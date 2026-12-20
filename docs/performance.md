# ReqLab — Performance Report

**Measured on:** Python 3.14 · GTK 4.24 · Libadwaita 1.10 · Linux x86_64
**Harness:** `scripts/perf/server.py`, `scripts/perf/seed_db.py`, `scripts/perf/bench.py`

## Budget vs. Baseline vs. Final

| Metric | Budget | Baseline | Final | Notes |
| --- | --- | --- | --- | --- |
| Cold start to usable window | < 1000 ms | ~87 ms import (`Gtk` + `src.window`) | Lazy view init on first visit | Collections, History, Environments no longer built before `win.present()` |
| 1 MB JSON send + parse | < 300 ms | 40.7 ms (`40.0` net + `0.7` parse) | **42.1 ms** (`41.5` net + `0.6` parse) | Reused `AsyncClient` + streaming |
| 10 MB JSON send + parse | < 3000 ms | 39.6 ms (`36.4` net + `3.1` parse) | **39.7 ms** (`36.1` net + `3.6` parse) | Streamed + 512 KB preview guard |
| 50 MB+ response | No freeze | Buffers full body in RAM | **Spills to temp file (>10 MB)** | Chunked (~64 KB) `GLib.idle_add` buffer insertion |
| History page (100k rows DB) | < 200 ms | 1.1 ms query (`LIMIT 200`) | **1.11 ms** keyset (`before_id=50000`) | SQLite `WAL`, schema v2 indexes, 1000-row retention cap |
| Collections load (10k requests) | < 50 ms | **52.82 ms** *(over budget)* | **23.96 ms** (`list_request_summaries`) | **2.2× faster** — skips body/params/headers blobs |
| 20 MB response peak RSS | Near baseline | **424.6 MB** peak RSS | **85.4 MB** peak (`80.5 MB` before) | **5× lower peak RSS** via streaming + temp-file spill |
| 2.32 MB JSON (18k objects) Tree | < 50 ms UI block | Truncated unformatted text | **18.6 ms** off-thread parse · **1.7 ms** tree mount | Lazy `Gtk.TreeListModel` (`MAX_TREE_JSON_BYTES = 5 MB`, 500 children/node) |
| Minified HTML (~58 KB + 17.5 KB line) | Smooth 60 FPS | Pango wrap stall | **12.8 ms** off-thread format · **2.5 ms** initial highlight | Wrap disabled > 4,096 chars; `GLib.PRIORITY_LOW` chunked insert |
| 600-row CSV Table | < 50 ms | Raw text dump | **0.3 ms** parse | Virtualized `Gtk.ColumnView` + `Gio.ListStore` |

## Top 10 Slowest Imports (`python3 -X importtime`)

| # | Module | Self (µs) | Cumulative (µs) |
| - | --- | ---: | ---: |
| 1 | `gi.repository.Gtk` | 41,331 | 41,816 |
| 2 | `src.database.models` | 3,184 | 3,257 |
| 3 | `src.window` | 3,052 | 45,082 |
| 4 | `_colorize` | 3,039 | 8,047 |
| 5 | `src.services.secret_service` | 2,655 | 2,795 |
| 6 | `http.cookiejar` | 2,357 | 2,963 |
| 7 | `asyncio.sslproto` | 2,131 | 2,399 |
| 8 | `typing` | 1,746 | 1,773 |
| 9 | `inspect` | 1,510 | 4,035 |
| 10 | `_ssl` | 1,469 | 1,469 |

## Key Optimizations Shipped (v1.8.0)

1. **HTTP pipeline (`src/core/http_client.py`):** Persistent `httpx.AsyncClient` reuse, `client.stream()` with cancellation checks inside the byte loop, and 10 MB temp-file spill keeping only 512 KB in RAM for preview.
2. **Response rendering (`src/views/response_view.py`):** Chunked (~64 KB) `GLib.idle_add` text buffer insertion (generation-guarded against stale inserts), 200 ms debounced find-in-response, and streaming save via `shutil.copyfile` for spilled responses.
3. **Database (`src/database/connection.py`, `src/database/repository.py`):** `WAL`, `synchronous=NORMAL`, 16 MB `cache_size`, `temp_store=MEMORY`, schema v2 indexes (`idx_history_id_desc`, `idx_history_method_status`, `idx_requests_collection_name`), keyset paging (`before_id`), `prune_history(keep=1000)`, and blob-free `list_request_summaries()`.
4. **Startup (`src/window.py`):** Lazy creation of `CollectionsView`, `HistoryView`, and `EnvironmentsView` on first sidebar selection.
