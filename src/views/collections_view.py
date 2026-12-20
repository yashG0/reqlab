# collections_view.py
#
# Copyright 2026 Yash Gaurkar
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Collections, folders, and saved requests management view."""

from gettext import gettext as _

from gi.repository import Adw, Gio, GLib, GObject, Gtk

from ..core.request_builder import KeyValueEntry
from ..database.models import Collection, SavedRequest
from ..database.repository import ReqLabRepository
from ..services.export_service import export_collection_json, import_collection_json


def _make_action_popover(items: list[tuple[str, object, bool]]) -> Gtk.Popover:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
    box.set_margin_top(4)
    box.set_margin_bottom(4)
    box.set_margin_start(4)
    box.set_margin_end(4)

    popover = Gtk.Popover()
    popover.set_child(box)

    for label, callback, destructive in items:
        btn = Gtk.Button(label=label)
        btn.add_css_class('flat')
        if destructive:
            btn.add_css_class('destructive-action')
        child_label = btn.get_child()
        if isinstance(child_label, Gtk.Label):
            child_label.set_xalign(0)
        btn.connect('clicked', lambda *_a, cb=callback: (popover.popdown(), cb()))
        box.append(btn)

    return popover


class CollectionsView(Gtk.Box):
    """Displays saved requests organized into collapsible collections and folders."""

    __gsignals__ = {
        'open-request': (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        'toast': (GObject.SignalFlags.RUN_FIRST, None, (str,)),
    }

    def __init__(self, repository: ReqLabRepository):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.repository = repository
        self._collapsed_ids: set[int] = set()

        self._build_toolbar()

        self._stack = Gtk.Stack()
        self._stack.set_vexpand(True)
        self.append(self._stack)

        empty = Adw.StatusPage()
        empty.set_icon_name('folder-symbolic')
        empty.set_title(_('No Saved Requests Yet'))
        empty.set_description(
            _('Create a collection or save a request to organize your APIs.')
        )
        empty_btn = Gtk.Button(label=_('Create Collection'))
        empty_btn.add_css_class('pill')
        empty_btn.add_css_class('suggested-action')
        empty_btn.set_halign(Gtk.Align.CENTER)
        empty_btn.connect('clicked', lambda *_: self._prompt_new_collection(parent_id=None))
        empty.set_child(empty_btn)
        self._stack.add_named(empty, 'empty')

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_vexpand(True)

        self._content_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        self._content_box.set_margin_top(12)
        self._content_box.set_margin_bottom(16)
        self._content_box.set_margin_start(16)
        self._content_box.set_margin_end(16)
        self._content_box.set_valign(Gtk.Align.START)
        clamp = Adw.Clamp(maximum_size=820, child=self._content_box)
        scrolled.set_child(clamp)
        self._stack.add_named(scrolled, 'list')

        self.refresh()

    def _build_toolbar(self):
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        bar.set_margin_top(8)
        bar.set_margin_bottom(8)
        bar.set_margin_start(16)
        bar.set_margin_end(16)

        self._search_toggle = Gtk.ToggleButton()
        self._search_toggle.set_icon_name('edit-find-symbolic')
        self._search_toggle.add_css_class('flat')
        self._search_toggle.set_tooltip_text(_('Search collections (Ctrl+F)'))
        self._search_toggle.update_property([Gtk.AccessibleProperty.LABEL], [_('Search collections')])
        bar.append(self._search_toggle)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        bar.append(spacer)

        self._new_btn = Gtk.Button()
        new_content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        new_content.append(Gtk.Image.new_from_icon_name('folder-new-symbolic'))
        new_content.append(Gtk.Label(label=_('New Collection')))
        self._new_btn.set_child(new_content)
        self._new_btn.connect('clicked', lambda *_: self._prompt_new_collection(parent_id=None))
        bar.append(self._new_btn)

        overflow_btn = Gtk.MenuButton()
        overflow_btn.set_icon_name('view-more-symbolic')
        overflow_btn.add_css_class('flat')
        overflow_btn.set_tooltip_text(_('Collection Actions'))
        overflow_btn.set_popover(
            _make_action_popover([
                (_('Import Collections…'), self._on_import_clicked, False),
                (_('Export Collections…'), self._on_export_clicked, False),
            ])
        )
        bar.append(overflow_btn)

        bar_clamp = Adw.Clamp(maximum_size=820, child=bar)
        self.append(bar_clamp)

        # Collapsible search bar
        self._search_bar = Gtk.SearchBar()
        self._search_bar.bind_property(
            'search-mode-enabled',
            self._search_toggle,
            'active',
            GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE,
        )
        self._search_entry = Gtk.SearchEntry()
        self._search_entry.set_placeholder_text(_('Filter by name, method, or URL…'))
        self._search_entry.set_hexpand(True)
        self._search_entry.connect('search-changed', lambda *_: self.refresh())
        self._search_bar.set_child(Adw.Clamp(maximum_size=820, child=self._search_entry))
        self._search_bar.connect_entry(self._search_entry)
        self.append(self._search_bar)

        self.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

    def toggle_search(self):
        """Show and focus the collection search bar."""
        self._search_bar.set_search_mode(True)
        self._search_entry.grab_focus()

    def refresh(self):
        """Reload collections and saved requests from SQLite."""
        while (child := self._content_box.get_first_child()) is not None:
            self._content_box.remove(child)

        collections = self.repository.list_collections()
        requests = self.repository.list_request_summaries()
        has_any = bool(collections or requests)
        self._new_btn.set_visible(has_any)

        query = self._search_entry.get_text().strip().lower()
        if query:
            requests = [
                r for r in requests
                if query in r.name.lower() or query in r.method.lower() or query in r.url.lower()
            ]

        if not has_any:
            self._stack.set_visible_child_name('empty')
            return

        if query and not requests:
            no_match = Adw.StatusPage(
                icon_name='edit-find-symbolic',
                title=_('No Matching Requests'),
                description=_('No saved requests match "{query}".').format(query=query),
            )
            self._content_box.append(no_match)
            self._stack.set_visible_child_name('list')
            return

        by_parent: dict[int | None, list[Collection]] = {}
        for col in collections:
            by_parent.setdefault(col.parent_id, []).append(col)

        reqs_by_col: dict[int | None, list[SavedRequest]] = {}
        for req in requests:
            reqs_by_col.setdefault(req.collection_id, []).append(req)

        for root_col in by_parent.get(None, []):
            self._render_collection(root_col, by_parent, reqs_by_col, depth=0)

        ungrouped = reqs_by_col.get(None, [])
        if ungrouped:
            group = Adw.PreferencesGroup(title=_('Unsorted Requests'))
            for req in ungrouped:
                group.add(self._build_request_row(req))
            self._content_box.append(group)

        self._stack.set_visible_child_name('list')

    def _emit_open_request(self, request_id: int | None):
        if request_id is None:
            return
        full_req = self.repository.get_request(request_id)
        if full_req is not None:
            self.emit('open-request', full_req)

    def _toggle_collapsed(self, collection_id: int):
        if collection_id in self._collapsed_ids:
            self._collapsed_ids.discard(collection_id)
        else:
            self._collapsed_ids.add(collection_id)
        self.refresh()

    def _render_collection(
        self,
        col: Collection,
        by_parent: dict[int | None, list[Collection]],
        reqs_by_col: dict[int | None, list[SavedRequest]],
        depth: int,
    ):
        is_collapsed = col.id in self._collapsed_ids
        group = Adw.PreferencesGroup(title=GLib.markup_escape_text(col.name))
        if depth > 0:
            group.set_margin_start(min(depth, 4) * 20)

        header_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)

        chevron_icon = 'pan-end-symbolic' if is_collapsed else 'pan-down-symbolic'
        collapse_btn = Gtk.Button.new_from_icon_name(chevron_icon)
        collapse_btn.add_css_class('flat')
        collapse_btn.set_tooltip_text(_('Expand') if is_collapsed else _('Collapse'))
        collapse_btn.connect('clicked', lambda *_, cid=col.id: self._toggle_collapsed(cid))
        header_actions.append(collapse_btn)

        col_menu_btn = Gtk.MenuButton()
        col_menu_btn.set_icon_name('view-more-symbolic')
        col_menu_btn.add_css_class('flat')
        col_menu_btn.set_tooltip_text(_('Collection Actions'))
        col_menu_btn.set_popover(
            _make_action_popover([
                (_('New Subfolder'), lambda cid=col.id: self._prompt_new_collection(parent_id=cid), False),
                (_('Rename'), lambda c=col: self._prompt_rename_collection(c), False),
                (_('Delete…'), lambda c=col: self._confirm_delete_collection(c), True),
            ])
        )
        header_actions.append(col_menu_btn)

        group.set_header_suffix(header_actions)

        if not is_collapsed:
            col_reqs = reqs_by_col.get(col.id, [])
            if col_reqs:
                for req in col_reqs:
                    group.add(self._build_request_row(req))
            elif not by_parent.get(col.id):
                empty_row = Adw.ActionRow(title=_('Empty collection'))
                empty_row.add_css_class('dim-label')
                group.add(empty_row)

        self._content_box.append(group)

        if not is_collapsed:
            for child_col in by_parent.get(col.id, []):
                self._render_collection(child_col, by_parent, reqs_by_col, depth=depth + 1)

    def _build_request_row(self, req: SavedRequest) -> Adw.ActionRow:
        row = Adw.ActionRow(
            title=GLib.markup_escape_text(req.name),
            subtitle=GLib.markup_escape_text(req.url),
        )
        row.set_activatable(True)
        row.connect('activated', lambda *_, rid=req.id: self._emit_open_request(rid))

        method_badge = Gtk.Label(label=req.method)
        method_badge.add_css_class('code')
        method_badge.add_css_class(f'method-{req.method.lower()}')
        method_badge.set_valign(Gtk.Align.CENTER)
        method_badge.set_width_chars(7)
        method_badge.set_xalign(0)
        row.add_prefix(method_badge)

        menu_btn = Gtk.MenuButton()
        menu_btn.set_icon_name('view-more-symbolic')
        menu_btn.add_css_class('flat')
        menu_btn.set_valign(Gtk.Align.CENTER)
        menu_btn.set_tooltip_text(_('Request Actions'))
        menu_btn.set_popover(
            _make_action_popover([
                (_('Rename'), lambda r=req: self._prompt_rename_request(r), False),
                (_('Duplicate'), lambda rid=req.id: self._duplicate_request(rid), False),
                (_('Delete…'), lambda r=req: self._confirm_delete_request(r), True),
            ])
        )
        row.add_suffix(menu_btn)

        return row

    def _prompt_text(self, heading: str, initial: str, confirm_label: str, on_confirm):
        dialog = Adw.AlertDialog(heading=heading)
        entry = Gtk.Entry()
        entry.set_text(initial)
        entry.set_activates_default(True)
        dialog.set_extra_child(entry)
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('confirm', confirm_label)
        dialog.set_response_appearance('confirm', Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response('confirm')
        dialog.set_close_response('cancel')

        def on_response(_dlg, response):
            if response == 'confirm':
                text = entry.get_text().strip()
                if text:
                    on_confirm(text)

        dialog.connect('response', on_response)
        dialog.present(self.get_root())

    def _prompt_new_collection(self, parent_id: int | None):
        heading = _('New Folder') if parent_id is not None else _('New Collection')

        def create(name: str):
            self.repository.create_collection(name, parent_id=parent_id)
            self.refresh()
            self.emit('toast', _('Created "{name}".').format(name=name))

        self._prompt_text(heading, '', _('Create'), create)

    def _prompt_rename_collection(self, col: Collection):
        def rename(name: str):
            self.repository.rename_collection(col.id, name)
            self.refresh()
            self.emit('toast', _('Collection renamed.'))

        self._prompt_text(_('Rename Collection'), col.name, _('Rename'), rename)

    def _confirm_delete_collection(self, col: Collection):
        count = len(self.repository.list_requests(collection_id=col.id))
        if count > 0:
            body = _('Subfolders will be deleted. {n} saved request(s) inside will become unsorted.').format(n=count)
        else:
            body = _('Subfolders inside this collection will also be deleted.')
        dialog = Adw.AlertDialog(
            heading=_('Delete "{name}"?').format(name=col.name),
            body=body,
        )
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('delete', _('Delete'))
        dialog.set_response_appearance('delete', Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('cancel')
        dialog.set_close_response('cancel')

        def on_response(_dlg, response):
            if response == 'delete':
                self.repository.delete_collection(col.id)
                self.refresh()
                self.emit('toast', _('Collection deleted.'))

        dialog.connect('response', on_response)
        dialog.present(self.get_root())

    def _prompt_rename_request(self, req: SavedRequest):
        def rename(name: str):
            if req.id is not None:
                self.repository.rename_request(req.id, name)
                self.refresh()
                self.emit('toast', _('Request renamed.'))

        self._prompt_text(_('Rename Request'), req.name, _('Rename'), rename)

    def _duplicate_request(self, request_id: int | None):
        if request_id is None:
            return
        dup = self.repository.duplicate_request(request_id)
        if dup is not None:
            self.refresh()
            self.emit('toast', _('Request duplicated.'))

    def _confirm_delete_request(self, req: SavedRequest):
        dialog = Adw.AlertDialog(
            heading=_('Delete "{name}"?').format(name=req.name),
            body=_('This saved request will be permanently removed.'),
        )
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('delete', _('Delete'))
        dialog.set_response_appearance('delete', Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('cancel')
        dialog.set_close_response('cancel')

        def on_response(_dlg, response):
            if response == 'delete' and req.id is not None:
                self.repository.delete_request(req.id)
                self.refresh()
                self.emit('toast', _('Request deleted.'))

        dialog.connect('response', on_response)
        dialog.present(self.get_root())

    def _on_import_clicked(self):
        dialog = Gtk.FileDialog(title=_('Import Collections JSON'))
        root = self.get_root()
        window = root if isinstance(root, Gtk.Window) else None
        dialog.open(window, None, self._on_import_finish)

    def _on_import_finish(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult):
        try:
            gfile = dialog.open_finish(result)
        except GLib.Error:
            return
        path = gfile.get_path()
        if not path:
            return
        try:
            with open(path, 'r', encoding='utf-8') as fh:
                col_names, req_dicts = import_collection_json(fh.read())
        except Exception as exc:
            self.emit('toast', _('Import failed: {err}').format(err=exc))
            return

        name_to_id: dict[str, int] = {c.name: c.id for c in self.repository.list_collections()}
        for col_name in col_names:
            if col_name not in name_to_id:
                created = self.repository.create_collection(col_name)
                name_to_id[col_name] = created.id

        for item in req_dicts:
            col_name = item.get('collection_name')
            col_id = name_to_id.get(col_name) if col_name else None
            params = [
                KeyValueEntry(str(p.get('key', '')), str(p.get('value', '')), bool(p.get('enabled', True)))
                for p in item.get('params', [])
                if isinstance(p, dict)
            ]
            headers = [
                KeyValueEntry(str(h.get('key', '')), str(h.get('value', '')), bool(h.get('enabled', True)))
                for h in item.get('headers', [])
                if isinstance(h, dict)
            ]
            self.repository.save_request(
                SavedRequest(
                    id=None,
                    collection_id=col_id,
                    name=str(item.get('name', 'Imported Request')),
                    method=str(item.get('method', 'GET')),
                    url=str(item.get('url', '')),
                    params=params,
                    headers=headers,
                    body_mode=str(item.get('body_mode', 'none')),
                    body=str(item.get('body', '')),
                )
            )

        self.refresh()
        self.emit('toast', _('Imported {count} requests.').format(count=len(req_dicts)))

    def _on_export_clicked(self):
        dialog = Adw.AlertDialog(
            heading=_('Export Collections'),
            body=_('Redact plaintext values of sensitive headers (Authorization, X-Api-Key, Cookie) before exporting?'),
        )
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('raw', _('Include Raw Headers'))
        dialog.add_response('redact', _('Export Redacted'))
        dialog.set_response_appearance('redact', Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response('redact')
        dialog.set_close_response('cancel')

        def on_choice(_dlg, response):
            if response not in ('redact', 'raw'):
                return
            redact = response == 'redact'
            file_dialog = Gtk.FileDialog(title=_('Export Collections JSON'))
            file_dialog.set_initial_name('reqlab-collections.json')
            root = self.get_root()
            window = root if isinstance(root, Gtk.Window) else None
            file_dialog.save(window, None, lambda d, res: self._on_export_finish(d, res, redact))

        dialog.connect('response', on_choice)
        dialog.present(self.get_root())

    def _on_export_finish(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult, redact_sensitive: bool = True):
        try:
            gfile = dialog.save_finish(result)
        except GLib.Error:
            return
        path = gfile.get_path()
        if not path:
            return
        payload = export_collection_json(
            self.repository.list_collections(),
            self.repository.list_requests(),
            redact_sensitive=redact_sensitive,
        )
        try:
            with open(path, 'w', encoding='utf-8') as fh:
                fh.write(payload)
        except OSError as exc:
            self.emit('toast', _('Export failed: {err}').format(err=exc))
            return
        msg = (
            _('Collections exported (sensitive headers redacted).')
            if redact_sensitive
            else _('Collections exported.')
        )
        self.emit('toast', msg)
