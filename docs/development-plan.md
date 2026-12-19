# ReqLab --- Development Plan

**Tagline:** Explore. Test. Understand.\
**Platform:** Linux\
**Language:** Python 3\
**UI:** GTK4 + Libadwaita\
**HTTP client:** httpx\
**Persistence:** SQLite

------------------------------------------------------------------------

## 1. Product vision

ReqLab is a lightweight, native GNOME API testing workbench for
building, sending, inspecting, and organizing HTTP requests.

The goal is not to recreate every feature of Postman. ReqLab should
provide a focused, responsive, polished native desktop experience with a
small and maintainable codebase.

### Core experience

-   Create and send HTTP requests.
-   Inspect response status, headers, body, size, and duration.
-   Save and organize requests.
-   Reuse variables across environments.
-   Review request history.

## 2. Technology stack

  Area             Technology                Purpose
  ---------------- ------------------------- ---------------------------------------
  Language         Python 3                  Application logic
  UI toolkit       GTK4                      Native desktop interface
  Design system    Libadwaita                GNOME styling and widgets
  HTTP client      httpx                     Synchronous/asynchronous HTTP support
  Database         SQLite                    Local persistence
  JSON             Python standard library   Parsing and formatting
  Secret storage   Secret Service            Sensitive credentials
  Build            Meson + PyGObject         Build and application integration
  Tests            pytest                    Unit and integration tests
  Packaging        Flatpak                   Linux distribution

### Engineering principles

-   Keep networking and database code independent of the UI.
-   Never block the GTK main thread with network or database work.
-   Use asynchronous HTTP requests and support cancellation.
-   Keep dependencies minimal where practical.
-   Store credentials and API secrets in Secret Service, not plaintext
    SQLite fields.
-   Handle large response bodies carefully to avoid freezing or
    excessive memory use.
-   Use structured errors and useful logging.

## 3. Proposed project structure

``` text
reqlab/
├── data/
│   ├── icons/
│   ├── styles/
│   └── ui/
├── src/
│   └── reqlab/
│       ├── __init__.py
│       ├── main.py
│       ├── application.py
│       ├── window/
│       │   ├── main_window.py
│       │   ├── workspace.py
│       │   └── dialogs.py
│       ├── views/
│       │   ├── request_view.py
│       │   ├── response_view.py
│       │   ├── collections_view.py
│       │   └── environments_view.py
│       ├── core/
│       │   ├── http_client.py
│       │   ├── request_builder.py
│       │   ├── response_parser.py
│       │   └── variables.py
│       ├── database/
│       │   ├── connection.py
│       │   ├── models.py
│       │   └── repository.py
│       └── services/
│           ├── export_service.py
│           └── secret_service.py
├── tests/
├── meson.build
├── pyproject.toml
├── README.md
└── LICENSE
```

This is a proposed structure, not a requirement to create every module
immediately. Add modules as the corresponding features are implemented.

## 4. Development roadmap

### Phase 1 --- Application foundation

**Goal:** Establish a working native GNOME application shell.

-   [ ] Initialize the Python, GTK4, and Libadwaita project.
-   [ ] Choose and verify a unique application ID.
-   [ ] Create the application entry point and main window.
-   [ ] Establish the header bar and navigation layout.
-   [ ] Add system, light, and dark theme support.
-   [ ] Set up logging and basic error handling.
-   [ ] Create the initial application icon and metadata.

**Deliverable:** A launchable native application with a stable shell.

### Phase 2 --- HTTP request builder

**Goal:** Allow users to configure common HTTP requests.

-   [ ] Add method selection: GET, POST, PUT, PATCH, DELETE, HEAD, and
    OPTIONS.
-   [ ] Add URL input.
-   [ ] Add query parameter editor.
-   [ ] Add request header editor.
-   [ ] Add JSON and raw request body support.
-   [ ] Validate basic request input.
-   [ ] Provide clear sending and error states.

**Deliverable:** A complete request configuration interface.

### Phase 3 --- HTTP execution engine

**Goal:** Send requests reliably without freezing the UI.

