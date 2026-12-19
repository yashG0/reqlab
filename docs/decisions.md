# ReqLab — Architecture & UI/UX Decisions

Record each decision gate from `ReqLab-UI-UX-Refinement-Plan.md` with its date and rationale.

## D1 — Navigation Model (Phase 1)

- **Status:** Decided
- **Options:**
  - **A.** Keep separate sidebar pages (`Request`, `Collections`, `History`, `Environments`), opening items directly in a Request tab.
  - **B.** Persistent Collections/History tree in the sidebar next to the editor; move Environments into a dialog.
- **Decision:** **Option A**
- **Date:** 2026-12-19
- **Reason:** Keeps the architecture simple, avoids sidebar/tab selection sync complexity, and already satisfies the 2-click re-run goal via tabbed opening. Option B can be revisited in a future release if needed.

## D2 — Large-Response Strategy (Phase 5)

- **Status:** Decided
- **Decision:** Truncate in-widget preview at **512 KB** (`MAX_PREVIEW_BYTES` in `src/core/response_parser.py`). Keep the full raw response bytes in memory for **Save to file** / **Copy** so a large payload never freezes GTK. Disable line-wrap toggling when truncated.
- **Date:** 2026-12-19
- **Reason:** Keeps the main thread responsive on multi-megabyte responses while preserving full-fidelity downloads.

## D3 — `GtkSourceView` Dependency (Phase 5)

- **Status:** Decided
- **Decision:** Keep **optional `GtkSourceView 5`** (`src/views/code_view.py`) with automatic fallback to plain `Gtk.TextView`.
- **Date:** 2026-12-19
- **Reason:** Gives syntax highlighting, line numbers, Adwaita light/dark schemes, and `GtkSource.SearchContext` match counts where installed, without hard-failing on minimal Linux installs.
