<div align="center">

  <img src="data/icons/hicolor/scalable/apps/me.yashgaurkar.ReqLab.svg" alt="ReqLab Logo" width="112" height="112" />

  <h1>ReqLab</h1>

  <p><strong>Explore. Test. Understand.</strong></p>
  <p>A native GNOME REST API testing workbench built with Python 3, GTK4, Libadwaita, <code>httpx</code>, and SQLite.</p>

  <p>
    <a href="https://github.com/yashG0/reqlab/actions/workflows/ci.yml"><img src="https://github.com/yashG0/reqlab/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
    <a href="https://github.com/yashG0/reqlab/releases/tag/v2.2.0"><img src="https://img.shields.io/badge/version-2.2.0-3584e4?style=flat-square" alt="Version 2.2.0" /></a>
    <img src="https://img.shields.io/badge/platform-Linux-2d2d2d?style=flat-square&logo=linux&logoColor=white" alt="Platform Linux" />
    <img src="https://img.shields.io/badge/UI-GTK4%20%2B%20Libadwaita-4a86cf?style=flat-square&logo=gnome&logoColor=white" alt="GTK4 + Libadwaita" />
    <a href="COPYING"><img src="https://img.shields.io/badge/license-GPL--3.0--or--later-green?style=flat-square" alt="GPL-3.0-or-later" /></a>
  </p>

  <p>
    <a href="#why-reqlab">Why ReqLab?</a> ·
    <a href="#screenshots">Screenshots</a> ·
    <a href="#features">Features</a> ·
    <a href="#installation">Installation</a> ·
    <a href="#keyboard-shortcuts">Shortcuts</a> ·
    <a href="#testing">Testing</a>
  </p>

</div>

---

## Why ReqLab?

Most API clients (Postman, Insomnia, Hoppscotch, Bruno) ship inside a browser or Electron runtime and often push cloud accounts or sync services.

**ReqLab** is built specifically for Linux and GNOME:

- **Native & lightweight** — GTK4 + Libadwaita, no Electron, fast startup, follows your system theme and accent color.
- **Local-first, no account** — Everything lives locally in SQLite; credentials go in your system keyring (`libsecret`).
- **Focused scope** — REST/HTTP APIs only. GraphQL, WebSockets, gRPC, and pre-request scripting are intentionally out of scope for now.

---

## Screenshots

| Dark Mode | Light Mode |
| :---: | :---: |
| ![ReqLab Request Workbench Dark](assets/screenshots/dark-workbench.png) | ![ReqLab Request Workbench Light](assets/screenshots/light-workbench.png) |

| Collections | History |
| :---: | :---: |
| ![ReqLab Collections](assets/screenshots/collections.png) | ![ReqLab History](assets/screenshots/history.png) |

<div align="center">
  <img src="assets/screenshots/environments.png" alt="ReqLab Environments" width="85%" />
  <br />
  <sub><em>Structured Environments editor with Text/Secret variable types and inline editing</em></sub>
</div>

---

## Features

- **Native GNOME UI** — Adaptive GTK4 + Libadwaita layout with collapsible sidebar and System / Light / Dark themes.
- **Multi-Tab Workspace** — Independent request tabs with dirty dots, duplicate, reopen closed (`Ctrl+Shift+T`), and context menus.
- **HTTP Request Builder** — `GET`, `POST`, `PUT`, `PATCH`, `DELETE`, `HEAD`, `OPTIONS` with params, headers, auth (`Bearer`, `Basic`, `API Key`), and `None` / `JSON` / `Raw` / `Form` / `Multipart` bodies.
- **Smart JSON Editor** — Syntax highlighting, auto-closing pairs, live validation, Format, Minify, and Clear (optional `GtkSourceView 5`).
- **Async Response Viewer** — Language-aware formatting & highlighting, lazy virtualized **JSON Tree** (up to 5 MB, copy value/path), native image **Preview**, virtualized CSV/TSV **Table**, `Headers` / `Cookies` tabs, `Formatted | Raw`, find with match counts, and smooth large/minified response guards.
- **Collections & History** — Local SQLite storage with folders, search, day-grouped history, method/status filters, repeat badges, and Undo delete toasts.
- **Environments & Secrets** — `{{variables}}` with `Text` / `Secret` types backed by `libsecret`, secret Extract toggle, inline warnings for plaintext secret headers, and redacted collection exports by default.
- **Import, Export & Chaining** — cURL import/export, ReqLab JSON, Postman Collection v2.1 import, response Assertions, and variable Extraction.

