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

"""Structured environments and variable management view with Secret Service support."""

from gettext import gettext as _
import sqlite3
import uuid

from gi.repository import Adw, Gdk, GLib, GObject, Gtk

from ..database.models import Environment
from ..database.repository import ReqLabRepository
from ..services.secret_service import SecretService
from .collections_view import _make_action_popover

SECRET_PREFIX = '__secret__:'


def is_secret_marker(value: str) -> bool:
    """Return True if a stored environment variable references Secret Service."""
    return isinstance(value, str) and value.startswith(SECRET_PREFIX)


def resolve_environment_variables(
    variables: dict[str, str],
    secrets: SecretService | None,
) -> dict[str, str]:
    """Resolve any __secret__:<ref> entries via SecretService."""
    resolved: dict[str, str] = {}
    for key, raw_value in variables.items():
        if is_secret_marker(raw_value):
            ref = raw_value[len(SECRET_PREFIX):]
            secret = secrets.get_secret(ref) if secrets is not None else None
            if secret is not None:
                resolved[key] = secret
        else:
            resolved[key] = raw_value
    return resolved


class EnvironmentsView(Gtk.Box):
    """Manage environments with Text/Secret variables, inline editing, and Secret Service."""

    __gsignals__ = {
        'environments-changed': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'toast': (GObject.SignalFlags.RUN_FIRST, None, (str,)),
    }

    def __init__(self, repository: ReqLabRepository, secrets: SecretService | None = None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.repository = repository
        self.secrets = secrets or SecretService()

        self._build_toolbar()

        self._stack = Gtk.Stack()
        self._stack.set_vexpand(True)
        self.append(self._stack)

        empty = Adw.StatusPage()
        empty.set_icon_name('preferences-other-symbolic')
        empty.set_title(_('No Environments Yet'))
        empty.set_description(
            _('Create environments like Development, Staging, or Production and reuse variables with {{name}}.')
        )
        empty_btn = Gtk.Button(label=_('New Environment'))
        empty_btn.add_css_class('pill')
        empty_btn.add_css_class('suggested-action')
        empty_btn.set_halign(Gtk.Align.CENTER)
        empty_btn.connect('clicked', lambda *_: self._prompt_create_environment())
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
        clamp = Adw.Clamp(maximum_size=900, child=self._content_box)
        scrolled.set_child(clamp)
        self._stack.add_named(scrolled, 'list')

        self.refresh()

    def _build_toolbar(self):
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        bar.set_margin_top(8)
        bar.set_margin_bottom(8)
        bar.set_margin_start(16)
        bar.set_margin_end(16)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        bar.append(spacer)

        self._new_btn = Gtk.Button()
        new_content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        new_content.append(Gtk.Image.new_from_icon_name('list-add-symbolic'))
        new_content.append(Gtk.Label(label=_('New Environment')))
        self._new_btn.set_child(new_content)
        self._new_btn.connect('clicked', lambda *_: self._prompt_create_environment())
        bar.append(self._new_btn)

        self.append(Adw.Clamp(maximum_size=900, child=bar))
        self.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

    def refresh(self):
        while (child := self._content_box.get_first_child()) is not None:
            self._content_box.remove(child)

        environments = self.repository.list_environments()
        self._new_btn.set_visible(bool(environments))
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

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)

        active_btn = Gtk.Button(label=_('Active') if env.is_active else _('Use'))
        active_btn.set_tooltip_text(
            _('Click to deactivate') if env.is_active else _('Set as active environment')
        )
        if env.is_active:
            active_btn.add_css_class('suggested-action')
        active_btn.connect('clicked', lambda *_, e=env: self._toggle_active(e))
        actions.append(active_btn)

        menu_btn = Gtk.MenuButton()
        menu_btn.set_icon_name('view-more-symbolic')
        menu_btn.add_css_class('flat')
        menu_btn.set_tooltip_text(_('Environment Actions'))
        menu_btn.update_property([Gtk.AccessibleProperty.LABEL], [_('Environment Actions')])
        menu_btn.set_popover(
            _make_action_popover([
                (_('Rename Environment'), lambda e=env: self._prompt_rename_environment(e), False),
                (_('Delete Environment…'), lambda e=env: self._confirm_delete(e), True),
            ])
        )
        actions.append(menu_btn)

        group.set_header_suffix(actions)

        # Column header row when variables exist
        if env.variables:
            hdr_row = Adw.PreferencesRow()
            hdr_row.set_activatable(False)
            hdr_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            hdr_box.set_margin_top(6)
            hdr_box.set_margin_bottom(6)
            hdr_box.set_margin_start(12)
            hdr_box.set_margin_end(12)

            for text, width in ((_('NAME'), 180), (_('TYPE'), 72)):
                lbl = Gtk.Label(label=text, xalign=0)
                lbl.add_css_class('caption-heading')
                lbl.add_css_class('dim-label')
                lbl.set_size_request(width, -1)
                hdr_box.append(lbl)

            val_hdr = Gtk.Label(label=_('VALUE'), xalign=0)
            val_hdr.add_css_class('caption-heading')
            val_hdr.add_css_class('dim-label')
            val_hdr.set_hexpand(True)
            hdr_box.append(val_hdr)

            hdr_row.set_child(hdr_box)
            group.add(hdr_row)

        for key, raw_value in env.variables.items():
            group.add(self._build_variable_row(env, key, raw_value))

        group.add(self._build_add_row(env))
        return group

    def _build_variable_row(self, env: Environment, key: str, raw_value: str) -> Adw.PreferencesRow:
        is_secret = is_secret_marker(raw_value)
        secret_ref = raw_value[len(SECRET_PREFIX):] if is_secret else None
        display_value = (
            (self.secrets.get_secret(secret_ref) or '')
            if is_secret and secret_ref
            else raw_value
        )

        row = Adw.PreferencesRow()
        row.set_activatable(False)
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        box.set_margin_top(6)
        box.set_margin_bottom(6)
        box.set_margin_start(12)
        box.set_margin_end(12)

        key_lbl = Gtk.Label(label=key, xalign=0)
        key_lbl.add_css_class('code')
        key_lbl.set_size_request(180, -1)
        key_lbl.set_ellipsize(3)  # END
        box.append(key_lbl)

        type_badge = Gtk.Label(label=_('Secret') if is_secret else _('Text'), xalign=0.5)
        type_badge.add_css_class('status-badge')
        type_badge.add_css_class('status-client-err' if is_secret else 'meta-label')
        type_badge.set_size_request(72, -1)
        type_badge.set_valign(Gtk.Align.CENTER)
        box.append(type_badge)

        val_entry = Gtk.Entry()
        val_entry.add_css_class('code')
        val_entry.set_hexpand(True)
        val_entry.set_text(display_value)
        if is_secret:
            val_entry.set_visibility(False)
        val_entry.set_tooltip_text(_('Press Enter to save changes'))

        def commit_edit(*_args):
            new_val = val_entry.get_text()
            if is_secret and secret_ref:
                if self.secrets.store_secret(secret_ref, new_val, label=f'ReqLab env {env.name}: {key}'):
                    self.emit('environments-changed')
                    self.emit('toast', _('Updated secret {{{{{name}}}}}.').format(name=key))
                else:
                    self.emit('toast', _('Secret Service unavailable — secret was not updated.'))
            else:
                self._save_variable(env, key, new_val, is_secret=False)

        val_entry.connect('activate', commit_edit)
        box.append(val_entry)

        if is_secret:
            eye_btn = Gtk.ToggleButton()
            eye_btn.set_icon_name('view-reveal-symbolic')
            eye_btn.add_css_class('flat')
            eye_btn.set_valign(Gtk.Align.CENTER)
            eye_btn.set_tooltip_text(_('Show or hide secret value'))
            eye_btn.update_property([Gtk.AccessibleProperty.LABEL], [_('Toggle secret visibility')])

            def on_eye_toggled(btn: Gtk.ToggleButton):
                visible = btn.get_active()
                val_entry.set_visibility(visible)
                btn.set_icon_name('view-conceal-symbolic' if visible else 'view-reveal-symbolic')

            eye_btn.connect('toggled', on_eye_toggled)
            box.append(eye_btn)

        menu_btn = Gtk.MenuButton()
        menu_btn.set_icon_name('view-more-symbolic')
        menu_btn.add_css_class('flat')
        menu_btn.set_valign(Gtk.Align.CENTER)
        menu_btn.set_tooltip_text(_('Variable Actions'))
        menu_btn.update_property([Gtk.AccessibleProperty.LABEL], [_('Variable Actions')])
        menu_btn.set_popover(
            _make_action_popover([
                (_('Copy {{{{{name}}}}}').format(name=key), lambda k=key: self._copy_placeholder(k), False),
                (_('Save Value'), commit_edit, False),
                (_('Duplicate'), lambda e=env, k=key, v=display_value, s=is_secret: self._duplicate_variable(e, k, v, s), False),
                (_('Delete'), lambda e=env, k=key, ref=secret_ref: self._remove_variable(e, k, ref), True),
            ])
        )
        box.append(menu_btn)

        row.set_child(box)
        return row

    def _build_add_row(self, env: Environment) -> Adw.PreferencesRow:
        add_row = Adw.PreferencesRow()
        add_row.set_activatable(False)
        add_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        add_box.set_margin_top(8)
        add_box.set_margin_bottom(8)
        add_box.set_margin_start(12)
        add_box.set_margin_end(12)

        key_entry = Gtk.Entry(placeholder_text=_('Variable name'))
        key_entry.add_css_class('code')
        key_entry.set_size_request(180, -1)
        add_box.append(key_entry)

        type_dd = Gtk.DropDown(model=Gtk.StringList.new([_('Text'), _('Secret')]))
        type_dd.set_selected(0)
        type_dd.set_size_request(72, -1)
        type_dd.set_tooltip_text(_('Secret values are stored in the system Secret Service'))
        add_box.append(type_dd)

        val_entry = Gtk.Entry(placeholder_text=_('Value'))
        val_entry.add_css_class('code')
        val_entry.set_hexpand(True)
        add_box.append(val_entry)

        def sync_visibility(*_args):
            val_entry.set_visibility(type_dd.get_selected() == 0)

        type_dd.connect('notify::selected', sync_visibility)

        add_btn = Gtk.Button(label=_('Add'))
        add_btn.set_valign(Gtk.Align.CENTER)
        add_box.append(add_btn)

        def on_add(*_args):
            k = key_entry.get_text().strip()
            v = val_entry.get_text().strip()
            is_secret = type_dd.get_selected() == 1
            if not k:
                key_entry.grab_focus()
                return
            self._save_variable(env, k, v, is_secret=is_secret)

        add_btn.connect('clicked', on_add)
        key_entry.connect('activate', lambda *_: val_entry.grab_focus())
        val_entry.connect('activate', on_add)

        add_row.set_child(add_box)
        return add_row

    def _copy_placeholder(self, key: str):
        display = Gdk.Display.get_default()
        if display is not None:
            placeholder = f'{{{{{key}}}}}'
            display.get_clipboard().set(placeholder)
            self.emit('toast', _('Copied {text}.').format(text=placeholder))

    def _save_variable(self, env: Environment, key: str, value: str, is_secret: bool):
        updated = dict(env.variables)
        if is_secret:
            existing = updated.get(key, '')
            ref = (
                existing[len(SECRET_PREFIX):]
                if is_secret_marker(existing)
                else f'env:{env.id}:{uuid.uuid4().hex}'
            )
            if not self.secrets.store_secret(ref, value, label=f'ReqLab env {env.name}: {key}'):
                self.emit('toast', _('Secret Service unavailable — secret was not saved.'))
                return
            updated[key] = f'{SECRET_PREFIX}{ref}'
        else:
            existing = updated.get(key, '')
            if is_secret_marker(existing):
                self.secrets.delete_secret(existing[len(SECRET_PREFIX):])
            updated[key] = value

        self.repository.update_environment(env.id, env.name, updated)
        self.refresh()
        self.emit('environments-changed')
        self.emit('toast', _('Saved {{{{{name}}}}}.').format(name=key))

    def _duplicate_variable(self, env: Environment, key: str, value: str, is_secret: bool):
        new_key = f'{key}_copy'
        idx = 2
        while new_key in env.variables:
            new_key = f'{key}_copy{idx}'
            idx += 1
        self._save_variable(env, new_key, value, is_secret=is_secret)

    def _remove_variable(self, env: Environment, key: str, secret_ref: str | None = None):
        if secret_ref:
            self.secrets.delete_secret(secret_ref)
        updated = dict(env.variables)
        updated.pop(key, None)
        self.repository.update_environment(env.id, env.name, updated)
        self.refresh()
        self.emit('environments-changed')
        self.emit('toast', _('Removed "{name}".').format(name=key))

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
                for val in env.variables.values():
                    if is_secret_marker(val):
                        self.secrets.delete_secret(val[len(SECRET_PREFIX):])
                self.repository.delete_environment(env.id)
                self.refresh()
                self.emit('environments-changed')
                self.emit('toast', _('Environment deleted.'))

        dialog.connect('response', on_response)
        dialog.present(self.get_root())

    def _prompt_create_environment(self):
        dialog = Adw.AlertDialog(heading=_('New Environment'))
        name_entry = Gtk.Entry(placeholder_text=_('Environment name (e.g. Development)'))
        name_entry.set_activates_default(True)
        dialog.set_extra_child(name_entry)
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('create', _('Create'))
        dialog.set_response_appearance('create', Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response('create')
        dialog.set_close_response('cancel')

        def on_response(_dlg, response):
            if response != 'create':
                return
            name = name_entry.get_text().strip()
            if not name:
                return
            try:
                self.repository.create_environment(name, {})
            except sqlite3.IntegrityError:
                self.emit('toast', _('An environment named "{name}" already exists.').format(name=name))
                return
            self.refresh()
            self.emit('environments-changed')
            self.emit('toast', _('Created environment "{name}".').format(name=name))

        dialog.connect('response', on_response)
        dialog.present(self.get_root())

    def _prompt_rename_environment(self, env: Environment):
        dialog = Adw.AlertDialog(heading=_('Rename Environment'))
        name_entry = Gtk.Entry()
        name_entry.set_text(env.name)
        name_entry.set_activates_default(True)
        dialog.set_extra_child(name_entry)
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('save', _('Rename'))
        dialog.set_response_appearance('save', Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response('save')
        dialog.set_close_response('cancel')

        def on_response(_dlg, response):
            if response != 'save':
                return
            name = name_entry.get_text().strip()
            if not name:
                return
            try:
                self.repository.update_environment(env.id, name, env.variables)
            except sqlite3.IntegrityError:
                self.emit('toast', _('An environment named "{name}" already exists.').format(name=name))
                return
            self.refresh()
            self.emit('environments-changed')
            self.emit('toast', _('Environment renamed.'))

        dialog.connect('response', on_response)
        dialog.present(self.get_root())
