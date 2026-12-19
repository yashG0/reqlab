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

"""Request execution history view."""

from gettext import gettext as _

from gi.repository import Adw, GLib, GObject, Gtk

from ..core.response_parser import format_duration
from ..database.models import HistoryEntry
from ..database.repository import ReqLabRepository


class HistoryView(Gtk.Box):
    """Displays previously sent HTTP requests with reopen and clear actions."""

    __gsignals__ = {
        'open-history': (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        'toast': (GObject.SignalFlags.RUN_FIRST, None, (str,)),
    }

    def __init__(self, repository: ReqLabRepository):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.repository = repository

        self._build_toolbar()

        self._stack = Gtk.Stack()
        self._stack.set_vexpand(True)
        self.append(self._stack)

        empty = Adw.StatusPage()
        empty.set_icon_name('document-open-recent-symbolic')
        empty.set_title(_('No History Yet'))
        empty.set_description(_('Sent requests will appear here automatically.'))
        self._stack.add_named(empty, 'empty')

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_vexpand(True)

        self._list_box = Gtk.ListBox()
        self._list_box.set_selection_mode(Gtk.SelectionMode.NONE)
        self._list_box.add_css_class('boxed-list')
        self._list_box.set_margin_top(16)
        self._list_box.set_margin_bottom(16)
        self._list_box.set_margin_start(16)
        self._list_box.set_margin_end(16)

        clamp = Adw.Clamp(maximum_size=820, child=self._list_box)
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

        self._clear_btn = Gtk.Button(label=_('Clear History'))
        self._clear_btn.add_css_class('destructive-action')
        self._clear_btn.connect('clicked', lambda *_: self._confirm_clear())
        bar.append(self._clear_btn)

        self.append(bar)
        self.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

    def refresh(self):
        """Reload recent history entries from SQLite."""
        while (child := self._list_box.get_first_child()) is not None:
            self._list_box.remove(child)

        entries = self.repository.list_history(limit=100)
        self._clear_btn.set_sensitive(bool(entries))

        if not entries:
            self._stack.set_visible_child_name('empty')
            return

        for entry in entries:
            self._list_box.append(self._build_row(entry))

        self._stack.set_visible_child_name('list')

    def _build_row(self, entry: HistoryEntry) -> Adw.ActionRow:
        meta_parts = []
        if entry.status_code is not None:
            meta_parts.append(str(entry.status_code))
        elif entry.error_message:
            meta_parts.append(_('Error'))
        if entry.elapsed_ms is not None:
            meta_parts.append(format_duration(entry.elapsed_ms))
        if entry.executed_at:
            meta_parts.append(entry.executed_at.replace('T', ' ').replace('+00:00', ' UTC'))

        row = Adw.ActionRow(
            title=GLib.markup_escape_text(entry.url),
            subtitle=GLib.markup_escape_text('  •  '.join(meta_parts)),
        )
        row.set_activatable(True)
        row.connect('activated', lambda *_, e=entry: self.emit('open-history', e))

        method_badge = Gtk.Label(label=entry.method)
        method_badge.add_css_class(f'method-{entry.method.lower()}')
        method_badge.set_valign(Gtk.Align.CENTER)
        method_badge.set_width_chars(7)
        method_badge.set_xalign(0)
        row.add_prefix(method_badge)

        del_btn = Gtk.Button.new_from_icon_name('user-trash-symbolic')
        del_btn.add_css_class('flat')
        del_btn.set_valign(Gtk.Align.CENTER)
        del_btn.set_tooltip_text(_('Remove from History'))
        del_btn.connect('clicked', lambda *_, eid=entry.id: self._delete_entry(eid))
        row.add_suffix(del_btn)

        return row

    def _delete_entry(self, entry_id: int):
        self.repository.delete_history_entry(entry_id)
        self.refresh()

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
                self.repository.clear_history()
                self.refresh()
                self.emit('toast', _('History cleared.'))

        dialog.connect('response', on_response)
        dialog.present(self.get_root())
