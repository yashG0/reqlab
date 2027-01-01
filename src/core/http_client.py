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

"""UI-independent async HTTP execution engine with a single owned event loop."""

import asyncio
from concurrent.futures import Future
from dataclasses import dataclass, field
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
SPILL_THRESHOLD_BYTES = 10 * 1024 * 1024  # 10 MB: spill larger bodies to temp file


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
    encoding: str = 'utf-8'
    redirect_count: int = 0
    redirect_urls: list[str] = field(default_factory=list)
    temp_file_path: str = ''


def cleanup_response_temp_file(response: ResponseData | None) -> None:
    """Delete a spilled response temp file if present, safe to call repeatedly."""
    if response is None or not response.temp_file_path:
        return
    path = response.temp_file_path
    response.temp_file_path = ''
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    except OSError as exc:
        logger.debug('Failed to remove temp response file %s: %s', path, exc)


class RequestError(Exception):
    """Structured error raised when an HTTP request fails."""

    def __init__(self, error_type: str, message: str, details: str = ''):
        super().__init__(message)
        self.error_type = error_type
        self.message = message
        self.details = details


class CancellationToken:
    """Thread-safe cancellation token tied to a single request's future/task."""

    def __init__(self):
        self._event = threading.Event()
        self._future: Future[Any] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._task: asyncio.Task[Any] | None = None
        self._lock = threading.Lock()

    def attach_future(self, future: Future[Any]):
        with self._lock:
            self._future = future
            if self._event.is_set():
                future.cancel()

    def attach_task(self, loop: asyncio.AbstractEventLoop, task: asyncio.Task[Any]):
        with self._lock:
            self._loop = loop
            self._task = task
            if self._event.is_set():
                loop.call_soon_threadsafe(task.cancel)

    def cancel(self):
        """Request cancellation of only this token's operation."""
        with self._lock:
            self._event.set()
            if self._future is not None and not self._future.done():
                self._future.cancel()
            if self._loop is not None and self._task is not None and not self._task.done():
                self._loop.call_soon_threadsafe(self._task.cancel)

    def is_cancelled(self) -> bool:
        return self._event.is_set()


def _parse_key_value_lines(raw_body: str) -> list[tuple[str, str]]:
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
    """Translate a RequestConfig into keyword arguments for httpx.AsyncClient.stream."""
    url = build_url_with_params(config.url, config.params)
    headers = build_headers_dict(config.headers)

    kwargs: dict[str, Any] = {
        'method': config.method,
        'url': url,
        'headers': headers,
    }

    if config.body_mode == 'form' and config.body:
        kwargs['data'] = _parse_key_value_lines(config.body)
    elif config.body_mode == 'multipart' and config.body:
        files_parts: list[tuple[str, Any]] = []
        opened_files: list[Any] = []
        try:
            for key, value in _parse_key_value_lines(config.body):
                if value.startswith('@') and len(value) > 1:
                    file_path = value[1:]
                    try:
                        fh = open(file_path, 'rb')
                    except FileNotFoundError as exc:
                        raise RequestError(
                            error_type='file',
                            message=f'Upload file not found: {file_path}',
                            details=str(exc),
                        ) from exc
                    except OSError as exc:
                        raise RequestError(
                            error_type='file',
                            message=f'Could not open upload file "{file_path}": {exc.strerror or exc}',
                            details=str(exc),
                        ) from exc
                    opened_files.append(fh)
                    files_parts.append((key, (os.path.basename(file_path), fh)))
                else:
                    # (None, value) forces httpx to emit a multipart/form-data part even for text-only bodies.
                    files_parts.append((key, (None, value)))
        except Exception:
            for fh in opened_files:
                try:
                    fh.close()
                except OSError:
                    pass
            raise
        if files_parts:
            kwargs['files'] = files_parts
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
    chosen = encoding or 'utf-8'
    try:
        return body_bytes.decode(chosen)
    except (LookupError, UnicodeDecodeError):
        return body_bytes.decode('utf-8', errors='replace')


