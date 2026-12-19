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

"""HTTP response inspection view."""

import logging
from gettext import gettext as _

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk

from ..core.assertions import AssertionResult
from ..core.http_client import ResponseData
from ..core.response_parser import ParsedResponse, parse_response

logger = logging.getLogger('reqlab.response_view')

STATUS_CSS_CLASSES = ('status-ok', 'status-redirect', 'status-client-err', 'status-server-err')


class ResponseView(Gtk.Box):
    """Displays HTTP response status, timing, size, headers, and formatted/raw body."""

    __gsignals__ = {
        'toast': (GObject.SignalFlags.RUN_FIRST, None, (str,)),
    }

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._current_response: ResponseData | None = None
        self._current_parsed: ParsedResponse | None = None
        self._show_formatted = True

        self._stack = Gtk.Stack()
        self._stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self._stack.set_vexpand(True)
        self.append(self._stack)

        self._build_empty_page()
        self._build_loading_page()
        self._build_response_page()

        self.show_empty()

    def _build_empty_page(self):
        page = Adw.StatusPage()
        page.set_icon_name('network-transmit-receive-symbolic')
        page.set_title(_('Ready to Send'))
        page.set_description(_('Configure your request above and click Send.'))
        self._stack.add_named(page, 'empty')

    def _build_loading_page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_valign(Gtk.Align.CENTER)
        box.set_halign(Gtk.Align.CENTER)
        box.set_margin_top(24)
        box.set_margin_bottom(24)

        spinner = Gtk.Spinner()
        spinner.set_size_request(32, 32)
        spinner.start()
        box.append(spinner)

        label = Gtk.Label(label=_('Sending request…'))
        label.add_css_class('title-4')
        label.add_css_class('dim-label')
        box.append(label)

        self._stack.add_named(box, 'loading')

    def _build_response_page(self):
        container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)

        # Status bar
        status_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        status_bar.set_margin_top(8)
        status_bar.set_margin_bottom(8)
        status_bar.set_margin_start(12)
        status_bar.set_margin_end(12)

        self.status_label = Gtk.Label()
        self.status_label.add_css_class('status-badge')
        self.status_label.set_selectable(True)
        status_bar.append(self.status_label)

        self.duration_label = Gtk.Label()
        self.duration_label.add_css_class('dim-label')
        status_bar.append(self.duration_label)

        self.size_label = Gtk.Label()
        self.size_label.add_css_class('dim-label')
        status_bar.append(self.size_label)

        self.assertions_badge = Gtk.Label()
        self.assertions_badge.add_css_class('status-badge')
        self.assertions_badge.set_visible(False)
        status_bar.append(self.assertions_badge)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        status_bar.append(spacer)

        self.copy_button = Gtk.Button()
        self.copy_button.set_icon_name('edit-copy-symbolic')
        self.copy_button.add_css_class('flat')
        self.copy_button.set_tooltip_text(_('Copy response body'))
        self.copy_button.connect('clicked', lambda *_: self._on_copy_clicked())
        status_bar.append(self.copy_button)

        self.save_button = Gtk.Button()
        self.save_button.set_icon_name('document-save-symbolic')
        self.save_button.add_css_class('flat')
        self.save_button.set_tooltip_text(_('Save response body to file'))
        self.save_button.connect('clicked', lambda *_: self._on_save_clicked())
        status_bar.append(self.save_button)

        container.append(status_bar)

        self.notice_banner = Adw.Banner()
        self.notice_banner.set_revealed(False)
        container.append(self.notice_banner)

        # Tabs: Body / Headers
        self.view_stack = Adw.ViewStack()

        body_tab = self._build_body_tab()
        body_page = self.view_stack.add_titled(body_tab, 'body', _('Body'))
        body_page.set_icon_name('text-x-generic-symbolic')

        headers_tab = self._build_headers_tab()
        self.headers_page = self.view_stack.add_titled(headers_tab, 'headers', _('Headers'))
        self.headers_page.set_icon_name('document-properties-symbolic')

        assertions_tab = self._build_assertions_tab()
        self.assertions_page = self.view_stack.add_titled(assertions_tab, 'assertions', _('Assertions'))
        self.assertions_page.set_icon_name('emblem-ok-symbolic')

        switcher = Adw.ViewSwitcher()
        switcher.set_stack(self.view_stack)
        switcher.set_policy(Adw.ViewSwitcherPolicy.WIDE)
        switcher.set_halign(Gtk.Align.START)
        switcher.set_margin_start(12)
        switcher.set_margin_top(4)
        switcher.set_margin_bottom(4)

        container.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        container.append(switcher)
        container.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        container.append(self.view_stack)

        self._stack.add_named(container, 'response')

    def _build_body_tab(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_margin_top(8)
        box.set_margin_bottom(8)
        box.set_margin_start(12)
        box.set_margin_end(12)

        mode_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        mode_bar.add_css_class('linked')
        mode_bar.set_halign(Gtk.Align.START)

        self.formatted_btn = Gtk.ToggleButton(label=_('Formatted'))
        self.formatted_btn.set_active(True)
        self.formatted_btn.connect('toggled', self._on_view_mode_toggled)
        mode_bar.append(self.formatted_btn)

        self.raw_btn = Gtk.ToggleButton(label=_('Raw'))
        self.raw_btn.set_group(self.formatted_btn)
        mode_bar.append(self.raw_btn)

        box.append(mode_bar)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_vexpand(True)
        scrolled.add_css_class('card')

        self.body_view = Gtk.TextView()
        self.body_view.set_editable(False)
        self.body_view.set_cursor_visible(True)
        self.body_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.body_view.set_top_margin(8)
        self.body_view.set_bottom_margin(8)
        self.body_view.set_left_margin(8)
        self.body_view.set_right_margin(8)
        self.body_view.add_css_class('body-editor')
        self.body_buffer = self.body_view.get_buffer()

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
        self.headers_list.set_margin_top(12)
        self.headers_list.set_margin_bottom(12)
        self.headers_list.set_margin_start(12)
        self.headers_list.set_margin_end(12)

        placeholder = Gtk.Label(label=_('No response headers.'))
        placeholder.add_css_class('dim-label')
        placeholder.set_margin_top(24)
        placeholder.set_margin_bottom(24)
        self.headers_list.set_placeholder(placeholder)

        scrolled.set_child(self.headers_list)
        return scrolled

    def _build_assertions_tab(self) -> Gtk.Widget:
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scrolled.set_vexpand(True)

        self.assertions_list = Gtk.ListBox()
        self.assertions_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self.assertions_list.add_css_class('boxed-list')
        self.assertions_list.set_margin_top(12)
        self.assertions_list.set_margin_bottom(12)
        self.assertions_list.set_margin_start(12)
        self.assertions_list.set_margin_end(12)

        placeholder = Gtk.Label(label=_('No assertions configured.'))
        placeholder.add_css_class('dim-label')
        placeholder.set_margin_top(24)
        placeholder.set_margin_bottom(24)
        self.assertions_list.set_placeholder(placeholder)

        scrolled.set_child(self.assertions_list)
        return scrolled

    def _populate_assertions(self, results: list[AssertionResult]):
        while (child := self.assertions_list.get_first_child()) is not None:
            self.assertions_list.remove(child)

        for css in ('status-ok', 'status-server-err'):
            self.assertions_badge.remove_css_class(css)

        if not results:
            self.assertions_badge.set_visible(False)
            return

        passed_count = sum(1 for r in results if r.passed)
        total_count = len(results)
        all_passed = passed_count == total_count
        self.assertions_badge.set_text(
            _('{passed}/{total} passed').format(passed=passed_count, total=total_count)
        )
        self.assertions_badge.add_css_class('status-ok' if all_passed else 'status-server-err')
        self.assertions_badge.set_visible(True)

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
        self._show_formatted = button.get_active()
        self._refresh_body_text()

    def _refresh_body_text(self):
        if self._current_parsed is None:
            self.body_buffer.set_text('')
            return
        if self._current_parsed.is_binary:
            self.body_buffer.set_text('')
            return
        text = (
            self._current_parsed.formatted_body
            if self._show_formatted
            else self._current_parsed.raw_body
        )
        self.body_buffer.set_text(text)

    def _update_status_badge(self, status_code: int, reason_phrase: str):
        for css in STATUS_CSS_CLASSES:
            self.status_label.remove_css_class(css)

        if 200 <= status_code < 300:
            self.status_label.add_css_class('status-ok')
        elif 300 <= status_code < 400:
            self.status_label.add_css_class('status-redirect')
        elif 400 <= status_code < 500:
            self.status_label.add_css_class('status-client-err')
        else:
            self.status_label.add_css_class('status-server-err')

        text = f'{status_code} {reason_phrase}'.strip()
        self.status_label.set_text(text)

    def _populate_headers(self, headers: list[tuple[str, str]]):
        while (child := self.headers_list.get_first_child()) is not None:
            self.headers_list.remove(child)

        for key, value in headers:
            row = Adw.ActionRow(title=GLib.markup_escape_text(key))
            row.set_subtitle(GLib.markup_escape_text(value))
            row.set_subtitle_selectable(True)
            row.add_css_class('property')
            self.headers_list.append(row)

    def _on_copy_clicked(self):
        if self._current_response is None or self._current_parsed is None:
            return
        if self._current_parsed.is_binary:
            self.emit('toast', _('Cannot copy binary response to clipboard.'))
            return
        text = (
            self._current_parsed.formatted_body
            if self._show_formatted and self._current_parsed.is_json and not self._current_parsed.is_truncated
            else self._current_response.body_text
        )
        display = Gdk.Display.get_default()
        if display is not None:
            display.get_clipboard().set(text)
            self.emit('toast', _('Response copied to clipboard.'))

    def _on_save_clicked(self):
        if self._current_response is None:
            return
        dialog = Gtk.FileDialog()
        dialog.set_title(_('Save Response Body'))
        ext = 'json' if (self._current_parsed and self._current_parsed.is_json) else 'txt'
        if self._current_parsed and self._current_parsed.is_binary:
            ext = 'bin'
        dialog.set_initial_name(f'response.{ext}')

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
            with open(path, 'wb') as fh:
                fh.write(self._current_response.body_bytes)
        except OSError as exc:
            logger.warning('Failed to write response file %s: %s', path, exc)
            self.emit('toast', _('Could not save file: {err}').format(err=exc))
            return

        self.emit('toast', _('Response saved.'))

    def show_empty(self):
        """Show the initial empty state."""
        self._stack.set_visible_child_name('empty')

    def show_loading(self):
        """Show the loading state while a request is in flight."""
        self._stack.set_visible_child_name('loading')

    def show_response(
        self,
        response: ResponseData,
        assertion_results: list[AssertionResult] | None = None,
    ):
        """Parse and display a captured HTTP response and optional assertion results."""
        self._current_response = response
        self._current_parsed = parse_response(response)

        self._update_status_badge(
            self._current_parsed.status_code,
            self._current_parsed.reason_phrase,
        )
        self.duration_label.set_text(self._current_parsed.duration_display)
        self.size_label.set_text(self._current_parsed.size_display)

        if self._current_parsed.notice:
            self.notice_banner.set_title(self._current_parsed.notice)
            self.notice_banner.set_revealed(True)
        else:
            self.notice_banner.set_revealed(False)

        self._populate_headers(self._current_parsed.headers)
        self._populate_assertions(assertion_results or [])
        self._refresh_body_text()
        self._stack.set_visible_child_name('response')
