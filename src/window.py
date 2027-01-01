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
from urllib.parse import urlsplit
import uuid

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .core.assertions import evaluate_assertions
from .core.chaining import extract_variables
from .core.http_client import CancellationToken, HttpClient, RequestError, ResponseData, cleanup_response_temp_file
from .core.request_builder import RequestConfig
from .core.variables import apply_auth_to_config, resolve_request_config
from .database.models import HistoryEntry, SavedRequest
from .database.repository import ReqLabRepository
from .services.export_service import export_request_to_curl, parse_curl
from .services.secret_service import SecretService
from .views.collections_view import CollectionsView
from .views.environments_view import (
    EnvironmentsView,
    SECRET_PREFIX,
    is_secret_marker,
    resolve_environment_variables,
)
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
    request_tab_view = Gtk.Template.Child()
    collections_container = Gtk.Template.Child()
    history_container = Gtk.Template.Child()
    environments_container = Gtk.Template.Child()
    toast_overlay = Gtk.Template.Child()

    def __init__(self, settings=None, **kwargs):
        super().__init__(**kwargs)
        self.settings = settings
        store_cookies = (
            self.settings.get_boolean('store-cookies')
            if self.settings is not None
            else True
        )
        self.http_client = HttpClient(store_cookies=store_cookies)
        self.repository = ReqLabRepository()
        self.secrets = SecretService()
        try:
            self.repository.migrate_plaintext_secrets(secrets=self.secrets)
        except Exception as exc:
            logger.warning('Secret migration skipped: %s', exc)
        self._tab_state: dict[Adw.TabPage, dict] = {}
        self._closed_tabs: list[dict] = []
        self._active_env_vars: dict[str, str] = {}
        self._env_options: list[tuple[int | None, str]] = []
        self._updating_env_dropdown = False

        self.request_tab_view.connect('notify::selected-page', self._on_selected_tab_changed)
        self.request_tab_view.connect('close-page', self._on_close_tab_page)
        self.request_tab_view.connect('setup-menu', self._on_tab_setup_menu)

        self.collections_view = None
        self.history_view = None
        self.environments_view = None

        self.env_dropdown.connect('notify::selected', self._on_env_dropdown_selected)
        self._refresh_env_dropdown()

        # Open the initial blank request tab
        self._create_request_tab()

        self._setup_actions()
        self._restore_window_state()

        self.sidebar_list.connect('row-selected', self._on_sidebar_row_selected)
        self.sidebar_list.select_row(self.row_requests)
        self.connect('close-request', self._on_close_request)

    def _ensure_collections_view(self):
        if self.collections_view is None:
            self.collections_view = CollectionsView(self.repository)
            self.collections_view.connect('open-request', self._on_open_saved_request)
            self.collections_view.connect('toast', lambda _v, msg: self.show_toast(msg))
            self.collections_container.set_child(self.collections_view)
        return self.collections_view

    def _ensure_history_view(self):
        if self.history_view is None:
            self.history_view = HistoryView(self.repository)
            self.history_view.connect('open-history', self._on_open_history_entry)
            self.history_view.connect('save-history-to-collection', self._on_save_history_to_collection)
            self.history_view.connect('go-to-request', lambda *_: self.sidebar_list.select_row(self.row_requests))
            self.history_view.connect('toast', lambda _v, msg: self.show_toast(msg))
            self.history_view.connect('toast-undo', self._on_toast_undo)
            self.history_container.set_child(self.history_view)
        return self.history_view

    def _ensure_environments_view(self):
        if self.environments_view is None:
            self.environments_view = EnvironmentsView(self.repository, secrets=self.secrets)
            self.environments_view.connect('environments-changed', lambda *_: self._refresh_env_dropdown())
            self.environments_view.connect('toast', lambda _v, msg: self.show_toast(msg))
            self.environments_container.set_child(self.environments_view)
        return self.environments_view

    def _setup_actions(self):
        toggle_action = Gio.SimpleAction.new('toggle-sidebar', None)
        toggle_action.connect('activate', self._on_toggle_sidebar)
        self.add_action(toggle_action)

        new_tab_action = Gio.SimpleAction.new('new-tab', None)
        new_tab_action.connect('activate', self._on_new_tab_action)
        self.add_action(new_tab_action)

        close_tab_action = Gio.SimpleAction.new('close-tab', None)
        close_tab_action.connect('activate', self._on_close_tab_action)
        self.add_action(close_tab_action)

        save_action = Gio.SimpleAction.new('save-request', None)
        save_action.connect('activate', self._on_save_action)
        self.add_action(save_action)

        save_as_action = Gio.SimpleAction.new('save-request-as', None)
        save_as_action.connect('activate', self._on_save_as_action)
        self.add_action(save_as_action)

        send_action = Gio.SimpleAction.new('send-request', None)
        send_action.connect('activate', self._on_send_action)
        self.add_action(send_action)

        focus_url_action = Gio.SimpleAction.new('focus-url', None)
        focus_url_action.connect('activate', self._on_focus_url_action)
        self.add_action(focus_url_action)

        find_action = Gio.SimpleAction.new('find-response', None)
        find_action.connect('activate', self._on_find_response_action)
        self.add_action(find_action)

        dup_tab_action = Gio.SimpleAction.new('duplicate-tab', None)
        dup_tab_action.connect('activate', self._on_duplicate_tab_action)
        self.add_action(dup_tab_action)

        close_others_action = Gio.SimpleAction.new('close-other-tabs', None)
        close_others_action.connect('activate', self._on_close_other_tabs_action)
        self.add_action(close_others_action)

        close_right_action = Gio.SimpleAction.new('close-tabs-right', None)
        close_right_action.connect('activate', self._on_close_tabs_right_action)
        self.add_action(close_right_action)

        close_all_action = Gio.SimpleAction.new('close-all-tabs', None)
        close_all_action.connect('activate', self._on_close_all_tabs_action)
        self.add_action(close_all_action)

        reopen_tab_action = Gio.SimpleAction.new('reopen-tab', None)
        reopen_tab_action.connect('activate', self._on_reopen_tab_action)
        self.add_action(reopen_tab_action)

        next_tab_action = Gio.SimpleAction.new('next-tab', None)
        next_tab_action.connect('activate', lambda *_: self._cycle_tab(1))
        self.add_action(next_tab_action)

        prev_tab_action = Gio.SimpleAction.new('prev-tab', None)
        prev_tab_action.connect('activate', lambda *_: self._cycle_tab(-1))
        self.add_action(prev_tab_action)

        for idx in range(1, 10):
            act = Gio.SimpleAction.new(f'select-tab-{idx}', None)
            act.connect('activate', lambda *_a, i=idx: self._select_tab_index(i - 1))
            self.add_action(act)

        import_curl_action = Gio.SimpleAction.new('import-curl', None)
        import_curl_action.connect('activate', self._on_import_curl_action)
        self.add_action(import_curl_action)

        export_curl_action = Gio.SimpleAction.new('export-curl', None)
        export_curl_action.connect('activate', self._on_export_curl_action)
        self.add_action(export_curl_action)

        clear_cookies_action = Gio.SimpleAction.new('clear-cookies', None)
        clear_cookies_action.connect('activate', lambda *_: self.clear_cookies())
        self.add_action(clear_cookies_action)

        app = self.get_application()
        if app is not None:
            app.set_accels_for_action('win.toggle-sidebar', ['F9'])
            app.set_accels_for_action('win.new-tab', ['<control>t'])
            app.set_accels_for_action('win.close-tab', ['<control>w'])
            app.set_accels_for_action('win.reopen-tab', ['<control><shift>t'])
            app.set_accels_for_action('win.next-tab', ['<control>Tab'])
            app.set_accels_for_action('win.prev-tab', ['<control><shift>Tab'])
            for idx in range(1, 10):
                app.set_accels_for_action(f'win.select-tab-{idx}', [f'<control>{idx}'])
            app.set_accels_for_action('win.save-request', ['<control>s'])
            app.set_accels_for_action('win.save-request-as', ['<control><shift>s'])
            app.set_accels_for_action('win.send-request', ['<control>Return', '<control>KP_Enter'])
            app.set_accels_for_action('win.focus-url', ['<control>l'])
            app.set_accels_for_action('win.find-response', ['<control>f'])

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

    # --- Tab management ---

    @staticmethod
    def _format_tab_title(method: str, url: str) -> str:
        cleaned = url.strip()
        if not cleaned:
            return _('New Request')
        parts = urlsplit(cleaned)
        path = parts.path or '/'
        short = f'{method} {path}'
        return short if len(short) <= 28 else f'{short[:27]}…'

    def _refresh_tab_label(self, page: Adw.TabPage):
        state = self._tab_state.get(page)
        view = page.get_child()
        if state is None or not isinstance(view, RequestView):
            return
        saved = state.get('saved_request')
        cfg = view.get_request_config()
        if saved is not None:
            base_title = saved.name
        else:
            base_title = self._format_tab_title(cfg.method, cfg.url)
        prefix = '• ' if state.get('dirty') else ''
        page.set_title(f'{prefix}{base_title}')
        page.set_tooltip(cfg.url or _('New Request'))

    def _create_request_tab(
        self,
        title: str | None = None,
        config: RequestConfig | None = None,
        saved: SavedRequest | None = None,
        auth_config: dict | None = None,
        secret_value: str | None = None,
    ) -> tuple[Adw.TabPage, RequestView]:
        view = RequestView()
        if self.settings is not None:
            view.set_saved_paned_position(self.settings.get_int('paned-position'))
        view.set_environment_variables(self._active_env_vars)
        if config is not None:
            view.load_request_config(config)
        if auth_config is not None:
            view.load_auth_config(auth_config, secret_value=secret_value)

        page = self.request_tab_view.append(view)
        self._tab_state[page] = {
            'saved_request': saved,
            'cancel_token': None,
            'request_id': 0,
            'dirty': False,
        }

        if title:
            page.set_title(title)
            if config is not None and config.url:
                page.set_tooltip(config.url)
        else:
            self._refresh_tab_label(page)

        view.connect('send-requested', lambda v, cfg, p=page: self._on_send_requested(p, v, cfg))
        view.connect('cancel-requested', lambda _v, p=page: self._on_cancel_requested(p))
        view.connect('save-requested', lambda v, cfg, p=page: self._on_save_requested(p, v, cfg))
        view.connect('dirty-changed', lambda _v, p=page: self._on_tab_dirty_changed(p))
        view.connect('paned-position-changed', self._on_paned_position_changed)
        view.connect('toast', lambda _v, msg: self.show_toast(msg))

        self.request_tab_view.set_selected_page(page)
        self._update_header_subtitle()
        return page, view

    def _on_tab_dirty_changed(self, page: Adw.TabPage):
        state = self._tab_state.get(page)
        if state is None:
            return
        state['dirty'] = True
        self._refresh_tab_label(page)
        if page == self.request_tab_view.get_selected_page():
            self._update_header_subtitle()

    def _on_tab_setup_menu(self, _tab_view: Adw.TabView, page: Adw.TabPage | None):
        if page is not None:
            self.request_tab_view.set_selected_page(page)
        n = self.request_tab_view.get_n_pages()
        current = self.request_tab_view.get_selected_page()
        pos = self.request_tab_view.get_page_position(current) if current is not None else 0

        self.lookup_action('close-other-tabs').set_enabled(n > 1)
        self.lookup_action('close-tabs-right').set_enabled(pos < n - 1)
        self.lookup_action('reopen-tab').set_enabled(bool(self._closed_tabs))

        menu = Gio.Menu()
        menu.append(_('Duplicate Tab'), 'win.duplicate-tab')
        menu.append(_('Reopen Closed Tab'), 'win.reopen-tab')
        section = Gio.Menu()
        section.append(_('Close Tab'), 'win.close-tab')
        section.append(_('Close Other Tabs'), 'win.close-other-tabs')
        section.append(_('Close Tabs to the Right'), 'win.close-tabs-right')
        section.append(_('Close All Tabs'), 'win.close-all-tabs')
        menu.append_section(None, section)
        self.request_tab_view.set_menu_model(menu)

    def _on_focus_url_action(self, _action, _param):
        self.sidebar_list.select_row(self.row_requests)
        _page, view = self._get_active_tab()
        if view is not None:
            view.focus_url()

    def _on_find_response_action(self, _action, _param):
        row = self.sidebar_list.get_selected_row()
        page_name = row.get_name() if row is not None else 'requests'
        if page_name == 'collections':
            self.collections_view.toggle_search()
            return
        if page_name == 'history':
            self.history_view.toggle_search()
            return
        _page, view = self._get_active_tab()
        if view is not None:
            view.toggle_response_search()

    def _on_duplicate_tab_action(self, _action, _param):
        page, view = self._get_active_tab()
        if page is None or view is None:
            return
        cfg = view.get_request_config()
        auth_cfg = view.get_auth_config(include_secrets=True)
        self._create_request_tab(config=cfg, auth_config=auth_cfg)

    def _on_close_other_tabs_action(self, _action, _param):
        current = self.request_tab_view.get_selected_page()
        if current is None:
            return
        to_close = [
            self.request_tab_view.get_nth_page(i)
            for i in range(self.request_tab_view.get_n_pages())
            if self.request_tab_view.get_nth_page(i) != current
        ]
        for page in to_close:
            self.request_tab_view.close_page(page)

    def _get_active_tab(self) -> tuple[Adw.TabPage | None, RequestView | None]:
        page = self.request_tab_view.get_selected_page()
        if page is None:
            return None, None
        child = page.get_child()
        return page, child if isinstance(child, RequestView) else None

    def _on_new_tab_action(self, _action, _param):
        self._create_request_tab()
        self.sidebar_list.select_row(self.row_requests)

    def _on_close_tab_action(self, _action, _param):
        page = self.request_tab_view.get_selected_page()
        if page is not None:
            self.request_tab_view.close_page(page)

    def _on_close_tab_page(self, _tab_view: Adw.TabView, page: Adw.TabPage) -> bool:
        state = self._tab_state.pop(page, None)
        view = page.get_child()
        if state is not None:
            if state.get('cancel_token') is not None:
                state['cancel_token'].cancel()
            if isinstance(view, RequestView):
                view.cleanup_response()
                cfg = view.get_request_config()
                if cfg.url.strip() or cfg.body.strip() or state.get('saved_request') is not None:
                    self._closed_tabs.append({
                        'config': cfg,
                        'saved': state.get('saved_request'),
                        'auth_config': view.get_auth_config(include_secrets=True),
                    })
                    if len(self._closed_tabs) > 20:
                        self._closed_tabs.pop(0)
        self.request_tab_view.close_page_finish(page, True)
        if self.request_tab_view.get_n_pages() == 0:
            self._create_request_tab()
        return True

    def _cycle_tab(self, delta: int):
        n = self.request_tab_view.get_n_pages()
        if n <= 1:
            return
        current = self.request_tab_view.get_selected_page()
        idx = self.request_tab_view.get_page_position(current) if current is not None else 0
        target = self.request_tab_view.get_nth_page((idx + delta) % n)
        self.request_tab_view.set_selected_page(target)

    def _select_tab_index(self, index: int):
        n = self.request_tab_view.get_n_pages()
        if 0 <= index < n:
            self.request_tab_view.set_selected_page(self.request_tab_view.get_nth_page(index))
            self.sidebar_list.select_row(self.row_requests)

    def _on_reopen_tab_action(self, _action, _param):
        if not self._closed_tabs:
            self.show_toast(_('No recently closed tabs to reopen.'))
            return
        snapshot = self._closed_tabs.pop()
        self._create_request_tab(
            config=snapshot.get('config'),
            saved=snapshot.get('saved'),
            auth_config=snapshot.get('auth_config'),
        )
        self.sidebar_list.select_row(self.row_requests)

    def _on_close_tabs_right_action(self, _action, _param):
        current = self.request_tab_view.get_selected_page()
        if current is None:
            return
        pos = self.request_tab_view.get_page_position(current)
        to_close = [
            self.request_tab_view.get_nth_page(i)
            for i in range(pos + 1, self.request_tab_view.get_n_pages())
        ]
        for page in to_close:
            self.request_tab_view.close_page(page)

    def _on_close_all_tabs_action(self, _action, _param):
        to_close = [
            self.request_tab_view.get_nth_page(i)
            for i in range(self.request_tab_view.get_n_pages())
        ]
        for page in to_close:
            self.request_tab_view.close_page(page)

    def _on_selected_tab_changed(self, _tab_view, _pspec):
        self._update_header_subtitle()

    def _update_header_subtitle(self):
        row = self.sidebar_list.get_selected_row()
        if row is None or row.get_name() != 'requests':
            self.header_title.set_subtitle('')
            return
        page, view = self._get_active_tab()
        state = self._tab_state.get(page) if page is not None else None
        saved = state.get('saved_request') if state else None
        dirty_prefix = '• ' if (state and state.get('dirty')) else ''
        if saved is not None:
            self.header_title.set_title(f'{dirty_prefix}{saved.name}')
            col_label = _('Unsorted')
            if saved.collection_id is not None:
                for col in self.repository.list_collections():
                    if col.id == saved.collection_id:
                        col_label = col.name
                        break
            self.header_title.set_subtitle(col_label)
        elif view is not None:
            cfg = view.get_request_config()
            self.header_title.set_title(
                f'{dirty_prefix}{self._format_tab_title(cfg.method, cfg.url)}'
            )
            self.header_title.set_subtitle(_('Not saved'))
        else:
            self.header_title.set_title(_('New Request'))
            self.header_title.set_subtitle('')

    def _on_save_action(self, _action, _param):
        _page, view = self._get_active_tab()
        if view is not None:
            view.request_save()

    def _on_save_as_action(self, _action, _param):
        page, view = self._get_active_tab()
        if page is not None and view is not None:
            self._prompt_save_dialog(page, view, view.get_request_config())

    def _on_send_action(self, _action, _param):
        _page, view = self._get_active_tab()
        if view is not None:
            view._on_send_clicked()

    # --- Environments ---

    def _refresh_env_dropdown(self):
        self._updating_env_dropdown = True
        try:
            envs = self.repository.list_environments()
            self._env_options = [(None, _('No Environment'))]
            active_idx = 0
            active_vars: dict[str, str] = {}
            active_env_id = None
            for idx, env in enumerate(envs, start=1):
                self._env_options.append((env.id, env.name))
                if env.is_active:
                    active_idx = idx
                    active_env_id = env.id
                    active_vars = env.variables

            prev_env_id = getattr(self, '_last_active_env_id', active_env_id)
            if active_env_id != prev_env_id:
                self.http_client.clear_cookies()
            self._last_active_env_id = active_env_id

            self.env_dropdown.set_model(
                Gtk.StringList.new([label for _, label in self._env_options])
            )
            self.env_dropdown.set_selected(active_idx)
            self._broadcast_env_vars(resolve_environment_variables(active_vars, self.secrets))
        finally:
            self._updating_env_dropdown = False

    def _broadcast_env_vars(self, variables: dict[str, str]):
        self._active_env_vars = dict(variables)
        for i in range(self.request_tab_view.get_n_pages()):
            page = self.request_tab_view.get_nth_page(i)
            child = page.get_child()
            if isinstance(child, RequestView):
                child.set_environment_variables(self._active_env_vars)

    def clear_cookies(self):
        """Clear all session cookies stored by the HTTP client."""
        self.http_client.clear_cookies()
        self.show_toast(_('Cookies cleared.'))

    def _on_env_dropdown_selected(self, dropdown: Gtk.DropDown, _pspec):
        if self._updating_env_dropdown:
            return
        idx = dropdown.get_selected()
        if 0 <= idx < len(self._env_options):
            env_id = self._env_options[idx][0]
            self.repository.set_active_environment(env_id)
            self._last_active_env_id = env_id
            self.http_client.clear_cookies()
            active_env = self.repository.get_active_environment()
            self._broadcast_env_vars(
                {} if active_env is None else resolve_environment_variables(active_env.variables, self.secrets)
            )
            if self.environments_view is not None:
                self.environments_view.refresh()

    def _on_paned_position_changed(self, _view: RequestView, pos: int):
        if self.settings is not None and pos > 0:
            self.settings.set_int('paned-position', pos)

    def _on_close_request(self, _window):
        if self.settings is not None:
            self.settings.set_boolean(
                'sidebar-visible',
                self.split_view.get_show_sidebar(),
            )
            _page, view = self._get_active_tab()
            if view is not None:
                self.settings.set_int('paned-position', view.get_paned_position())
        for i in range(self.request_tab_view.get_n_pages()):
            child = self.request_tab_view.get_nth_page(i).get_child()
            if isinstance(child, RequestView):
                child.cleanup_response()
        self.http_client.close()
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
            self.env_dropdown.set_visible(page_name in ('requests', 'environments'))
            self._update_header_subtitle()
            logger.debug('Switched view to: %s', page_name)
            if page_name == 'collections':
                self._ensure_collections_view().refresh()
            elif page_name == 'history':
                self._ensure_history_view().refresh()
            elif page_name == 'environments':
                self._ensure_environments_view().refresh()
            if self.split_view.get_collapsed():
                self.split_view.set_show_sidebar(False)

    # --- HTTP execution ---

    def _resolve_for_send(self, view: RequestView, config: RequestConfig) -> tuple[RequestConfig, dict]:
        active_env = self.repository.get_active_environment()
        variables = (
            {}
            if active_env is None
            else resolve_environment_variables(active_env.variables, self.secrets)
        )

        resolved = resolve_request_config(config, variables)
        auth_with_secrets = view.get_auth_config(include_secrets=True)
        resolved = apply_auth_to_config(
            resolved,
            auth_with_secrets,
            secret_lookup=self.secrets.get_secret,
        )
        non_secret_auth = view.get_auth_config(include_secrets=False)
        return resolved, non_secret_auth

    def _on_send_requested(self, page: Adw.TabPage, view: RequestView, config: RequestConfig):
        state = self._tab_state.get(page)
        if state is None:
            return
        if state['cancel_token'] is not None:
            state['cancel_token'].cancel()

        state['request_id'] += 1
        request_id = state['request_id']
        token = CancellationToken()
        state['cancel_token'] = token

        send_config, non_secret_auth = self._resolve_for_send(view, config)
        self._refresh_tab_label(page)

        view.clear_error()
        view.set_sending(True)
        view.show_loading_response()
        logger.info('Sending request #%d: %s %s', request_id, send_config.method, send_config.url)

        def on_success(response: ResponseData):
            GLib.idle_add(self._handle_request_success, page, view, request_id, config, non_secret_auth, response)

        def on_error(err: RequestError):
            GLib.idle_add(self._handle_request_error, page, view, request_id, config, non_secret_auth, err)

        override_timeout = view.get_timeout_override()
        if override_timeout is not None:
            timeout_seconds = override_timeout
        elif self.settings is not None and not self.settings.get_boolean('limit-timeout'):
            timeout_seconds = 0.0
        elif self.settings is not None:
            timeout_seconds = float(self.settings.get_int('request-timeout'))
        else:
            timeout_seconds = 30.0
        follow_redirects = (
            self.settings.get_boolean('follow-redirects')
            if self.settings is not None
            else True
        )
        if self.settings is not None:
            self.http_client.set_store_cookies(self.settings.get_boolean('store-cookies'))

        self.http_client.send_in_background(
            send_config,
            on_success=on_success,
            on_error=on_error,
            timeout=timeout_seconds,
            cancel_token=token,
            follow_redirects=follow_redirects,
        )

    def _handle_request_success(
        self,
        page: Adw.TabPage,
        view: RequestView,
        request_id: int,
        config: RequestConfig,
        non_secret_auth: dict,
        response: ResponseData,
    ):
        state = self._tab_state.get(page)
        if state is None or request_id != state['request_id']:
            cleanup_response_temp_file(response)
            return GLib.SOURCE_REMOVE
        state['cancel_token'] = None
        view.set_sending(False)
        rules = view.get_assertion_rules()
        results = evaluate_assertions(response, rules) if rules else []
        view.show_response(response, assertion_results=results)

        extract_rules = view.get_extraction_rules()
        if extract_rules:
            self._apply_extractions(response, extract_rules)

        self.repository.record_history(
            config,
            status_code=response.status_code,
            elapsed_ms=response.elapsed_ms,
            size_bytes=response.size_bytes,
            auth_config=non_secret_auth,
        )
        self.repository.prune_history(keep=1000)
        if self.history_view is not None:
            self.history_view.refresh()
        return GLib.SOURCE_REMOVE

    def _apply_extractions(self, response: ResponseData, rules):
        active_env = self.repository.get_active_environment()
        if active_env is None:
            self.show_toast(_('Activate an environment to save extracted variables.'))
            return
        results = extract_variables(response, rules)
        updated_vars = dict(active_env.variables)
        extracted_count = 0
        secret_failures = 0
        for res in results:
            if not res.found:
                continue
            var_name = res.rule.variable_name.strip()
            existing = updated_vars.get(var_name, '')
            store_as_secret = res.rule.is_secret or is_secret_marker(existing)
            if store_as_secret:
                ref = (
                    existing[len(SECRET_PREFIX):]
                    if is_secret_marker(existing)
                    else f'env:{active_env.id}:{uuid.uuid4().hex}'
                )
                if not self.secrets.store_secret(
                    ref,
                    res.value,
                    label=f'ReqLab env {active_env.name}: {var_name}',
                ):
                    secret_failures += 1
                    continue
                updated_vars[var_name] = f'{SECRET_PREFIX}{ref}'
            else:
                updated_vars[var_name] = res.value
            extracted_count += 1
        if extracted_count > 0:
            self.repository.update_environment(active_env.id, active_env.name, updated_vars)
            self._broadcast_env_vars(resolve_environment_variables(updated_vars, self.secrets))
            if self.environments_view is not None:
                self.environments_view.refresh()
        if secret_failures > 0:
            self.show_toast(
                _('Secret Service unavailable — {count} secret variable(s) were not saved.').format(
                    count=secret_failures
                )
            )
        elif extracted_count > 0:
            self.show_toast(
                _('Extracted {count} variable(s) into "{env}".').format(
                    count=extracted_count,
                    env=active_env.name,
                )
            )
        else:
            self.show_toast(_('No matching values found for extractors.'))

    def _handle_request_error(
        self,
        page: Adw.TabPage,
        view: RequestView,
        request_id: int,
        config: RequestConfig,
        non_secret_auth: dict,
        err: RequestError,
    ):
        state = self._tab_state.get(page)
        if state is None or request_id != state['request_id']:
            return GLib.SOURCE_REMOVE
        state['cancel_token'] = None
        view.set_sending(False)
        if err.error_type == 'cancelled':
            view.show_empty_response()
            self.show_toast(_('Request cancelled.'))
        else:
            view.show_response_error(err)
            self.repository.record_history(
                config,
                error_message=err.message,
                auth_config=non_secret_auth,
            )
            self.repository.prune_history(keep=1000)
            if self.history_view is not None:
                self.history_view.refresh()
        return GLib.SOURCE_REMOVE

    def _on_cancel_requested(self, page: Adw.TabPage):
        logger.info('Cancel requested')
        state = self._tab_state.get(page)
        if state is not None and state.get('cancel_token') is not None:
            state['cancel_token'].cancel()

    # --- Save & Open ---

    def _extract_transient_secret(self, auth_with_secrets: dict) -> str:
        auth_type = auth_with_secrets.get('type', 'none')
        if auth_type == 'bearer':
            return str(auth_with_secrets.get('_token', ''))
        if auth_type == 'basic':
            return str(auth_with_secrets.get('_password', ''))
        if auth_type == 'api_key':
            return str(auth_with_secrets.get('_api_key', ''))
        return ''

    def _build_safe_auth_for_save(self, view: RequestView, name: str, existing_ref: str | None = None) -> dict:
        auth_full = view.get_auth_config(include_secrets=True)
        auth_safe = view.get_auth_config(include_secrets=False)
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

    def _on_save_requested(self, page: Adw.TabPage, view: RequestView, config: RequestConfig):
        state = self._tab_state.get(page)
        current = state.get('saved_request') if state else None
        if current is not None and current.id is not None:
            existing_ref = current.auth_config.get('secret_ref')
            auth_safe = self._build_safe_auth_for_save(view, current.name, existing_ref=existing_ref)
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
            saved_res = self.repository.save_request(updated, secrets=self.secrets)
            state['saved_request'] = saved_res
            state['dirty'] = False
            self._refresh_tab_label(page)
            self._update_header_subtitle()
            if self.collections_view is not None:
                self.collections_view.refresh()
            self.show_toast(_('Updated "{name}".').format(name=current.name))
            return

        self._prompt_save_dialog(page, view, config)

    def _prompt_save_dialog(self, page: Adw.TabPage, view: RequestView, config: RequestConfig):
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

            auth_safe = self._build_safe_auth_for_save(view, name, existing_ref=None)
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
            saved_res = self.repository.save_request(saved, secrets=self.secrets)
            if page in self._tab_state:
                self._tab_state[page]['saved_request'] = saved_res
                self._tab_state[page]['dirty'] = False
                self._refresh_tab_label(page)
                self._update_header_subtitle()
            if self.collections_view is not None:
                self.collections_view.refresh()
            self.show_toast(_('Saved "{name}".').format(name=name))

        dialog.connect('response', on_response)
        dialog.present(self)

    def _on_open_saved_request(self, _view, saved: SavedRequest):
        # Reuse tab if this saved request is already open
        for page, state in self._tab_state.items():
            existing = state.get('saved_request')
            if existing is not None and existing.id == saved.id:
                self.request_tab_view.set_selected_page(page)
                self.sidebar_list.select_row(self.row_requests)
                return

        secret_value = None
        saved = self.repository.get_request(saved.id, secrets=self.secrets) or saved
        secret_ref = saved.auth_config.get('secret_ref')
        if secret_ref:
            secret_value = self.secrets.get_secret(str(secret_ref))
        self._create_request_tab(
            title=saved.name,
            config=saved.to_request_config(),
            saved=saved,
            auth_config=saved.auth_config,
            secret_value=secret_value,
        )
        self.sidebar_list.select_row(self.row_requests)
        self.show_toast(_('Opened "{name}".').format(name=saved.name))

    def _on_open_history_entry(self, _view, entry: HistoryEntry):
        self._create_request_tab(
            title=self._format_tab_title(entry.method, entry.url),
            config=entry.to_request_config(),
            saved=None,
            auth_config=entry.auth_config,
            secret_value=None,
        )
        self.sidebar_list.select_row(self.row_requests)

    def _on_save_history_to_collection(self, _view, entry: HistoryEntry):
        page, view = self._create_request_tab(
            title=self._format_tab_title(entry.method, entry.url),
            config=entry.to_request_config(),
            saved=None,
            auth_config=entry.auth_config,
            secret_value=None,
        )
        self.sidebar_list.select_row(self.row_requests)
        self._prompt_save_dialog(page, view, entry.to_request_config())

    # --- cURL import / export ---

    def _on_import_curl_action(self, _action, _param):
        dialog = Adw.AlertDialog(
            heading=_('Import cURL Command'),
            body=_('Paste a cURL command to open in a new request tab.'),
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
            self._create_request_tab(
                title=f'{config.method} {config.url[:24]}'.strip(),
                config=config,
            )
            self.sidebar_list.select_row(self.row_requests)
            self.show_toast(_('Imported {method} request from cURL.').format(method=config.method))

        dialog.connect('response', on_response)
        dialog.present(self)

    def _on_export_curl_action(self, _action, _param):
        _page, view = self._get_active_tab()
        if view is None:
            return
        config = view.get_request_config()
        if not config.url.strip():
            self.show_toast(_('Enter a URL before copying as cURL.'))
            return
        cmd = export_request_to_curl(config)
        display = Gdk.Display.get_default()
        if display is not None:
            display.get_clipboard().set(cmd)
            self.show_toast(_('cURL command copied to clipboard.'))

    def _on_toast_undo(self, _view, message: str, on_undo, on_commit):
        toast = Adw.Toast.new(message)
        toast.set_button_label(_('Undo'))
        toast.set_timeout(5)
        undone = {'value': False}

        def handle_button(_toast):
            undone['value'] = True
            on_undo()

        def handle_dismissed(_toast):
            if not undone['value']:
                on_commit()

        toast.connect('button-clicked', handle_button)
        toast.connect('dismissed', handle_dismissed)
        self.toast_overlay.add_toast(toast)

    def show_toast(self, message):
        """Display a native Libadwaita toast notification."""
        self.toast_overlay.add_toast(Adw.Toast.new(message))
