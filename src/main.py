# main.py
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
import os
import sys
import gi

from gettext import gettext as _

gi.require_version('Gtk', '4.0')
gi.require_version('Adw', '1')

from gi.repository import Gtk, Gdk, Gio, GLib, Adw
from .window import ReqlabWindow

APP_ID = 'me.yashgaurkar.ReqLab'
COLOR_SCHEME_MAP = {
    'system': Adw.ColorScheme.DEFAULT,
    'light': Adw.ColorScheme.FORCE_LIGHT,
    'dark': Adw.ColorScheme.FORCE_DARK,
}

logger = logging.getLogger('reqlab')


def setup_logging():
    """Configure application logging and unhandled exception logging."""
    level_name = 'DEBUG' if os.environ.get('REQLAB_DEBUG') else 'INFO'
    level = getattr(logging, level_name, logging.INFO)
    logging.basicConfig(
        level=level,
        format='%(asctime)s [%(levelname)s] %(name)s: %(message)s',
        datefmt='%H:%M:%S',
    )

    def handle_exception(exc_type, exc_value, exc_traceback):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_traceback)
            return
        logger.critical(
            'Unhandled exception',
            exc_info=(exc_type, exc_value, exc_traceback),
        )

    sys.excepthook = handle_exception


def load_settings():
    """Load GSettings if the schema is installed, otherwise return None."""
    schema_source = Gio.SettingsSchemaSource.get_default()
    if schema_source is not None and schema_source.lookup(APP_ID, True) is not None:
        return Gio.Settings.new(APP_ID)
    logger.warning('GSettings schema %s not found; settings will not persist', APP_ID)
    return None


