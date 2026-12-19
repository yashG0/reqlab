# http_client.py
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

"""UI-independent asynchronous HTTP execution engine built on httpx."""

import asyncio
from dataclasses import dataclass
import logging
import os
import tempfile
import threading
import time
from typing import Any, Callable

from .request_builder import RequestConfig, build_headers_dict, build_url_with_params

logger = logging.getLogger('reqlab.http_client')

try:
    import httpx
except ImportError:  # pragma: no cover - exercised in environments without httpx
    httpx = None  # type: ignore[assignment]

DEFAULT_TIMEOUT_SECONDS = 30.0
SPILL_THRESHOLD_BYTES = 10 * 1024 * 1024  # 10 MB: stream larger bodies to temp file


@dataclass
class ResponseData:
    """Captured HTTP response independent of GTK or httpx objects."""

    status_code: int
    reason_phrase: str
    headers: list[tuple[str, str]]
    body_bytes: bytes
    body_text: str
    content_type: str
    elapsed_ms: float
    size_bytes: int
    url: str
    http_version: str = ''
    redirect_count: int = 0
    redirect_urls: list[str] = None  # type: ignore[assignment]
    temp_file_path: str = ''

    def __post_init__(self):
        if self.redirect_urls is None:
            self.redirect_urls = []


class RequestError(Exception):
    """Structured error raised when an HTTP request fails."""

    def __init__(self, error_type: str, message: str, details: str = ''):
        super().__init__(message)
        self.error_type = error_type
        self.message = message
        self.details = details


class CancellationToken:
    """Thread-safe cancellation token for in-flight HTTP requests."""

    def __init__(self):
        self._event = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task[Any] | None = None
        self._lock = threading.Lock()

    def attach_task(self, loop: asyncio.AbstractEventLoop, task: asyncio.Task[Any]):
        with self._lock:
            self._loop = loop
            self._task = task
            if self._event.is_set():
                loop.call_soon_threadsafe(task.cancel)

    def cancel(self):
        """Request cancellation of the attached async operation."""
        with self._lock:
            self._event.set()
            if self._loop is not None and self._task is not None and not self._task.done():
                self._loop.call_soon_threadsafe(self._task.cancel)

    def is_cancelled(self) -> bool:
        return self._event.is_set()


def _parse_key_value_lines(raw_body: str) -> list[tuple[str, str]]:
    """Parse newline-delimited key=value pairs for form/multipart bodies."""
    pairs: list[tuple[str, str]] = []
    for line in raw_body.splitlines():
        stripped = line.strip()
        if not stripped or '=' not in stripped:
            continue
        key, value = stripped.split('=', 1)
        if key.strip():
            pairs.append((key.strip(), value.strip()))
    return pairs


def prepare_request_kwargs(config: RequestConfig) -> dict[str, Any]:
    """Translate a RequestConfig into keyword arguments for httpx.AsyncClient.request."""
    url = build_url_with_params(config.url, config.params)
    headers = build_headers_dict(config.headers)

    kwargs: dict[str, Any] = {
        'method': config.method,
        'url': url,
        'headers': headers,
    }

    if config.body_mode == 'form' and config.body:
        kwargs['data'] = dict(_parse_key_value_lines(config.body))
    elif config.body_mode == 'multipart' and config.body:
        data_fields: dict[str, str] = {}
        files_fields: dict[str, Any] = {}
        for key, value in _parse_key_value_lines(config.body):
            if value.startswith('@') and len(value) > 1:
                file_path = value[1:]
                files_fields[key] = (file_path.split('/')[-1], open(file_path, 'rb'))
            else:
                data_fields[key] = value
        if data_fields:
            kwargs['data'] = data_fields
        if files_fields:
            kwargs['files'] = files_fields
    elif config.body_mode != 'none' and config.body:
        kwargs['content'] = config.body.encode('utf-8')
        if config.body_mode == 'json':
            has_content_type = any(k.lower() == 'content-type' for k in headers)
            if not has_content_type:
                headers['Content-Type'] = 'application/json'

    return kwargs