-   [ ] Implement the HTTP client using `httpx`.
-   [ ] Execute requests asynchronously.
-   [ ] Support request timeouts.
-   [ ] Support cancellation where practical.
-   [ ] Handle connection, DNS, TLS, timeout, and HTTP errors.
-   [ ] Capture response status, headers, body, and timing.
-   [ ] Add tests using mocked HTTP responses.

**Deliverable:** A reliable HTTP engine independent of GTK widgets.

### Phase 4 --- Response inspection

**Goal:** Make API responses easy to understand.

-   [ ] Display status code and reason phrase.
-   [ ] Display response duration and body size.
-   [ ] Display response headers.
-   [ ] Pretty-print JSON responses.
-   [ ] Provide formatted and raw response views.
-   [ ] Add copy-response and save-response actions.
-   [ ] Handle invalid JSON and non-text responses gracefully.
-   [ ] Avoid loading very large responses into a single text widget.

**Deliverable:** A useful request-and-response workflow.

### Phase 5 --- Persistence, collections, and history

**Goal:** Let users retain and organize their work.

-   [ ] Create SQLite database and schema.
-   [ ] Add collections and folders.
-   [ ] Save, rename, duplicate, and delete requests.
-   [ ] Store request method, URL, parameters, headers, body, and
    non-secret authentication configuration.
-   [ ] Record request history.
-   [ ] Allow users to reopen a previous request.
-   [ ] Add database migrations or a schema-version strategy.

**Deliverable:** A persistent local API workspace.

### Phase 6 --- Environments and authentication

**Goal:** Reuse requests across development, staging, and production.

-   [ ] Create, edit, and delete environments.
-   [ ] Support environment variables.
-   [ ] Support variable substitution in URLs, headers, and bodies.
-   [ ] Show the active environment clearly.
-   [ ] Add Bearer token authentication.
-   [ ] Add Basic authentication.
-   [ ] Add API key authentication.
-   [ ] Store secrets through Secret Service.
-   [ ] Preview resolved variables safely before sending.

**Deliverable:** Reusable requests with safer credential handling.

### Phase 7 --- Import, export, and advanced features

**Goal:** Improve interoperability and testing workflows.

-   [ ] Import cURL commands.
-   [ ] Export requests and collections.
-   [ ] Import supported collection formats.
-   [ ] Support form URL-encoded bodies.
-   [ ] Support multipart form data and file uploads.
-   [ ] Add automated response assertions.
-   [ ] Consider request chaining and scripting only after the core is
    stable.
-   [ ] Evaluate WebSocket support as a separate feature.

**Deliverable:** A more capable API testing workbench.

### Phase 8 --- Polish and distribution

**Goal:** Prepare a reliable public release.

-   [ ] Review keyboard navigation and shortcuts.
-   [ ] Check accessibility and screen-reader labels.
-   [ ] Verify light, dark, and system theme behavior.
-   [ ] Add empty, loading, success, and error states.
-   [ ] Test on supported Linux environments.
-   [ ] Add AppStream metadata and desktop integration.
-   [ ] Create Flatpak manifest and verify permissions.
-   [ ] Write installation and usage documentation.
-   [ ] Add screenshots and release notes.
-   [ ] Set up automated checks and release workflow.

**Deliverable:** A documented, tested, distributable ReqLab release.

## 5. MVP scope --- ReqLab 1.0

Keep the first release focused. The following features define the
initial usable product:

-   [ ] Native GTK4 + Libadwaita application shell.
-   [ ] HTTP methods and URL input.
-   [ ] Query parameters and request headers.
-   [ ] JSON and raw request body.
-   [ ] Asynchronous request execution.
-   [ ] Response status, headers, body, size, and duration.
-   [ ] JSON formatting and raw response view.
-   [ ] Request history.
-   [ ] Save and reopen requests.
-   [ ] SQLite persistence.
-   [ ] System, light, and dark themes.
-   [ ] Basic automated tests.

Collections, environments, advanced authentication, scripting, and
WebSocket support can follow in later releases.

## 6. UI/UX direction

ReqLab should feel like a GNOME application, not a web application
placed inside a desktop window.

