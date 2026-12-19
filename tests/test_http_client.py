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


if __name__ == '__main__':
    unittest.main()
