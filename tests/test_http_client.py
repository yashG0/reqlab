"""Unit and mocked-transport tests for core.http_client."""

import asyncio
import unittest
from unittest.mock import patch

from src.core import http_client
from src.core.http_client import (
    CancellationToken,
    HttpClient,
    RequestError,
    classify_connect_error,
    prepare_request_kwargs,
)
from src.core.request_builder import KeyValueEntry, RequestConfig


class TestHttpClientHelpers(unittest.TestCase):
    def test_prepare_request_kwargs_sets_json_content_type(self):
        cfg = RequestConfig(
            method='POST',
            url='https://api.example.com/users',
            params=[KeyValueEntry('dry_run', '1', True)],
            body_mode='json',
            body='{"name":"Ada"}',
        )
        kwargs = prepare_request_kwargs(cfg)
        self.assertEqual(kwargs['method'], 'POST')
        self.assertEqual(kwargs['url'], 'https://api.example.com/users?dry_run=1')
        self.assertEqual(kwargs['headers']['Content-Type'], 'application/json')
        self.assertEqual(kwargs['content'], b'{"name":"Ada"}')

    def test_prepare_request_kwargs_respects_user_content_type(self):
        cfg = RequestConfig(
            method='POST',
            url='https://api.example.com/users',
            headers=[KeyValueEntry('content-type', 'application/merge-patch+json')],
            body_mode='json',
            body='{"name":"Ada"}',
        )
        kwargs = prepare_request_kwargs(cfg)
        self.assertEqual(kwargs['headers']['content-type'], 'application/merge-patch+json')
        self.assertNotIn('Content-Type', kwargs['headers'])

    def test_classify_connect_error(self):
        dns_err = classify_connect_error(Exception('[Errno -2] Name or service not known'))
        self.assertEqual(dns_err.error_type, 'dns')

        tls_err = classify_connect_error(Exception('SSL certificate verify failed'))
        self.assertEqual(tls_err.error_type, 'tls')

        conn_err = classify_connect_error(Exception('Connection refused'))
        self.assertEqual(conn_err.error_type, 'connection')

    def test_missing_httpx_raises_dependency_error(self):
        client = HttpClient()
        cfg = RequestConfig(method='GET', url='https://api.example.com')
        with patch.object(http_client, 'httpx', None):
            with self.assertRaises(RequestError) as ctx:
                asyncio.run(client.send(cfg))
        self.assertEqual(ctx.exception.error_type, 'dependency')

    def test_pre_cancelled_token(self):
        client = HttpClient()
        token = CancellationToken()
        token.cancel()
        cfg = RequestConfig(method='GET', url='https://api.example.com')

        fake_httpx = object() if http_client.httpx is None else http_client.httpx
        with patch.object(http_client, 'httpx', fake_httpx):
            with self.assertRaises(RequestError) as ctx:
                asyncio.run(client.send(cfg, cancel_token=token))
        self.assertEqual(ctx.exception.error_type, 'cancelled')


