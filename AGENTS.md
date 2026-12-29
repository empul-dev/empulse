# AGENTS.md

Activity monitoring dashboard for Emby media servers: active streams, playback history, per-user and library statistics, graphs. Async Python backend, server-rendered HTML, vanilla JS.

## Commands

[uv](https://docs.astral.sh/uv/) installs the versions from `uv.lock` on its own, also in a fresh worktree. Keep to the Python in `.python-version`, which is the one of the Docker image: some deadlocks do not happen on older versions.

```bash
make test                                                    # all tests, about 10 s
uv run --locked --extra dev pytest tests/test_auth.py -v     # one file
make lint                                                    # Ruff, required by CI
make translations                                            # collect new texts for empulse/locales
make dev                                                     # dev server on port 8189
uv lock                                                      # after changing pyproject.toml
```

The code is not formatted with `ruff format`; match the lines around your change.

Async tests run without `@pytest.mark.asyncio`. The fixture `db` is an in-memory database.

## Working in this repository

- If `AGENTS.local.md` exists in the main checkout (first line of `git worktree list`), read it too. It holds local instructions and is not part of the repository.
- Before you write a statistics query or review a change, read `CODING_STANDARDS.md`.
- `GLOSSARY.md` defines the terms, `docs/adr/` the decisions behind the data model.
- After changing queries, caching or middleware, compare with `origin/main` under load: `tools/bench/README.md`. Pass the changed endpoints. The test suite has missed a deadlock that this found.
- After changing how a page looks, look at it with `tools/screenshots/look.py`: it starts a demo and takes pictures in both themes, on desktop and phone.
- After adding or changing a text, run `make translations` and translate it, see `docs/translating.md`.
- After changing scripts or filters of a page, run `tests/test_browser.py` and `tests/test_browser_diary.py` with Playwright (command in the first). `make test` skips it.
- To publish a version, follow `docs/releasing.md`.

## Architecture

### Backend (Python / FastAPI)

**Entry point:** `empulse/app.py` — `create_app()` factory. Lifespan initializes DB, clears sessions, launches background tasks (poller, Emby WebSocket, poster cache, movie identity sync, update checker), registers routers, applies auth + security header middleware.

**Routers:** `/` → `web/router.py` (HTML pages), `/api` → `web/api.py` (REST + htmx partials), `/ws` → `web/websocket.py` (browser push).

**Core pipeline:**
1. `activity/poller.py` — `SessionPoller` polls Emby API every N seconds
2. `activity/processor.py` — `ActivityProcessor` detects state transitions (start/pause/resume/stop/watched)
3. `activity/session_state.py` — `SessionStateTracker` holds in-memory active session state with pause event tracking
4. On stop → writes to `history` table with final stats

**Emby integration:** `emby/client.py` (async httpx client, the only place that adds and removes the server prefix of IDs, except for `returning_server.py`), `emby/server.py` (address, key and prefix of a server), `emby/models.py` (Pydantic models for Emby responses), `emby/websocket.py` (listens for Emby server events to trigger immediate polls), `emby/cache.py` (keeps the catalog, new items, what users have marked as played and avatars in memory for a short time), `emby/answers.py` (asks several servers at once, of which some can be down).

**Database:** `database.py` — SQLite with aiosqlite, WAL mode. Single global connection via `get_db()`. Schema defined as `SCHEMA` constant. Migrations run in `_migrate()` on startup. Query modules in `db/` (history, users, persons, libraries, movies, servers, stats).

**Auth:** `web/auth.py` — sessions, rate limits, CSRF, roles (admin/viewer). Viewers read only their own plays, through `get_scope` in `web/deps.py`. Before you change login, roles or who may see what, or add a route, read `docs/access.md`.

**Config:** `config.py` — pydantic-settings loading from env vars / `.env`. Key vars: `EMBY_URL`, `EMBY_API_KEY`, `EMBY_EXTERNAL_URL` (further servers with `_2`, `_3`), `AUTH_PASSWORD`, `SECRET_KEY`, `POLL_INTERVAL`, `DB_PATH`.

### Frontend (Jinja2 / htmx / vanilla JS)

No build step. Server-rendered HTML with lightweight client-side enhancements.

- **Templates:** `templates/` — Jinja2 with `base.html` layout. `EmpulseTemplates` subclass auto-injects `current_user` and `csp_nonce`. `templates/partials/` for htmx-swappable fragments.
- **CSS:** PicoCSS (CDN) + `static/css/style.css` for custom styles.
- **JS:** `static/js/app.js` — auto-reconnecting WebSocket, htmx event handlers, Chart.js rendering. No framework, no bundler.
- **Static files** served at `/static` via Starlette `StaticFiles`. Always link them with `{{ asset_url('css/style.css') }}`: browsers keep them until the file changes.

### Frontend ↔ Backend Communication

Three patterns:

1. **htmx partials** (primary) — `hx-get="/api/now-playing"` returns rendered HTML fragments. Triggers: page load, polling intervals, WebSocket-dispatched events.
2. **fetch → JSON** — Chart data (`/api/charts/*`), admin actions. JS calls `fetch()`, renders with Chart.js or updates DOM.
3. **WebSocket push** — Browser connects to `/ws`. Backend broadcasts `{"type": "refresh", "target": "now-playing"}` on activity changes. JS dispatches `refresh-{target}` event on `document.body`, which triggers htmx re-polls.

### Key Files

| File | Purpose |
|---|---|
| `empulse/app.py` | App factory, lifespan, middleware |
| `empulse/config.py` | Settings singleton (env vars) |
| `empulse/database.py` | Schema, migrations, `get_db()` |
| `empulse/web/router.py` | Page routes (HTML) |
| `empulse/web/api.py` | REST API + htmx partials |
| `empulse/web/auth.py` | Auth middleware, tokens, CSRF |
| `empulse/web/websocket.py` | Browser WebSocket manager |
| `empulse/activity/processor.py` | State transition detection |
| `empulse/i18n.py`, `empulse/locales/` | Texts and numbers in the language of the request, and the translations. `web/display.py` picks the language |
| `empulse/play_scope.py` | Whose plays someone may see, and what of which servers; every statistics query takes it |
| `empulse/translated_templates.py` | Compiles each template once per language, with its texts already in it |
| `empulse/web/display.py` | Language and formats of a request: own display choice, display default, or what fits the browser. `db/display.py` stores them |
| `empulse/stream_kind.py` | What Emby did to a stream (video or audio transcode, remux, direct). The only rule for it; the history stores the result as `stream_kind` |
| `empulse/transcode_causes.py` | Page "Transcoding": groups video transcodes into causes, with the facts and the steps to check of each. `db/transcoding.py` has the query, `web/transcoding.py` the page |
| `empulse/play_time_repair.py` | Check, repair and undo of overcounted play time |
| `empulse/cleanup.py` | Cleanup: since when nobody has used a title, and its size. `emby/storage.py` loads both from Emby, `web/cleanup.py` has the page |
| `empulse/playback_import.py` | Import of plays from the Emby plugin Playback Reporting, and their removal |
| `empulse/sign_in.py` | Which servers accept a name and password. With several servers, one only gets passwords of names it has, and nothing tells the outside which servers or users exist |
| `empulse/connections.py` | The configured Emby servers: which one each address leads to, their state, the connection test |
| `empulse/returning_server.py` | New IDs for the earlier plays of a server, if another one in the config has the same or could have them |
| `empulse/linked_users.py` | Link users who are the same person, and undo it |
| `empulse/removed_users.py` | Delete the data of users who no longer exist in Emby |
| `empulse/safe_write.py` | Base for changes to recorded data: backup, own connection, no plays that are running or not saved yet |
| `empulse/web/linked_users.py` | Settings partial for linked users |
| `empulse/web/play_time.py` | Settings partials for the play time repair |
| `empulse/web/playback_import.py` | Import: dashboard timeline and settings partials |
| `empulse/web/review.py` | Year in review: pages, data, hidden titles, dashboard banner |
| `empulse/db/review.py` | Year in review: queries |
| `empulse/static/js/app.js` | Client-side JS of every page |
| `empulse/static/js/review-*.js` | Year in review: `film` (scenes), `gl`, `audio`, `video` (file export), `copy` (texts), `player`, `page` and `batch` (the two pages) |
| `empulse/templates/partials/stream_charts*.html` | The two charts that admins see on "Transcoding" and everyone else in Graphs, and the colours of the stream kinds |
| `empulse/web/diary.py`, `empulse/db/diary.py` | Diary: page, choice of a person for the local admin, and data; all rules about what makes an entry |
| `empulse/finished.py` | When a movie or episode is finished, for the diary and the year in review |
| `empulse/static/js/diary*.js` | Diary: `diary.js` (page, views, filter), `place` (the current entry, which all parts follow), `address`, `stage`, `strip`, `weeks`, `calendar`, `titles` (cards), `dates` (one title with all its dates), `flight` (posters between the views), `parts` (texts and pictures) |
| `empulse/templates/base.html` | Base layout template |
| `pyproject.toml` | Dependencies, Ruff and pytest config |

## Key conventions

- Async throughout: database, HTTP calls and route handlers
- Database migrations go in `_migrate()` in `database.py` and must be safe to run twice
- Pydantic models for all Emby API responses (`emby/models.py`)
- Auth tokens: HMAC-signed 5-part format `{timestamp}.{nonce}.{user_id_b64}.{role}.{hmac}`
