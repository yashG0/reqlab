# history_view.py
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

"""Request execution history view with day grouping, search, and undo delete."""

from datetime import datetime, timedelta
from gettext import gettext as _

from gi.repository import Adw, GLib, GObject, Gtk

from ..core.response_parser import format_duration
from ..database.models import HistoryEntry
from ..database.repository import ReqLabRepository


def _parse_local_datetime(iso_str: str) -> datetime | None:
    if not iso_str:
        return None
    try:
        dt = datetime.fromisoformat(iso_str)
        if dt.tzinfo is not None:
            return dt.astimezone()
        return dt
    except ValueError:
        return None


def _format_relative_time(dt: datetime | None) -> str:
    if dt is None:
        return ''
    now = datetime.now(dt.tzinfo)
    seconds = int((now - dt).total_seconds())
    if seconds < 60:
        return _('just now')
    minutes = seconds // 60
    if minutes < 60:
        return _('{n} min ago').format(n=minutes)
    hours = minutes // 60
    if hours < 24:
        return _('{n} hr ago').format(n=hours)
    return dt.strftime('%H:%M')


def _day_group_label(dt: datetime | None) -> str:
    if dt is None:
        return _('Earlier')
    today = datetime.now(dt.tzinfo).date()
    entry_date = dt.date()
    if entry_date == today:
        return _('Today')
    if entry_date == today - timedelta(days=1):
        return _('Yesterday')
    return entry_date.isoformat()


