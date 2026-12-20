# key_value_editor.py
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

"""Reusable key-value list editor for query parameters and HTTP headers."""

from gettext import gettext as _

from gi.repository import GObject, Gtk

from ..core.request_builder import KeyValueEntry
from ..core.variables import is_sensitive_plaintext_header


class KeyValueRow(Gtk.Box):
    """A single editable key-value row with enable toggle and remove button."""

    __gsignals__ = {
        'changed': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'remove-requested': (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(
        self,
        key_placeholder='Key',
        value_placeholder='Value',
        entry=None,
        warn_sensitive_headers: bool = False,
    ):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._warn_sensitive = warn_sensitive_headers
        self.set_margin_top(4)
        self.set_margin_bottom(4)
        self.set_margin_start(6)
        self.set_margin_end(6)

        self.check = Gtk.CheckButton()
        self.check.set_active(True if entry is None else entry.enabled)
        self.check.set_tooltip_text(_('Enable or disable this row'))
        self.check.connect('toggled', lambda *_: self.emit('changed'))
        self.append(self.check)

        self.key_entry = Gtk.Entry()
        self.key_entry.set_hexpand(True)
        self.key_entry.add_css_class('code')
        self.key_entry.set_placeholder_text(key_placeholder)
        self.key_entry.set_text('' if entry is None else entry.key)
        self.key_entry.connect('changed', self._on_field_changed)
        self.append(self.key_entry)

        self.value_entry = Gtk.Entry()
        self.value_entry.set_hexpand(True)
        self.value_entry.add_css_class('code')
        self.value_entry.set_placeholder_text(value_placeholder)
        self.value_entry.set_text('' if entry is None else entry.value)
        self.value_entry.connect('changed', self._on_field_changed)
        self.append(self.value_entry)

        self.secret_warn_icon = Gtk.Image.new_from_icon_name('dialog-warning-symbolic')
        self.secret_warn_icon.set_pixel_size(14)
        self.secret_warn_icon.add_css_class('warning')
        self.secret_warn_icon.set_tooltip_text(
            _('Plaintext secret header — move to the Auth tab or a {{secret}} env variable to store in keyring.')
        )
        self.secret_warn_icon.set_visible(False)
        self.append(self.secret_warn_icon)
        self._update_secret_warning()

        remove_btn = Gtk.Button.new_from_icon_name('edit-delete-symbolic')
        remove_btn.add_css_class('flat')
        remove_btn.set_tooltip_text(_('Remove row'))
        remove_btn.connect('clicked', lambda *_: self.emit('remove-requested'))
        self.append(remove_btn)

    def _on_field_changed(self, _entry):
        self._update_secret_warning()
        self.emit('changed')

    def _update_secret_warning(self):
        if not self._warn_sensitive:
            self.secret_warn_icon.set_visible(False)
            return
        warn = is_sensitive_plaintext_header(
            self.key_entry.get_text(),
            self.value_entry.get_text(),
        )
        self.secret_warn_icon.set_visible(warn)

    def get_entry(self) -> KeyValueEntry:
        """Return the current row data."""
        return KeyValueEntry(
            key=self.key_entry.get_text(),
            value=self.value_entry.get_text(),
            enabled=self.check.get_active(),
        )


class KeyValueEditor(Gtk.Box):
    """Editable list of KeyValueRow items with an Add button."""

    __gsignals__ = {
        'changed': (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(
        self,
        key_placeholder='Key',
        value_placeholder='Value',
        add_label='Add Row',
        empty_label='No entries yet.',
        warn_sensitive_headers: bool = False,
    ):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._key_placeholder = key_placeholder
        self._value_placeholder = value_placeholder
        self._warn_sensitive = warn_sensitive_headers
        self._rows: list[KeyValueRow] = []

        self.set_margin_top(8)
        self.set_margin_bottom(8)
        self.set_margin_start(12)
        self.set_margin_end(12)

        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        add_btn = Gtk.Button()
        add_content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        add_content.append(Gtk.Image.new_from_icon_name('list-add-symbolic'))
        add_content.append(Gtk.Label(label=add_label))
        add_btn.set_child(add_content)
        add_btn.add_css_class('flat')
        add_btn.connect('clicked', lambda *_: self.add_row())
        toolbar.append(add_btn)

        self._empty_hint = Gtk.Label(label=empty_label, xalign=0)
        self._empty_hint.add_css_class('dim-label')
        self._empty_hint.add_css_class('caption')
        toolbar.append(self._empty_hint)
        self.append(toolbar)

        self._list_box = Gtk.ListBox()
        self._list_box.set_selection_mode(Gtk.SelectionMode.NONE)
        self._list_box.add_css_class('boxed-list')

        self._scrolled = Gtk.ScrolledWindow()
        self._scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._scrolled.set_propagate_natural_height(True)
        self._scrolled.set_vexpand(False)
        self._scrolled.set_child(self._list_box)
        self._scrolled.set_visible(False)
        self.append(self._scrolled)

    def _sync_empty_state(self):
        has_rows = bool(self._rows)
        self._empty_hint.set_visible(not has_rows)
        self._scrolled.set_visible(has_rows)

    def add_row(self, entry=None):
        """Append a new editable row."""
        row_widget = KeyValueRow(
            key_placeholder=self._key_placeholder,
            value_placeholder=self._value_placeholder,
            entry=entry,
            warn_sensitive_headers=self._warn_sensitive,
        )
        list_row = Gtk.ListBoxRow()
        list_row.set_activatable(False)
        list_row.set_child(row_widget)

        row_widget.connect('changed', lambda *_: self.emit('changed'))
        row_widget.connect(
            'remove-requested',
            lambda *_: self._remove_row(row_widget, list_row),
        )

        self._rows.append(row_widget)
        self._list_box.append(list_row)
        self._sync_empty_state()
        self.emit('changed')

    def _remove_row(self, row_widget: KeyValueRow, list_row: Gtk.ListBoxRow):
        if row_widget in self._rows:
            self._rows.remove(row_widget)
        self._list_box.remove(list_row)
        self._sync_empty_state()
        self.emit('changed')

    def get_entries(self) -> list[KeyValueEntry]:
        """Return all rows as KeyValueEntry instances."""
        return [row.get_entry() for row in self._rows]

    def set_entries(self, entries: list[KeyValueEntry]):
        """Replace all rows with the provided entries."""
        while self._rows:
            row_widget = self._rows.pop()
            parent = row_widget.get_parent()
            if parent is not None:
                self._list_box.remove(parent)
        for entry in entries:
            self.add_row(entry)
        self._sync_empty_state()
