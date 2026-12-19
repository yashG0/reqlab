#!/usr/bin/env python3
"""Local benchmark HTTP server for ReqLab performance testing.

Endpoints:
  /json?mb=N      Pretty-printed JSON payload (~N MB)
  /oneline?mb=N   Minified single-line JSON payload (~N MB)
  /delay?s=N      Waits N seconds before responding
"""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sys
import time
from urllib.parse import parse_qs, urlparse


def _build_payload(target_mb: float, pretty: bool) -> bytes:
    target_bytes = max(1, int(target_mb * 1024 * 1024))
    chunk = {
        'id': 123456,
        'login': 'yashG0',
        'name': 'ReqLab Benchmark Item',
        'url': 'https://api.example.com/v1/items/123456',
        'tags': ['gtk4', 'libadwaita', 'httpx', 'sqlite'],
        'active': True,
    }
    encoded_item = json.dumps(chunk, indent=2 if pretty else None)
    sep = ',\n' if pretty else ','
    count = max(1, target_bytes // (len(encoded_item) + len(sep)))
    body = '[' + sep.join([encoded_item] * count) + ']'
    return body.encode('utf-8')


class PerfHandler(BaseHTTPRequestHandler):
    def log_message(self, _format, *_args):
        pass

    def do_GET(self):
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)

        if parsed.path == '/json':
            mb = float(qs.get('mb', ['1'])[0])
            data = _build_payload(mb, pretty=True)
            self._send(200, 'application/json', data)
        elif parsed.path == '/oneline':
            mb = float(qs.get('mb', ['1'])[0])
            data = _build_payload(mb, pretty=False)
            self._send(200, 'application/json', data)
        elif parsed.path == '/delay':
            delay = float(qs.get('s', ['1'])[0])
            time.sleep(min(delay, 60.0))
            data = json.dumps({'delayed_seconds': delay}).encode('utf-8')
            self._send(200, 'application/json', data)
        else:
            self._send(404, 'application/json', b'{"error":"not found"}')

    def _send(self, code: int, content_type: str, data: bytes):
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main():
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 18765
    server = ThreadingHTTPServer(('127.0.0.1', port), PerfHandler)
    print(f'Perf server listening on http://127.0.0.1:{port}')
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