class ReqlabApplication(Adw.Application):
    """The main application singleton class."""

    def __init__(self, version='0.1.0'):
        super().__init__(application_id=APP_ID,
                         flags=Gio.ApplicationFlags.DEFAULT_FLAGS,
                         resource_base_path='/me/yashgaurkar/ReqLab')
        self.version = version
        self.settings = load_settings()

        initial_scheme = 'system'
        if self.settings is not None:
            initial_scheme = self.settings.get_string('color-scheme')
        if initial_scheme not in COLOR_SCHEME_MAP:
            initial_scheme = 'system'

        self.create_action('quit', lambda *_: self.quit(), ['<control>q'])
        self.create_action('about', self.on_about_action)
        self.create_action('preferences', self.on_preferences_action, ['<control>comma'])

        scheme_action = Gio.SimpleAction.new_stateful(
            'color-scheme',
            GLib.VariantType.new('s'),
            GLib.Variant.new_string(initial_scheme),
        )
        scheme_action.connect('change-state', self.on_color_scheme_change_state)
        self.add_action(scheme_action)
        if self.settings is not None and self.settings.get_boolean('code-ligatures'):
            self.do_activate_ligatures = True
        self._load_css()
        self._apply_color_scheme(initial_scheme)

    def _load_css(self):
        provider = Gtk.CssProvider()
        provider.load_from_resource('/me/yashgaurkar/ReqLab/style.css')
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display,
                provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )

    def _apply_color_scheme(self, scheme):
        style_manager = Adw.StyleManager.get_default()
        style_manager.set_color_scheme(COLOR_SCHEME_MAP.get(scheme, Adw.ColorScheme.DEFAULT))
        logger.debug('Applied color scheme: %s', scheme)

    def on_color_scheme_change_state(self, action, value):
        scheme = value.get_string()
        if scheme not in COLOR_SCHEME_MAP:
            logger.warning('Ignoring unknown color scheme: %s', scheme)
            return
        action.set_state(value)
        self._apply_color_scheme(scheme)
        if self.settings is not None:
            self.settings.set_string('color-scheme', scheme)

    def do_activate(self):
        """Called when the application is activated.

        We raise the application's main window, creating it if
        necessary.
        """
        win = self.props.active_window
        if not win:
            logger.info('Creating main window')
            win = ReqlabWindow(application=self, settings=self.settings)
            if self.settings is not None and self.settings.get_boolean('code-ligatures'):
                win.add_css_class('code-ligatures')
        win.present()

    def on_about_action(self, *args):
        """Callback for the app.about action."""
        about = Adw.AboutDialog(
            application_name='ReqLab',
            application_icon=APP_ID,
            developer_name='Yash Gaurkar',
            version=self.version,
            comments=_('Explore. Test. Understand.\nA native Linux REST API testing workbench.'),
            website='https://github.com/yashG0/reqlab',
            issue_url='https://github.com/yashG0/reqlab/issues',
            license_type=Gtk.License.GPL_3_0,
            release_notes_version=self.version,
            release_notes=_(
                '<p>UI/UX refinement release featuring:</p>'
                '<ul>'
                '<li>Semantic Libadwaita colors and text-only editor tabs.</li>'
                '<li>Header bar request title with dirty indicator and New Tab button.</li>'
                '<li>Save / Save As split button and per-request timeout override.</li>'
                '<li>Collapsible Collections, History day grouping, Undo delete toasts, and overflow menus.</li>'
                '<li>Response Copy Headers, Wrap toggle, Ctrl+F Find bar, and inline error page with Send Again.</li>'
                '<li>Total wall-clock timeout deadline and Follow Redirects in Preferences.</li>'
                '</ul>'
            ),
            # Translators: Replace "translator-credits" with your name/username, and optionally an email or URL.
            translator_credits=_('translator-credits'),
            developers=['Yash Gaurkar'],
            copyright='© 2026 Yash Gaurkar',
        )
        about.present(self.props.active_window)

    def on_preferences_action(self, *args):
        """Callback for the app.preferences action."""
        dialog = Adw.PreferencesDialog(title=_('Preferences'))
        page = Adw.PreferencesPage(
            title=_('General'),
            icon_name='preferences-system-symbolic',
        )
        appearance_group = Adw.PreferencesGroup(
            title=_('Appearance'),
            description=_('Choose how ReqLab looks.'),
        )

        schemes = ['system', 'light', 'dark']
        scheme_labels = Gtk.StringList.new([_('System'), _('Light'), _('Dark')])
        theme_row = Adw.ComboRow(
            title=_('Color Scheme'),
            subtitle=_('Follow system style or force light/dark mode'),
            model=scheme_labels,
        )

        current_scheme = self.lookup_action('color-scheme').get_state().get_string()
        theme_row.set_selected(schemes.index(current_scheme) if current_scheme in schemes else 0)

        def on_theme_selected(row, _pspec):
            selected_idx = row.get_selected()
            if 0 <= selected_idx < len(schemes):
                self.change_action_state(
                    'color-scheme',
                    GLib.Variant.new_string(schemes[selected_idx]),
                )

        theme_row.connect('notify::selected', on_theme_selected)
        appearance_group.add(theme_row)

        ligatures_row = Adw.SwitchRow(
            title=_('Code Ligatures'),
            subtitle=_('Render programming ligatures (e.g. !=, ->) in code views'),
            active=False,
        )
        if self.settings is not None:
            ligatures_row.set_active(self.settings.get_boolean('code-ligatures'))

            def on_ligatures_toggled(row, _p):
                enabled = row.get_active()
                self.settings.set_boolean('code-ligatures', enabled)
                active_win = self.props.active_window
                if active_win is not None:
                    if enabled:
                        active_win.add_css_class('code-ligatures')
                    else:
                        active_win.remove_css_class('code-ligatures')

            ligatures_row.connect('notify::active', on_ligatures_toggled)
        appearance_group.add(ligatures_row)
        page.add(appearance_group)

        network_group = Adw.PreferencesGroup(
            title=_('Networking'),
            description=_('Default HTTP client behavior.'),
        )
        limit_row = Adw.SwitchRow(
            title=_('Limit Request Time'),
            subtitle=_('Enforce a total wall-clock deadline per request'),
            active=True,
        )
        timeout_adj = Gtk.Adjustment(value=30, lower=1, upper=600, step_increment=5, page_increment=30)
        timeout_row = Adw.SpinRow(
            title=_('Request Timeout (seconds)'),
            subtitle=_('Total deadline including connect, send, and read'),
            adjustment=timeout_adj,
        )
        redirects_row = Adw.SwitchRow(
            title=_('Follow Redirects'),
            subtitle=_('Automatically follow HTTP 3xx redirects'),
            active=True,
        )
        cookies_row = Adw.SwitchRow(
            title=_('Store Cookies'),
            subtitle=_('Send cookies from previous responses on subsequent requests'),
            active=True,
        )
        clear_cookies_row = Adw.ActionRow(
            title=_('Session Cookies'),
            subtitle=_('Automatically cleared when the active environment changes'),
        )
        clear_cookies_btn = Gtk.Button(label=_('Clear Cookies'))
        clear_cookies_btn.set_valign(Gtk.Align.CENTER)

        def on_clear_cookies(_btn):
            active_win = self.props.active_window
            if active_win is not None and hasattr(active_win, 'clear_cookies'):
                active_win.clear_cookies()

        clear_cookies_btn.connect('clicked', on_clear_cookies)
        clear_cookies_row.add_suffix(clear_cookies_btn)

        if self.settings is not None:
            limit_active = self.settings.get_boolean('limit-timeout')
            limit_row.set_active(limit_active)
            timeout_row.set_sensitive(limit_active)
            timeout_row.set_value(self.settings.get_int('request-timeout'))
            redirects_row.set_active(self.settings.get_boolean('follow-redirects'))
            cookies_row.set_active(self.settings.get_boolean('store-cookies'))

            def on_limit_toggled(row, _p):
                enabled = row.get_active()
                self.settings.set_boolean('limit-timeout', enabled)
                timeout_row.set_sensitive(enabled)

            def on_cookies_toggled(row, _p):
                enabled = row.get_active()
                self.settings.set_boolean('store-cookies', enabled)
                active_win = self.props.active_window
                if active_win is not None and hasattr(active_win, 'http_client'):
                    active_win.http_client.set_store_cookies(enabled)

            limit_row.connect('notify::active', on_limit_toggled)
            timeout_row.connect(
                'notify::value',
                lambda row, _p: self.settings.set_int('request-timeout', int(row.get_value())),
            )
            redirects_row.connect(
                'notify::active',
                lambda row, _p: self.settings.set_boolean('follow-redirects', row.get_active()),
            )
            cookies_row.connect('notify::active', on_cookies_toggled)
        network_group.add(limit_row)
        network_group.add(timeout_row)
        network_group.add(redirects_row)
        network_group.add(cookies_row)
        network_group.add(clear_cookies_row)
        page.add(network_group)

        dialog.add(page)
        dialog.present(self.props.active_window)

    def create_action(self, name, callback, shortcuts=None):
        """Add an application action.

        Args:
            name: the name of the action
            callback: the function to be called when the action is
              activated
            shortcuts: an optional list of accelerators
        """
        action = Gio.SimpleAction.new(name, None)
        action.connect('activate', callback)
        self.add_action(action)
        if shortcuts:
            self.set_accels_for_action(f'app.{name}', shortcuts)


def main(version):
    """The application's entry point."""
    setup_logging()
    logger.info('Starting ReqLab %s', version)
    app = ReqlabApplication(version=version)
    return app.run(sys.argv)
