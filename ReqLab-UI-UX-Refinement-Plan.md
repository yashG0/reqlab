# ReqLab — UI/UX Refinement Plan

**Baseline:** v1.1.0
**Target:** v1.6.0
**Stack:** Python 3 · GTK4 · Libadwaita · httpx · SQLite
**App ID:** `me.yashgaurkar.ReqLab`

This plan refines the existing UI. It adds no new product areas (scripting, WebSocket, and so on). Order matters: fix the flow first, then semantics, then the details that depend on them.

---

## Decisions to make (gates)

| ID | Decision | Decide in | Options |
|----|----------|-----------|---------|
| D1 | Navigation model | Phase 1 | **A.** Keep pages, but open items in a Request tab. **B.** Persistent collections/history tree in the sidebar, Environments moved to a dialog. |
| D2 | Large-response strategy | Phase 5 | Size threshold, truncated preview, "load full" or "save to file". Wrap and find depend on this. |
| D3 | `GtkSourceView` dependency | Phase 5 | Yes (highlighting, search context, match counts) or plain `Gtk.TextView` plus hand-written search. |

Record each decision in `docs/decisions.md` with the date and the reason.

---

## Phase 0 — Baseline and quick fixes (v1.1.1)

**Goal:** Measure the current state and ship the zero-risk fixes.

- [ ] Time five tasks and record clicks and seconds:
  1. Send a request with a custom header.
  2. Save it to a collection.
  3. Re-run it from the collection.
  4. Switch environment and send again.
  5. Find a request sent yesterday.
- [ ] Take one screenshot per page (dark theme) for before/after comparison.
- [ ] Change `Categories=Development;Network;Utility;` to `Categories=Development;WebDevelopment;` in `data/me.yashgaurkar.ReqLab.desktop.in`.
- [ ] Run `desktop-file-validate` and `appstreamcli validate` on the Flatpak and AppImage builds, not just appimagetool.

**Exit criteria**
- The baseline numbers are written down.
- Validators report no category hints or warnings.

---

## Phase 1 — Flow and navigation (v1.2.0)

**Goal:** Re-running a saved request takes two clicks or fewer from anywhere.

- [ ] Opening a request from Collections or History switches to the Request page and opens it in a **new tab** (or focuses the existing tab if it is already open).
- [ ] Decide **D1**. If B: sidebar becomes a switchable tree (Collections / History) next to the editor, and Environments becomes a dialog from the header dropdown ("Manage Environments…").
- [ ] Make the row click the primary action everywhere. Rename, Duplicate, Move and Delete move to a `⋯` menu (see Phase 3).
- [ ] Show the environment dropdown only on pages where it matters (Request, Environments), or keep it global and make it visibly active (see Phase 4).

**Notes**
- Option A is a small change. Option B needs sidebar state, selection sync with tabs, and a collapse behavior with `Adw.Breakpoint`.
- If B slips, ship A in 1.2.0 and move B to a later minor release.

**Exit criteria**
- Timed task 3 (re-run from collection) is two clicks or fewer.
- No dead-end pages: every list item leads to the editor.

---

## Phase 2 — Visual semantics (v1.2.0)

**Goal:** Color and icons mean one thing each and follow system settings.

### Colors
- [ ] Remove hardcoded hex values from the CSS. Use Adwaita named colors: `@accent_bg_color`, `@success_color`, `@warning_color`, `@error_color`.
- [ ] **Send** is the only filled `suggested-action` on the Request page.
- [ ] Create actions (New Collection, New Environment) use the standard suggested style or a plain button. They no longer share a color with the GET method.
- [ ] Define one set of method classes used everywhere (Request tab, Collections, History): `.method-get`, `.method-post`, `.method-put`, `.method-patch`, `.method-delete`, `.method-head`, `.method-options`.
- [ ] Color is never the only cue. The method label stays visible.
- [ ] Style the selected method inside the dropdown popover as well, not only the closed dropdown button.
- [ ] Status chip colored by class, always with text and an icon:
  - 2xx success, 3xx accent, 4xx warning, 5xx error.