class HttpClient:
    """Async HTTP client owning one dedicated background event loop.

    All background requests execute concurrently on that single loop so shared
    httpx.AsyncClient connection pools are never accessed from a closed loop.
    """

    def __init__(
        self,
        transport: Any = None,
        default_timeout: float = DEFAULT_TIMEOUT_SECONDS,
        store_cookies: bool = True,
    ):
        self._transport = transport
        self.default_timeout = default_timeout
        self._store_cookies = bool(store_cookies)

        # Owned background loop state
        self._loop_lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._loop_thread: threading.Thread | None = None
        self._loop_ready = threading.Event()
        self._clients: dict[bool, Any] = {}  # keyed by follow_redirects
        self._closing = False

    @staticmethod
    def is_available() -> bool:
        return httpx is not None

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        with self._loop_lock:
            if self._closing:
                raise RequestError(error_type='cancelled', message='HTTP client is shutting down.')
            if self._loop is not None and self._loop.is_running():
                return self._loop

            self._loop_ready.clear()

            def run_loop():
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                self._loop = loop
                self._loop_ready.set()
                try:
                    loop.run_forever()
                finally:
                    # Cancel any remaining tasks before closing the loop
                    pending = asyncio.all_tasks(loop)
                    for task in pending:
                        task.cancel()
                    if pending:
                        loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                    loop.run_until_complete(loop.shutdown_asyncgens())
                    loop.close()
                    self._loop = None

            self._loop_thread = threading.Thread(
                target=run_loop,
                daemon=True,
                name='reqlab-http-loop',
            )
            self._loop_thread.start()

        self._loop_ready.wait(timeout=5.0)
        if self._loop is None:
            raise RequestError(error_type='unknown', message='Failed to start HTTP event loop.')
        return self._loop

    def set_store_cookies(self, enabled: bool) -> None:
        """Enable or disable persisting Set-Cookie headers across requests."""
        self._store_cookies = bool(enabled)
        if not self._store_cookies:
            self.clear_cookies()

    def clear_cookies(self) -> None:
        """Clear all cookies stored across shared httpx clients."""
        with self._loop_lock:
            loop = self._loop

        if loop is not None and loop.is_running():
            async def _clear():
                for client in list(self._clients.values()):
                    if not client.is_closed:
                        client.cookies.clear()

            try:
                fut = asyncio.run_coroutine_threadsafe(_clear(), loop)
                fut.result(timeout=2.0)
            except Exception as exc:
                logger.debug('Failed to clear cookies: %s', exc)
        else:
            for client in list(self._clients.values()):
                if not client.is_closed:
                    client.cookies.clear()

    async def _get_client(self, follow_redirects: bool) -> Any:
        # Only reuse persistent clients when executing on our dedicated loop.
        running_loop = asyncio.get_running_loop()
        if self._loop is not None and running_loop is self._loop:
            client = self._clients.get(follow_redirects)
            if client is None or client.is_closed:
                client = httpx.AsyncClient(
                    transport=self._transport,
                    follow_redirects=follow_redirects,
                )
                self._clients[follow_redirects] = client
            return client
        # Direct asyncio.run(client.send(...)) callers get an ephemeral client bound to their loop.
        return None

    async def _read_stream_with_spill(
        self,
        response: Any,
        cancel_token: CancellationToken | None,
    ) -> tuple[bytes, int, str]:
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

        ephemeral_client = None
        active_client = None
        try:
            shared = await self._get_client(follow_redirects)
            if shared is None:
                ephemeral_client = httpx.AsyncClient(
                    transport=self._transport,
                    follow_redirects=follow_redirects,
                )
                active_client = ephemeral_client
            else:
                active_client = shared

            if not self._store_cookies:
                active_client.cookies.clear()

            async def _execute():
                async with active_client.stream(**req_kwargs) as response:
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
        except asyncio.CancelledError:
            logger.info('Request cancelled: %s %s', req_kwargs['method'], req_kwargs['url'])
            raise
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
            if not self._store_cookies and active_client is not None and not active_client.is_closed:
                active_client.cookies.clear()
            if ephemeral_client is not None:
                await ephemeral_client.aclose()
            files_arg = req_kwargs.get('files')
            if isinstance(files_arg, dict):
                items = list(files_arg.values())
            elif isinstance(files_arg, list):
                items = [entry[1] for entry in files_arg if isinstance(entry, tuple) and len(entry) >= 2]
            else:
                items = []
            for file_tuple in items:
                if isinstance(file_tuple, tuple) and len(file_tuple) >= 2:
                    handle = file_tuple[1]
                    if hasattr(handle, 'close'):
                        handle.close()

        elapsed_ms = (time.perf_counter() - start) * 1000.0
        headers_list = list(response.headers.multi_items())
        content_type = response.headers.get('content-type', '')
        encoding = response.encoding or 'utf-8'
        body_text = _decode_body(body_bytes, encoding)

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
            encoding=encoding,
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
    ) -> Future[Any] | None:
        """Schedule a request concurrently on the owned background event loop."""
        token = cancel_token or CancellationToken()
        try:
            loop = self._ensure_loop()
        except RequestError as err:
            on_error(err)
            return None

        future = asyncio.run_coroutine_threadsafe(
            self.send(
                config,
                timeout=timeout,
                cancel_token=token,
                follow_redirects=follow_redirects,
            ),
            loop,
        )
        token.attach_future(future)

        def _done(fut: Future[Any]):
            if fut.cancelled():
                on_error(RequestError(error_type='cancelled', message='Request cancelled.'))
                return
            exc = fut.exception()
            if exc is not None:
                if isinstance(exc, RequestError):
                    on_error(exc)
                else:
                    logger.exception('Unexpected error during HTTP request', exc_info=exc)
                    on_error(
                        RequestError(
                            error_type='unknown',
                            message=f'Unexpected error: {exc}',
                            details=str(exc),
                        )
                    )
            else:
                on_success(fut.result())

        future.add_done_callback(_done)
        return future

    def close(self):
        """Cleanly close shared httpx clients, cancel pending tasks, and stop the loop."""
        with self._loop_lock:
            self._closing = True
            loop = self._loop
            thread = self._loop_thread

        if loop is not None and loop.is_running():
            async def _shutdown_clients():
                for client in list(self._clients.values()):
                    if not client.is_closed:
                        await client.aclose()
                self._clients.clear()

            try:
                fut = asyncio.run_coroutine_threadsafe(_shutdown_clients(), loop)
                fut.result(timeout=2.0)
            except Exception as exc:
                logger.debug('Client shutdown warning: %s', exc)
            finally:
                loop.call_soon_threadsafe(loop.stop)

        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
