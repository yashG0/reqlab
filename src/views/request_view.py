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

from gi.repository import Adw, Gio, GLib, GObject, Gtk

from ..core.assertions import ASSERTION_OPERATORS, ASSERTION_TARGETS, AssertionResult, AssertionRule
from ..core.chaining import EXTRACTION_SOURCES, ExtractionRule
from ..core.http_client import RequestError, ResponseData
from ..core.request_builder import (
    BODY_MODES,
    HTTP_METHODS,
    RequestConfig,
    build_url_with_params,
    format_json_body,
    validate_request,
)
from ..core.variables import API_KEY_LOCATIONS, AUTH_TYPES, substitute_variables
from .code_view import create_code_view, highlight_error_line, set_code_language
from .key_value_editor import KeyValueEditor
from .response_view import ResponseView

logger = logging.getLogger('reqlab.request_view')

METHOD_CSS_CLASSES = tuple(f'method-{m.lower()}' for m in HTTP_METHODS)
BODY_MODE_LABELS = (_('None'), _('JSON'), _('Raw'), _('Form (URL-encoded)'), _('Multipart'))
AUTH_TYPE_LABELS = (_('None'), _('Bearer Token'), _('Basic Auth'), _('API Key'))
API_KEY_LOC_LABELS = (_('Header'), _('Query Parameter'))