### Icons
- [ ] Request sidebar item: replace the upload glyph with the ⇄ request/response symbol (matches the app icon and the empty state).
- [ ] Save button: use `document-save-symbolic`, not a download arrow, and add a tooltip with the shortcut.
- [ ] Use one consistent symbolic icon set (for example `edit-copy-symbolic`, `edit-delete-symbolic`, `view-more-symbolic`).
- [ ] Request editor tabs (Params, Headers, Body, Auth): text only, no icons.

**Exit criteria**
- Changing the system accent color changes the app.
- Light theme has no unreadable green or gray text.

---

## Phase 3 — Request editor (v1.3.0)

**Goal:** The editor shows its state at a glance and works from the keyboard.

### Tabs
- [ ] Tab title is `METHOD /path` (for example `GET /users`), or the saved name once saved. Put the full URL in a tooltip so different hosts stay distinguishable.
- [ ] Show a `•` dirty indicator on tabs with unsaved changes.
- [ ] Set the tab bar's `autohide` so it is hidden with one tab, and set `expand-tabs` to false so a single tab does not span the window.
- [ ] Count badges on editor tabs: `Params (2)`, `Headers (3)`, `Body •`.

### Editor content
- [ ] Collapse the empty Params panel into a single row with the Add Parameter action.
- [ ] Key/value rows get an enable checkbox. Resolve `{{variable}}` highlighting against the active environment.
- [ ] Reduce bold. Tabs and secondary buttons use regular weight, and the selected tab uses semibold.
- [ ] Keep the URL field and the Params table in sync (typing `?a=1` adds a row).
- [ ] Hide **Assertions** and **Extract** unless they are functional. A stub tab costs more trust than a missing feature.

### Send behavior
- [ ] While a request runs, Send becomes **Cancel** with a spinner.
- [ ] Inline URL validation with a clear message.

### Keyboard
- [ ] Method picker: type-ahead (press `P` to cycle POST/PUT/PATCH), and a shortcut to focus it.
- [ ] Shortcuts: `Ctrl+Enter` send · `Ctrl+S` save · `Ctrl+L` focus URL · `Ctrl+T` new tab · `Ctrl+W` close tab · `Ctrl+,` preferences.
- [ ] Tab context menu via `Adw.TabView`'s `setup-menu`: Duplicate Tab, Close Other Tabs, Close Tab. Lowest priority in this phase.

**Exit criteria**
- Every unsaved change is visible on its tab.
- Send, save and new tab work without touching the mouse.

---

## Phase 4 — Collections, History and safety (v1.4.0)

**Goal:** Lists are scannable and nothing irreversible happens in one click.

### Collections
- [ ] Row click opens the request in a tab (Phase 1). The pencil is removed.
- [ ] `⋯` menu per row: Rename, Duplicate, Move to…, Delete.
- [ ] Collections expand and collapse.
- [ ] Search entry (`Gtk.SearchEntry`) filtering by name, method or URL. Match highlighting is optional.
- [ ] Align the page header and the list column (same clamp width).

### History
- [ ] Show **local time** (store UTC, convert for display). Absolute time in a tooltip, relative time in the row ("2 min ago").
- [ ] Group by day: Today, Yesterday, then dates.
- [ ] Color the status code (Phase 2) and show the status text.
- [ ] Collapse identical consecutive entries (same method, URL and body) into one row with `×3`. This is display grouping only; no data is deleted.
- [ ] Search by method, URL or status.
- [ ] Size the list to its content instead of stretching a card to the window bottom.
- [ ] Row actions: Open, Save to Collection, Delete.

### Empty states
- [ ] Collections: **Create Collection** button inside the `Adw.StatusPage`.
- [ ] Environments: **New Environment** button inside the `Adw.StatusPage`.
- [ ] History: **Send a Request** button that jumps to the Request page.

### Safety
- [ ] `Adw.AlertDialog` with a destructive response for **Clear History** and for **Delete Collection** (include the number of requests that will be removed).
- [ ] Single-item delete: `Adw.Toast` with an **Undo** button. Commit the delete after the toast times out.
- [ ] Environments: add a "Production" flag. The active environment chip is tinted for flagged environments.
- [ ] Optional: confirm before sending non-GET requests to a flagged environment.

