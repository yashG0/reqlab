# ReqLab

**Explore. Test. Understand.**

ReqLab is a lightweight, native GNOME API testing workbench built with Python 3, GTK4, Libadwaita, `httpx`, and SQLite.

## Features

- **Native GNOME UI** with system, light, and dark themes and responsive collapsible sidebar.
- **HTTP request builder** for `GET`, `POST`, `PUT`, `PATCH`, `DELETE`, `HEAD`, and `OPTIONS`.
- **Query parameters, headers, and bodies** (`None`, `JSON` with formatter, `Raw`, `Form URL-encoded`, and `Multipart` with `@path` file uploads).
- **Asynchronous execution** powered by `httpx` with timeouts, cancellation, and structured error reporting.
- **Response inspection** with status badge, duration, size, formatted JSON / raw views, headers list, copy, save to file, binary detection, and large-body preview guards.
- **SQLite persistence** with collections, nested folders, saved requests, and automatic execution history (`~/.local/share/reqlab/reqlab.db`).
- **Environments & authentication** with `{{variable}}` substitution, active environment switcher, Bearer/Basic/API Key auth, and `libsecret` Secret Service credential storage.
- **Import & export** for cURL commands, ReqLab native collection JSON, and Postman Collection v2.1.
- **Automated response assertions** (`src/core/assertions.py`).

## Dependencies

- Python 3
- GTK 4 & Libadwaita (`python-gobject`)
- `httpx` (`python-httpx`)
- `libsecret` (for system Secret Service storage)
- Meson & Ninja (for building and installing)

## Build & Run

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

## Testing

Run unit tests (core logic, HTTP mocked transport, database, variables, export/import, assertions):

```bash
python3 -m unittest discover -s tests -v
```

Run Meson validation tests (desktop file, GSettings schema, AppStream metainfo):

```bash
meson test -C build --print-errorlogs
```

## Keyboard Shortcuts

| Shortcut | Action |
|---|---|
| `Ctrl+Enter` | Send request |
| `Ctrl+S` | Save request |
| `F9` | Toggle sidebar |
| `Ctrl+,` | Open Preferences |
| `Ctrl+Q` | Quit |

## AppImage

Build an AppImage (requires `appimagetool` in `PATH`):

```bash
./packaging/build-appimage.sh
```

The resulting AppImage is written to `dist/ReqLab-<arch>.AppImage`.

## Flatpak

A manifest is included at [me.yashgaurkar.ReqLab.json](me.yashgaurkar.ReqLab.json):

```bash
flatpak-builder --user --install --force-clean build-flatpak me.yashgaurkar.ReqLab.json
```

## License

GPL-3.0-or-later — see [COPYING](COPYING).
