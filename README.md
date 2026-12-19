<div align="center">

  <img src="data/icons/hicolor/scalable/apps/me.yashgaurkar.ReqLab.svg" alt="ReqLab Logo" width="112" height="112" />

  <h1>ReqLab</h1>

  <p><strong>Explore. Test. Understand.</strong></p>
  <p>A lightweight, fast, native GNOME REST API testing workbench built with Python 3, GTK4, Libadwaita, <code>httpx</code>, and SQLite.</p>

  <p>
    <a href="https://github.com/yashG0/reqlab/releases/tag/v2.0.0"><img src="https://img.shields.io/badge/version-2.0.0-3584e4?style=flat-square" alt="Version 2.0.0" /></a>
    <img src="https://img.shields.io/badge/platform-Linux-2d2d2d?style=flat-square&logo=linux&logoColor=white" alt="Platform Linux" />
    <img src="https://img.shields.io/badge/UI-GTK4%20%2B%20Libadwaita-4a86cf?style=flat-square&logo=gnome&logoColor=white" alt="GTK4 + Libadwaita" />
    <img src="https://img.shields.io/badge/python-3.11%2B-3776ab?style=flat-square&logo=python&logoColor=white" alt="Python 3" />
    <a href="COPYING"><img src="https://img.shields.io/badge/license-GPL--3.0--or--later-green?style=flat-square" alt="GPL-3.0-or-later" /></a>
  </p>

  <p>
    <a href="#screenshots">Screenshots</a> ·
    <a href="#features">Features</a> ·
    <a href="#installation">Installation</a> ·
    <a href="#keyboard-shortcuts">Shortcuts</a> ·
    <a href="#testing">Testing</a>
  </p>

</div>

---

## Screenshots

### Request Workbench — Dark & Light Modes

| Dark Mode | Light Mode |
| :---: | :---: |
| ![ReqLab Request Workbench Dark](asserts/ss/Screenshot%20From%202026-12-19%2018-11-21.png) | ![ReqLab Request Workbench Light](asserts/ss/Screenshot%20From%202026-12-19%2018-11-40.png) |

### Collections, History & Environments

| Collections | History |
| :---: | :---: |
| ![ReqLab Collections](asserts/ss/Screenshot%20From%202026-12-19%2018-11-24.png) | ![ReqLab History](asserts/ss/Screenshot%20From%202026-12-19%2018-11-25.png) |

<div align="center">
  <img src="asserts/ss/Screenshot%20From%202026-12-19%2018-11-27.png" alt="ReqLab Environments" width="85%" />
  <br />
  <sub><em>Structured Environments editor with Text/Secret variable types and inline editing</em></sub>
</div>

---

## Features

- **Native GNOME Design** — Built with GTK4 + Libadwaita, adaptive collapsible sidebar (`F9`), restrained system accent color support, and System / Light / Dark themes.
- **Multiple Request Tabs** — Work across multiple requests with `AdwTabView` / `AdwTabBar` (`Ctrl+T`, `Ctrl+W`, `Ctrl+Shift+T` reopen closed, `Ctrl+Tab`, `Ctrl+1`–`9`), smart `METHOD /path` titles, `•` dirty indicator, and adaptive context menu (`Duplicate`, `Close Other`, `Close Right`, `Close All`).
- **HTTP Request Builder** — Supports `GET`, `POST`, `PUT`, `PATCH`, `DELETE`, `HEAD`, and `OPTIONS` with query params, headers, auth (`Bearer`, `Basic`, `API Key`), and `None` / `JSON` / `Raw` / `Form` / `Multipart` bodies.
- **Smart JSON Editor** — Powered by `GtkSourceView 5` (with automatic `GtkTextView` fallback), matching bracket highlighting, auto-closing pairs, smart Enter, live `Valid JSON` / error line underline, **Format**, **Minify**, and **Clear**.
- **Async HTTP Engine** — Powered by `httpx` on a single persistent background event loop (`reqlab-http-loop`) with connection reuse, streaming + 10 MB temp-file spill, total wall-clock deadlines, per-request timeout overrides, isolated per-tab cancellation, and compact error pages (`Send Again` + expandable details).
- **Compact Response Viewer** — Persistent 60/40 draggable split, 2-row chrome, pulsing progress bar + live timer, status chip with encoding & redirect chain popover, **Cookies** tab, `Formatted | Raw` view, `Wrap` toggle, 200 ms debounced `Ctrl+F` find with match counts, context-aware **Copy** / overflow menu, smart **Save** filename, binary detection, and chunked (~64 KB) insertion for large bodies.
- **Collections & History** — Local SQLite (`WAL`, schema v2 indexes, keyset paging, 1000-entry retention cap) at `~/.local/share/reqlab/reqlab.db` with collapsible collections, nested folders, `⋮` action menus, `Ctrl+F` search, day-grouped history, relative local timestamps, method/status filters, `×N` repeat collapse badges with tooltips, and **Undo** delete toasts.
- **Environments & Secret Service** — Reuse `{{variables}}` across URLs, params, headers, and bodies with inline editing, `Text` / `Secret` types, masked values with visibility toggle, and **`libsecret` Secret Service** credential storage (no plaintext secrets in SQLite).
- **Import, Export & Testing** — Import/export cURL commands, ReqLab native JSON, and Postman Collection v2.1; run built-in **Assertions** (`status`, `elapsed_ms`, `header`, `json_path`, `body`) and **Extract** variables for request chaining.