@unittest.skipUnless(http_client.httpx is not None, 'httpx is not installed')
class TestHttpClientMockTransport(unittest.TestCase):
    def test_success_response_captured(self):
        httpx = http_client.httpx

        def handler(request):
            self.assertEqual(request.method, 'GET')
            self.assertEqual(str(request.url), 'https://api.example.com/hello?a=1')
            return httpx.Response(
                200,
                headers={'Content-Type': 'application/json', 'X-Test': 'yes'},
                json={'message': 'ok'},
            )

        client = HttpClient(transport=httpx.MockTransport(handler))
        cfg = RequestConfig(
            method='GET',
            url='https://api.example.com/hello',
            params=[KeyValueEntry('a', '1')],
        )
        res = asyncio.run(client.send(cfg))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.reason_phrase, 'OK')
        self.assertIn('application/json', res.content_type)
        self.assertIn('"message":"ok"', res.body_text.replace(' ', ''))
        self.assertGreaterEqual(res.elapsed_ms, 0.0)
        self.assertEqual(res.size_bytes, len(res.body_bytes))

    def test_http_error_status_returned_as_response(self):
        httpx = http_client.httpx
        transport = httpx.MockTransport(
            lambda _req: httpx.Response(404, json={'error': 'not found'})
        )
        client = HttpClient(transport=transport)
        res = asyncio.run(client.send(RequestConfig(url='https://api.example.com/missing')))
        self.assertEqual(res.status_code, 404)
        self.assertEqual(res.reason_phrase, 'Not Found')

    def test_timeout_error_mapped(self):
        httpx = http_client.httpx

        def handler(request):
            raise httpx.ReadTimeout('timed out', request=request)

        client = HttpClient(transport=httpx.MockTransport(handler))
        with self.assertRaises(RequestError) as ctx:
            asyncio.run(client.send(RequestConfig(url='https://api.example.com/slow'), timeout=0.5))
        self.assertEqual(ctx.exception.error_type, 'timeout')

    def test_text_only_multipart_sent_as_multipart_with_repeated_keys(self):
        httpx = http_client.httpx
        captured = {}

        def handler(request):
            captured['content_type'] = request.headers.get('content-type', '')
            captured['body'] = request.content
            return httpx.Response(200, text='ok')

        client = HttpClient(transport=httpx.MockTransport(handler))
        cfg = RequestConfig(
            method='POST',
            url='https://api.example.com/upload',
            body_mode='multipart',
            body='name=Ada\ntag=one\ntag=two',
        )
        res = asyncio.run(client.send(cfg))
        self.assertEqual(res.status_code, 200)
        self.assertIn('multipart/form-data', captured['content_type'])
        raw = captured['body'].decode('utf-8', errors='replace')
        self.assertIn('name="name"', raw)
        self.assertIn('Ada', raw)
        self.assertIn('one', raw)
        self.assertIn('two', raw)

    def test_cleanup_response_temp_file_deletes_once_safely(self):
        import os
        import tempfile
        from src.core.http_client import ResponseData, cleanup_response_temp_file

        fd, path = tempfile.mkstemp(prefix='reqlab-test-', suffix='.bin')
        os.write(fd, b'large-body')
        os.close(fd)
        resp = ResponseData(
            status_code=200,
            reason_phrase='OK',
            headers=[],
            body_bytes=b'large-body',
            body_text='large-body',
            content_type='application/octet-stream',
            elapsed_ms=1.0,
            size_bytes=10,
            url='https://api.example.com/big',
            temp_file_path=path,
        )
        self.assertTrue(os.path.exists(path))
        cleanup_response_temp_file(resp)
        self.assertFalse(os.path.exists(path))
        self.assertEqual(resp.temp_file_path, '')
        # Calling again or on None must be a safe no-op
        cleanup_response_temp_file(resp)
        cleanup_response_temp_file(None)

    def test_cookies_clear_and_disable_persistence(self):
        import threading
        httpx = http_client.httpx
        seen_cookies = []

        def handler(request):
            seen_cookies.append(request.headers.get('cookie', ''))
            return httpx.Response(200, headers={'Set-Cookie': 'sid=abc123; Path=/'}, text='ok')

        client = HttpClient(transport=httpx.MockTransport(handler))
        try:
            def send_one():
                done = threading.Event()
                client.send_in_background(
                    RequestConfig(url='https://api.example.com/cookies'),
                    on_success=lambda _r: done.set(),
                    on_error=lambda _e: done.set(),
                )
                self.assertTrue(done.wait(timeout=3.0))

            send_one()
            send_one()
            # Default: cookie carries over
            self.assertIn('sid=abc123', seen_cookies[1])

            # clear_cookies wipes the jar
            client.clear_cookies()
            send_one()
            self.assertEqual(seen_cookies[2], '')

            # Disabling cookie storage prevents future carry-over
            client.set_store_cookies(False)
            send_one()
            self.assertEqual(seen_cookies[3], '')
        finally:
            client.close()

    def test_missing_upload_file_raises_request_error_and_closes_opened_handles(self):
        import os
        import tempfile
        from pathlib import Path
        opened_handles = []
        real_open = open

        def tracking_open(path, mode='r', *args, **kwargs):
            fh = real_open(path, mode, *args, **kwargs)
            if 'b' in mode:
                opened_handles.append(fh)
            return fh

        with tempfile.TemporaryDirectory() as tmpdir:
            good_file = Path(tmpdir) / 'good.txt'
            good_file.write_bytes(b'ok')
            missing_file = Path(tmpdir) / 'does-not-exist.bin'

            cfg = RequestConfig(
                method='POST',
                url='https://api.example.com/upload',
                body_mode='multipart',
                body=f'first=@{good_file}\nsecond=@{missing_file}',
            )
            with patch('builtins.open', side_effect=tracking_open):
                with self.assertRaises(RequestError) as ctx:
                    prepare_request_kwargs(cfg)

            self.assertEqual(ctx.exception.error_type, 'file')
            self.assertIn(str(missing_file), ctx.exception.message)
            self.assertEqual(len(opened_handles), 1)
            self.assertTrue(opened_handles[0].closed)


if __name__ == '__main__':
    unittest.main()
