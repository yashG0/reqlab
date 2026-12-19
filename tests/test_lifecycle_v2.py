"""Comprehensive v2.0.0 tests for HTTP lifecycle, concurrency, cancellation, and cookies."""

import asyncio
import threading
import unittest

import httpx

from src.core.http_client import CancellationToken, HttpClient
from src.core.request_builder import RequestConfig
from src.core.response_parser import parse_set_cookies


class TestHttpClientLifecycleV2(unittest.TestCase):
    def test_consecutive_background_requests_no_closed_loop_error(self):
        """Regression test: 2nd+ request must NOT raise 'Event loop is closed'."""
        calls = 0

        def handler(request):
            nonlocal calls
            calls += 1
            return httpx.Response(200, json={'call': calls})

        client = HttpClient(transport=httpx.MockTransport(handler))
        try:
            for expected in (1, 2, 3):
                done = threading.Event()
                box = {}

                def on_ok(resp, b=box, d=done):
                    b['resp'] = resp
                    d.set()

                def on_err(err, b=box, d=done):
                    b['err'] = err
                    d.set()

                client.send_in_background(
                    RequestConfig(url=f'https://api.example.com/item/{expected}'),
                    on_success=on_ok,
                    on_error=on_err,
                )
                self.assertTrue(done.wait(timeout=5.0), f'Request {expected} timed out')
                self.assertNotIn('err', box, f'Unexpected error on request {expected}: {box.get("err")}')
                self.assertEqual(box['resp'].status_code, 200)
                self.assertIn(f'"call":{expected}', box['resp'].body_text.replace(' ', ''))
        finally:
            client.close()

    def test_concurrent_requests_and_isolated_cancellation(self):
        """Cancelling one request must not affect another concurrent request."""
        started = threading.Event()

        async def handler(request):
            if 'slow' in str(request.url):
                started.set()
                await asyncio.sleep(5.0)
                return httpx.Response(200, text='slow')
            await asyncio.sleep(0.05)
            return httpx.Response(200, text='fast')

        client = HttpClient(transport=httpx.MockTransport(handler))
        try:
            slow_done = threading.Event()
            fast_done = threading.Event()
            slow_box = {}
            fast_box = {}
            slow_token = CancellationToken()

            client.send_in_background(
                RequestConfig(url='https://api.example.com/slow'),
                on_success=lambda r: (slow_box.setdefault('resp', r), slow_done.set()),
                on_error=lambda e: (slow_box.setdefault('err', e), slow_done.set()),
                cancel_token=slow_token,
            )
            self.assertTrue(started.wait(timeout=3.0))

            client.send_in_background(
                RequestConfig(url='https://api.example.com/fast'),
                on_success=lambda r: (fast_box.setdefault('resp', r), fast_done.set()),
                on_error=lambda e: (fast_box.setdefault('err', e), fast_done.set()),
            )

            # Cancel only the slow tab's request
            slow_token.cancel()

            self.assertTrue(slow_done.wait(timeout=3.0))
            self.assertTrue(fast_done.wait(timeout=3.0))
            self.assertEqual(slow_box['err'].error_type, 'cancelled')
            self.assertEqual(fast_box['resp'].status_code, 200)
            self.assertEqual(fast_box['resp'].body_text, 'fast')
        finally:
            client.close()

    def test_shutdown_during_active_request(self):
        """Closing HttpClient while a request is in flight must exit cleanly."""
        started = threading.Event()

        async def handler(_request):
            started.set()
            await asyncio.sleep(10.0)
            return httpx.Response(200, text='never')

        client = HttpClient(transport=httpx.MockTransport(handler))
        done = threading.Event()
        err_box = {}
        client.send_in_background(
            RequestConfig(url='https://api.example.com/hang'),
            on_success=lambda _r: done.set(),
            on_error=lambda e: (err_box.setdefault('err', e), done.set()),
        )
        self.assertTrue(started.wait(timeout=3.0))
        client.close()
        self.assertTrue(done.wait(timeout=3.0))
        self.assertEqual(err_box['err'].error_type, 'cancelled')

    def test_http_404_and_500_expose_body_and_headers(self):
        def handler(request):
            code = 404 if 'missing' in str(request.url) else 500
            return httpx.Response(
                code,
                headers={'X-Error-Code': f'E{code}', 'Content-Type': 'application/json'},
                json={'detail': f'error {code}'},
            )

        client = HttpClient(transport=httpx.MockTransport(handler))
        try:
            for path, expected in (('missing', 404), ('boom', 500)):
                res = asyncio.run(client.send(RequestConfig(url=f'https://api.example.com/{path}')))
                self.assertEqual(res.status_code, expected)
                self.assertIn(f'error {expected}', res.body_text)
                self.assertTrue(any(k.lower() == 'x-error-code' and v == f'E{expected}' for k, v in res.headers))
        finally:
            client.close()

    def test_parse_set_cookies(self):
        headers = [
            ('Content-Type', 'application/json'),
            ('Set-Cookie', 'session=abc123; HttpOnly; Secure; Path=/'),
            ('set-cookie', 'theme=dark; Max-Age=3600'),
        ]
        cookies = parse_set_cookies(headers)
        self.assertEqual(len(cookies), 2)
        self.assertEqual(cookies[0], ('session', 'abc123', 'HttpOnly; Secure; Path=/'))
        self.assertEqual(cookies[1], ('theme', 'dark', 'Max-Age=3600'))


if __name__ == '__main__':
    unittest.main()