class RequestView(Gtk.Box):
    """Main workspace view for configuring HTTP requests and viewing responses."""

    __gsignals__ = {
        'send-requested': (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        'cancel-requested': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'save-requested': (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        'toast': (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        'dirty-changed': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'paned-position-changed': (GObject.SignalFlags.RUN_FIRST, None, (int,)),
    }

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._is_sending = False
        self._loading = True
        self._environment_variables: dict[str, str] = {}
        self._assertion_rows: list[tuple[Gtk.ListBoxRow, Gtk.DropDown, Gtk.Entry, Gtk.DropDown, Gtk.Entry]] = []
        self._extraction_rows: list[tuple[Gtk.ListBoxRow, Gtk.DropDown, Gtk.Entry, Gtk.Entry, Gtk.ToggleButton]] = []

        self._build_error_banner()
        self._build_request_bar()
        self._build_paned_workspace()

        self._update_method_style()
        self._update_body_mode_ui()
        self._update_auth_ui()
        self._update_url_preview()
        self._loading = False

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
        self.url_entry.set_width_chars(14)
        self.url_entry.set_placeholder_text('https://api.example.com/users')
        self.url_entry.set_tooltip_text(_('Request URL (Ctrl+L)'))
        self.url_entry.set_input_purpose(Gtk.InputPurpose.URL)
        self.url_entry.add_css_class('code')
        self.url_entry.connect('changed', lambda *_: self._on_input_changed())
        self.url_entry.connect('activate', lambda *_: self._on_send_clicked())
        bar.append(self.url_entry)

        self.send_button = Gtk.Button(label=_('Send'))
        self.send_button.add_css_class('suggested-action')
        self.send_button.add_css_class('send-button')
        self.send_button.set_size_request(76, -1)
        self.send_button.set_tooltip_text(_('Send request (Ctrl+Enter)'))
        self.send_button.connect('clicked', lambda *_: self._on_send_clicked())
        bar.append(self.send_button)

        self.save_button = Adw.SplitButton(label=_('Save'))
        self.save_button.set_tooltip_text(_('Save request (Ctrl+S)'))
        save_menu = Gio.Menu()
        save_menu.append(_('Save As…'), 'win.save-request-as')
        save_menu.append(_('Copy as cURL'), 'win.export-curl')
        self.save_button.set_menu_model(save_menu)
        self.save_button.connect('clicked', lambda *_: self.request_save())
        bar.append(self.save_button)

        # Per-request options popover (timeout override)
        opts_btn = Gtk.MenuButton()
        opts_btn.set_icon_name('emblem-system-symbolic')
        opts_btn.add_css_class('flat')
        opts_btn.set_tooltip_text(_('Request Options (timeout override)'))
        opts_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        opts_box.set_margin_top(10)
        opts_box.set_margin_bottom(10)
        opts_box.set_margin_start(12)
        opts_box.set_margin_end(12)
        opts_box.append(Gtk.Label(label=_('Timeout Override (seconds)'), xalign=0))
        timeout_hint = Gtk.Label(label=_('0 uses the global default from Preferences'), xalign=0)
        timeout_hint.add_css_class('dim-label')
        timeout_hint.add_css_class('caption')
        opts_box.append(timeout_hint)
        self.timeout_override_spin = Gtk.SpinButton.new_with_range(0, 600, 5)
        self.timeout_override_spin.set_value(0)
        opts_box.append(self.timeout_override_spin)
        opts_popover = Gtk.Popover()
        opts_popover.set_child(opts_box)
        opts_btn.set_popover(opts_popover)
        bar.append(opts_btn)

        self.append(bar)
        self.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

    def _build_paned_workspace(self):
        paned = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL)
        paned.set_vexpand(True)
        paned.set_shrink_start_child(False)
        paned.set_shrink_end_child(False)
        paned.add_css_class('workspace-paned')
        self._paned = paned
        self._paned_ratio_applied = False
        self._applying_paned_pos = False
        self._paned_save_timer_id: int | None = None

        def set_paned_internal(pos: int):
            self._applying_paned_pos = True
            try:
                paned.set_position(pos)
            finally:
                self._applying_paned_pos = False

        def on_position_notify(*_args):
            if self._applying_paned_pos or not self._paned_ratio_applied:
                return
            pos = paned.get_position()
            if pos <= 0:
                return
            if self._paned_save_timer_id is not None:
                GLib.source_remove(self._paned_save_timer_id)

            def flush():
                self._paned_save_timer_id = None
                self.emit('paned-position-changed', pos)
                return GLib.SOURCE_REMOVE

            self._paned_save_timer_id = GLib.timeout_add(150, flush)

        def apply_initial_ratio(*_args):
            height = paned.get_height()
            if height <= 200:
                return
            min_pane = 140
            if not self._paned_ratio_applied:
                saved_pos = getattr(self, '_saved_paned_pos', 0)
                if min_pane < saved_pos < height - min_pane:
                    set_paned_internal(saved_pos)
                else:
                    set_paned_internal(int(height * 0.60))
                self._paned_ratio_applied = True
            else:
                # Keep divider within usable bounds when resizing between fullscreen & small window
                pos = paned.get_position()
                if pos > height - min_pane:
                    set_paned_internal(max(min_pane, height - min_pane))
                elif pos < min_pane:
                    set_paned_internal(min_pane)

        paned.connect('notify::height', apply_initial_ratio)
        paned.connect('notify::position', on_position_notify)

        # Request configuration section
        request_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        self.config_stack = Gtk.Stack()
        self.config_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)

        # Params tab
        params_container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.params_editor = KeyValueEditor(
            key_placeholder=_('Parameter name'),
            value_placeholder=_('Value'),
            add_label=_('Add Parameter'),
            empty_label=_('No query parameters.'),
        )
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

        self._params_page = self.config_stack.add_titled(params_container, 'params', _('Params'))

        # Headers tab
        self.headers_editor = KeyValueEditor(
            key_placeholder=_('Header name'),
            value_placeholder=_('Value'),
            add_label=_('Add Header'),
            empty_label=_('No request headers.'),
            warn_sensitive_headers=True,
        )
        self.headers_editor.connect('changed', lambda *_: self._on_input_changed())
        self._headers_page = self.config_stack.add_titled(self.headers_editor, 'headers', _('Headers'))

        # Body tab
        body_page_widget = self._build_body_tab()
        self._body_page = self.config_stack.add_titled(body_page_widget, 'body', _('Body'))

        # Auth tab
        auth_page_widget = self._build_auth_tab()
        self.config_stack.add_titled(auth_page_widget, 'auth', _('Auth'))

        # Assertions tab
        assertions_page_widget = self._build_assertions_tab()
        self.config_stack.add_titled(assertions_page_widget, 'assertions', _('Assertions'))

        # Extract tab (request chaining)
        extract_page_widget = self._build_extract_tab()
        self.config_stack.add_titled(extract_page_widget, 'extract', _('Extract'))

        switcher = Gtk.StackSwitcher()
        switcher.set_stack(self.config_stack)
        switcher.add_css_class('tab-switcher')
        switcher.set_margin_top(2)
        switcher.set_margin_bottom(0)
        switcher.set_halign(Gtk.Align.START)
        switcher.set_margin_start(12)
        switcher.set_margin_end(12)

        tabs_scroller = Gtk.ScrolledWindow()
        tabs_scroller.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        tabs_scroller.set_child(switcher)

        request_box.append(tabs_scroller)
        request_box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        request_box.append(self.config_stack)

        paned.set_start_child(request_box)

        # Response viewer section
        self.response_view = ResponseView()
        self.response_view.connect('toast', lambda _v, msg: self.emit('toast', msg))
        self.response_view.connect('send-again', lambda *_: self._on_send_clicked())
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

        self.json_status_label = Gtk.Label()
        self.json_status_label.add_css_class('status-badge')
        self.json_status_label.set_visible(False)
        toolbar.append(self.json_status_label)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        toolbar.append(spacer)

        self.format_json_btn = Gtk.Button(label=_('Format'))
        self.format_json_btn.add_css_class('flat')
        self.format_json_btn.set_tooltip_text(_('Pretty-print JSON'))
        self.format_json_btn.connect('clicked', lambda *_: self._on_format_json_clicked())
        toolbar.append(self.format_json_btn)

        self.minify_json_btn = Gtk.Button(label=_('Minify'))
        self.minify_json_btn.add_css_class('flat')
        self.minify_json_btn.set_tooltip_text(_('Compact JSON onto one line'))
        self.minify_json_btn.connect('clicked', lambda *_: self._on_minify_json_clicked())
        toolbar.append(self.minify_json_btn)

        self.clear_body_btn = Gtk.Button.new_from_icon_name('edit-clear-symbolic')
        self.clear_body_btn.add_css_class('flat')
        self.clear_body_btn.set_tooltip_text(_('Clear body'))
        self.clear_body_btn.connect('clicked', lambda *_: self.body_buffer.set_text(''))
        toolbar.append(self.clear_body_btn)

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

        self.body_text_view, self.body_buffer = create_code_view(editable=True, language=None)
        self.body_buffer.connect('changed', lambda *_: self._on_input_changed())
        self.body_scrolled.set_child(self.body_text_view)
        box.append(self.body_scrolled)

        return box

    def _build_auth_tab(self) -> Gtk.Widget:
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(12)
        box.set_margin_end(12)

        type_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        type_label = Gtk.Label(label=_('Auth Type:'))
        type_label.add_css_class('dim-label')
        type_row.append(type_label)

        self.auth_type_dropdown = Gtk.DropDown(model=Gtk.StringList.new(list(AUTH_TYPE_LABELS)))
        self.auth_type_dropdown.set_selected(0)
        self.auth_type_dropdown.connect('notify::selected', lambda *_: self._update_auth_ui())
        type_row.append(self.auth_type_dropdown)
        box.append(type_row)

        self.auth_none_label = Gtk.Label(
            label=_('No authentication will be added to this request.'),
            xalign=0,
        )
        self.auth_none_label.add_css_class('dim-label')
        box.append(self.auth_none_label)

        # Bearer Token
        self.auth_bearer_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.auth_bearer_box.append(Gtk.Label(label=_('Bearer Token'), xalign=0))
        self.bearer_token_entry = Gtk.PasswordEntry()
        self.bearer_token_entry.set_show_peek_icon(True)
        self.auth_bearer_box.append(self.bearer_token_entry)
        box.append(self.auth_bearer_box)

        # Basic Auth
        self.auth_basic_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.basic_user_entry = Gtk.Entry(placeholder_text=_('Username'))
        self.basic_pass_entry = Gtk.PasswordEntry()
        self.basic_pass_entry.set_show_peek_icon(True)
        self.auth_basic_box.append(Gtk.Label(label=_('Username'), xalign=0))
        self.auth_basic_box.append(self.basic_user_entry)
        self.auth_basic_box.append(Gtk.Label(label=_('Password'), xalign=0))
        self.auth_basic_box.append(self.basic_pass_entry)
        box.append(self.auth_basic_box)

        # API Key
        self.auth_apikey_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.api_key_name_entry = Gtk.Entry(placeholder_text='X-API-Key')
        self.api_key_value_entry = Gtk.PasswordEntry()
        self.api_key_value_entry.set_show_peek_icon(True)
        self.api_key_loc_dropdown = Gtk.DropDown(model=Gtk.StringList.new(list(API_KEY_LOC_LABELS)))
        self.api_key_loc_dropdown.set_selected(0)
        self.auth_apikey_box.append(Gtk.Label(label=_('Key Name'), xalign=0))
        self.auth_apikey_box.append(self.api_key_name_entry)
        self.auth_apikey_box.append(Gtk.Label(label=_('Key Value'), xalign=0))
        self.auth_apikey_box.append(self.api_key_value_entry)
        self.auth_apikey_box.append(Gtk.Label(label=_('Add To'), xalign=0))
        self.auth_apikey_box.append(self.api_key_loc_dropdown)
        box.append(self.auth_apikey_box)

        hint = Gtk.Label(
            label=_('Secrets are stored in the system Secret Service when saved, never plaintext SQLite.'),
            xalign=0,
            wrap=True,
        )
        hint.add_css_class('dim-label')
        hint.add_css_class('caption')
        box.append(hint)

        scrolled.set_child(box)
        return scrolled

    def _build_assertions_tab(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(12)
        box.set_margin_end(12)

        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        add_btn = Gtk.Button()
        add_content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        add_content.append(Gtk.Image.new_from_icon_name('list-add-symbolic'))
        add_content.append(Gtk.Label(label=_('Add Assertion')))
        add_btn.set_child(add_content)
        add_btn.connect('clicked', lambda *_: self.add_assertion_row())
        toolbar.append(add_btn)
        box.append(toolbar)

        self._assertions_list = Gtk.ListBox()
        self._assertions_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self._assertions_list.add_css_class('boxed-list')

        placeholder = Gtk.Label(label=_('No assertions yet. Add a rule like status equals 200.'))
        placeholder.add_css_class('dim-label')
        placeholder.set_margin_top(24)
        placeholder.set_margin_bottom(24)
        self._assertions_list.set_placeholder(placeholder)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_vexpand(True)
        scrolled.set_child(self._assertions_list)
        box.append(scrolled)
        return box

    def add_assertion_row(self, rule: AssertionRule | None = None):
        row_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        row_box.set_margin_top(4)
        row_box.set_margin_bottom(4)
        row_box.set_margin_start(6)
        row_box.set_margin_end(6)

        target_dd = Gtk.DropDown(model=Gtk.StringList.new(list(ASSERTION_TARGETS)))
        target_dd.set_selected(
            ASSERTION_TARGETS.index(rule.target) if rule and rule.target in ASSERTION_TARGETS else 0
        )
        row_box.append(target_dd)

        field_entry = Gtk.Entry(placeholder_text=_('Field (header or path)'))
        field_entry.add_css_class('code')
        field_entry.set_hexpand(True)
        if rule and rule.field_name:
            field_entry.set_text(rule.field_name)
        row_box.append(field_entry)

        op_dd = Gtk.DropDown(model=Gtk.StringList.new(list(ASSERTION_OPERATORS)))
        op_dd.set_selected(
            ASSERTION_OPERATORS.index(rule.operator) if rule and rule.operator in ASSERTION_OPERATORS else 0
        )
        row_box.append(op_dd)

        expected_entry = Gtk.Entry(placeholder_text=_('Expected value'))
        expected_entry.add_css_class('code')
        expected_entry.set_hexpand(True)
        expected_entry.set_text('200' if rule is None else rule.expected)
        row_box.append(expected_entry)

        list_row = Gtk.ListBoxRow()
        list_row.set_activatable(False)
        list_row.set_child(row_box)

        record = (list_row, target_dd, field_entry, op_dd, expected_entry)

        def sync_visibility(*_args):
            t = ASSERTION_TARGETS[target_dd.get_selected()]
            op = ASSERTION_OPERATORS[op_dd.get_selected()]
            field_entry.set_visible(t in ('header', 'json_path'))
            expected_entry.set_visible(op != 'exists')

        target_dd.connect('notify::selected', sync_visibility)
        op_dd.connect('notify::selected', sync_visibility)
        sync_visibility()

        remove_btn = Gtk.Button.new_from_icon_name('user-trash-symbolic')
        remove_btn.add_css_class('flat')
        remove_btn.set_tooltip_text(_('Remove assertion'))
        remove_btn.connect('clicked', lambda *_: self._remove_assertion_row(record, list_row))
        row_box.append(remove_btn)

        self._assertion_rows.append(record)
        self._assertions_list.append(list_row)

    def _remove_assertion_row(self, record, list_row: Gtk.ListBoxRow):
        if record in self._assertion_rows:
            self._assertion_rows.remove(record)
        self._assertions_list.remove(list_row)

    def get_assertion_rules(self) -> list[AssertionRule]:
        """Return all configured assertion rules."""
        rules: list[AssertionRule] = []
        for _row, target_dd, field_entry, op_dd, expected_entry in self._assertion_rows:
            target = ASSERTION_TARGETS[target_dd.get_selected()]
            operator = ASSERTION_OPERATORS[op_dd.get_selected()]
            rules.append(
                AssertionRule(
                    target=target,
                    operator=operator,
                    expected=expected_entry.get_text(),
                    field_name=field_entry.get_text().strip(),
                )
            )
        return rules

    def _build_extract_tab(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(12)
        box.set_margin_end(12)

        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        add_btn = Gtk.Button()
        add_content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        add_content.append(Gtk.Image.new_from_icon_name('list-add-symbolic'))
        add_content.append(Gtk.Label(label=_('Add Extractor')))
        add_btn.set_child(add_content)
        add_btn.connect('clicked', lambda *_: self.add_extraction_row())
        toolbar.append(add_btn)
        box.append(toolbar)

        self._extract_list = Gtk.ListBox()
        self._extract_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self._extract_list.add_css_class('boxed-list')

        placeholder = Gtk.Label(
            label=_('No extractors yet. Save response values into the active environment.')
        )
        placeholder.add_css_class('dim-label')
        placeholder.set_margin_top(24)
        placeholder.set_margin_bottom(24)
        self._extract_list.set_placeholder(placeholder)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_vexpand(True)
        scrolled.set_child(self._extract_list)
        box.append(scrolled)
        return box

    def add_extraction_row(self, rule: ExtractionRule | None = None):
        row_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        row_box.set_margin_top(4)
        row_box.set_margin_bottom(4)
        row_box.set_margin_start(6)
        row_box.set_margin_end(6)

        source_dd = Gtk.DropDown(model=Gtk.StringList.new(list(EXTRACTION_SOURCES)))
        source_dd.set_selected(
            EXTRACTION_SOURCES.index(rule.source) if rule and rule.source in EXTRACTION_SOURCES else 0
        )
        row_box.append(source_dd)

        field_entry = Gtk.Entry(placeholder_text=_('JSON path or header (e.g. data.token)'))
        field_entry.add_css_class('code')
        field_entry.set_hexpand(True)
        if rule:
            field_entry.set_text(rule.field_name)
        row_box.append(field_entry)

        row_box.append(Gtk.Label(label='→'))

        var_entry = Gtk.Entry(placeholder_text=_('Variable name (e.g. auth_token)'))
        var_entry.add_css_class('code')
        var_entry.set_hexpand(True)
        if rule:
            var_entry.set_text(rule.variable_name)
        row_box.append(var_entry)

        secret_toggle = Gtk.ToggleButton()
        secret_toggle.set_icon_name('changes-allow-symbolic')
        secret_toggle.add_css_class('flat')
        secret_toggle.set_tooltip_text(_('Save extracted value as Secret in system keyring'))
        secret_toggle.update_property([Gtk.AccessibleProperty.LABEL], [_('Save extracted value as Secret')])
        if rule and rule.is_secret:
            secret_toggle.set_active(True)
            secret_toggle.set_icon_name('changes-prevent-symbolic')

        def on_secret_toggled(btn: Gtk.ToggleButton):
            btn.set_icon_name('changes-prevent-symbolic' if btn.get_active() else 'changes-allow-symbolic')

        secret_toggle.connect('toggled', on_secret_toggled)
        row_box.append(secret_toggle)

        list_row = Gtk.ListBoxRow()
        list_row.set_activatable(False)
        list_row.set_child(row_box)

        record = (list_row, source_dd, field_entry, var_entry, secret_toggle)

        remove_btn = Gtk.Button.new_from_icon_name('user-trash-symbolic')
        remove_btn.add_css_class('flat')
        remove_btn.set_tooltip_text(_('Remove extractor'))
        remove_btn.connect('clicked', lambda *_: self._remove_extraction_row(record, list_row))
        row_box.append(remove_btn)

        self._extraction_rows.append(record)
        self._extract_list.append(list_row)

    def _remove_extraction_row(self, record, list_row: Gtk.ListBoxRow):
        if record in self._extraction_rows:
            self._extraction_rows.remove(record)
        self._extract_list.remove(list_row)

    def get_extraction_rules(self) -> list[ExtractionRule]:
        """Return all configured variable extraction rules."""
        rules: list[ExtractionRule] = []
        for _row, source_dd, field_entry, var_entry, secret_toggle in self._extraction_rows:
            source = EXTRACTION_SOURCES[source_dd.get_selected()]
            field_name = field_entry.get_text().strip()
            var_name = var_entry.get_text().strip()
            if field_name and var_name:
                rules.append(
                    ExtractionRule(
                        source=source,
                        field_name=field_name,
                        variable_name=var_name,
                        is_secret=secret_toggle.get_active(),
                    )
                )
        return rules

    def _update_auth_ui(self):
        auth_type = self.get_auth_type()
        self.auth_none_label.set_visible(auth_type == 'none')
        self.auth_bearer_box.set_visible(auth_type == 'bearer')
        self.auth_basic_box.set_visible(auth_type == 'basic')
        self.auth_apikey_box.set_visible(auth_type == 'api_key')

    def get_auth_type(self) -> str:
        idx = self.auth_type_dropdown.get_selected()
        return AUTH_TYPES[idx] if 0 <= idx < len(AUTH_TYPES) else 'none'

    def get_auth_config(self, include_secrets: bool = True) -> dict:
        """Return auth configuration dict.

        When include_secrets=False, only non-secret fields are returned (safe for SQLite).
        """
        auth_type = self.get_auth_type()
        cfg: dict = {'type': auth_type}
        if auth_type == 'bearer':
            if include_secrets:
                cfg['_token'] = self.bearer_token_entry.get_text()
        elif auth_type == 'basic':
            cfg['username'] = self.basic_user_entry.get_text()
            if include_secrets:
                cfg['_password'] = self.basic_pass_entry.get_text()
        elif auth_type == 'api_key':
            loc_idx = self.api_key_loc_dropdown.get_selected()
            cfg['key_name'] = self.api_key_name_entry.get_text().strip()
            cfg['location'] = API_KEY_LOCATIONS[loc_idx] if 0 <= loc_idx < len(API_KEY_LOCATIONS) else 'header'
            if include_secrets:
                cfg['_api_key'] = self.api_key_value_entry.get_text()
        return cfg

    def load_auth_config(self, auth_config: dict, secret_value: str | None = None):
        auth_type = auth_config.get('type', 'none')
        if auth_type in AUTH_TYPES:
            self.auth_type_dropdown.set_selected(AUTH_TYPES.index(auth_type))
        else:
            self.auth_type_dropdown.set_selected(0)

        self.bearer_token_entry.set_text('')
        self.basic_user_entry.set_text(str(auth_config.get('username', '')))
        self.basic_pass_entry.set_text('')
        self.api_key_name_entry.set_text(str(auth_config.get('key_name', '')))
        self.api_key_value_entry.set_text('')
        loc = auth_config.get('location', 'header')
        self.api_key_loc_dropdown.set_selected(
            API_KEY_LOCATIONS.index(loc) if loc in API_KEY_LOCATIONS else 0
        )

        if secret_value:
            if auth_type == 'bearer':
                self.bearer_token_entry.set_text(secret_value)
            elif auth_type == 'basic':
                self.basic_pass_entry.set_text(secret_value)
            elif auth_type == 'api_key':
                self.api_key_value_entry.set_text(secret_value)

        self._update_auth_ui()

    def set_environment_variables(self, variables: dict[str, str]):
        """Update active environment variables used for live URL preview."""
        self._environment_variables = dict(variables)
        self._update_url_preview()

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
        if not self._loading:
            self.emit('dirty-changed')

    def _update_body_mode_ui(self):
        mode = self._get_selected_body_mode()
        has_body = mode != 'none'
        self.body_empty_label.set_visible(not has_body)
        self.body_scrolled.set_visible(has_body)
        self.format_json_btn.set_visible(mode == 'json')
        self.minify_json_btn.set_visible(mode == 'json')
        self.clear_body_btn.set_visible(has_body)
        set_code_language(self.body_buffer, 'json' if mode == 'json' else None)
        self._update_json_validation()
        self._update_tab_badges()
        self.clear_error()

    def _update_tab_badges(self):
        params_count = sum(1 for e in self.params_editor.get_entries() if e.enabled and e.key.strip())
        headers_count = sum(1 for e in self.headers_editor.get_entries() if e.enabled and e.key.strip())
        has_body = self._get_selected_body_mode() != 'none' and bool(self._get_body_text().strip())

        self._params_page.set_title(
            _('Params ({n})').format(n=params_count) if params_count > 0 else _('Params')
        )
        self._headers_page.set_title(
            _('Headers ({n})').format(n=headers_count) if headers_count > 0 else _('Headers')
        )
        self._body_page.set_title(_('Body •') if has_body else _('Body'))

    def _update_url_preview(self):
        entered = self.url_entry.get_text().strip()
        raw_url = build_url_with_params(
            entered,
            self.params_editor.get_entries(),
        )
        resolved = substitute_variables(raw_url, self._environment_variables)
        if resolved and resolved != entered:
            self.url_preview_label.set_text(f'{_("Resolved URL:")} {resolved}')
            self.url_preview_label.set_visible(True)
        else:
            self.url_preview_label.set_visible(False)

    def _update_json_validation(self):
        if self._get_selected_body_mode() != 'json':
            self.json_status_label.set_visible(False)
            highlight_error_line(self.body_buffer, None)
            return
        raw = self._get_body_text().strip()
        if not raw:
            self.json_status_label.set_visible(False)
            highlight_error_line(self.body_buffer, None)
            return
        for css in ('status-ok', 'status-server-err'):
            self.json_status_label.remove_css_class(css)
        try:
            json.loads(raw)
        except json.JSONDecodeError as exc:
            self.json_status_label.set_text(
                _('Line {line}, Col {col}: {msg}').format(
                    line=exc.lineno,
                    col=exc.colno,
                    msg=exc.msg,
                )
            )
            self.json_status_label.add_css_class('status-server-err')
            self.json_status_label.set_visible(True)
            highlight_error_line(self.body_buffer, exc.lineno)
        else:
            self.json_status_label.set_text(_('Valid JSON'))
            self.json_status_label.add_css_class('status-ok')
            self.json_status_label.set_visible(True)
            highlight_error_line(self.body_buffer, None)

    def _on_input_changed(self):
        self._update_url_preview()
        self._update_json_validation()
        self._update_tab_badges()
        if self.error_banner.get_revealed():
            self.clear_error()
        if not self._loading:
            self.emit('dirty-changed')

    def focus_url(self):
        """Focus and select the URL entry."""
        self.url_entry.grab_focus()
        self.url_entry.select_region(0, -1)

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

    def _on_minify_json_clicked(self):
        raw = self._get_body_text().strip()
        if not raw:
            return
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            self.show_error(
                _('Invalid JSON (line {line}, column {col}): {msg}').format(
                    line=exc.lineno,
                    col=exc.colno,
                    msg=exc.msg,
                )
            )
            return
        self.body_buffer.set_text(json.dumps(parsed, separators=(',', ':'), ensure_ascii=False))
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

    def set_saved_paned_position(self, pos: int):
        """Provide a saved divider position (0 keeps the default 60/40 ratio)."""
        self._saved_paned_pos = max(0, int(pos))

    def get_paned_position(self) -> int:
        """Return the current vertical divider position in pixels."""
        return self._paned.get_position()

    def get_timeout_override(self) -> float | None:
        """Return per-request timeout in seconds, or None to use global default."""
        val = int(self.timeout_override_spin.get_value())
        return float(val) if val > 0 else None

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
        """Toggle between idle (Send) and sending (Cancel) states."""
        self._is_sending = is_sending
        if is_sending:
            self.send_button.set_label(_('Cancel'))
            self.send_button.set_tooltip_text(_('Cancel request'))
            self.send_button.remove_css_class('suggested-action')
            self.send_button.add_css_class('destructive-action')
        else:
            self.send_button.set_label(_('Send'))
            self.send_button.set_tooltip_text(_('Send request (Ctrl+Enter)'))
            self.send_button.remove_css_class('destructive-action')
            self.send_button.add_css_class('suggested-action')

    def show_error(self, message: str):
        """Display an inline validation or request error message."""
        self.error_banner.set_title(message)
        self.error_banner.set_revealed(True)

    def clear_error(self):
        """Hide the inline error banner."""
        self.error_banner.set_revealed(False)

    def show_response(
        self,
        response: ResponseData,
        assertion_results: list[AssertionResult] | None = None,
    ):
        """Display a full HTTP response and optional assertion results."""
        self.response_view.show_response(response, assertion_results=assertion_results)

    def show_loading_response(self):
        """Switch the response viewer into the loading state."""
        self.response_view.show_loading()

    def show_empty_response(self):
        """Reset the response viewer to its empty state."""
        self.response_view.show_empty()

    def show_response_error(self, err: RequestError):
        """Show the inline error page with Send Again and expandable details."""
        self.response_view.show_error_state(err)

    def cleanup_response(self):
        """Release any spilled response temp file owned by this tab."""
        self.response_view.cleanup_temp_file()

    def toggle_response_search(self):
        """Open and focus the find bar in the response viewer."""
        self.response_view.toggle_search()

    def request_save(self):
        """Emit save-requested with the current request configuration."""
        self.emit('save-requested', self.get_request_config())

    def load_request_config(self, config: RequestConfig):
        """Populate all editor fields from a RequestConfig."""
        self._loading = True
        try:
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
            self._update_tab_badges()
            self.clear_error()
        finally:
            self._loading = False
