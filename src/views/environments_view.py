# environments_view.py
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

"""Environments and variable management view."""

from gettext import gettext as _
import sqlite3

from gi.repository import Adw, GLib, GObject, Gtk

from ..database.models import Environment
from ..database.repository import ReqLabRepository


class EnvironmentsView(Gtk.Box):
    """Create, edit, activate, and delete environments and their variables."""

    __gsignals__ = {
        'environments-changed': (GObject.SignalFlags.RUN_FIRST, None, ()),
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
        empty.set_icon_name('preferences-system-network-symbolic')
        empty.set_title(_('No Environments Yet'))
        empty.set_description(
            _('Create environments like Development, Staging, or Production and reuse variables with {{name}}.')
        )
        empty_btn = Gtk.Button(label=_('New Environment'))
        empty_btn.add_css_class('pill')
        empty_btn.set_halign(Gtk.Align.CENTER)
        empty_btn.connect('clicked', lambda *_: self._prompt_environment_dialog(None))
        empty.set_child(empty_btn)
        self._stack.add_named(empty, 'empty')

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_vexpand(True)

        self._content_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        self._content_box.set_margin_top(16)
        self._content_box.set_margin_bottom(16)
        self._content_box.set_margin_start(16)
        self._content_box.set_margin_end(16)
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

        title = Gtk.Label(label=_('Environments & Variables'), xalign=0)
        title.add_css_class('heading')
        title.set_hexpand(True)
        bar.append(title)

        new_btn = Gtk.Button()
        new_content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        new_content.append(Gtk.Image.new_from_icon_name('list-add-symbolic'))
        new_content.append(Gtk.Label(label=_('New Environment')))
        new_btn.set_child(new_content)
        new_btn.connect('clicked', lambda *_: self._prompt_environment_dialog(None))
        bar.append(new_btn)

        self.append(bar)
        self.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

    def refresh(self):
        while (child := self._content_box.get_first_child()) is not None:
            self._content_box.remove(child)

        environments = self.repository.list_environments()
        if not environments:
            self._stack.set_visible_child_name('empty')
            return

        for env in environments:
            self._content_box.append(self._build_env_group(env))

        self._stack.set_visible_child_name('list')

    def _build_env_group(self, env: Environment) -> Adw.PreferencesGroup:
        title = GLib.markup_escape_text(env.name)
        desc = _('Active environment') if env.is_active else _('Inactive')
        group = Adw.PreferencesGroup(title=title, description=desc)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)

        active_btn = Gtk.Button(label=_('Active') if env.is_active else _('Use'))
        if env.is_active:
            active_btn.add_css_class('suggested-action')
        active_btn.connect('clicked', lambda *_, e=env: self._toggle_active(e))
        actions.append(active_btn)

        edit_btn = Gtk.Button.new_from_icon_name('document-edit-symbolic')
        edit_btn.add_css_class('flat')
        edit_btn.set_tooltip_text(_('Edit Environment'))
        edit_btn.connect('clicked', lambda *_, e=env: self._prompt_environment_dialog(e))
        actions.append(edit_btn)

        del_btn = Gtk.Button.new_from_icon_name('edit-delete-symbolic')
        del_btn.add_css_class('flat')
        del_btn.set_tooltip_text(_('Delete Environment'))
        del_btn.connect('clicked', lambda *_, e=env: self._confirm_delete(e))
        actions.append(del_btn)

        group.set_header_suffix(actions)

        if env.variables:
            for key, value in env.variables.items():
                row = Adw.ActionRow(
                    title=GLib.markup_escape_text(key),
                    subtitle=GLib.markup_escape_text(value),
                )
                row.set_subtitle_selectable(True)
                row.add_css_class('property')
                group.add(row)
        else:
            empty_row = Adw.ActionRow(title=_('No variables defined'))
            empty_row.add_css_class('dim-label')
            group.add(empty_row)

        return group

    def _toggle_active(self, env: Environment):
        new_id = None if env.is_active else env.id
        self.repository.set_active_environment(new_id)
        self.refresh()
        self.emit('environments-changed')

    def _confirm_delete(self, env: Environment):
        dialog = Adw.AlertDialog(
            heading=_('Delete "{name}"?').format(name=env.name),
            body=_('All variables in this environment will be removed.'),
        )
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('delete', _('Delete'))
        dialog.set_response_appearance('delete', Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response('cancel')
        dialog.set_close_response('cancel')

        def on_response(_dlg, response):
            if response == 'delete':
                self.repository.delete_environment(env.id)
                self.refresh()
                self.emit('environments-changed')
                self.emit('toast', _('Environment deleted.'))

        dialog.connect('response', on_response)
        dialog.present(self.get_root())

    def _prompt_environment_dialog(self, env: Environment | None):
        is_edit = env is not None
        dialog = Adw.AlertDialog(
            heading=_('Edit Environment') if is_edit else _('New Environment'),
            body=_('Enter variables one per line as key=value.'),
        )

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)

        name_entry = Gtk.Entry()
        name_entry.set_placeholder_text(_('Environment name (e.g. Development)'))
        name_entry.set_text('' if env is None else env.name)
        box.append(name_entry)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_min_content_height(120)
        scrolled.add_css_class('card')

        vars_view = Gtk.TextView()
        vars_view.set_top_margin(6)
        vars_view.set_bottom_margin(6)
        vars_view.set_left_margin(6)
        vars_view.set_right_margin(6)
        vars_view.add_css_class('body-editor')
        vars_buf = vars_view.get_buffer()
        if env is not None and env.variables:
            vars_buf.set_text('\n'.join(f'{k}={v}' for k, v in env.variables.items()))
        scrolled.set_child(vars_view)
        box.append(scrolled)

        dialog.set_extra_child(box)
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('save', _('Save') if is_edit else _('Create'))
        dialog.set_response_appearance('save', Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response('save')
        dialog.set_close_response('cancel')

        def on_response(_dlg, response):
            if response != 'save':
                return
            name = name_entry.get_text().strip()
            if not name:
                self.emit('toast', _('Environment name is required.'))
                return
            start = vars_buf.get_start_iter()
            end = vars_buf.get_end_iter()
            raw = vars_buf.get_text(start, end, True)
            variables: dict[str, str] = {}
            for line in raw.splitlines():
                stripped = line.strip()
                if not stripped or '=' not in stripped:
                    continue
                k, v = stripped.split('=', 1)
                if k.strip():
                    variables[k.strip()] = v.strip()

            try:
                if env is None:
                    self.repository.create_environment(name, variables)
                else:
                    self.repository.update_environment(env.id, name, variables)
            except sqlite3.IntegrityError:
                self.emit('toast', _('An environment named "{name}" already exists.').format(name=name))
                return

            self.refresh()
            self.emit('environments-changed')
            self.emit('toast', _('Saved environment "{name}".').format(name=name))

        dialog.connect('response', on_response)
        dialog.present(self.get_root())