---

## Installation

### AppImage (Linux x86_64)

Download `ReqLab-x86_64.AppImage` from the [Releases](https://github.com/yashG0/reqlab/releases) page:

```bash
chmod +x ReqLab-x86_64.AppImage
./ReqLab-x86_64.AppImage
```

To build the AppImage locally (requires `appimagetool` and `rsvg-convert`):

```bash
./packaging/build-appimage.sh
```

The AppImage is generated at `dist/ReqLab-x86_64.AppImage`.

### Build from Source (Meson)

**Dependencies:** Python 3, GTK 4, Libadwaita (`python-gobject`), `python-httpx`, `libsecret`, Meson, Ninja *(optional: `gtksourceview5` for syntax highlighting, `jetbrains-mono` font for code views)*.

```bash
meson setup build --prefix="$HOME/.local"
meson compile -C build
meson install -C build
reqlab
```

Run with debug logging:

```bash
REQLAB_DEBUG=1 reqlab
```

---

## Keyboard Shortcuts

| Shortcut | Action |
| :--- | :--- |
| `Ctrl+Enter` | Send request |
| `Ctrl+L` | Focus URL bar |
| `Ctrl+S` | Save request (updates in place when opened from Collections) |
| `Ctrl+Shift+S` | Save request as a new copy |
| `Ctrl+T` | New request tab |
| `Ctrl+W` | Close request tab |
| `Ctrl+Shift+T` | Reopen recently closed tab |
| `Ctrl+Tab` / `Ctrl+Shift+Tab` | Next / previous tab |
| `Ctrl+1`–`Ctrl+9` | Switch to tab 1–9 |
| `Ctrl+F` | Find in response / Search Collections or History |
| `F9` | Toggle sidebar |
| `Ctrl+,` | Open Preferences |
| `Ctrl+Q` | Quit |

---

## Testing

Run the unit test suite (request builder, HTTP mocked transport, response parser, SQLite repository, variables/auth, chaining, export/import, assertions):

```bash
python3 -m unittest discover -s tests -v
```

Run Meson validation tests (desktop entry, GSettings schema, AppStream metainfo):

```bash
meson test -C build --print-errorlogs
```

---

## Project Structure

```text
reqlab/
├── asserts/ss/          # Application screenshots (dark & light)
├── data/                # Icons, desktop entry, GSettings schema, AppStream metainfo
├── docs/                # Architecture & UI/UX decision log (decisions.md)
├── packaging/           # AppImage build script
├── src/
│   ├── core/            # UI-independent HTTP client, builder, parser, variables, assertions, chaining
│   ├── database/        # SQLite connection, schema migrations, models, repository
│   ├── services/        # Secret Service (libsecret) and cURL/collection import-export
│   ├── views/           # GTK4/Libadwaita views (Request, Response, Code, Collections, History, Environments)
│   ├── main.py          # Application entry point, logging, theme & preferences
│   ├── window.py        # Main window, tabs, actions, and orchestration
│   └── style.css        # Restrained semantic Libadwaita styling
├── scripts/perf/        # Local benchmark server, DB seeder, timing helper
├── tests/               # Automated unit & lifecycle tests (47 tests)
```

---

## License

ReqLab is licensed under the **GNU General Public License v3.0 or later** — see [COPYING](COPYING) for details.

<div align="center">
  <sub>Built by <a href="https://github.com/yashG0">Yash Gaurkar</a> · © 2026</sub>
</div>
