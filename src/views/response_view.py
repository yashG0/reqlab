# response_view.py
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

"""Compact 2-row HTTP response inspection view."""

import json
import logging
import re
import shutil
import threading
from gettext import gettext as _
from urllib.parse import urlsplit

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk

from ..core.assertions import AssertionResult
from ..core.http_client import RequestError, ResponseData, cleanup_response_temp_file
from ..core.response_parser import (
    MAX_HIGHLIGHT_BYTES,
    MAX_HIGHLIGHT_LINE_CHARS,
    MAX_LONG_LINE_CHARS,
    ParsedResponse,
    measure_max_line_length,
    parse_csv_preview,
    parse_response,
    parse_set_cookies,
)
from .code_view import (
    HAS_GTK_SOURCE,
    GtkSource,
    create_code_view,
    set_code_language,
    set_highlight_syntax,
)

logger = logging.getLogger('reqlab.response_view')

STATUS_CSS_CLASSES = ('status-ok', 'status-redirect', 'status-client-err', 'status-server-err')

ERROR_TITLES = {
    'dns': 'Could Not Resolve Host',
    'tls': 'Secure Connection Failed',
    'timeout': 'Request Timed Out',
    'connection': 'Connection Failed',
    'http': 'HTTP Error',
    'file': 'Upload File Error',
    'dependency': 'Missing Dependency',
}


def _derive_save_filename(response: ResponseData, parsed: ParsedResponse | None) -> str:
    """Extract filename from Content-Disposition header or derive from URL path."""
    for key, value in response.headers:
        if key.lower() == 'content-disposition':
            match = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";\r\n]+)"?', value, re.IGNORECASE)
            if match:
                return match.group(1).strip()

    path = urlsplit(response.url).path.rstrip('/')
    base = path.split('/')[-1] if path else ''
    if base and '.' in base:
        return base

    ext = parsed.file_ext if (parsed and parsed.file_ext) else 'txt'
    return f'{base}.{ext}' if base else f'response.{ext}'


MAX_JSON_TREE_CHILDREN = 500


class _JsonTreeNode(GObject.Object):
    """Lightweight node wrapper for the virtualized Gtk.TreeListModel JSON viewer."""

    def __init__(self, key: str, value: object, path: str, is_summary: bool = False):
        super().__init__()
        self.key = key
        self.value = value
        self.path = path
        self.is_summary = is_summary

    @property
    def is_expandable(self) -> bool:
        return not self.is_summary and isinstance(self.value, (dict, list)) and bool(self.value)

    def value_preview(self) -> tuple[str, str]:
        """Return (display_text, css_class) for the node value."""
        if self.is_summary:
            return (str(self.value), 'dim-label')
        val = self.value
        if isinstance(val, dict):
            n = len(val)
            return (f'{{{n} {"key" if n == 1 else "keys"}}}', 'dim-label')
        if isinstance(val, list):
            n = len(val)
            return (f'[{n} {"item" if n == 1 else "items"}]', 'dim-label')
        if val is None:
            return ('null', 'json-null')
        if isinstance(val, bool):
            return ('true' if val else 'false', 'json-bool')
        if isinstance(val, (int, float)):
            return (str(val), 'json-number')
        text = str(val)
        if len(text) > 160:
            text = text[:160] + '…'
        return (json.dumps(text, ensure_ascii=False), 'json-string')

    def copy_value_text(self) -> str:
        if isinstance(self.value, (dict, list)):
            return json.dumps(self.value, indent=2, ensure_ascii=False)
        if self.value is None:
            return 'null'
        if isinstance(self.value, bool):
            return 'true' if self.value else 'false'
        return str(self.value)


def _populate_json_store(store: Gio.ListStore, value: object, parent_path: str):
    if isinstance(value, dict):
        items = list(value.items())
        for k, v in items[:MAX_JSON_TREE_CHILDREN]:
            key_s = str(k)
            path = f'{parent_path}.{key_s}' if parent_path else key_s
            store.append(_JsonTreeNode(key_s, v, path))
        extra = len(items) - MAX_JSON_TREE_CHILDREN
        if extra > 0:
            store.append(_JsonTreeNode('…', f'{extra} more keys (use Save for full body)', parent_path, is_summary=True))
    elif isinstance(value, list):
        for idx, v in enumerate(value[:MAX_JSON_TREE_CHILDREN]):
            path = f'{parent_path}.{idx}' if parent_path else str(idx)
            store.append(_JsonTreeNode(str(idx), v, path))
        extra = len(value) - MAX_JSON_TREE_CHILDREN
        if extra > 0:
            store.append(_JsonTreeNode('…', f'{extra} more items (use Save for full body)', parent_path, is_summary=True))


class _CsvRowObject(GObject.Object):
    """Lightweight wrapper holding one CSV/TSV row for Gtk.ColumnView."""

    def __init__(self, cells: list[str]):
        super().__init__()
        self.cells = cells