class HistoryView(Gtk.Box):
    """Displays previously sent HTTP requests grouped by day with reopen, search, and undo."""

    __gsignals__ = {
        'open-history': (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        'go-to-request': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'toast': (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        'toast-undo': (GObject.SignalFlags.RUN_FIRST, None, (str, object, object)),
    }

    def __init__(self, repository: ReqLabRepository):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.repository = repository
        self._pending_deletes: set[int] = set()

        self._build_toolbar()

        self._stack = Gtk.Stack()
        self._stack.set_vexpand(True)
        self.append(self._stack)

        empty = Adw.StatusPage()
        empty.set_icon_name('document-open-recent-symbolic')
        empty.set_title(_('No History Yet'))
        empty.set_description(_('Sent requests will appear here automatically.'))
        cta_btn = Gtk.Button(label=_('Send a Request'))
        cta_btn.add_css_class('pill')
        cta_btn.set_halign(Gtk.Align.CENTER)
        cta_btn.connect('clicked', lambda *_: self.emit('go-to-request'))
        empty.set_child(cta_btn)
        self._stack.add_named(empty, 'empty')

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_vexpand(True)

        self._content_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        self._content_box.set_margin_top(16)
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
        bar.set_margin_top(12)
        bar.set_margin_bottom(12)
        bar.set_margin_start(16)
        bar.set_margin_end(16)

        title = Gtk.Label(label=_('Request History'), xalign=0)
        title.add_css_class('heading')
        title.set_hexpand(True)
        bar.append(title)

        self._search_entry = Gtk.SearchEntry()
        self._search_entry.set_placeholder_text(_('Search history…'))
        self._search_entry.connect('search-changed', lambda *_: self.refresh())
        bar.append(self._search_entry)

        self._clear_btn = Gtk.Button(label=_('Clear History'))
        self._clear_btn.add_css_class('destructive-action')
        self._clear_btn.connect('clicked', lambda *_: self._confirm_clear())
        bar.append(self._clear_btn)

        self.append(bar)
        self.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

    def _collapse_consecutive(self, entries: list[HistoryEntry]) -> list[tuple[HistoryEntry, int]]:
        collapsed: list[tuple[HistoryEntry, int]] = []
        for entry in entries:
            if collapsed:
                prev, count = collapsed[-1]
                if (
                    prev.method == entry.method
                    and prev.url == entry.url
                    and prev.body == entry.body
                    and prev.status_code == entry.status_code
                ):
                    collapsed[-1] = (prev, count + 1)
                    continue
            collapsed.append((entry, 1))
        return collapsed

    def refresh(self):
        """Reload recent history entries from SQLite."""
        while (child := self._content_box.get_first_child()) is not None:
            self._content_box.remove(child)

        raw_entries = [
            e for e in self.repository.list_history(limit=200)
            if e.id not in self._pending_deletes
        ]
        self._clear_btn.set_sensitive(bool(raw_entries))

        query = self._search_entry.get_text().strip().lower() if hasattr(self, '_search_entry') else ''
        if query:
            raw_entries = [
                e for e in raw_entries
                if query in e.method.lower()
                or query in e.url.lower()
                or (e.status_code is not None and query in str(e.status_code))
            ]

        if not raw_entries:
            self._stack.set_visible_child_name('empty')
            return

        # Group by day label preserving order
        groups: list[tuple[str, list[HistoryEntry]]] = []
        group_map: dict[str, list[HistoryEntry]] = {}
        for entry in raw_entries:
            dt = _parse_local_datetime(entry.executed_at)
            label = _day_group_label(dt)
            if label not in group_map:
                group_map[label] = []
                groups.append((label, group_map[label]))
            group_map[label].append(entry)

        for label, group_entries in groups:
            pref_group = Adw.PreferencesGroup(title=label)
            for entry, repeat_count in self._collapse_consecutive(group_entries):
                pref_group.add(self._build_row(entry, repeat_count))
            self._content_box.append(pref_group)

        self._stack.set_visible_child_name('list')

    def _build_row(self, entry: HistoryEntry, repeat_count: int = 1) -> Adw.ActionRow:
        dt = _parse_local_datetime(entry.executed_at)
        meta_parts = []
        if entry.elapsed_ms is not None:
            meta_parts.append(format_duration(entry.elapsed_ms))
        if dt is not None:
            meta_parts.append(_format_relative_time(dt))
        elif entry.error_message:
            meta_parts.append(_('Error'))

        row = Adw.ActionRow(
            title=GLib.markup_escape_text(entry.url),
            subtitle=GLib.markup_escape_text('  •  '.join(meta_parts)),
        )
        if dt is not None:
            row.set_tooltip_text(dt.strftime('%Y-%m-%d %H:%M:%S %Z'))
        row.set_activatable(True)
        row.connect('activated', lambda *_, e=entry: self.emit('open-history', e))

        method_badge = Gtk.Label(label=entry.method)
        method_badge.add_css_class(f'method-{entry.method.lower()}')
        method_badge.set_valign(Gtk.Align.CENTER)
        method_badge.set_width_chars(7)
        method_badge.set_xalign(0)
        row.add_prefix(method_badge)

        if entry.status_code is not None:
            status_lbl = Gtk.Label(label=str(entry.status_code))
            status_lbl.add_css_class('status-badge')
            if 200 <= entry.status_code < 300:
                status_lbl.add_css_class('status-ok')
            elif 300 <= entry.status_code < 400:
                status_lbl.add_css_class('status-redirect')
            elif 400 <= entry.status_code < 500:
                status_lbl.add_css_class('status-client-err')
            else:
                status_lbl.add_css_class('status-server-err')
            status_lbl.set_valign(Gtk.Align.CENTER)
            row.add_suffix(status_lbl)

        if repeat_count > 1:
            count_lbl = Gtk.Label(label=f'×{repeat_count}')
            count_lbl.add_css_class('dim-label')
            count_lbl.set_valign(Gtk.Align.CENTER)
            row.add_suffix(count_lbl)

        del_btn = Gtk.Button.new_from_icon_name('edit-delete-symbolic')
        del_btn.add_css_class('flat')
        del_btn.set_valign(Gtk.Align.CENTER)
        del_btn.set_tooltip_text(_('Remove from History'))
        del_btn.connect('clicked', lambda *_, eid=entry.id: self._delete_entry_with_undo(eid))
        row.add_suffix(del_btn)

        return row

    def _delete_entry_with_undo(self, entry_id: int):
        self._pending_deletes.add(entry_id)
        self.refresh()

        def on_undo():
            self._pending_deletes.discard(entry_id)
            self.refresh()

        def on_commit():
            if entry_id in self._pending_deletes:
                self._pending_deletes.discard(entry_id)
                self.repository.delete_history_entry(entry_id)

        self.emit('toast-undo', _('Removed from history.'), on_undo, on_commit)

    def _confirm_clear(self):
        dialog = Adw.AlertDialog(
            heading=_('Clear all request history?'),
            body=_('This action cannot be undone.'),
        )
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('clear', _('Clear'))
        dialog.set_response_appearance('clear', Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('cancel')
        dialog.set_close_response('cancel')

        def on_response(_dlg, response):
            if response == 'clear':
                self._pending_deletes.clear()
                self.repository.clear_history()
                self.refresh()
                self.emit('toast', _('History cleared.'))

        dialog.connect('response', on_response)
        dialog.present(self.get_root())