def classify_connect_error(exc: Exception) -> RequestError:
    """Classify connection errors into dns, tls, or generic connection errors."""
    raw = str(exc)
    lowered = raw.lower()

    if any(token in lowered for token in ('ssl', 'tls', 'certificate', 'cert ')):
        return RequestError(
            error_type='tls',
            message='TLS/SSL error: could not verify a secure connection.',
            details=raw,
        )
    if any(
        token in lowered
        for token in (
            'name or service not known',
            'nodename nor servname',
            'temporary failure in name resolution',
            'getaddrinfo failed',
            'gaierror',
            'dns',
        )
    ):
        return RequestError(
            error_type='dns',
            message='DNS lookup failed: could not resolve host.',
            details=raw,
        )
    return RequestError(
        error_type='connection',
        message='Connection failed: could not reach server.',
        details=raw,
    )


def _decode_body(body_bytes: bytes, encoding: str | None) -> str:
    """Decode response bytes safely without raising UnicodeDecodeError."""
    chosen = encoding or 'utf-8'
    try:
        return body_bytes.decode(chosen)
    except (LookupError, UnicodeDecodeError):
        return body_bytes.decode('utf-8', errors='replace')


class HttpClient:
    """Asynchronous HTTP client powered by httpx with connection reuse and streaming."""

    def __init__(self, transport: Any = None, default_timeout: float = DEFAULT_TIMEOUT_SECONDS):
        self._transport = transport
        self.default_timeout = default_timeout
        self._shared_client: Any = None
        self._shared_follow_redirects: bool | None = None

    @staticmethod
    def is_available() -> bool:
        """Return True if httpx is installed and importable."""
        return httpx is not None

    async def _get_or_create_client(self, follow_redirects: bool) -> Any:
        if (
            self._shared_client is None
            or self._shared_client.is_closed
            or self._shared_follow_redirects != follow_redirects
        ):
            if self._shared_client is not None and not self._shared_client.is_closed:
                await self._shared_client.aclose()
            self._shared_client = httpx.AsyncClient(
                transport=self._transport,
                follow_redirects=follow_redirects,
            )
            self._shared_follow_redirects = follow_redirects
        return self._shared_client

    async def _read_stream_with_spill(
        self,
        response: Any,
        cancel_token: CancellationToken | None,
    ) -> tuple[bytes, int, str]:
        """Stream response body; spill to a temp file when exceeding SPILL_THRESHOLD_BYTES."""
        chunks: list[bytes] = []
        total_size = 0
        temp_path = ''
        temp_file = None

        try:
            async for chunk in response.aiter_bytes(chunk_size=65536):
                if cancel_token is not None and cancel_token.is_cancelled():
                    raise asyncio.CancelledError()
                total_size += len(chunk)
                if temp_file is not None:
                    temp_file.write(chunk)
                elif total_size > SPILL_THRESHOLD_BYTES:
                    fd, temp_path = tempfile.mkstemp(prefix='reqlab-resp-', suffix='.bin')
                    temp_file = os.fdopen(fd, 'wb')
                    for prev in chunks:
                        temp_file.write(prev)
                    chunks.clear()
                    temp_file.write(chunk)
                else:
                    chunks.append(chunk)
        except Exception:
            if temp_file is not None:
                temp_file.close()
                if temp_path and os.path.exists(temp_path):
                    os.unlink(temp_path)
            raise
        finally:
            if temp_file is not None:
                temp_file.close()

        if temp_path:
            # Keep only the first 512 KB in memory for preview; full body lives in temp_path
            with open(temp_path, 'rb') as fh:
                preview_bytes = fh.read(512 * 1024)
            return preview_bytes, total_size, temp_path

        body_bytes = b''.join(chunks)
        chunks.clear()
        return body_bytes, total_size, ''

    async def send(
        self,
        config: RequestConfig,
        timeout: float | None = None,
        cancel_token: CancellationToken | None = None,
        follow_redirects: bool = True,
    ) -> ResponseData:
        """Send an HTTP request asynchronously with streaming and return ResponseData."""
        if httpx is None:
            raise RequestError(
                error_type='dependency',
                message='httpx is not installed. Install it with: sudo pacman -S python-httpx',
            )

        if cancel_token is not None and cancel_token.is_cancelled():
            raise RequestError(error_type='cancelled', message='Request cancelled.')

        req_kwargs = prepare_request_kwargs(config)
        if timeout == 0:
            effective_timeout = None
        else:
            effective_timeout = self.default_timeout if timeout is None else timeout
        req_kwargs['timeout'] = effective_timeout
        start = time.perf_counter()

        logger.debug('Sending %s %s', req_kwargs['method'], req_kwargs['url'])

        temp_path = ''
        try:
            async def _execute():
                client = await self._get_or_create_client(follow_redirects)
                async with client.stream(**req_kwargs) as response:
                    b_bytes, b_size, t_path = await self._read_stream_with_spill(
                        response, cancel_token
                    )
                    return response, b_bytes, b_size, t_path

            if effective_timeout is not None:
                async with asyncio.timeout(effective_timeout):
                    response, body_bytes, total_size, temp_path = await _execute()
            else:
                response, body_bytes, total_size, temp_path = await _execute()
        except TimeoutError as exc:
            logger.warning('Request deadline exceeded: %s %s', req_kwargs['method'], req_kwargs['url'])
            raise RequestError(
                error_type='timeout',
                message=f'Request timed out after {effective_timeout:g}s (total deadline).',
                details=str(exc),
            ) from exc
        except asyncio.CancelledError as exc:
            logger.info('Request cancelled: %s %s', req_kwargs['method'], req_kwargs['url'])
            raise RequestError(error_type='cancelled', message='Request cancelled.') from exc
        except httpx.TimeoutException as exc:
            logger.warning('Request timed out: %s %s', req_kwargs['method'], req_kwargs['url'])
            raise RequestError(
                error_type='timeout',
                message=f'Request timed out after {effective_timeout:g}s.',
                details=str(exc),
            ) from exc
        except httpx.ConnectError as exc:
            err = classify_connect_error(exc)
            logger.warning('%s error: %s', err.error_type, err.details)
            raise err from exc
        except httpx.HTTPError as exc:
            logger.warning('HTTP transport error: %s', exc)
            raise RequestError(
                error_type='http',
                message=f'HTTP error: {exc}',
                details=str(exc),
            ) from exc
        finally:
            files_arg = req_kwargs.get('files')
            if isinstance(files_arg, dict):
                for file_tuple in files_arg.values():
                    if isinstance(file_tuple, tuple) and len(file_tuple) >= 2:
                        handle = file_tuple[1]
                        if hasattr(handle, 'close'):
                            handle.close()

        elapsed_ms = (time.perf_counter() - start) * 1000.0
        headers_list = list(response.headers.multi_items())
        content_type = response.headers.get('content-type', '')
        body_text = _decode_body(body_bytes, response.encoding)

        logger.info(
            'Response %d %s (%d bytes, %.1f ms%s)',
            response.status_code,
            response.reason_phrase,
            total_size,
            elapsed_ms,
            ', spilled' if temp_path else '',
        )

        redirect_urls = [str(r.url) for r in getattr(response, 'history', [])]
        return ResponseData(
            status_code=response.status_code,
            reason_phrase=response.reason_phrase,
            headers=headers_list,
            body_bytes=body_bytes,
            body_text=body_text,
            content_type=content_type,
            elapsed_ms=elapsed_ms,
            size_bytes=total_size,
            url=str(response.url),
            http_version=response.http_version,
            redirect_count=len(redirect_urls),
            redirect_urls=redirect_urls,
            temp_file_path=temp_path,
        )

    def send_in_background(
        self,
        config: RequestConfig,
        on_success: Callable[[ResponseData], None],
        on_error: Callable[[RequestError], None],
        timeout: float | None = None,
        cancel_token: CancellationToken | None = None,
        follow_redirects: bool = True,
    ) -> threading.Thread:
        """Execute a request on a background daemon thread without blocking the UI."""
        token = cancel_token or CancellationToken()

        def worker():
            async def runner():
                loop = asyncio.get_running_loop()
                task = asyncio.create_task(
                    self.send(
                        config,
                        timeout=timeout,
                        cancel_token=token,
                        follow_redirects=follow_redirects,
                    )
                )
                token.attach_task(loop, task)
                return await task

            try:
                result = asyncio.run(runner())
            except RequestError as err:
                on_error(err)
            except Exception as exc:  # pragma: no cover - defensive fallback
                logger.exception('Unexpected error during HTTP request')
                on_error(
                    RequestError(
                        error_type='unknown',
                        message=f'Unexpected error: {exc}',
                        details=str(exc),
                    )
                )
            else:
                on_success(result)

        thread = threading.Thread(target=worker, daemon=True, name='reqlab-http')
        thread.start()
        return thread
