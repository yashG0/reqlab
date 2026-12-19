# code_view.py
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

"""Optional GtkSourceView 5 wrapper with plain Gtk.TextView fallback."""

import logging

from gi.repository import Adw, Gtk

logger = logging.getLogger('reqlab.code_view')

try:
    import gi
    gi.require_version('GtkSource', '5')
    from gi.repository import GtkSource
    HAS_GTK_SOURCE = True
except Exception:  # pragma: no cover - fallback when GtkSourceView 5 unavailable
    GtkSource = None
    HAS_GTK_SOURCE = False


def _apply_style_scheme(buffer):
    if not HAS_GTK_SOURCE or not isinstance(buffer, GtkSource.Buffer):
        return
    style_manager = Adw.StyleManager.get_default()
    scheme_manager = GtkSource.StyleSchemeManager.get_default()
    is_dark = style_manager.get_dark()
    candidates = ('Adwaita-dark', 'oblivion', 'classic-dark') if is_dark else ('Adwaita', 'tango', 'classic')
    for name in candidates:
        scheme = scheme_manager.get_scheme(name)
        if scheme is not None:
            buffer.set_style_scheme(scheme)
            return


def set_code_language(buffer, lang_id: str | None):
    """Set the syntax highlighting language on a GtkSource.Buffer (no-op for plain TextBuffer)."""
    if not HAS_GTK_SOURCE or not isinstance(buffer, GtkSource.Buffer):
        return
    if not lang_id:
        buffer.set_language(None)
        return
    lang_manager = GtkSource.LanguageManager.get_default()
    buffer.set_language(lang_manager.get_language(lang_id))


def create_code_view(editable: bool = True, language: str | None = None) -> tuple[Gtk.TextView, Gtk.TextBuffer]:
    """Create a syntax-highlighted code editor/viewer, falling back to Gtk.TextView."""
    if HAS_GTK_SOURCE:
        buffer = GtkSource.Buffer()
        view = GtkSource.View.new_with_buffer(buffer)
        view.set_show_line_numbers(True)
        view.set_highlight_current_line(editable)
        view.set_auto_indent(editable)
        view.set_tab_width(2)
        view.set_insert_spaces_instead_of_tabs(True)
        view.set_monospace(True)
        set_code_language(buffer, language)
        _apply_style_scheme(buffer)

        style_manager = Adw.StyleManager.get_default()
        style_manager.connect('notify::dark', lambda *_: _apply_style_scheme(buffer))
    else:
        view = Gtk.TextView()
        buffer = view.get_buffer()

    view.set_editable(editable)
    view.set_cursor_visible(True)
    view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
    view.set_top_margin(8)
    view.set_bottom_margin(8)
    view.set_left_margin(8)
    view.set_right_margin(8)
    view.add_css_class('body-editor')
    return view, buffer