### Proposed workspace

``` text
┌────────────────────────────────────────────────────────┐
│ ReqLab                                  [Environment ▾] │
├──────────────┬─────────────────────────────────────────┤
│              │                                         │
│ Collections  │  GET  [https://api.example.com/users]   │
│              │                              [ Send ]   │
│  My APIs     ├─────────────────────────────────────────┤
│   Users      │  Params   Headers   Body   Auth         │
│   Posts      │                                         │
│              │  Request configuration                  │
│              │                                         │
│  History     ├─────────────────────────────────────────┤
│              │  Response                               │
│              │  200 OK     142 ms     1.2 KB           │
│              │                                         │
│              │  Body   Headers                         │
│              │  {                                      │
│              │    "message": "success"                 │
│              │  }                                      │
└──────────────┴─────────────────────────────────────────┘
```

### Design principles

1.  Use `Adw.ApplicationWindow` and appropriate Libadwaita widgets.
2.  Use a compact header bar and clear navigation.
3.  Keep collections and history in a collapsible sidebar.
4.  Make request configuration and response inspection easy to scan.
5.  Use color to distinguish HTTP methods, but never rely on color
    alone.
6.  Use native dialogs, toast notifications, and standard keyboard
    behavior.
7.  Avoid excessive borders, gradients, decorative animations, and
    visual clutter.
8.  Provide clear empty, loading, success, and error states.

## 7. Initial database model

  Table            Responsibility
  ---------------- --------------------------------------------
  `collections`    Collection names and organization
  `requests`       Saved request configuration
  `environments`   Environment names and non-secret variables
  `history`        Request execution history
  `settings`       Application preferences

A saved request should include an ID, optional collection ID, name,
method, URL, parameters, headers, body, authentication configuration,
and timestamps.

Do not store passwords, tokens, or API keys as plaintext in SQLite.
Store secret references and use the system Secret Service.

## 8. Testing strategy

-   **Unit tests:** Request construction, variable substitution,
    response parsing, and serialization.
-   **HTTP tests:** Mocked success responses, HTTP errors, timeouts,
    connection failures, and cancellation.
-   **Database tests:** CRUD operations, persistence, and schema
    migrations.
-   **UI tests:** Critical navigation, request submission, and response
    states where practical.
-   **Manual tests:** Theme behavior, accessibility, keyboard
    navigation, large responses, and real API compatibility.

## 9. Release milestones

  Milestone   Focus               Expected outcome
  ----------- ------------------- ---------------------------------
  M1          Application shell   Launchable GNOME application
  M2          Request builder     Configurable HTTP requests
  M3          HTTP engine         Reliable asynchronous execution
  M4          Response viewer     Readable response inspection
  M5          Persistence         Saved requests and history
  M6          Release polish      Tested and packaged ReqLab 1.0

## 10. Project identity

  Property          Proposed value
  ----------------- --------------------------------------
  Name              ReqLab
  Tagline           Explore. Test. Understand.
  Description       A native Linux API testing workbench
  Language          Python 3
  UI toolkit        GTK4
  Design system     Libadwaita
  HTTP library      httpx
  Database          SQLite
  Platform          Linux
  Packaging         Flatpak
  Repository name   `reqlab`
  Application ID    Choose and verify before release
  License           Decide before public release

------------------------------------------------------------------------

## 11. Development rules

1.  Build one milestone at a time.
2.  Keep UI, networking, persistence, and secret storage separate.
3.  Do not add dependencies without a clear reason.
4.  Test core logic independently of the UI.
5.  Keep the application responsive during every network operation.
6.  Handle failures explicitly; do not silently swallow exceptions.
7.  Commit after each meaningful, working milestone.
8.  Update documentation when behavior or architecture changes.
9.  Prefer a small, reliable feature set over unfinished feature
    breadth.
10. Revisit architecture when real requirements justify it, not
    pre-emptively.

## Final direction

ReqLab 1.0 should be a focused, reliable, beautiful native API client.
Build the application shell first, then the request engine, then
response inspection and persistence. Advanced features should come only
after the core workflow is dependable.