class ResponseView(Gtk.Box):
    """Displays HTTP response status, timing, size, headers, formatted/raw body, and errors."""

    __gsignals__ = {
        'toast': (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        'send-again': (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.add_css_class('response-pane')
        self._current_response: ResponseData | None = None
        self._current_parsed: ParsedResponse | None = None
        self._show_formatted = True
        self._search_context = None
        self._search_settings = None
        self._search_debounce_id: int | None = None
        self._insert_idle_id: int | None = None
        self._insert_generation = 0
        self._render_generation = 0
        self._user_wrap_pref = True
        self._updating_wrap = False
        self._updating_mode = False
        self._body_dirty = False
        self._json_tree_dirty = False
        self._json_tree_data: object = None

        self._stack = Gtk.Stack()
        self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self._stack.set_transition_duration(220)
        self._stack.set_vexpand(True)
        self._pulse_timer_id: int | None = None
        self._elapsed_timer_id: int | None = None
        self._send_started_at: float = 0.0

        self._progress_bar = Gtk.ProgressBar()
        self._progress_bar.set_pulse_step(0.08)
        self._progress_bar.add_css_class('response-progress')
        self._progress_bar.set_visible(False)
        self.append(self._progress_bar)
        self.append(self._stack)

        self._build_empty_page()
        self._build_loading_page()
        self._build_error_page()
        self._build_response_page()

        self.show_empty()

    def _build_empty_page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_valign(Gtk.Align.CENTER)
        box.set_halign(Gtk.Align.CENTER)
        box.set_margin_top(24)
        box.set_margin_bottom(24)
        box.set_margin_start(24)
        box.set_margin_end(24)

        icon = Gtk.Image.new_from_icon_name('network-transmit-receive-symbolic')
        icon.set_pixel_size(36)
        icon.add_css_class('dim-label')
        box.append(icon)

        title = Gtk.Label(label=_('No Response Yet'))
        title.add_css_class('heading')
        box.append(title)

        desc = Gtk.Label(label=_('Send a request above to inspect status, headers, and body.'))
        desc.add_css_class('dim-label')
        desc.add_css_class('caption')
        desc.set_justify(Gtk.Justification.CENTER)
        box.append(desc)

        self._stack.add_named(box, 'empty')

    def _build_loading_page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_valign(Gtk.Align.CENTER)
        box.set_halign(Gtk.Align.CENTER)
        box.set_margin_top(16)
        box.set_margin_bottom(16)

        if hasattr(Adw, 'Spinner'):
            spinner = Adw.Spinner()
            spinner.set_size_request(32, 32)
        else:
            spinner = Gtk.Spinner()
            spinner.set_size_request(32, 32)
            spinner.start()
        box.append(spinner)

        self._loading_label = Gtk.Label(label=_('Sending request…'))
        self._loading_label.add_css_class('heading')
        box.append(self._loading_label)

        self._loading_time_label = Gtk.Label(label='0.0 s')
        self._loading_time_label.add_css_class('dim-label')
        self._loading_time_label.add_css_class('numeric')
        self._loading_time_label.add_css_class('caption')
        box.append(self._loading_time_label)

        self._stack.add_named(box, 'loading')

    def _build_error_page(self):
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_valign(Gtk.Align.CENTER)
        box.set_halign(Gtk.Align.CENTER)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(24)
        box.set_margin_end(24)

        self._error_icon = Gtk.Image.new_from_icon_name('network-error-symbolic')
        self._error_icon.set_pixel_size(36)
        self._error_icon.add_css_class('dim-label')
        box.append(self._error_icon)

        self._error_title_label = Gtk.Label(wrap=True)
        self._error_title_label.add_css_class('heading')
        self._error_title_label.set_justify(Gtk.Justification.CENTER)
        box.append(self._error_title_label)

        self._error_desc_label = Gtk.Label(wrap=True)
        self._error_desc_label.add_css_class('dim-label')
        self._error_desc_label.add_css_class('caption')
        self._error_desc_label.set_justify(Gtk.Justification.CENTER)
        self._error_desc_label.set_max_width_chars(48)
        box.append(self._error_desc_label)

        send_again_btn = Gtk.Button(label=_('Send Again'))
        send_again_btn.add_css_class('pill')
        send_again_btn.set_halign(Gtk.Align.CENTER)
        send_again_btn.set_margin_top(4)
        send_again_btn.connect('clicked', lambda *_: self.emit('send-again'))
        box.append(send_again_btn)

        self._error_expander = Gtk.Expander(label=_('Technical Details'))
        self._error_expander.set_halign(Gtk.Align.CENTER)
        self._error_details_label = Gtk.Label(xalign=0, wrap=True, selectable=True)
        self._error_details_label.add_css_class('dim-label')
        self._error_details_label.add_css_class('code')
        self._error_details_label.set_margin_top(6)
        self._error_details_label.set_max_width_chars(56)
        self._error_expander.set_child(self._error_details_label)
        box.append(self._error_expander)

        scrolled.set_child(box)
        self._stack.add_named(scrolled, 'error')

    def _build_response_page(self):
        container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        # Row 1: Status chip (clickable for details) · duration · size · type · actions
        status_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        status_bar.set_margin_top(6)
        status_bar.set_margin_bottom(6)
        status_bar.set_margin_start(12)
        status_bar.set_margin_end(12)

        self.status_menu_btn = Gtk.MenuButton()
        self.status_menu_btn.add_css_class('status-badge')
        self.status_menu_btn.add_css_class('numeric')
        self.status_menu_btn.add_css_class('flat')
        self.status_menu_btn.set_tooltip_text(_('Click for response details'))
        chip_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.status_icon = Gtk.Image()
        self.status_icon.set_pixel_size(14)
        chip_box.append(self.status_icon)
        self.status_label = Gtk.Label()
        chip_box.append(self.status_label)
        self.status_menu_btn.set_child(chip_box)

        self._details_label = Gtk.Label(xalign=0, wrap=True, selectable=True)
        self._details_label.set_margin_top(8)
        self._details_label.set_margin_bottom(8)
        self._details_label.set_margin_start(10)
        self._details_label.set_margin_end(10)
        self._details_label.set_max_width_chars(56)
        details_popover = Gtk.Popover()
        details_popover.set_child(self._details_label)
        self.status_menu_btn.set_popover(details_popover)
        status_bar.append(self.status_menu_btn)

        self.duration_label = Gtk.Label()
        self.duration_label.add_css_class('meta-label')
        self.duration_label.add_css_class('numeric')
        self.duration_label.set_tooltip_text(_('Total time (send + headers + body download)'))
        status_bar.append(self.duration_label)

        self.size_label = Gtk.Label()
        self.size_label.add_css_class('meta-label')
        self.size_label.add_css_class('numeric')
        status_bar.append(self.size_label)

        self.content_type_label = Gtk.Label()
        self.content_type_label.add_css_class('meta-label')
        self.content_type_label.set_ellipsize(3)  # END
        status_bar.append(self.content_type_label)

        self.format_badge = Gtk.Label()
        self.format_badge.add_css_class('format-pill')
        self.format_badge.set_valign(Gtk.Align.CENTER)
        self.format_badge.set_tooltip_text(_('Detected response format'))
        self.format_badge.set_visible(False)
        status_bar.append(self.format_badge)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        status_bar.append(spacer)

        actions_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        actions_box.add_css_class('linked')

        self.find_button = Gtk.ToggleButton()
        self.find_button.set_icon_name('edit-find-symbolic')
        self.find_button.add_css_class('flat')
        self.find_button.set_tooltip_text(_('Find in response (Ctrl+F)'))
        self.find_button.update_property([Gtk.AccessibleProperty.LABEL], [_('Find in response')])
        actions_box.append(self.find_button)

        self.copy_button = Gtk.Button()
        self.copy_button.set_icon_name('edit-copy-symbolic')
        self.copy_button.add_css_class('flat')
        self.copy_button.set_tooltip_text(_('Copy active tab (body or headers)'))
        self.copy_button.update_property([Gtk.AccessibleProperty.LABEL], [_('Copy response')])
        self.copy_button.connect('clicked', lambda *_: self._on_copy_clicked())
        actions_box.append(self.copy_button)

        self.save_button = Gtk.Button()
        self.save_button.set_icon_name('document-save-symbolic')
        self.save_button.add_css_class('flat')
        self.save_button.set_tooltip_text(_('Save response body to file'))
        self.save_button.update_property([Gtk.AccessibleProperty.LABEL], [_('Save response body')])
        self.save_button.connect('clicked', lambda *_: self._on_save_clicked())
        actions_box.append(self.save_button)

        overflow_btn = Gtk.MenuButton()
        overflow_btn.set_icon_name('view-more-symbolic')
        overflow_btn.add_css_class('flat')
        overflow_btn.set_tooltip_text(_('More response actions'))
        overflow_btn.update_property([Gtk.AccessibleProperty.LABEL], [_('More response actions')])
        overflow_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        overflow_box.set_margin_top(4)
        overflow_box.set_margin_bottom(4)
        overflow_box.set_margin_start(4)
        overflow_box.set_margin_end(4)
        overflow_popover = Gtk.Popover()
        overflow_popover.set_child(overflow_box)

        def add_resp_action(label: str, callback):
            btn = Gtk.Button(label=label)
            btn.add_css_class('flat')
            lbl = btn.get_child()
            if isinstance(lbl, Gtk.Label):
                lbl.set_xalign(0)
            btn.connect('clicked', lambda *_: (overflow_popover.popdown(), callback()))
            overflow_box.append(btn)

        add_resp_action(_('Copy Formatted Body'), lambda: self._copy_body_mode(True))
        add_resp_action(_('Copy Raw Body'), lambda: self._copy_body_mode(False))
        add_resp_action(_('Copy Headers'), self._copy_headers_only)
        add_resp_action(_('Save Body…'), self._on_save_clicked)
        add_resp_action(_('Clear Cookies'), self._on_clear_cookies_action)
        overflow_btn.set_popover(overflow_popover)
        actions_box.append(overflow_btn)

        status_bar.append(actions_box)

        container.append(status_bar)

        # Compact inline notice (replaces full-width Adw.Banner for invalid JSON / parse warnings)
        self.notice_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.notice_bar.add_css_class('compact-notice')
        self.notice_bar.set_margin_start(12)
        self.notice_bar.set_margin_end(12)
        self.notice_bar.set_margin_top(6)
        self.notice_bar.set_margin_bottom(2)
        self.notice_bar.set_halign(Gtk.Align.START)
        self.notice_bar.set_visible(False)

        notice_icon = Gtk.Image.new_from_icon_name('dialog-warning-symbolic')
        notice_icon.set_pixel_size(14)
        notice_icon.set_valign(Gtk.Align.CENTER)
        self.notice_bar.append(notice_icon)

        self.notice_label = Gtk.Label(xalign=0)
        self.notice_label.add_css_class('caption')
        self.notice_label.set_ellipsize(3)  # END
        self.notice_label.set_hexpand(False)
        self.notice_bar.append(self.notice_label)

        notice_dismiss = Gtk.Button.new_from_icon_name('window-close-symbolic')
        notice_dismiss.add_css_class('flat')
        notice_dismiss.add_css_class('circular')
        notice_dismiss.add_css_class('compact-notice-close')
        notice_dismiss.set_tooltip_text(_('Dismiss notice'))
        notice_dismiss.update_property([Gtk.AccessibleProperty.LABEL], [_('Dismiss notice')])
        notice_dismiss.connect('clicked', lambda *_: self.notice_bar.set_visible(False))
        self.notice_bar.append(notice_dismiss)

        # Row 2: Merged tabs + body controls (saves an entire row of chrome)
        self.view_stack = Gtk.Stack()
        self.view_stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)

        body_tab = self._build_body_tab()
        self.body_page = self.view_stack.add_titled(body_tab, 'body', _('Body'))

        tree_tab = self._build_json_tree_tab()
        self.tree_page = self.view_stack.add_titled(tree_tab, 'tree', _('Tree'))
        self.tree_page.set_visible(False)

        preview_tab = self._build_preview_tab()
        self.preview_page = self.view_stack.add_titled(preview_tab, 'preview', _('Preview'))
        self.preview_page.set_visible(False)

        table_tab = self._build_table_tab()
        self.table_page = self.view_stack.add_titled(table_tab, 'table', _('Table'))
        self.table_page.set_visible(False)

        headers_tab = self._build_headers_tab()
        self.headers_page = self.view_stack.add_titled(headers_tab, 'headers', _('Headers'))

        cookies_tab = self._build_cookies_tab()
        self.cookies_page = self.view_stack.add_titled(cookies_tab, 'cookies', _('Cookies'))
        self.cookies_page.set_visible(False)

        assertions_tab = self._build_assertions_tab()
        self.assertions_page = self.view_stack.add_titled(assertions_tab, 'assertions', _('Assertions'))
        self.assertions_page.set_visible(False)

        tab_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        tab_row.set_margin_start(12)
        tab_row.set_margin_end(12)
        tab_row.set_margin_top(2)
        tab_row.set_margin_bottom(0)

        switcher = Gtk.StackSwitcher()
        switcher.set_stack(self.view_stack)
        switcher.add_css_class('tab-switcher')
        tab_row.append(switcher)

        row_spacer = Gtk.Box()
        row_spacer.set_hexpand(True)
        tab_row.append(row_spacer)

        self.body_controls_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        mode_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        mode_bar.add_css_class('linked')
        mode_bar.add_css_class('mode-switcher')

        self.formatted_btn = Gtk.ToggleButton(label=_('Formatted'))
        self.formatted_btn.set_active(True)
        self.formatted_btn.connect('toggled', self._on_view_mode_toggled)
        mode_bar.append(self.formatted_btn)

        self.raw_btn = Gtk.ToggleButton(label=_('Raw'))
        self.raw_btn.set_group(self.formatted_btn)
        mode_bar.append(self.raw_btn)
        self.body_controls_box.append(mode_bar)

        self.wrap_warn_icon = Gtk.Image.new_from_icon_name('dialog-information-symbolic')
        self.wrap_warn_icon.set_pixel_size(14)
        self.wrap_warn_icon.add_css_class('dim-label')
        self.wrap_warn_icon.set_valign(Gtk.Align.CENTER)
        self.wrap_warn_icon.set_visible(False)
        self.body_controls_box.append(self.wrap_warn_icon)

        self.wrap_toggle = Gtk.ToggleButton()
        self.wrap_toggle.set_icon_name('view-wrapped-symbolic')
        self.wrap_toggle.set_active(True)
        self.wrap_toggle.add_css_class('flat')
        self.wrap_toggle.add_css_class('wrap-toggle')
        self.wrap_toggle.set_tooltip_text(_('Toggle line wrapping'))
        self.wrap_toggle.update_property([Gtk.AccessibleProperty.LABEL], [_('Toggle line wrapping')])
        self.wrap_toggle.connect('toggled', self._on_wrap_toggled)
        self.body_controls_box.append(self.wrap_toggle)

        tab_row.append(self.body_controls_box)

        self.view_stack.connect('notify::visible-child-name', self._on_response_tab_changed)

        container.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        container.append(tab_row)
        container.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        container.append(self.notice_bar)
        container.append(self.view_stack)

        self._stack.add_named(container, 'response')

    def _on_response_tab_changed(self, _stack, _pspec):
        name = self.view_stack.get_visible_child_name()
        is_body = name == 'body'
        self.body_controls_box.set_visible(is_body)
        if is_body and self._body_dirty:
            self._body_dirty = False
            self._refresh_body_text(reset_scroll=True)
        if name == 'tree' and self._json_tree_dirty:
            self._json_tree_dirty = False
            self._rebuild_json_tree_model(self._json_tree_data)
        if is_body:
            self.copy_button.set_tooltip_text(_('Copy response body'))
        elif name == 'headers':
            self.copy_button.set_tooltip_text(_('Copy all response headers'))
        elif name == 'preview':
            self.copy_button.set_tooltip_text(_('Copy image source if text'))

    def _build_json_tree_tab(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_margin_top(6)
        box.set_margin_bottom(8)
        box.set_margin_start(12)
        box.set_margin_end(12)

        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._tree_meta_label = Gtk.Label(xalign=0)
        self._tree_meta_label.add_css_class('meta-label')
        self._tree_meta_label.add_css_class('caption')
        self._tree_meta_label.set_hexpand(True)
        toolbar.append(self._tree_meta_label)

        collapse_btn = Gtk.Button(label=_('Collapse All'))
        collapse_btn.add_css_class('flat')
        collapse_btn.connect('clicked', lambda *_: self._collapse_json_tree())
        toolbar.append(collapse_btn)
        box.append(toolbar)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.add_css_class('card')

        factory = Gtk.SignalListItemFactory()
        factory.connect('setup', self._on_json_tree_setup)
        factory.connect('bind', self._on_json_tree_bind)

        self._json_tree_view = Gtk.ListView.new(None, factory)
        self._json_tree_view.add_css_class('code')
        scrolled.set_child(self._json_tree_view)
        box.append(scrolled)
        return box

    def _on_json_tree_setup(self, _factory, list_item):
        expander = Gtk.TreeExpander()
        row_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row_box.set_margin_top(2)
        row_box.set_margin_bottom(2)
        row_box.set_margin_end(8)

        key_lbl = Gtk.Label(xalign=0)
        key_lbl.add_css_class('json-key')
        row_box.append(key_lbl)

        sep_lbl = Gtk.Label(label=':')
        sep_lbl.add_css_class('dim-label')
        row_box.append(sep_lbl)

        val_lbl = Gtk.Label(xalign=0)
        val_lbl.set_hexpand(True)
        val_lbl.set_ellipsize(3)  # END
        val_lbl.set_selectable(True)
        row_box.append(val_lbl)

        copy_menu_btn = Gtk.MenuButton()
        copy_menu_btn.set_icon_name('edit-copy-symbolic')
        copy_menu_btn.add_css_class('flat')
        copy_menu_btn.set_tooltip_text(_('Copy value or JSON path'))
        row_box.append(copy_menu_btn)

        expander.set_child(row_box)
        list_item.set_child(expander)

    def _on_json_tree_bind(self, _factory, list_item):
        tree_row = list_item.get_item()
        expander = list_item.get_child()
        expander.set_list_row(tree_row)
        node = tree_row.get_item()
        row_box = expander.get_child()

        key_lbl = row_box.get_first_child()
        sep_lbl = key_lbl.get_next_sibling()
        val_lbl = sep_lbl.get_next_sibling()
        copy_menu_btn = val_lbl.get_next_sibling()

        key_lbl.set_text(node.key)
        text, css_cls = node.value_preview()
        val_lbl.set_text(text)
        for cls in ('dim-label', 'json-string', 'json-number', 'json-bool', 'json-null'):
            val_lbl.remove_css_class(cls)
        val_lbl.add_css_class(css_cls)

        copy_menu_btn.set_visible(not node.is_summary)
        if not node.is_summary:
            pop = Gtk.Popover()
            pop_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            pop_box.set_margin_top(4)
            pop_box.set_margin_bottom(4)
            pop_box.set_margin_start(4)
            pop_box.set_margin_end(4)

            def copy_text(val: str, toast_msg: str):
                pop.popdown()
                display = Gdk.Display.get_default()
                if display is not None:
                    display.get_clipboard().set(val)
                    self.emit('toast', toast_msg)

            btn_val = Gtk.Button(label=_('Copy Value'))
            btn_val.add_css_class('flat')
            btn_val.connect('clicked', lambda *_, n=node: copy_text(n.copy_value_text(), _('Copied JSON value.')))
            pop_box.append(btn_val)

            btn_path = Gtk.Button(label=_('Copy Path ({p})').format(p=node.path[:32]))
            btn_path.add_css_class('flat')
            btn_path.connect('clicked', lambda *_, n=node: copy_text(n.path, _('Copied JSON path: {p}').format(p=n.path)))
            pop_box.append(btn_path)

            pop.set_child(pop_box)
            copy_menu_btn.set_popover(pop)

    def _create_json_child_model(self, node: _JsonTreeNode):
        if not node.is_expandable:
            return None
        store = Gio.ListStore.new(_JsonTreeNode)
        _populate_json_store(store, node.value, node.path)
        return store

    def _rebuild_json_tree_model(self, data: object):
        if not isinstance(data, (dict, list)):
            self._json_tree_view.set_model(None)
            self._tree_meta_label.set_text('')
            return
        root_store = Gio.ListStore.new(_JsonTreeNode)
        _populate_json_store(root_store, data, '')
        tree_model = Gtk.TreeListModel.new(
            root_store,
            False,  # passthrough
            False,  # autoexpand
            self._create_json_child_model,
        )
        selection = Gtk.NoSelection.new(tree_model)
        self._json_tree_view.set_model(selection)
        if isinstance(data, dict):
            self._tree_meta_label.set_text(_('Object with {n} top-level keys').format(n=len(data)))
        else:
            self._tree_meta_label.set_text(_('Array with {n} items').format(n=len(data)))

    def _collapse_json_tree(self):
        self._rebuild_json_tree_model(self._json_tree_data)

    def _build_preview_tab(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(8)
        box.set_margin_bottom(8)
        box.set_margin_start(12)
        box.set_margin_end(12)

        self._preview_meta_label = Gtk.Label(xalign=0.5)
        self._preview_meta_label.add_css_class('meta-label')
        self._preview_meta_label.add_css_class('caption')
        self._preview_meta_label.add_css_class('numeric')
        box.append(self._preview_meta_label)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.add_css_class('card')

        self._preview_picture = Gtk.Picture()
        self._preview_picture.set_can_shrink(True)
        self._preview_picture.set_content_fit(Gtk.ContentFit.CONTAIN)
        self._preview_picture.set_halign(Gtk.Align.CENTER)
        self._preview_picture.set_valign(Gtk.Align.CENTER)
        self._preview_picture.set_margin_top(16)
        self._preview_picture.set_margin_bottom(16)
        self._preview_picture.set_margin_start(16)
        self._preview_picture.set_margin_end(16)
        scrolled.set_child(self._preview_picture)
        box.append(scrolled)
        return box

    def _build_table_tab(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_margin_top(6)
        box.set_margin_bottom(8)
        box.set_margin_start(12)
        box.set_margin_end(12)

        self._table_meta_label = Gtk.Label(xalign=0)
        self._table_meta_label.add_css_class('meta-label')
        self._table_meta_label.add_css_class('caption')
        self._table_meta_label.add_css_class('numeric')
        box.append(self._table_meta_label)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.add_css_class('card')

        self._csv_store = Gio.ListStore.new(_CsvRowObject)
        self._csv_selection = Gtk.NoSelection.new(self._csv_store)
        self._csv_column_view = Gtk.ColumnView.new(self._csv_selection)
        self._csv_column_view.set_show_column_separators(True)
        self._csv_column_view.set_show_row_separators(True)
        self._csv_column_view.add_css_class('code')
        scrolled.set_child(self._csv_column_view)
        box.append(scrolled)
        return box

    def _populate_image_preview(self, response: ResponseData, parsed: ParsedResponse) -> str:
        if not parsed.is_image:
            self.preview_page.set_visible(False)
            self._preview_picture.set_paintable(None)
            self._preview_meta_label.set_text('')
            return ''
        try:
            texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(response.body_bytes))
            self._preview_picture.set_paintable(texture)
            dims = f'{texture.get_width()} × {texture.get_height()} px'
            mime = response.content_type.split(';', 1)[0].strip()
            self._preview_meta_label.set_text(f'{dims} · {mime} · {parsed.size_display}')
            self.preview_page.set_visible(True)
            return dims
        except Exception as exc:
            logger.debug('Could not decode image preview: %s', exc)
            self.preview_page.set_visible(False)
            self._preview_picture.set_paintable(None)
            self._preview_meta_label.set_text('')
            return ''

    def _populate_csv_table(self, parsed: ParsedResponse):
        # Clear existing columns
        cols_model = self._csv_column_view.get_columns()
        while cols_model.get_n_items() > 0:
            self._csv_column_view.remove_column(cols_model.get_item(0))
        self._csv_store.remove_all()

        if parsed.format_label not in ('CSV', 'TSV') or parsed.is_binary:
            self.table_page.set_visible(False)
            return

        delimiter = '\t' if parsed.format_label == 'TSV' else ','
        headers, rows, truncated = parse_csv_preview(parsed.raw_body, delimiter=delimiter)
        if not headers:
            self.table_page.set_visible(False)
            return

        for col_idx, header_text in enumerate(headers):
            factory = Gtk.SignalListItemFactory()

            def on_setup(_f, list_item):
                lbl = Gtk.Label(xalign=0)
                lbl.set_ellipsize(3)  # END
                lbl.set_margin_start(6)
                lbl.set_margin_end(6)
                lbl.set_margin_top(3)
                lbl.set_margin_bottom(3)
                list_item.set_child(lbl)

            def on_bind(_f, list_item, idx=col_idx):
                item = list_item.get_item()
                lbl = list_item.get_child()
                if item is not None and lbl is not None:
                    val = item.cells[idx] if idx < len(item.cells) else ''
                    lbl.set_text(val)

            factory.connect('setup', on_setup)
            factory.connect('bind', on_bind)
            col = Gtk.ColumnViewColumn.new(header_text, factory)
            col.set_resizable(True)
            self._csv_column_view.append_column(col)

        for row in rows:
            self._csv_store.append(_CsvRowObject(row))

        note = _('Showing {r} rows × {c} columns').format(r=len(rows), c=len(headers))
        if truncated:
            note += _(' (truncated for speed)')
        self._table_meta_label.set_text(note)
        self.table_page.set_visible(True)

    def _build_body_tab(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.set_margin_top(6)
        box.set_margin_bottom(8)
        box.set_margin_start(12)
        box.set_margin_end(12)

        # Find bar
        self.search_bar = Gtk.SearchBar()
        self.search_bar.bind_property(
            'search-mode-enabled',
            self.find_button,
            'active',
            GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE,
        )
        search_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.search_entry = Gtk.SearchEntry()
        self.search_entry.set_hexpand(True)
        self.search_entry.set_placeholder_text(_('Find in response…'))
        self.search_entry.connect('search-changed', lambda *_: self._on_search_changed())
        self.search_entry.connect('activate', lambda *_: self._find_next())
        search_box.append(self.search_entry)

        self.match_count_label = Gtk.Label()
        self.match_count_label.add_css_class('dim-label')
        search_box.append(self.match_count_label)

        prev_btn = Gtk.Button.new_from_icon_name('go-up-symbolic')
        prev_btn.add_css_class('flat')
        prev_btn.set_tooltip_text(_('Previous match'))
        prev_btn.connect('clicked', lambda *_: self._find_prev())
        search_box.append(prev_btn)

        next_btn = Gtk.Button.new_from_icon_name('go-down-symbolic')
        next_btn.add_css_class('flat')
        next_btn.set_tooltip_text(_('Next match'))
        next_btn.connect('clicked', lambda *_: self._find_next())
        search_box.append(next_btn)

        self.search_bar.set_child(search_box)
        self.search_bar.connect_entry(self.search_entry)
        box.append(self.search_bar)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.add_css_class('card')

        self.body_view, self.body_buffer = create_code_view(editable=False, language=None)
        if HAS_GTK_SOURCE and isinstance(self.body_buffer, GtkSource.Buffer):
            self._search_settings = GtkSource.SearchSettings()
            self._search_settings.set_wrap_around(True)
            self._search_context = GtkSource.SearchContext.new(
                self.body_buffer,
                self._search_settings,
            )
            self._search_context.set_highlight(True)
            self._search_context.connect(
                'notify::occurrences-count',
                lambda *_: self._update_match_count(),
            )

        self._body_scrolled = scrolled
        scrolled.set_child(self.body_view)
        box.append(scrolled)
        return box

    def _build_headers_tab(self) -> Gtk.Widget:
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_vexpand(True)

        self.headers_list = Gtk.ListBox()
        self.headers_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self.headers_list.add_css_class('boxed-list')
        self.headers_list.set_margin_top(8)
        self.headers_list.set_margin_bottom(8)
        self.headers_list.set_margin_start(12)
        self.headers_list.set_margin_end(12)

        placeholder = Gtk.Label(label=_('No response headers.'))
        placeholder.add_css_class('dim-label')
        placeholder.set_margin_top(16)
        placeholder.set_margin_bottom(16)
        self.headers_list.set_placeholder(placeholder)
        self._header_name_size_group = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)

        scrolled.set_child(self.headers_list)
        return scrolled

    def _populate_headers_column_header(self, headers: list[tuple[str, str]]):
        if not headers:
            return
        hdr_row = Gtk.ListBoxRow()
        hdr_row.set_activatable(False)
        hdr_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        hdr_box.set_margin_top(6)
        hdr_box.set_margin_bottom(6)
        hdr_box.set_margin_start(12)
        hdr_box.set_margin_end(8)

        name_hdr = Gtk.Label(label=_('NAME'), xalign=0)
        name_hdr.add_css_class('caption-heading')
        name_hdr.add_css_class('dim-label')
        name_hdr.set_width_chars(16)
        name_hdr.set_max_width_chars(24)
        self._header_name_size_group.add_widget(name_hdr)
        hdr_box.append(name_hdr)

        val_hdr = Gtk.Label(label=_('VALUE'), xalign=0)
        val_hdr.add_css_class('caption-heading')
        val_hdr.add_css_class('dim-label')
        val_hdr.set_hexpand(True)
        hdr_box.append(val_hdr)

        hdr_row.set_child(hdr_box)
        self.headers_list.append(hdr_row)

    def _copy_single_header(self, key: str, value: str):
        display = Gdk.Display.get_default()
        if display is not None:
            display.get_clipboard().set(f'{key}: {value}')
            self.emit('toast', _('Copied header "{name}".').format(name=key))

    def _build_cookies_tab(self) -> Gtk.Widget:
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_vexpand(True)

        self.cookies_list = Gtk.ListBox()
        self.cookies_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self.cookies_list.add_css_class('boxed-list')
        self.cookies_list.set_margin_top(8)
        self.cookies_list.set_margin_bottom(8)
        self.cookies_list.set_margin_start(12)
        self.cookies_list.set_margin_end(12)

        placeholder = Gtk.Label(label=_('No cookies in response.'))
        placeholder.add_css_class('dim-label')
        placeholder.set_margin_top(16)
        placeholder.set_margin_bottom(16)
        self.cookies_list.set_placeholder(placeholder)

        scrolled.set_child(self.cookies_list)
        return scrolled

    def _populate_cookies(self, headers: list[tuple[str, str]]):
        while (child := self.cookies_list.get_first_child()) is not None:
            self.cookies_list.remove(child)
        cookies = parse_set_cookies(headers)
        self.cookies_page.set_visible(bool(cookies))
        self.cookies_page.set_title(
            _('Cookies ({n})').format(n=len(cookies)) if cookies else _('Cookies')
        )
        for name, value, attrs in cookies:
            subtitle = f'{value}  ({attrs})' if attrs else value
            row = Adw.ActionRow(
                title=GLib.markup_escape_text(name),
                subtitle=GLib.markup_escape_text(subtitle),
            )
            row.set_subtitle_selectable(True)
            row.add_css_class('property')
            self.cookies_list.append(row)

    def _on_clear_cookies_action(self):
        root = self.get_root()
        if root is not None and hasattr(root, 'clear_cookies'):
            root.clear_cookies()

    def _copy_headers_only(self):
        if self._current_response is None or not self._current_response.headers:
            self.emit('toast', _('No headers to copy.'))
            return
        text = '\n'.join(f'{k}: {v}' for k, v in self._current_response.headers)
        display = Gdk.Display.get_default()
        if display is not None:
            display.get_clipboard().set(text)
            self.emit('toast', _('Response headers copied to clipboard.'))

    def _copy_body_mode(self, formatted: bool):
        if self._current_response is None or self._current_parsed is None:
            return
        if self._current_parsed.is_binary:
            self.emit('toast', _('Cannot copy binary response to clipboard.'))
            return
        text = (
            self._current_parsed.formatted_body
            if formatted and self._current_parsed.is_formatted and not self._current_parsed.is_truncated
            else self._current_response.body_text
        )
        display = Gdk.Display.get_default()
        if display is not None:
            display.get_clipboard().set(text)
            self.emit('toast', _('Response copied to clipboard.'))

    def _build_assertions_tab(self) -> Gtk.Widget:
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_vexpand(True)

        self.assertions_list = Gtk.ListBox()
        self.assertions_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self.assertions_list.add_css_class('boxed-list')
        self.assertions_list.set_margin_top(8)
        self.assertions_list.set_margin_bottom(8)
        self.assertions_list.set_margin_start(12)
        self.assertions_list.set_margin_end(12)

        placeholder = Gtk.Label(label=_('No assertions configured.'))
        placeholder.add_css_class('dim-label')
        placeholder.set_margin_top(16)
        placeholder.set_margin_bottom(16)
        self.assertions_list.set_placeholder(placeholder)

        scrolled.set_child(self.assertions_list)
        return scrolled

    def _populate_assertions(self, results: list[AssertionResult]):
        while (child := self.assertions_list.get_first_child()) is not None:
            self.assertions_list.remove(child)

        if not results:
            self.assertions_page.set_visible(False)
            self.assertions_page.set_title(_('Assertions'))
            return

        passed_count = sum(1 for r in results if r.passed)
        total_count = len(results)
        self.assertions_page.set_visible(True)
        self.assertions_page.set_title(
            _('Assertions ({p}/{t})').format(p=passed_count, t=total_count)
        )

        for res in results:
            rule = res.rule
            title = f'{rule.target}'
            if rule.field_name:
                title += f' ({rule.field_name})'
            title += f' {rule.operator}'
            if rule.expected and rule.operator != 'exists':
                title += f' {rule.expected}'

            row = Adw.ActionRow(
                title=GLib.markup_escape_text(title),
                subtitle=GLib.markup_escape_text(res.message),
            )
            badge = Gtk.Label(label=_('PASS') if res.passed else _('FAIL'))
            badge.add_css_class('assertion-pass' if res.passed else 'assertion-fail')
            badge.set_valign(Gtk.Align.CENTER)
            row.add_prefix(badge)
            self.assertions_list.append(row)

    def _on_view_mode_toggled(self, button: Gtk.ToggleButton):
        if self._updating_mode:
            return
        self._show_formatted = button.get_active()
        self._refresh_body_text()

    def _on_wrap_toggled(self, button: Gtk.ToggleButton):
        active = button.get_active()
        if not self._updating_wrap:
            self._user_wrap_pref = active
        mode = Gtk.WrapMode.WORD_CHAR if active else Gtk.WrapMode.NONE
        self.body_view.set_wrap_mode(mode)

    def _on_search_changed(self):
        if self._search_debounce_id is not None:
            GLib.source_remove(self._search_debounce_id)
            self._search_debounce_id = None

        def apply_search():
            self._search_debounce_id = None
            text = self.search_entry.get_text()
            if self._search_settings is not None:
                self._search_settings.set_search_text(text or None)
            else:
                self.match_count_label.set_text('')
            return GLib.SOURCE_REMOVE

        self._search_debounce_id = GLib.timeout_add(200, apply_search)

    def _update_match_count(self):
        if self._search_context is None:
            return
        count = self._search_context.get_occurrences_count()
        if not self.search_entry.get_text():
            self.match_count_label.set_text('')
        elif count >= 0:
            self.match_count_label.set_text(_('{n} matches').format(n=count))

    def _find_next(self):
        text = self.search_entry.get_text()
        if not text:
            return
        insert = self.body_buffer.get_iter_at_mark(self.body_buffer.get_selection_bound())
        if self._search_context is not None:
            ok, start, end, _wrapped = self._search_context.forward(insert)
            if ok:
                self.body_buffer.select_range(start, end)
                self.body_view.scroll_to_iter(start, 0.2, False, 0.0, 0.5)
        else:
            match = insert.forward_search(text, Gtk.TextSearchFlags.CASE_INSENSITIVE, None)
            if match is not None:
                start, end = match
                self.body_buffer.select_range(start, end)
                self.body_view.scroll_to_iter(start, 0.2, False, 0.0, 0.5)

    def _find_prev(self):
        text = self.search_entry.get_text()
        if not text:
            return
        insert = self.body_buffer.get_iter_at_mark(self.body_buffer.get_insert())
        if self._search_context is not None:
            ok, start, end, _wrapped = self._search_context.backward(insert)
            if ok:
                self.body_buffer.select_range(start, end)
                self.body_view.scroll_to_iter(start, 0.2, False, 0.0, 0.5)
        else:
            match = insert.backward_search(text, Gtk.TextSearchFlags.CASE_INSENSITIVE, None)
            if match is not None:
                start, end = match
                self.body_buffer.select_range(start, end)
                self.body_view.scroll_to_iter(start, 0.2, False, 0.0, 0.5)

    def toggle_search(self):
        """Show and focus the find bar inside the response body tab."""
        self.view_stack.set_visible_child_name('body')
        self.search_bar.set_search_mode(True)
        self.search_entry.grab_focus()

    def _set_wrap_safely(self, allow_wrap: bool):
        self._updating_wrap = True
        try:
            self.wrap_toggle.set_sensitive(allow_wrap)
            target = self._user_wrap_pref if allow_wrap else False
            self.wrap_toggle.set_active(target)
            self.body_view.set_wrap_mode(
                Gtk.WrapMode.WORD_CHAR if target else Gtk.WrapMode.NONE
            )
        finally:
            self._updating_wrap = False

    def _refresh_body_text(self, reset_scroll: bool = False):
        self._insert_generation += 1
        generation = self._insert_generation
        if self._insert_idle_id is not None:
            GLib.source_remove(self._insert_idle_id)
            self._insert_idle_id = None

        if self._current_parsed is None or self._current_parsed.is_binary:
            set_highlight_syntax(self.body_buffer, False)
            self.body_buffer.set_text('')
            self._set_wrap_safely(True)
            return

        text = (
            self._current_parsed.formatted_body
            if self._show_formatted
            else self._current_parsed.raw_body
        )

        # Evaluate long-line & highlight safety for the *currently displayed* view mode.
        max_line_len = (
            self._current_parsed.max_line_length
            if self._show_formatted
            else measure_max_line_length(text)
        )
        allow_wrap = not self._current_parsed.is_truncated and max_line_len <= MAX_LONG_LINE_CHARS
        self._set_wrap_safely(allow_wrap)

        should_highlight = (
            bool(self._current_parsed.language_id)
            and len(text) <= MAX_HIGHLIGHT_BYTES
            and max_line_len <= MAX_HIGHLIGHT_LINE_CHARS
        )

        def finish_insert():
            set_highlight_syntax(self.body_buffer, should_highlight)
            if reset_scroll and hasattr(self, '_body_scrolled'):
                vadj = self._body_scrolled.get_vadjustment()
                hadj = self._body_scrolled.get_hadjustment()
                if vadj is not None:
                    vadj.set_value(0.0)
                if hadj is not None:
                    hadj.set_value(0.0)

        # Pause syntax highlighting while replacing text so GtkSourceView doesn't re-lex per chunk.
        set_highlight_syntax(self.body_buffer, False)

        # Small responses insert immediately; larger responses insert in ~32 KB chunks.
        chunk_size = 32768
        if len(text) <= chunk_size:
            self.body_buffer.set_text(text)
            finish_insert()
            return

        self.body_buffer.set_text('')
        offset = {'pos': 0}

        def insert_next_chunk():
            if generation != self._insert_generation:
                self._insert_idle_id = None
                return GLib.SOURCE_REMOVE
            pos = offset['pos']
            end_pos = min(pos + chunk_size, len(text))
            end_iter = self.body_buffer.get_end_iter()
            if hasattr(self.body_buffer, 'begin_irreversible_action'):
                self.body_buffer.begin_irreversible_action()
                self.body_buffer.insert(end_iter, text[pos:end_pos])
                self.body_buffer.end_irreversible_action()
            else:
                self.body_buffer.insert(end_iter, text[pos:end_pos])
            offset['pos'] = end_pos
            if end_pos >= len(text):
                self._insert_idle_id = None
                finish_insert()
                return GLib.SOURCE_REMOVE
            return GLib.SOURCE_CONTINUE

        self._insert_idle_id = GLib.idle_add(insert_next_chunk, priority=GLib.PRIORITY_LOW)

    def _update_status_badge(self, status_code: int, reason_phrase: str):
        for css in STATUS_CSS_CLASSES:
            self.status_menu_btn.remove_css_class(css)

        if 200 <= status_code < 300:
            self.status_menu_btn.add_css_class('status-ok')
            self.status_icon.set_from_icon_name('object-select-symbolic')
        elif 300 <= status_code < 400:
            self.status_menu_btn.add_css_class('status-redirect')
            self.status_icon.set_from_icon_name('mail-forward-symbolic')
        elif 400 <= status_code < 500:
            self.status_menu_btn.add_css_class('status-client-err')
            self.status_icon.set_from_icon_name('dialog-warning-symbolic')
        else:
            self.status_menu_btn.add_css_class('status-server-err')
            self.status_icon.set_from_icon_name('dialog-error-symbolic')

        text = f'{status_code} {reason_phrase}'.strip()
        self.status_label.set_text(text)

    def _populate_headers(self, headers: list[tuple[str, str]]):
        while (child := self.headers_list.get_first_child()) is not None:
            self.headers_list.remove(child)
        self._header_name_size_group = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)

        self.headers_page.set_title(
            _('Headers ({n})').format(n=len(headers)) if headers else _('Headers')
        )

        self._populate_headers_column_header(headers)
        for key, value in headers:
            row = Gtk.ListBoxRow()
            row.set_activatable(False)
            row_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
            row_box.set_margin_top(5)
            row_box.set_margin_bottom(5)
            row_box.set_margin_start(12)
            row_box.set_margin_end(8)

            name_lbl = Gtk.Label(label=key, xalign=0, valign=Gtk.Align.START)
            name_lbl.add_css_class('code')
            name_lbl.add_css_class('header-name-col')
            name_lbl.set_selectable(True)
            name_lbl.set_width_chars(16)
            name_lbl.set_max_width_chars(24)
            name_lbl.set_ellipsize(3)  # END
            name_lbl.set_tooltip_text(key)
            self._header_name_size_group.add_widget(name_lbl)
            row_box.append(name_lbl)

            val_lbl = Gtk.Label(label=value, xalign=0, valign=Gtk.Align.CENTER)
            val_lbl.add_css_class('code')
            val_lbl.set_hexpand(True)
            val_lbl.set_wrap(True)
            val_lbl.set_wrap_mode(2)  # Pango.WrapMode.WORD_CHAR
            val_lbl.set_selectable(True)
            row_box.append(val_lbl)

            copy_btn = Gtk.Button.new_from_icon_name('edit-copy-symbolic')
            copy_btn.add_css_class('flat')
            copy_btn.add_css_class('header-copy-btn')
            copy_btn.set_valign(Gtk.Align.CENTER)
            copy_btn.set_tooltip_text(_('Copy "{name}: {val}"').format(name=key, val=value[:40]))
            copy_btn.update_property([Gtk.AccessibleProperty.LABEL], [_('Copy {name} header').format(name=key)])
            copy_btn.connect('clicked', lambda *_, k=key, v=value: self._copy_single_header(k, v))
            row_box.append(copy_btn)

            row.set_child(row_box)
            self.headers_list.append(row)

    def _on_copy_clicked(self):
        if self._current_response is None or self._current_parsed is None:
            return
        if self.view_stack.get_visible_child_name() == 'headers':
            if not self._current_response.headers:
                self.emit('toast', _('No headers to copy.'))
                return
            text = '\n'.join(f'{k}: {v}' for k, v in self._current_response.headers)
            display = Gdk.Display.get_default()
            if display is not None:
                display.get_clipboard().set(text)
                self.emit('toast', _('Response headers copied to clipboard.'))
            return

        if self._current_parsed.is_binary:
            self.emit('toast', _('Cannot copy binary response to clipboard.'))
            return
        self._copy_body_mode(self._show_formatted)

    def _on_save_clicked(self):
        if self._current_response is None:
            return
        dialog = Gtk.FileDialog()
        dialog.set_title(_('Save Response Body'))
        dialog.set_initial_name(_derive_save_filename(self._current_response, self._current_parsed))

        root = self.get_root()
        window = root if isinstance(root, Gtk.Window) else None
        dialog.save(window, None, self._on_save_dialog_finish)

    def _on_save_dialog_finish(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult):
        try:
            gfile = dialog.save_finish(result)
        except GLib.Error as exc:
            if not exc.matches(Gtk.dialog_error_quark(), Gtk.DialogError.DISMISSED):
                logger.warning('Save dialog error: %s', exc.message)
                self.emit('toast', _('Could not save response: {err}').format(err=exc.message))
            return

        path = gfile.get_path()
        if not path or self._current_response is None:
            return
        try:
            if self._current_response.temp_file_path:
                shutil.copyfile(self._current_response.temp_file_path, path)
            else:
                with open(path, 'wb') as fh:
                    fh.write(self._current_response.body_bytes)
        except OSError as exc:
            logger.warning('Failed to write response file %s: %s', path, exc)
            self.emit('toast', _('Could not save file: {err}').format(err=exc))
            return

        self.emit('toast', _('Response saved.'))

    def _stop_loading_animation(self):
        if self._pulse_timer_id is not None:
            GLib.source_remove(self._pulse_timer_id)
            self._pulse_timer_id = None
        if self._elapsed_timer_id is not None:
            GLib.source_remove(self._elapsed_timer_id)
            self._elapsed_timer_id = None
        self._progress_bar.set_visible(False)

    def cleanup_temp_file(self):
        """Delete the currently displayed response's spilled temp file, if any."""
        if self._current_response is not None:
            cleanup_response_temp_file(self._current_response)

    def show_empty(self):
        """Show the initial empty state."""
        self._render_generation += 1
        self._stop_loading_animation()
        self.cleanup_temp_file()
        self._current_response = None
        self._stack.set_visible_child_name('empty')

    def show_loading(self):
        """Show the animated loading state with pulsing progress bar and live timer."""
        import time
        self._render_generation += 1
        self._stop_loading_animation()
        self.cleanup_temp_file()
        self._current_response = None
        self._loading_label.set_text(_('Sending request…'))
        self._send_started_at = time.monotonic()
        self._loading_time_label.set_text('0.0 s')
        self._progress_bar.set_visible(True)
        self._stack.set_visible_child_name('loading')

        def on_pulse():
            self._progress_bar.pulse()
            return GLib.SOURCE_CONTINUE

        def on_tick():
            elapsed = time.monotonic() - self._send_started_at
            self._loading_time_label.set_text(f'{elapsed:.1f} s')
            return GLib.SOURCE_CONTINUE

        self._pulse_timer_id = GLib.timeout_add(65, on_pulse)
        self._elapsed_timer_id = GLib.timeout_add(100, on_tick)

    def show_error_state(self, err: RequestError):
        """Display a compact inline error page with Send Again and expandable details."""
        self._render_generation += 1
        self._stop_loading_animation()
        self.cleanup_temp_file()
        self._current_response = None
        title = _(ERROR_TITLES.get(err.error_type, 'Request Failed'))
        icon_name = 'network-error-symbolic' if err.error_type in ('dns', 'connection') else 'dialog-error-symbolic'
        self._error_icon.set_from_icon_name(icon_name)
        self._error_title_label.set_text(title)
        self._error_desc_label.set_text(err.message)
        details = f'Type: {err.error_type}\n{err.details or err.message}'
        self._error_details_label.set_text(details)
        self._error_expander.set_expanded(False)
        self._stack.set_visible_child_name('error')

    def show_response(
        self,
        response: ResponseData,
        assertion_results: list[AssertionResult] | None = None,
    ):
        """Parse off the main thread and display a captured HTTP response smoothly."""
        self._render_generation += 1
        render_gen = self._render_generation
        if self._current_response is not response:
            self.cleanup_temp_file()
        self._current_response = response
        self._loading_label.set_text(_('Formatting response…'))

        def worker():
            parsed = parse_response(response)
            GLib.idle_add(self._apply_parsed_response, render_gen, response, parsed, assertion_results or [])

        threading.Thread(target=worker, daemon=True, name='reqlab-format').start()

    def _apply_parsed_response(
        self,
        render_gen: int,
        response: ResponseData,
        parsed: ParsedResponse,
        assertion_results: list[AssertionResult],
    ):
        if render_gen != self._render_generation:
            if response is not self._current_response:
                cleanup_response_temp_file(response)
            return GLib.SOURCE_REMOVE

        self._stop_loading_animation()
        self._current_response = response
        self._current_parsed = parsed

        self._update_status_badge(parsed.status_code, parsed.reason_phrase)
        self.duration_label.set_text(parsed.duration_display)
        self.size_label.set_text(parsed.size_display)

        short_ct = response.content_type.split(';', 1)[0].strip()
        self.content_type_label.set_text(short_ct)
        self.content_type_label.set_visible(bool(short_ct))

        self.format_badge.set_text(parsed.format_label)
        self.format_badge.set_visible(bool(parsed.format_label))

        img_dims = self._populate_image_preview(response, parsed)
        self._populate_csv_table(parsed)

        details_lines = [
            f'URL: {response.url}',
            f'Protocol: {response.http_version or "HTTP"}',
            f'Content-Type: {response.content_type or "—"}',
            f'Format: {parsed.format_label}',
            f'Encoding: {response.encoding or "utf-8"}',
        ]
        if parsed.line_count:
            details_lines.append(f'Lines: {parsed.line_count:,}')
        if img_dims:
            details_lines.append(f'Dimensions: {img_dims}')
        details_lines.append(f'Redirects: {response.redirect_count}')
        if response.redirect_urls:
            details_lines.append('Chain: ' + ' → '.join(response.redirect_urls))
        self._details_label.set_text('\n'.join(details_lines))

        self._updating_mode = True
        try:
            self.formatted_btn.set_sensitive(parsed.is_formatted and not parsed.is_truncated)
            if not parsed.is_formatted and self._show_formatted:
                self._show_formatted = False
                self.raw_btn.set_active(True)
            elif parsed.is_formatted and not self._show_formatted:
                self._show_formatted = True
                self.formatted_btn.set_active(True)
        finally:
            self._updating_mode = False

        if parsed.minified_warning:
            self.wrap_warn_icon.set_tooltip_text(parsed.minified_warning)
            self.wrap_warn_icon.set_visible(True)
        else:
            self.wrap_warn_icon.set_visible(False)

        if parsed.notice:
            self.notice_label.set_text(parsed.notice)
            self.notice_bar.set_tooltip_text(parsed.notice)
            self.notice_bar.set_visible(True)
        else:
            self.notice_label.set_text('')
            self.notice_bar.set_tooltip_text(None)
            self.notice_bar.set_visible(False)

        self._populate_headers(parsed.headers)
        self._populate_cookies(parsed.headers)
        self._populate_assertions(assertion_results)
        set_code_language(self.body_buffer, parsed.language_id)

        # Configure lazy virtualized JSON Tree tab
        self._json_tree_data = parsed.json_data if parsed.has_json_tree else None
        self.tree_page.set_visible(parsed.has_json_tree)
        self._json_tree_dirty = parsed.has_json_tree

        # Show Preview for raster images (keep Body for SVG & all text/binary-fallback responses)
        has_preview = self.preview_page.get_visible()
        has_table = self.table_page.get_visible()
        show_body_tab = not (parsed.is_binary and has_preview)
        self.body_page.set_visible(show_body_tab)

        if has_preview and parsed.is_binary:
            self.view_stack.set_visible_child_name('preview')
            self._body_dirty = False
            self.body_buffer.set_text('')
        elif has_table:
            self.view_stack.set_visible_child_name('table')
            self._body_dirty = True
        elif parsed.has_json_tree and parsed.is_truncated:
            # For huge >512 KB JSON responses, open straight to the full lazy Tree view!
            self.view_stack.set_visible_child_name('tree')
            self._json_tree_dirty = False
            self._rebuild_json_tree_model(self._json_tree_data)
            self._body_dirty = True
        else:
            self.view_stack.set_visible_child_name('body')
            self._body_dirty = False
            self._refresh_body_text(reset_scroll=True)
        self._stack.set_visible_child_name('response')
        return GLib.SOURCE_REMOVE
