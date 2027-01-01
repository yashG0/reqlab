"""Headless GTK4/Libadwaita smoke tests (skipped cleanly when PyGObject is unavailable)."""

import os
import tempfile
import unittest

try:
    import gi
    gi.require_version('Gtk', '4.0')
    gi.require_version('Adw', '1')
    from gi.repository import Adw, Gdk, Gio, GLib, Gtk
    HAS_GTK = True
except Exception:  # pragma: no cover - headless CI without PyGObject
    HAS_GTK = False


def _load_gresource_if_available() -> bool:
    candidates = [
        os.environ.get('REQLAB_GRESOURCE', ''),
        os.path.join(os.path.dirname(__file__), '..', 'build', 'src', 'reqlab.gresource'),
        '/usr/local/share/reqlab/reqlab.gresource',
    ]
    for path in candidates:
        if path and os.path.exists(path):
            try:
                res = Gio.Resource.load(path)
                res._register()
                return True
            except GLib.Error:
                pass
    return False


@unittest.skipUnless(HAS_GTK, 'PyGObject GTK4/Adw not available')
class TestGtkViewsSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if Gdk.Display.get_default() is None:
            raise unittest.SkipTest('No GTK display available (run under xvfb-run)')
        Adw.init()
        cls.has_resource = _load_gresource_if_available()

    def test_response_view_formats_and_tabs(self):
        from src.core.http_client import ResponseData
        from src.core.response_parser import parse_response
        from src.views.response_view import ResponseView

        rv = ResponseView()

        # JSON
        json_b = b'{"ok":true,"items":[1,2,3]}'
        r_json = ResponseData(200, 'OK', [('Content-Type', 'application/json'), ('X-Test', '123')], json_b, json_b.decode(), 'application/json', 10.0, len(json_b), 'https://example.com/a')
        rv._apply_parsed_response(rv._render_generation, r_json, parse_response(r_json), [])
        # Verify compact two-column Headers table (1 header row + 2 data rows)
        hdr_count = 0
        child = rv.headers_list.get_first_child()
        while child is not None:
            hdr_count += 1
            child = child.get_next_sibling()
        self.assertEqual(hdr_count, 3)
        self.assertEqual(rv.format_badge.get_text(), 'JSON')
        self.assertTrue(rv.body_page.get_visible())
        self.assertTrue(rv.tree_page.get_visible())
        self.assertFalse(rv.preview_page.get_visible())
        self.assertFalse(rv.table_page.get_visible())
        self.assertFalse(rv.wrap_warn_icon.get_visible())
        # Trigger lazy JSON tree model build
        rv.view_stack.set_visible_child_name('tree')
        self.assertIsNotNone(rv._json_tree_view.get_model())

        # JSON Lines (application/jsonl) with one invalid line
        jsonl_b = b'{"a":1}\n{bad}\n{"a":2}\n'
        r_jsonl = ResponseData(200, 'OK', [('Content-Type', 'application/jsonl')], jsonl_b, jsonl_b.decode(), 'application/jsonl', 9.0, len(jsonl_b), 'https://example.com/events.jsonl')
        rv._apply_parsed_response(rv._render_generation, r_jsonl, parse_response(r_jsonl), [])
        self.assertEqual(rv.format_badge.get_text(), 'JSON Lines')
        self.assertTrue(rv.tree_page.get_visible())
        self.assertTrue(rv.formatted_btn.get_sensitive())
        self.assertIn('line 2', rv.notice_label.get_text().lower())
        self.assertTrue(rv.notice_bar.get_visible())

        # Minified HTML with long line
        long_js = 'a' * 5000
        html_b = f'<!doctype html><html><head><title>T</title></head><body><script>{long_js}</script></body></html>'.encode()
        r_html = ResponseData(200, 'OK', [('Content-Type', 'text/html')], html_b, html_b.decode(), 'text/html', 15.0, len(html_b), 'https://example.com')
        rv._apply_parsed_response(rv._render_generation, r_html, parse_response(r_html), [])
        self.assertEqual(rv.format_badge.get_text(), 'HTML')
        self.assertTrue(rv.wrap_warn_icon.get_visible())
        self.assertFalse(rv.wrap_toggle.get_sensitive())
        self.assertFalse(rv.notice_bar.get_visible())

        # CSV Table tab
        csv_b = b'id,name\n1,Yash\n2,Sam\n'
        r_csv = ResponseData(200, 'OK', [('Content-Type', 'text/csv')], csv_b, csv_b.decode(), 'text/csv', 8.0, len(csv_b), 'https://example.com/d.csv')
        rv._apply_parsed_response(rv._render_generation, r_csv, parse_response(r_csv), [])
        self.assertTrue(rv.table_page.get_visible())
        self.assertEqual(rv.view_stack.get_visible_child_name(), 'table')

        # Raster PNG Preview tab
        png_b = bytes.fromhex('89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082')
        r_png = ResponseData(200, 'OK', [('Content-Type', 'image/png')], png_b, '', 'image/png', 8.0, len(png_b), 'https://example.com/p.png')
        rv._apply_parsed_response(rv._render_generation, r_png, parse_response(r_png), [])
        self.assertTrue(rv.preview_page.get_visible())
        self.assertFalse(rv.body_page.get_visible())
        self.assertEqual(rv.view_stack.get_visible_child_name(), 'preview')

        # SVG dual Preview + Body
        svg_b = b'<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"><circle cx="4" cy="4" r="3"/></svg>'
        r_svg = ResponseData(200, 'OK', [('Content-Type', 'image/svg+xml')], svg_b, svg_b.decode(), 'image/svg+xml', 8.0, len(svg_b), 'https://example.com/i.svg')
        rv._apply_parsed_response(rv._render_generation, r_svg, parse_response(r_svg), [])
        self.assertTrue(rv.preview_page.get_visible())
        self.assertTrue(rv.body_page.get_visible())

        # Non-image binary shows notice banner
        bin_b = b'\x00\x01\x02\x03'
        r_bin = ResponseData(200, 'OK', [('Content-Type', 'application/octet-stream')], bin_b, '', 'application/octet-stream', 5.0, len(bin_b), 'https://example.com/f.bin')
        rv._apply_parsed_response(rv._render_generation, r_bin, parse_response(r_bin), [])
        self.assertTrue(rv.notice_bar.get_visible())
        self.assertEqual(rv.format_badge.get_text(), 'BINARY')

        # Spilled temp file stays alive while displayed (for Save), deleted on clear/replace
        import tempfile
        fd, tpath = tempfile.mkstemp(prefix='reqlab-smoke-', suffix='.bin')
        os.write(fd, b'spilled')
        os.close(fd)
        r_spill = ResponseData(200, 'OK', [('Content-Type', 'text/plain')], b'spilled', 'spilled', 'text/plain', 5.0, 7, 'https://example.com/big', temp_file_path=tpath)
        rv._apply_parsed_response(rv._render_generation, r_spill, parse_response(r_spill), [])
        self.assertTrue(os.path.exists(tpath))
        rv.show_empty()
        self.assertFalse(os.path.exists(tpath))

    def test_request_view_auth_sanitization_and_secret_extraction(self):
        from src.views.request_view import RequestView

        rv = RequestView()
        rv.auth_type_dropdown.set_selected(1)  # bearer
        rv.bearer_token_entry.set_text('super-secret-token')
        full = rv.get_auth_config(include_secrets=True)
        safe = rv.get_auth_config(include_secrets=False)
        self.assertEqual(full.get('_token'), 'super-secret-token')
        self.assertNotIn('_token', safe)

        # Verify ExtractionRule secret toggle round-trip
        from src.core.chaining import ExtractionRule
        rv.add_extraction_row(ExtractionRule('json_path', 'data.token', 'tok', is_secret=True))
        rules = rv.get_extraction_rules()
        self.assertEqual(len(rules), 1)
        self.assertTrue(rules[0].is_secret)
        self.assertEqual(rules[0].variable_name, 'tok')

        # Verify sensitive plaintext header warning icon
        from src.core.request_builder import KeyValueEntry
        rv.headers_editor.add_row(KeyValueEntry('Authorization', 'Bearer raw-secret'))
        row = rv.headers_editor._rows[-1]
        self.assertTrue(row.secret_warn_icon.get_visible())
        row.value_entry.set_text('Bearer {{auth_token}}')
        self.assertFalse(row.secret_warn_icon.get_visible())

    def test_main_window_tab_lifecycle_with_temp_db(self):
        if not self.has_resource:
            self.skipTest('Compiled reqlab.gresource not found')
        from src.window import ReqlabWindow

        with tempfile.TemporaryDirectory() as tmpdir:
            old_xdg = os.environ.get('XDG_DATA_HOME')
            os.environ['XDG_DATA_HOME'] = tmpdir
            try:
                app = Adw.Application(application_id='me.yashgaurkar.ReqLab.SmokeTest')
                results = {}

                def on_activate(a):
                    try:
                        win = ReqlabWindow(application=a)
                        results['initial'] = win.request_tab_view.get_n_pages()
                        p2, v2 = win._create_request_tab()
                        v2.url_entry.set_text('https://api.example.com/smoke')
                        results['after_new'] = win.request_tab_view.get_n_pages()
                        win.request_tab_view.set_selected_page(p2)
                        win._on_close_tab_action(None, None)
                        results['after_close'] = win.request_tab_view.get_n_pages()
                        win._on_reopen_tab_action(None, None)
                        results['after_reopen'] = win.request_tab_view.get_n_pages()
                        _rp, rv_reopened = win._get_active_tab()
                        results['reopened_url'] = rv_reopened.url_entry.get_text()
                        win.http_client.close()
                        win.repository.close()
                        win.destroy()
                    except Exception as exc:
                        results['error'] = exc
                    finally:
                        a.quit()

                app.connect('activate', on_activate)
                app.run([])
                if 'error' in results:
                    raise results['error']
                self.assertEqual(results['initial'], 1)
                self.assertEqual(results['after_new'], 2)
                self.assertEqual(results['after_close'], 1)
                self.assertEqual(results['after_reopen'], 2)
                self.assertEqual(results['reopened_url'], 'https://api.example.com/smoke')
            finally:
                if old_xdg is None:
                    os.environ.pop('XDG_DATA_HOME', None)
                else:
                    os.environ['XDG_DATA_HOME'] = old_xdg


if __name__ == '__main__':
    unittest.main()