**Exit criteria**
- Timed task 5 (find yesterday's request) takes under 10 seconds.
- No one-click irreversible action remains.

---

## Phase 5 — Response viewer (v1.5.0)

**Goal:** The response pane stays readable and fast for real APIs.

- [ ] Decide **D2** (large responses) and **D3** (`GtkSourceView`) first. Wrap and find depend on them.
- [ ] Status bar: status chip, duration, size.
- [ ] **Copy Headers** button (all headers in one click).
- [ ] **Wrap toggle** for the body. Disable or warn above the large-response threshold, because toggling wrap re-lays out the whole buffer.
- [ ] **Find** (`Ctrl+F`) with `Gtk.SearchBar` and `Gtk.SearchEntry`. Search must cover the whole body, not only the rendered part. With `GtkSourceView`, use `GtkSource.SearchContext` for highlight-all and match counts.
- [ ] Error states: replace the top `Adw.Banner` with an inline `Adw.StatusPage` in the response pane for DNS, connection, TLS and timeout failures.
  - Button label **Send Again**, not "Retry". Re-sending a POST can duplicate side effects, so do not present it as automatically safe.
  - Expandable technical details (`Adw.ExpanderRow` or `Gtk.Expander`): exception type, message, elapsed time.
- [ ] Keep `Adw.Banner` only for transient, non-blocking notices.
- [ ] Non-text and invalid JSON responses show a clear fallback (raw view, "Save to file").

**Exit criteria**
- A 50 MB response does not freeze the window.
- Each failure class (DNS, refused, TLS, timeout) shows a distinct, actionable message.

---

## Phase 6 — Settings (v1.5.0)

**Goal:** Expose the controls API testers actually need.

- [ ] **Default request timeout** in Preferences. Allow 1–600 s plus "No limit". Back it with `httpx.Timeout` (separate connect and read values under an advanced section).
- [ ] **Per-request timeout override** in the request options. The case that matters is one slow endpoint.
- [ ] **Follow redirects** toggle (default on).
- [ ] **Verify TLS** toggle, per request only, with a visible warning when off.
- [ ] Keep Preferences on `Adw.PreferencesDialog` with grouped rows and a short description under each setting.

**Exit criteria**
- A slow endpoint can be tested without changing the global default.

---

## Phase 7 — Verification and release (v1.6.0)

**Goal:** Prove it works across themes, sizes and input methods.

### Matrix
| Axis | Values |
|------|--------|
| Color scheme | light, dark, system |
| Accent color | at least 3 (use `ADW_DEBUG_ACCENT_COLOR`) |
| Contrast | default and high contrast (`ADW_DEBUG_HIGH_CONTRAST`) |
| Width | 360, 600, 900, 1200 px |

Force the scheme with `ADW_DEBUG_COLOR_SCHEME=prefer-light` (or `prefer-dark`). Use `GTK_DEBUG=interactive` for live CSS inspection.

### Checks
- [ ] Narrow layout: sidebar collapses via `Adw.Breakpoint`. The Request page is usable at 360 px.
- [ ] Contrast: small gray metadata text meets 4.5:1. Measure it; the History metadata looks closer to 3.5:1 in the screenshots.
- [ ] Keyboard-only pass on every page.
- [ ] Screen-reader pass with Orca (labels on icon-only buttons, tab titles, status announcements).
- [ ] Keyboard shortcuts window (`Ctrl+?`) and About dialog present in the main menu.
- [ ] Repeat the five timed tasks from Phase 0 and compare.
- [ ] Release notes, updated screenshots, and AppStream metadata.

**Exit criteria**
- Every page passes the full matrix with no clipped text or unreadable controls.
- Timed tasks are faster than the Phase 0 baseline.

---

## Version map

| Version | Phases | Theme |
|---------|--------|-------|
| 1.1.1 | 0 | Baseline, desktop-file fix |
| 1.2.0 | 1, 2 | Flow and visual semantics |
| 1.3.0 | 3 | Request editor |
| 1.4.0 | 4 | Lists, empty states, safety |
| 1.5.0 | 5, 6 | Response viewer and settings |
| 1.6.0 | 7 | Verification and polish |

## Deliberately out of scope

- Scripting, request chaining, WebSocket support.
- Custom themes beyond system light, dark and accent.
- Cloud sync or accounts.

## Working rules

1. Ship each version only when its exit criteria pass.
2. One decision gate at a time; write the decision down.
3. No hardcoded colors. If a color is needed, add a named token.
4. Every destructive action has a confirmation or an undo.
5. Update screenshots and release notes with each minor version.
