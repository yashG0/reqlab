# request_view.py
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

"""HTTP request builder view."""

import json
import logging
from gettext import gettext as _

from gi.repository import Adw, GObject, Gtk

from ..core.http_client import ResponseData
from ..core.request_builder import (
    BODY_MODES,
    HTTP_METHODS,
    RequestConfig,
    build_url_with_params,
    format_json_body,
    validate_request,
)
from .key_value_editor import KeyValueEditor
from .response_view import ResponseView

logger = logging.getLogger('reqlab.request_view')

METHOD_CSS_CLASSES = tuple(f'method-{m.lower()}' for m in HTTP_METHODS)
BODY_MODE_LABELS = (_('None'), _('JSON'), _('Raw'))


class RequestView(Gtk.Box):
    """Main workspace view for configuring HTTP requests and viewing responses."""

    __gsignals__ = {
        'send-requested': (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        'cancel-requested': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'save-requested': (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        'toast': (GObject.SignalFlags.RUN_FIRST, None, (str,)),
    }

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._is_sending = False

        self._build_error_banner()
        self._build_request_bar()
        self._build_paned_workspace()

        self._update_method_style()
        self._update_body_mode_ui()
        self._update_url_preview()

    def _build_error_banner(self):
        self.error_banner = Adw.Banner()
        self.error_banner.set_button_label(_('Dismiss'))
        self.error_banner.set_revealed(False)
        self.error_banner.connect('button-clicked', lambda *_: self.clear_error())
        self.append(self.error_banner)

    def _build_request_bar(self):
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        bar.set_margin_top(12)
        bar.set_margin_bottom(12)
        bar.set_margin_start(12)
        bar.set_margin_end(12)

        method_model = Gtk.StringList.new(list(HTTP_METHODS))
        self.method_dropdown = Gtk.DropDown(model=method_model)
        self.method_dropdown.set_selected(0)
        self.method_dropdown.set_tooltip_text(_('HTTP method'))
        self.method_dropdown.connect('notify::selected', lambda *_: self._update_method_style())
        bar.append(self.method_dropdown)

        self.url_entry = Gtk.Entry()
        self.url_entry.set_hexpand(True)
        self.url_entry.set_placeholder_text('https://api.example.com/users')
        self.url_entry.set_input_purpose(Gtk.InputPurpose.URL)
        self.url_entry.connect('changed', lambda *_: self._on_input_changed())
        self.url_entry.connect('activate', lambda *_: self._on_send_clicked())
        bar.append(self.url_entry)

        self.send_button = Gtk.Button()
        self.send_button.add_css_class('suggested-action')
        self.send_button.set_tooltip_text(_('Send request'))
        self._send_spinner = Gtk.Spinner()
        self._send_label = Gtk.Label(label=_('Send'))
        btn_content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        btn_content.append(self._send_spinner)
        btn_content.append(self._send_label)
        self.send_button.set_child(btn_content)
        self._send_spinner.set_visible(False)
        self.send_button.connect('clicked', lambda *_: self._on_send_clicked())
        bar.append(self.send_button)

        self.save_button = Gtk.Button()
        self.save_button.set_icon_name('document-save-symbolic')
        self.save_button.set_tooltip_text(_('Save request (Ctrl+S)'))
        self.save_button.connect('clicked', lambda *_: self.request_save())
        bar.append(self.save_button)

        self.append(bar)
        self.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

    def _build_paned_workspace(self):
        paned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL)
        paned.set_vexpand(True)
        paned.set_position(320)
        paned.set_shrink_start_child(False)
        paned.set_shrink_end_child(False)

        # Request configuration section
        request_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        self.config_stack = Adw.ViewStack()

        # Params tab
        params_container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.params_editor = KeyValueEditor(
            key_placeholder=_('Parameter name'),
            value_placeholder=_('Value'),
            add_label=_('Add Parameter'),
            empty_label=_('No query parameters.'),
        )
        self.params_editor.set_vexpand(True)
        self.params_editor.connect('changed', lambda *_: self._on_input_changed())
        params_container.append(self.params_editor)

        self.url_preview_label = Gtk.Label(xalign=0)
        self.url_preview_label.set_ellipsize(3)  # Pango.EllipsizeMode.END
        self.url_preview_label.set_selectable(True)
        self.url_preview_label.add_css_class('dim-label')
        self.url_preview_label.add_css_class('url-preview')
        self.url_preview_label.set_margin_start(12)
        self.url_preview_label.set_margin_end(12)
        self.url_preview_label.set_margin_bottom(8)
        params_container.append(self.url_preview_label)

        params_page = self.config_stack.add_titled(params_container, 'params', _('Params'))
        params_page.set_icon_name('view-list-symbolic')

        # Headers tab
        self.headers_editor = KeyValueEditor(
            key_placeholder=_('Header name'),
            value_placeholder=_('Value'),
            add_label=_('Add Header'),
            empty_label=_('No request headers.'),
        )
        self.headers_editor.connect('changed', lambda *_: self._on_input_changed())
        headers_page = self.config_stack.add_titled(self.headers_editor, 'headers', _('Headers'))
        headers_page.set_icon_name('document-properties-symbolic')

        # Body tab
        body_page_widget = self._build_body_tab()
        body_page = self.config_stack.add_titled(body_page_widget, 'body', _('Body'))
        body_page.set_icon_name('text-x-generic-symbolic')

        switcher = Adw.ViewSwitcher()
        switcher.set_stack(self.config_stack)
        switcher.set_policy(Adw.ViewSwitcherPolicy.WIDE)
        switcher.set_margin_top(4)
        switcher.set_margin_bottom(4)
        switcher.set_halign(Gtk.Align.START)
        switcher.set_margin_start(12)

        request_box.append(switcher)
        request_box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        request_box.append(self.config_stack)

        paned.set_start_child(request_box)

        # Response viewer section
        self.response_view = ResponseView()
        self.response_view.connect('toast', lambda _v, msg: self.emit('toast', msg))
        paned.set_end_child(self.response_view)

        self.append(paned)

    def _build_body_tab(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(12)
        box.set_margin_end(12)

        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)

        mode_label = Gtk.Label(label=_('Body Type:'))
        mode_label.add_css_class('dim-label')
        toolbar.append(mode_label)

        mode_model = Gtk.StringList.new(list(BODY_MODE_LABELS))
        self.body_mode_dropdown = Gtk.DropDown(model=mode_model)
        self.body_mode_dropdown.set_selected(0)
        self.body_mode_dropdown.connect('notify::selected', lambda *_: self._update_body_mode_ui())
        toolbar.append(self.body_mode_dropdown)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        toolbar.append(spacer)

        self.format_json_btn = Gtk.Button(label=_('Format JSON'))
        self.format_json_btn.add_css_class('flat')
        self.format_json_btn.connect('clicked', lambda *_: self._on_format_json_clicked())
        toolbar.append(self.format_json_btn)

        box.append(toolbar)

        self.body_empty_label = Gtk.Label(
            label=_('This request does not have a body.'),
        )
        self.body_empty_label.add_css_class('dim-label')
        self.body_empty_label.set_vexpand(True)
        box.append(self.body_empty_label)

        self.body_scrolled = Gtk.ScrolledWindow()
        self.body_scrolled.set_vexpand(True)
        self.body_scrolled.add_css_class('card')

        self.body_text_view = Gtk.TextView()
        self.body_text_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.body_text_view.set_top_margin(8)
        self.body_text_view.set_bottom_margin(8)
        self.body_text_view.set_left_margin(8)
        self.body_text_view.set_right_margin(8)
        self.body_text_view.add_css_class('body-editor')
        self.body_buffer = self.body_text_view.get_buffer()
        self.body_buffer.connect('changed', lambda *_: self._on_input_changed())
        self.body_scrolled.set_child(self.body_text_view)
        box.append(self.body_scrolled)

        return box

    def _get_selected_method(self) -> str:
        idx = self.method_dropdown.get_selected()
        if 0 <= idx < len(HTTP_METHODS):
            return HTTP_METHODS[idx]
        return 'GET'

    def _get_selected_body_mode(self) -> str:
        idx = self.body_mode_dropdown.get_selected()
        if 0 <= idx < len(BODY_MODES):
            return BODY_MODES[idx]
        return 'none'

    def _get_body_text(self) -> str:
        start = self.body_buffer.get_start_iter()
        end = self.body_buffer.get_end_iter()
        return self.body_buffer.get_text(start, end, True)

    def _update_method_style(self):
        for css_class in METHOD_CSS_CLASSES:
            self.method_dropdown.remove_css_class(css_class)
        method = self._get_selected_method()
        self.method_dropdown.add_css_class(f'method-{method.lower()}')

    def _update_body_mode_ui(self):
        mode = self._get_selected_body_mode()
        has_body = mode != 'none'
        self.body_empty_label.set_visible(not has_body)
        self.body_scrolled.set_visible(has_body)
        self.format_json_btn.set_visible(mode == 'json')
        self.clear_error()

    def _update_url_preview(self):
        resolved = build_url_with_params(
            self.url_entry.get_text(),
            self.params_editor.get_entries(),
        )
        if resolved:
            self.url_preview_label.set_text(f'{_("Resolved URL:")} {resolved}')
            self.url_preview_label.set_visible(True)
        else:
            self.url_preview_label.set_visible(False)

    def _on_input_changed(self):
        self._update_url_preview()
        if self.error_banner.get_revealed():
            self.clear_error()

    def _on_format_json_clicked(self):
        raw = self._get_body_text().strip()
        if not raw:
            return
        try:
            formatted = format_json_body(raw)
        except json.JSONDecodeError as exc:
            self.show_error(
                _('Invalid JSON (line {line}, column {col}): {msg}').format(
                    line=exc.lineno,
                    col=exc.colno,
                    msg=exc.msg,
                )
            )
            return
        self.body_buffer.set_text(formatted)
        self.clear_error()

    def _on_send_clicked(self):
        if self._is_sending:
            self.emit('cancel-requested')
            return

        config = self.get_request_config()
        errors = validate_request(config)
        if errors:
            self.show_error(errors[0])
            logger.debug('Request validation failed: %s', errors)
            return

        self.clear_error()
        self.emit('send-requested', config)

    def get_request_config(self) -> RequestConfig:
        """Build a RequestConfig dataclass from the current UI state."""
        return RequestConfig(
            method=self._get_selected_method(),
            url=self.url_entry.get_text().strip(),
            params=self.params_editor.get_entries(),
            headers=self.headers_editor.get_entries(),
            body_mode=self._get_selected_body_mode(),
            body=self._get_body_text(),
        )

    def set_sending(self, is_sending: bool):
        """Toggle between idle (Send) and sending (Cancel + spinner) states."""
        self._is_sending = is_sending
        if is_sending:
            self._send_spinner.set_visible(True)
            self._send_spinner.start()
            self._send_label.set_text(_('Cancel'))
            self.send_button.remove_css_class('suggested-action')
            self.send_button.add_css_class('destructive-action')
        else:
            self._send_spinner.stop()
            self._send_spinner.set_visible(False)
            self._send_label.set_text(_('Send'))
            self.send_button.remove_css_class('destructive-action')
            self.send_button.add_css_class('suggested-action')

    def show_error(self, message: str):
        """Display an inline validation or request error message."""
        self.error_banner.set_title(message)
        self.error_banner.set_revealed(True)

    def clear_error(self):
        """Hide the inline error banner."""
        self.error_banner.set_revealed(False)

    def show_response(self, response: ResponseData):
        """Display a full HTTP response in the response viewer."""
        self.response_view.show_response(response)

    def show_loading_response(self):
        """Switch the response viewer into the loading state."""
        self.response_view.show_loading()

    def show_empty_response(self):
        """Reset the response viewer to its empty state."""
        self.response_view.show_empty()

    def request_save(self):
        """Emit save-requested with the current request configuration."""
        self.emit('save-requested', self.get_request_config())

    def load_request_config(self, config: RequestConfig):
        """Populate all editor fields from a RequestConfig."""
        if config.method in HTTP_METHODS:
            self.method_dropdown.set_selected(HTTP_METHODS.index(config.method))
        else:
            self.method_dropdown.set_selected(0)
        self.url_entry.set_text(config.url)
        self.params_editor.set_entries(config.params)
        self.headers_editor.set_entries(config.headers)
        if config.body_mode in BODY_MODES:
            self.body_mode_dropdown.set_selected(BODY_MODES.index(config.body_mode))
        else:
            self.body_mode_dropdown.set_selected(0)
        self.body_buffer.set_text(config.body)
        self._update_method_style()
        self._update_body_mode_ui()
        self._update_url_preview()
        self.clear_error()
