# ReqLab — Architecture & Implementation Notes

Detailed implementation notes kept out of the main `README.md`.

## Layering

- **`src/core/`** — UI-independent logic (no GTK / `gi` imports):
  - `http_client.py`: Single persistent background event loop (`reqlab-http-loop`) owning one reused `httpx.AsyncClient`, streaming responses with cancellation checks inside the byte loop, total wall-clock deadlines, per-request timeout overrides, and temp-file spill (>10 MB).
  - `request_builder.py`: Request configuration, query-param merging, header filtering, JSON formatting, and validation for `GET`, `POST`, `PUT`, `PATCH`, `DELETE`, `HEAD`, and `OPTIONS`.
  - `response_parser.py`: Language detection (`JSON`, `NDJSON`, `HTML`, `XML`, `SVG`, `RSS`, `ATOM`, `CSS`, `JS`, `TS`, `YAML`, `MD`, `CSV`, `TSV`, `SQL`, `FORM`, `TOML`, `SH`, `SSE`, `TEXT`), stdlib formatters (including HTML leaf-tag collapsing & inline `<style>` formatting), CSV preview parser, image MIME detection, `Set-Cookie` parsing, and preview/format/highlight safety guards (`MAX_PREVIEW_BYTES = 512 KB`, `MAX_FORMAT_BYTES = 256 KB`, `MAX_LONG_LINE_CHARS = 4,096`, `MAX_HIGHLIGHT_LINE_CHARS = 65,536`).
  - `variables.py`: `{{variable}}` substitution, unresolved-variable detection, and `Bearer` / `Basic` / `API Key` auth application.
  - `assertions.py`: Response assertions for `status`, `elapsed_ms`, `header`, `json_path`, and `body`.
  - `chaining.py`: JSONPath and header variable extraction for request chaining.
- **`src/database/`** — Thread-safe SQLite repository (`~/.local/share/reqlab/reqlab.db`):
  - `WAL` journal mode, `synchronous=NORMAL`, 16 MB cache, schema v2 indexes, keyset paging (`before_id`), blob-free `list_request_summaries()`, and 1,000-entry history retention cap (`prune_history(keep=1000)`).
- **`src/services/`**:
  - `secret_service.py`: `libsecret` (FreeDesktop Secret Service) integration.
  - `export_service.py`: cURL import/export, ReqLab native JSON, and Postman Collection v2.1 import.
- **`src/views/`** — GTK4 + Libadwaita UI:
  - `code_view.py`: Optional `GtkSourceView 5` editor/viewer with matching-bracket highlighting, auto-closing pairs, smart Enter, and automatic `Gtk.TextView` fallback.
  - `request_view.py`: Request tabs, method/URL bar, live JSON validation, Auth, Assertions, and Extract editors.
  - `response_view.py`: 2-row response chrome, persistent 60/40 draggable split, off-thread `parse_response()` worker, pulsing progress bar + live timer, status details popover (encoding, line count, dimensions & redirect chain), compact `.format-pill` badge, native `Gtk.Picture` **Preview** tab (images + dual SVG), virtualized `Gtk.ColumnView` **Table** tab (CSV/TSV), `Body` / `Headers` / `Cookies` tabs, `Formatted | Raw` toggle, `Wrap` toggle with inline minified-line warning icon, 200 ms debounced `Ctrl+F` find with match counts, `GLib.PRIORITY_LOW` chunked insertion with paused syntax highlighting & lazy `Body` rendering, and streaming file save.
  - `collections_view.py`, `history_view.py`, `environments_view.py`: Lazily constructed on first sidebar selection to keep cold start fast.

## Security & Secret Storage

- **Auth tab secrets** (`Bearer` token, `Basic` password, `API Key` value): Stored in `libsecret`; SQLite keeps only non-secret metadata and a `secret_ref` key (`include_secrets=False`).
- **Environment variables marked `Secret`**: Stored in `libsecret`; SQLite stores only a `__secret__:<ref>` placeholder.
- **History entries**: Store the **unresolved** `RequestConfig` (preserving `{{variables}}` placeholders) and `non_secret_auth`, never resolved `Authorization` headers injected by Auth or secret environment variables.
- **Collection exports (`reqlab-collection` JSON)**: Do not include `auth_config`, and export unresolved request templates.
- **cURL export**: Exports the unresolved `RequestConfig` from the editor.
- **Extract tab**: Supports a per-rule **Secret** lock toggle that stores extracted values in `libsecret` instead of plaintext SQLite. Extracting into an existing `Secret` environment variable always preserves its secret storage (never falls back to plaintext).
- **Raw custom headers**: Headers like `Authorization`, `Proxy-Authorization`, `X-Api-Key`, `X-Auth-Token`, `Cookie`, and `Set-Cookie` display an inline warning icon when given a plaintext value (not a `{{variable}}`), and **Export Collections** redacts them to `{{REDACTED}}` by default unless the user opts to include raw headers.

## Related Docs

- [decisions.md](decisions.md) — Key architecture and UI/UX decisions (`D1`–`D3`)
- [performance.md](performance.md) — Measured benchmarks and v1.8.0 optimization report
- [development-plan.md](development-plan.md) — Original roadmap
- [ui-ux-refinement-plan.md](ui-ux-refinement-plan.md) — UI/UX refinement plan
