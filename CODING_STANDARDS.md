# Coding standards

What a review checks beyond Ruff and `tests/test_conventions.py`.

## Statistics

- **Pick the view by the names the query needs.** `counted_plays` has the current `series_name` and the `movie_key`. A query that needs neither reads `recorded_plays`, which is several times faster. Both leave out plays that are too short to count.
- **Read `history` itself only to record or merge plays, for totals that show no name, or to know whether a title was played at all, for which short plays count too.** See `docs/adr/0003-series-follow-their-emby-name.md`. The diary needs short plays as well, because one of them can finish a title, but with the current names: it reads `NAMED_PLAYS` (`database.py`).
- **Put `@cached` (`db/cached.py`) on a query for a page or chart**, and `@cached_response` on a chart handler in `web/api.py` or on what gives another large answer, such as the diary, which `@cached` would copy each time. Both remember the result until the database changes. A result that depends on the current time beyond the day stays uncached. So does a handler that depends on the request. Remembered results contain raw dates, which the scripts format, because everyone has their own formats. Whose plays it reads must be an argument, so that it is part of what is remembered. The language is part of it only with `@cached_response`, so a `@cached` query returns no translated texts.
- **A query takes whose plays it may read as `scope`** (`play_scope.py`), without a default, and a handler gets it from `Depends(get_scope)`, which includes the server chosen in the navigation. With a filter by user, it takes `Depends(get_filtered_scope)`. Pages about a single user or title, and images, take `Depends(get_full_scope)`, which ignores that choice. Only queries about one user take a `user_id` instead, behind `require_self_or_admin`. It stands for the whole person, so they read with `get_person_scope` (`db/persons.py`). If their result contains `link_id`, they take the scope of whoever looks at it as well, because it can lead to a server that person may not see (`with_visible_links` in `db/movies.py`). Lists and rankings of users are for admins.
- **Count and rank users by `person`**, a column of both views, not by `user_id`, and name them with `with_person_names`. Linked users are one person, see `docs/adr/0006-persons-are-beside-the-user.md`.
- **Give every `ORDER BY` with a limit or pages a unique last column**, such as `id`. Equal rows otherwise change places when an index changes.

## Database

- **Values go into SQL as parameters.** Only constants from the code may be put into the text of a query.
- **Changes to recorded plays by an admin use `safe_write.py`**: backup first, own connection, no plays that are running or not saved yet. Linking users needs no backup, because it leaves every recorded play as it is.
- **Never roll back on the shared connection.** Cached results would then be out of date.

## Caches

- **A limit on entries must also free them.** A timer or closure that still holds an evicted answer keeps it in memory; test it with a weak reference.

## Pages

- **Every text can be translated**: English in the code, inside `_()`, `t()` or `mark()`, with a translation in each file of `empulse/locales/`. See `docs/translating.md`. The review video has its own texts in `review-copy.js`.
- **The button classes of Empulse** (`settings-btn`) instead of the blue default buttons of Pico.
- **A layout has room for longer texts.** Check with `look.py --longer 40`.
- **Each text on a page says something that is not already visible there.**
- **A new page reuses the pattern of its neighbours**: filter toolbar and compact table. The diary is the exception: it shows posters, one entry large, a month of them or all titles as cards.
- **Every chart uses Chart.js with the colours, tooltip, legend and scales of the Graphs page.** No charts built from HTML or CSS, and no second chart library. The only exception is the bar of weeks in the diary. It shows amounts too, but is a slider with a pointer and keys, which Chart.js does not have.
- **No reassuring texts**, such as "a backup is created first" or "you can undo this later". A confirmation only asks the question. The exception is a warning of real data loss, such as "Playback Reporting may no longer have them."
