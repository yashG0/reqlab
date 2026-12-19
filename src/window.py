# window.py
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

import logging
from gettext import gettext as _

from gi.repository import Adw, Gio, GLib, Gtk

from .core.http_client import CancellationToken, HttpClient, RequestError, ResponseData
from .core.request_builder import RequestConfig
from .views.request_view import RequestView

logger = logging.getLogger('reqlab.window')

PAGE_TITLES = {
    'requests': _('Request'),
    'collections': _('Collections'),
    'history': _('History'),
    'environments': _('Environments'),
}


@Gtk.Template(resource_path='/me/yashgaurkar/ReqLab/window.ui')
class ReqlabWindow(Adw.ApplicationWindow):
    __gtype_name__ = 'ReqlabWindow'

    split_view = Gtk.Template.Child()
    sidebar_list = Gtk.Template.Child()
    row_requests = Gtk.Template.Child()
    header_title = Gtk.Template.Child()
    content_stack = Gtk.Template.Child()
    request_container = Gtk.Template.Child()
    toast_overlay = Gtk.Template.Child()

    def __init__(self, settings=None, **kwargs):
        super().__init__(**kwargs)
        self.settings = settings
        self.http_client = HttpClient()
        self._active_cancel_token: CancellationToken | None = None
        self._active_request_id = 0

        self.request_view = RequestView()
        self.request_view.connect('send-requested', self._on_send_requested)
        self.request_view.connect('cancel-requested', self._on_cancel_requested)
        self.request_view.connect('toast', lambda _v, msg: self.show_toast(msg))
        self.request_container.set_child(self.request_view)

        self._setup_actions()
        self._restore_window_state()

        self.sidebar_list.connect('row-selected', self._on_sidebar_row_selected)
        self.sidebar_list.select_row(self.row_requests)
        self.connect('close-request', self._on_close_request)

    def _setup_actions(self):
        toggle_action = Gio.SimpleAction.new('toggle-sidebar', None)
        toggle_action.connect('activate', self._on_toggle_sidebar)
        self.add_action(toggle_action)

        app = self.get_application()
        if app is not None:
            app.set_accels_for_action('win.toggle-sidebar', ['F9'])

    def _restore_window_state(self):
        if self.settings is None:
            return
        self.settings.bind(
            'window-width',
            self,
            'default-width',
            Gio.SettingsBindFlags.DEFAULT,
        )
        self.settings.bind(
            'window-height',
            self,
            'default-height',
            Gio.SettingsBindFlags.DEFAULT,
        )
        self.settings.bind(
            'window-maximized',
            self,
            'maximized',
            Gio.SettingsBindFlags.DEFAULT,
        )
        self.split_view.set_show_sidebar(self.settings.get_boolean('sidebar-visible'))

    def _on_close_request(self, _window):
        if self.settings is not None:
            self.settings.set_boolean(
                'sidebar-visible',
                self.split_view.get_show_sidebar(),
            )
        return False

    def _on_toggle_sidebar(self, _action, _param):
        self.split_view.set_show_sidebar(not self.split_view.get_show_sidebar())

    def _on_sidebar_row_selected(self, _listbox, row):
        if row is None:
            return
        page_name = row.get_name()
        if page_name in PAGE_TITLES:
            self.content_stack.set_visible_child_name(page_name)
            self.header_title.set_title(PAGE_TITLES[page_name])
            logger.debug('Switched view to: %s', page_name)
            if self.split_view.get_collapsed():
                self.split_view.set_show_sidebar(False)

    def _on_send_requested(self, _view, config: RequestConfig):
        if self._active_cancel_token is not None:
            self._active_cancel_token.cancel()

        self._active_request_id += 1
        request_id = self._active_request_id
        token = CancellationToken()
        self._active_cancel_token = token

        self.request_view.clear_error()
        self.request_view.set_sending(True)
        self.request_view.show_loading_response()
        logger.info('Sending request #%d: %s %s', request_id, config.method, config.url)

        def on_success(response: ResponseData):
            GLib.idle_add(self._handle_request_success, request_id, response)

        def on_error(err: RequestError):
            GLib.idle_add(self._handle_request_error, request_id, err)

        self.http_client.send_in_background(
            config,
            on_success=on_success,
            on_error=on_error,
            cancel_token=token,
        )

    def _handle_request_success(self, request_id: int, response: ResponseData):
        if request_id != self._active_request_id:
            return GLib.SOURCE_REMOVE
        self._active_cancel_token = None
        self.request_view.set_sending(False)
        self.request_view.show_response(response)
        return GLib.SOURCE_REMOVE

    def _handle_request_error(self, request_id: int, err: RequestError):
        if request_id != self._active_request_id:
            return GLib.SOURCE_REMOVE
        self._active_cancel_token = None
        self.request_view.set_sending(False)
        self.request_view.show_empty_response()
        if err.error_type == 'cancelled':
            self.show_toast(_('Request cancelled.'))
        else:
            self.request_view.show_error(err.message)
        return GLib.SOURCE_REMOVE

    def _on_cancel_requested(self, _view):
        logger.info('Cancel requested')
        if self._active_cancel_token is not None:
            self._active_cancel_token.cancel()

    def show_toast(self, message):
        """Display a native Libadwaita toast notification."""
        self.toast_overlay.add_toast(Adw.Toast.new(message))
