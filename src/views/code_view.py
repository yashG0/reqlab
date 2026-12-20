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

"""Modern GtkSourceView 5 editor/viewer with smart JSON editing and TextView fallback."""

import logging

from gi.repository import Adw, Gdk, Gtk

logger = logging.getLogger('reqlab.code_view')

try:
    import gi
    gi.require_version('GtkSource', '5')
    from gi.repository import GtkSource
    HAS_GTK_SOURCE = True
except Exception:  # pragma: no cover - fallback when GtkSourceView 5 unavailable
    GtkSource = None
    HAS_GTK_SOURCE = False

AUTO_CLOSE_PAIRS = {
    '{': '}',
    '[': ']',
    '"': '"',
}
CLOSING_CHARS = set(AUTO_CLOSE_PAIRS.values())


def _apply_style_scheme(buffer):
    if not HAS_GTK_SOURCE or not isinstance(buffer, GtkSource.Buffer):
        return
    style_manager = Adw.StyleManager.get_default()
    scheme_manager = GtkSource.StyleSchemeManager.get_default()
    is_dark = style_manager.get_dark()
    candidates = (
        ('Adwaita-dark', 'oblivion', 'classic-dark')
        if is_dark
        else ('Adwaita', 'tango', 'classic')
    )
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


def set_highlight_syntax(buffer, enabled: bool):
    """Enable or disable GtkSource.Buffer syntax highlighting (no-op for plain TextBuffer)."""
    if not HAS_GTK_SOURCE or not isinstance(buffer, GtkSource.Buffer):
        return
    buffer.set_highlight_syntax(enabled)


def _attach_json_editing_controller(view: Gtk.TextView, buffer: Gtk.TextBuffer):
    """Add IDE-like auto-close pairs, skip-over, and smart Enter for JSON editing."""
    controller = Gtk.EventControllerKey.new()
    controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)

    def on_key_pressed(_ctrl, keyval: int, _keycode: int, state: Gdk.ModifierType) -> bool:
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return False

        # Only apply smart JSON editing when language is json
        if HAS_GTK_SOURCE and isinstance(buffer, GtkSource.Buffer):
            lang = buffer.get_language()
            if lang is None or lang.get_id() != 'json':
                return False

        unicode_val = Gdk.keyval_to_unicode(keyval)
        ch = chr(unicode_val) if unicode_val else ''

        insert_iter = buffer.get_iter_at_mark(buffer.get_insert())
        next_char = ''
        if not insert_iter.is_end():
            next_iter = insert_iter.copy()
            next_iter.forward_char()
            next_char = buffer.get_text(insert_iter, next_iter, False)

        # Smart skip-over when typing a closing brace/bracket/quote already under cursor
        if ch in CLOSING_CHARS and next_char == ch and not buffer.get_has_selection():
            insert_iter.forward_char()
            buffer.place_cursor(insert_iter)
            return True

        # Auto-close {}, [], ""
        if ch in AUTO_CLOSE_PAIRS:
            close_ch = AUTO_CLOSE_PAIRS[ch]
            if buffer.get_has_selection():
                start, end = buffer.get_selection_bounds()
                selected = buffer.get_text(start, end, True)
                buffer.begin_user_action()
                buffer.delete(start, end)
                buffer.insert_at_cursor(f'{ch}{selected}{close_ch}')
                buffer.end_user_action()
                return True
            buffer.begin_user_action()
            buffer.insert_at_cursor(f'{ch}{close_ch}')
            cursor = buffer.get_iter_at_mark(buffer.get_insert())
            cursor.backward_char()
            buffer.place_cursor(cursor)
            buffer.end_user_action()
            return True

        # Smart Enter between {} or [] expands to an indented block
        if keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            if not insert_iter.is_start() and not buffer.get_has_selection():
                prev_iter = insert_iter.copy()
                prev_iter.backward_char()
                prev_char = buffer.get_text(prev_iter, insert_iter, False)
                if (prev_char, next_char) in (('{', '}'), ('[', ']')):
                    line_start = insert_iter.copy()
                    line_start.set_line_offset(0)
                    line_text = buffer.get_text(line_start, insert_iter, False)
                    indent = line_text[: len(line_text) - len(line_text.lstrip(' \t'))]
                    inner_indent = indent + '  '
                    buffer.begin_user_action()
                    buffer.insert_at_cursor(f'\n{inner_indent}\n{indent}')
                    cursor = buffer.get_iter_at_mark(buffer.get_insert())
                    cursor.backward_chars(len(indent) + 1)
                    buffer.place_cursor(cursor)
                    buffer.end_user_action()
                    return True

        # Backspace removes matched empty pair ({}|, []|, ""|)
        if keyval == Gdk.KEY_BackSpace and not buffer.get_has_selection() and not insert_iter.is_start():
            prev_iter = insert_iter.copy()
            prev_iter.backward_char()
            prev_char = buffer.get_text(prev_iter, insert_iter, False)
            if prev_char in AUTO_CLOSE_PAIRS and next_char == AUTO_CLOSE_PAIRS[prev_char]:
                end_iter = insert_iter.copy()
                end_iter.forward_char()
                buffer.begin_user_action()
                buffer.delete(prev_iter, end_iter)
                buffer.end_user_action()
                return True

        return False

    controller.connect('key-pressed', on_key_pressed)
    view.add_controller(controller)


def create_code_view(
    editable: bool = True,
    language: str | None = None,
) -> tuple[Gtk.TextView, Gtk.TextBuffer]:
    """Create a modern syntax-highlighted code editor/viewer, falling back to Gtk.TextView."""
    if HAS_GTK_SOURCE:
        buffer = GtkSource.Buffer()
        buffer.set_highlight_matching_brackets(True)
        view = GtkSource.View.new_with_buffer(buffer)
        view.set_show_line_numbers(True)
        view.set_highlight_current_line(editable)
        view.set_auto_indent(editable)
        view.set_indent_on_tab(editable)
        view.set_smart_backspace(editable)
        view.set_smart_home_end(GtkSource.SmartHomeEndType.BEFORE)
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
    view.set_pixels_above_lines(2)
    view.set_pixels_below_lines(2)
    view.set_top_margin(8)
    view.set_bottom_margin(8)
    view.set_left_margin(8)
    view.set_right_margin(8)
    view.add_css_class('code')

    # Add error underline tag for live JSON validation feedback
    buffer.create_tag(
        'json-error',
        underline=4,  # Pango.Underline.ERROR
        underline_rgba=Gdk.RGBA(red=0.88, green=0.11, blue=0.14, alpha=1.0),
    )

    if editable:
        _attach_json_editing_controller(view, buffer)

    return view, buffer


def highlight_error_line(buffer: Gtk.TextBuffer, line_number: int | None):
    """Underline a 1-based line number with the json-error tag, or clear if None."""
    start = buffer.get_start_iter()
    end = buffer.get_end_iter()
    buffer.remove_tag_by_name('json-error', start, end)
    if line_number is None or line_number < 1:
        return
    ok, line_start = buffer.get_iter_at_line(line_number - 1)
    if not ok:
        return
    line_end = line_start.copy()
    if not line_end.ends_line():
        line_end.forward_to_line_end()
    buffer.apply_tag_by_name('json-error', line_start, line_end)