For implementation details and measured benchmarks, see [docs/architecture.md](docs/architecture.md), [docs/decisions.md](docs/decisions.md), and [docs/performance.md](docs/performance.md).

---

## Installation

### Flatpak Bundle (Linux x86_64) *(Recommended)*

Download `ReqLab-x86_64.flatpak` from the [Releases](https://github.com/yashG0/reqlab/releases) page (uses GNOME Platform `51` with bundled `httpx` — consistent across distros):

```bash
flatpak install --user ReqLab-x86_64.flatpak
flatpak run me.yashgaurkar.ReqLab
```

To build the Flatpak locally from [`packaging/me.yashgaurkar.ReqLab.json`](packaging/me.yashgaurkar.ReqLab.json):

```bash
flatpak-builder --force-clean --user --install build-flatpak packaging/me.yashgaurkar.ReqLab.json
flatpak run me.yashgaurkar.ReqLab
```

### Build from Source (Meson)

**Dependencies:** Python 3, GTK 4, Libadwaita (`python-gobject`), `python-httpx`, `libsecret`, Meson, Ninja *(optional: `gtksourceview5` for syntax highlighting, `jetbrains-mono` font for code views)*.

```bash
meson setup build --prefix=/usr/local
meson compile -C build
sudo meson install -C build
reqlab
```

> Using `--prefix=/usr/local` ensures GNOME Shell launches ReqLab cleanly from the application menu. Run with `REQLAB_DEBUG=1 reqlab` for verbose logs.

### AppImage (Linux x86_64)

Download `ReqLab-x86_64.AppImage` from the [Releases](https://github.com/yashG0/reqlab/releases) page *(note: GTK4/Libadwaita AppImages depend on host system libraries and may vary across distros; Flatpak or Meson is more reliable)*:

```bash
chmod +x ReqLab-x86_64.AppImage
./ReqLab-x86_64.AppImage
```

To build locally (requires `appimagetool` and `rsvg-convert`):

```bash
./packaging/build-appimage.sh
```

---

## Keyboard Shortcuts

| Shortcut | Action |
| :--- | :--- |
| `Ctrl+Enter` | Send request |
| `Ctrl+L` | Focus URL bar |
| `Ctrl+S` / `Ctrl+Shift+S` | Save / Save As |
| `Ctrl+T` / `Ctrl+W` | New / close tab |
| `Ctrl+Shift+T` | Reopen recently closed tab |
| `Ctrl+Tab` / `Ctrl+Shift+Tab` | Next / previous tab |
| `Ctrl+1`–`Ctrl+9` | Switch to tab 1–9 |
| `Ctrl+F` | Find in response / Search Collections or History |
| `F9` | Toggle sidebar |
| `Ctrl+,` | Open Preferences |
| `Ctrl+Q` | Quit |

---

## Testing

The automated test suite (**60 tests**) covers both the UI-independent layers (`core/`, `database/`, `services/`) and a headless **GTK4/Libadwaita smoke suite** (`tests/test_gtk_smoke.py`) run under `xvfb-run` in CI.

```bash
python3 -m unittest discover -s tests -v
```

Validate desktop entry, GSettings schema, and AppStream metadata:

```bash
meson test -C build --print-errorlogs
```

---

## Project Structure

```text
reqlab/
├── assets/screenshots/  # Application screenshots (dark & light)
├── data/                # Icons, desktop entry, GSettings schema, AppStream metainfo
├── docs/                # Architecture notes, decisions, performance report, plans
├── packaging/           # AppImage build script & Flatpak manifest
├── scripts/perf/        # Local benchmark server, DB seeder, timing helper
├── src/
│   ├── core/            # UI-independent HTTP client, builder, parser, variables, assertions, chaining
│   ├── database/        # SQLite connection, schema migrations, models, repository
│   ├── services/        # Secret Service (libsecret) and cURL/collection import-export
│   ├── views/           # GTK4/Libadwaita views
│   ├── main.py          # Application entry point, logging, theme & preferences
│   ├── window.py        # Main window, tabs, actions, and orchestration
│   └── style.css        # Restrained semantic Libadwaita styling
└── tests/               # Unit, lifecycle & headless GTK4 smoke tests (60 tests)
```

---

## License

ReqLab is licensed under the **GNU General Public License v3.0 or later** — see [COPYING](COPYING) for details.

<div align="center">
  <sub>Built by <a href="https://github.com/yashG0">Yash Gaurkar</a> · © 2026</sub>
</div>
