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
import uuid

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .core.assertions import evaluate_assertions
from .core.http_client import CancellationToken, HttpClient, RequestError, ResponseData
from .core.request_builder import RequestConfig
from .core.variables import apply_auth_to_config, resolve_request_config
from .database.models import HistoryEntry, SavedRequest
from .database.repository import ReqLabRepository
from .services.export_service import export_request_to_curl, parse_curl
from .services.secret_service import SecretService
from .views.collections_view import CollectionsView
from .views.environments_view import EnvironmentsView
from .views.history_view import HistoryView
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
    env_dropdown = Gtk.Template.Child()
    content_stack = Gtk.Template.Child()
    request_container = Gtk.Template.Child()
    collections_container = Gtk.Template.Child()
    history_container = Gtk.Template.Child()
    environments_container = Gtk.Template.Child()
    toast_overlay = Gtk.Template.Child()

    def __init__(self, settings=None, **kwargs):
        super().__init__(**kwargs)
        self.settings = settings
        self.http_client = HttpClient()
        self.repository = ReqLabRepository()
        self.secrets = SecretService()
        self._active_cancel_token: CancellationToken | None = None
        self._active_request_id = 0
        self._current_saved_request: SavedRequest | None = None
        self._env_options: list[tuple[int | None, str]] = []
        self._updating_env_dropdown = False

        self.request_view = RequestView()
        self.request_view.connect('send-requested', self._on_send_requested)
        self.request_view.connect('cancel-requested', self._on_cancel_requested)
        self.request_view.connect('save-requested', self._on_save_requested)
        self.request_view.connect('toast', lambda _v, msg: self.show_toast(msg))
        self.request_container.set_child(self.request_view)

        self.collections_view = CollectionsView(self.repository)
        self.collections_view.connect('open-request', self._on_open_saved_request)
        self.collections_view.connect('toast', lambda _v, msg: self.show_toast(msg))
        self.collections_container.set_child(self.collections_view)

        self.history_view = HistoryView(self.repository)
        self.history_view.connect('open-history', self._on_open_history_entry)
        self.history_view.connect('toast', lambda _v, msg: self.show_toast(msg))
        self.history_container.set_child(self.history_view)

        self.environments_view = EnvironmentsView(self.repository)
        self.environments_view.connect('environments-changed', lambda *_: self._refresh_env_dropdown())
        self.environments_view.connect('toast', lambda _v, msg: self.show_toast(msg))
        self.environments_container.set_child(self.environments_view)

        self.env_dropdown.connect('notify::selected', self._on_env_dropdown_selected)
        self._refresh_env_dropdown()

        self._setup_actions()
        self._restore_window_state()

        self.sidebar_list.connect('row-selected', self._on_sidebar_row_selected)
        self.sidebar_list.select_row(self.row_requests)
        self.connect('close-request', self._on_close_request)

    def _setup_actions(self):
        toggle_action = Gio.SimpleAction.new('toggle-sidebar', None)
        toggle_action.connect('activate', self._on_toggle_sidebar)
        self.add_action(toggle_action)

        save_action = Gio.SimpleAction.new('save-request', None)
        save_action.connect('activate', lambda *_: self.request_view.request_save())
        self.add_action(save_action)

        save_as_action = Gio.SimpleAction.new('save-request-as', None)
        save_as_action.connect('activate', lambda *_: self._prompt_save_dialog(self.request_view.get_request_config()))
        self.add_action(save_as_action)

        send_action = Gio.SimpleAction.new('send-request', None)
        send_action.connect('activate', lambda *_: self.request_view._on_send_clicked())
        self.add_action(send_action)

        import_curl_action = Gio.SimpleAction.new('import-curl', None)
        import_curl_action.connect('activate', self._on_import_curl_action)
        self.add_action(import_curl_action)

        export_curl_action = Gio.SimpleAction.new('export-curl', None)
        export_curl_action.connect('activate', self._on_export_curl_action)
        self.add_action(export_curl_action)

        app = self.get_application()
        if app is not None:
            app.set_accels_for_action('win.toggle-sidebar', ['F9'])
            app.set_accels_for_action('win.save-request', ['<control>s'])
            app.set_accels_for_action('win.save-request-as', ['<control><shift>s'])
            app.set_accels_for_action('win.send-request', ['<control>Return'])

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

    def _refresh_env_dropdown(self):
        self._updating_env_dropdown = True
        try:
            envs = self.repository.list_environments()
            self._env_options = [(None, _('No Environment'))]
            active_idx = 0
            active_vars: dict[str, str] = {}
            for idx, env in enumerate(envs, start=1):
                self._env_options.append((env.id, env.name))
                if env.is_active:
                    active_idx = idx
                    active_vars = env.variables

            self.env_dropdown.set_model(
                Gtk.StringList.new([label for _, label in self._env_options])
            )
            self.env_dropdown.set_selected(active_idx)
            self.request_view.set_environment_variables(active_vars)
        finally:
            self._updating_env_dropdown = False

    def _on_env_dropdown_selected(self, dropdown: Gtk.DropDown, _pspec):
        if self._updating_env_dropdown:
            return
        idx = dropdown.get_selected()
        if 0 <= idx < len(self._env_options):
            env_id = self._env_options[idx][0]
            self.repository.set_active_environment(env_id)
            active_env = self.repository.get_active_environment()
            self.request_view.set_environment_variables(
                {} if active_env is None else active_env.variables
            )
            self.environments_view.refresh()

    def _on_close_request(self, _window):
        if self.settings is not None:
            self.settings.set_boolean(
                'sidebar-visible',
                self.split_view.get_show_sidebar(),
            )
        self.repository.close()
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
            if page_name == 'requests' and self._current_saved_request is not None:
                self.header_title.set_subtitle(self._current_saved_request.name)
            else:
                self.header_title.set_subtitle('')
            logger.debug('Switched view to: %s', page_name)
            if page_name == 'collections':
                self.collections_view.refresh()
            elif page_name == 'history':
                self.history_view.refresh()
            elif page_name == 'environments':
                self.environments_view.refresh()
            if self.split_view.get_collapsed():
                self.split_view.set_show_sidebar(False)

    def _resolve_for_send(self, config: RequestConfig) -> tuple[RequestConfig, dict]:
        active_env = self.repository.get_active_environment()
        variables = {} if active_env is None else active_env.variables

        resolved = resolve_request_config(config, variables)
        auth_with_secrets = self.request_view.get_auth_config(include_secrets=True)
        resolved = apply_auth_to_config(
            resolved,
            auth_with_secrets,
            secret_lookup=self.secrets.get_secret,
        )
        non_secret_auth = self.request_view.get_auth_config(include_secrets=False)
        return resolved, non_secret_auth

    def _on_send_requested(self, _view, config: RequestConfig):
        if self._active_cancel_token is not None:
            self._active_cancel_token.cancel()

        self._active_request_id += 1
        request_id = self._active_request_id
        token = CancellationToken()
        self._active_cancel_token = token

        send_config, non_secret_auth = self._resolve_for_send(config)

        self.request_view.clear_error()
        self.request_view.set_sending(True)
        self.request_view.show_loading_response()
        logger.info('Sending request #%d: %s %s', request_id, send_config.method, send_config.url)

        def on_success(response: ResponseData):
            GLib.idle_add(self._handle_request_success, request_id, config, non_secret_auth, response)

        def on_error(err: RequestError):
            GLib.idle_add(self._handle_request_error, request_id, config, non_secret_auth, err)

        self.http_client.send_in_background(
            send_config,
            on_success=on_success,
            on_error=on_error,
            cancel_token=token,
        )

    def _handle_request_success(
        self,
        request_id: int,
        config: RequestConfig,
        non_secret_auth: dict,
        response: ResponseData,
    ):
        if request_id != self._active_request_id:
            return GLib.SOURCE_REMOVE
        self._active_cancel_token = None
        self.request_view.set_sending(False)
        rules = self.request_view.get_assertion_rules()
        results = evaluate_assertions(response, rules) if rules else []
        self.request_view.show_response(response, assertion_results=results)
        self.repository.record_history(
            config,
            status_code=response.status_code,
            elapsed_ms=response.elapsed_ms,
            size_bytes=response.size_bytes,
            auth_config=non_secret_auth,
        )
        self.history_view.refresh()
        return GLib.SOURCE_REMOVE

    def _handle_request_error(
        self,
        request_id: int,
        config: RequestConfig,
        non_secret_auth: dict,
        err: RequestError,
    ):
        if request_id != self._active_request_id:
            return GLib.SOURCE_REMOVE
        self._active_cancel_token = None
        self.request_view.set_sending(False)
        self.request_view.show_empty_response()
        if err.error_type == 'cancelled':
            self.show_toast(_('Request cancelled.'))
        else:
            self.request_view.show_error(err.message)
            self.repository.record_history(
                config,
                error_message=err.message,
                auth_config=non_secret_auth,
            )
            self.history_view.refresh()
        return GLib.SOURCE_REMOVE

    def _on_cancel_requested(self, _view):
        logger.info('Cancel requested')
        if self._active_cancel_token is not None:
            self._active_cancel_token.cancel()

    def _extract_transient_secret(self, auth_with_secrets: dict) -> str:
        auth_type = auth_with_secrets.get('type', 'none')
        if auth_type == 'bearer':
            return str(auth_with_secrets.get('_token', ''))
        if auth_type == 'basic':
            return str(auth_with_secrets.get('_password', ''))
        if auth_type == 'api_key':
            return str(auth_with_secrets.get('_api_key', ''))
        return ''

    def _build_safe_auth_for_save(self, name: str, existing_ref: str | None = None) -> dict:
        auth_full = self.request_view.get_auth_config(include_secrets=True)
        auth_safe = self.request_view.get_auth_config(include_secrets=False)
        secret_value = self._extract_transient_secret(auth_full)
        if secret_value:
            ref_key = existing_ref or f'request:{uuid.uuid4().hex}'
            if self.secrets.store_secret(ref_key, secret_value, label=f'ReqLab: {name}'):
                auth_safe['secret_ref'] = ref_key
            else:
                self.show_toast(_('Secret Service unavailable — credential was not persisted.'))
        elif existing_ref:
            self.secrets.delete_secret(existing_ref)
        return auth_safe

    def _on_save_requested(self, _view, config: RequestConfig):
        if self._current_saved_request is not None and self._current_saved_request.id is not None:
            current = self._current_saved_request
            existing_ref = current.auth_config.get('secret_ref')
            auth_safe = self._build_safe_auth_for_save(current.name, existing_ref=existing_ref)
            updated = SavedRequest(
                id=current.id,
                collection_id=current.collection_id,
                name=current.name,
                method=config.method,
                url=config.url,
                params=config.params,
                headers=config.headers,
                body_mode=config.body_mode,
                body=config.body,
                auth_config=auth_safe,
                created_at=current.created_at,
            )
            self._current_saved_request = self.repository.save_request(updated)
            self.header_title.set_subtitle(self._current_saved_request.name)
            self.collections_view.refresh()
            self.show_toast(_('Updated "{name}".').format(name=current.name))
            return

        self._prompt_save_dialog(config)

    def _prompt_save_dialog(self, config: RequestConfig):
        dialog = Adw.AlertDialog(heading=_('Save Request'))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)

        name_entry = Gtk.Entry()
        default_name = f'{config.method} {config.url}'.strip() if config.url else _('Untitled Request')
        name_entry.set_placeholder_text(_('Request name'))
        name_entry.set_text(default_name)
        name_entry.set_activates_default(True)
        box.append(name_entry)

        collections = self.repository.list_collections()
        collection_options: list[tuple[int | None, str]] = [(None, _('Unsorted'))]
        for col in collections:
            collection_options.append((col.id, col.name))

        col_dropdown = Gtk.DropDown(
            model=Gtk.StringList.new([label for _, label in collection_options])
        )
        col_dropdown.set_selected(0)
        box.append(col_dropdown)

        dialog.set_extra_child(box)
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('save', _('Save'))
        dialog.set_response_appearance('save', Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response('save')
        dialog.set_close_response('cancel')

        def on_response(_dlg, response):
            if response != 'save':
                return
            name = name_entry.get_text().strip() or default_name
            selected_idx = col_dropdown.get_selected()
            collection_id = (
                collection_options[selected_idx][0]
                if 0 <= selected_idx < len(collection_options)
                else None
            )

            auth_safe = self._build_safe_auth_for_save(name, existing_ref=None)
            saved = SavedRequest(
                id=None,
                collection_id=collection_id,
                name=name,
                method=config.method,
                url=config.url,
                params=config.params,
                headers=config.headers,
                body_mode=config.body_mode,
                body=config.body,
                auth_config=auth_safe,
            )
            self._current_saved_request = self.repository.save_request(saved)
            self.header_title.set_subtitle(self._current_saved_request.name)
            self.collections_view.refresh()
            self.show_toast(_('Saved "{name}".').format(name=name))

        dialog.connect('response', on_response)
        dialog.present(self)

    def _on_open_saved_request(self, _view, saved: SavedRequest):
        self._current_saved_request = saved
        self.request_view.load_request_config(saved.to_request_config())
        secret_value = None
        secret_ref = saved.auth_config.get('secret_ref')
        if secret_ref:
            secret_value = self.secrets.get_secret(str(secret_ref))
        self.request_view.load_auth_config(saved.auth_config, secret_value=secret_value)
        self.sidebar_list.select_row(self.row_requests)
        self.header_title.set_subtitle(saved.name)
        self.show_toast(_('Opened "{name}".').format(name=saved.name))

    def _on_open_history_entry(self, _view, entry: HistoryEntry):
        self._current_saved_request = None
        self.header_title.set_subtitle('')
        self.request_view.load_request_config(entry.to_request_config())
        self.request_view.load_auth_config(entry.auth_config, secret_value=None)
        self.sidebar_list.select_row(self.row_requests)

    def _on_import_curl_action(self, _action, _param):
        dialog = Adw.AlertDialog(
            heading=_('Import cURL Command'),
            body=_('Paste a cURL command to populate the request builder.'),
        )
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_min_content_height(100)
        scrolled.add_css_class('card')

        text_view = Gtk.TextView()
        text_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        text_view.set_top_margin(6)
        text_view.set_bottom_margin(6)
        text_view.set_left_margin(6)
        text_view.set_right_margin(6)
        text_view.add_css_class('body-editor')
        buf = text_view.get_buffer()
        scrolled.set_child(text_view)

        dialog.set_extra_child(scrolled)
        dialog.add_response('cancel', _('Cancel'))
        dialog.add_response('import', _('Import'))
        dialog.set_response_appearance('import', Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response('import')
        dialog.set_close_response('cancel')

        def on_response(_dlg, response):
            if response != 'import':
                return
            raw = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
            try:
                config = parse_curl(raw)
            except ValueError as exc:
                self.show_toast(_('Import failed: {err}').format(err=exc))
                return
            self._current_saved_request = None
            self.header_title.set_subtitle('')
            self.request_view.load_request_config(config)
            self.sidebar_list.select_row(self.row_requests)
            self.show_toast(_('Imported {method} request from cURL.').format(method=config.method))

        dialog.connect('response', on_response)
        dialog.present(self)

    def _on_export_curl_action(self, _action, _param):
        config = self.request_view.get_request_config()
        if not config.url.strip():
            self.show_toast(_('Enter a URL before copying as cURL.'))
            return
        cmd = export_request_to_curl(config)
        display = Gdk.Display.get_default()
        if display is not None:
            display.get_clipboard().set(cmd)
            self.show_toast(_('cURL command copied to clipboard.'))

    def show_toast(self, message):
        """Display a native Libadwaita toast notification."""
        self.toast_overlay.add_toast(Adw.Toast.new(message))
