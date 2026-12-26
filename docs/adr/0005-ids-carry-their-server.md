# IDs carry their server, and history is not rewritten

Two Emby servers give the same item, series and library IDs to different things. Every query, link, poster, cache entry and identity table uses these IDs, so telling servers apart by a second column would mean adding it to each of them, and one forgotten place would silently mix two titles. Instead, IDs of every further server get a prefix with its number, such as `s2-76985`, and everything else treats an ID as opaque text. The server that was known at the update keeps its IDs, so no recorded play has to be rewritten, and with one server, going back to an earlier release still works.

- Only `EmbyClient` adds and removes the prefix, with `KnownServer`. Recognising a server compares its users the same way. An ID of another server is never sent to Emby: it would name something else there.
- The number belongs to the ID Emby gives its own server, stored in `servers`. The address and the position in the config can change without making it another server.
- A server with an unknown ID but with users of a known one is that server, for example after a new installation. User IDs are random, so they do not collide like item IDs.
- Every server whose users were known before the update has no prefix, because its recorded plays have none. Two of them can still share item IDs, as before.
- `history.server_id` exists for filtering, not for telling IDs apart. It holds the number, which stays when Emby's ID changes. `users.server_id` holds Emby's ID, as it did before.
- A play whose user's server is unknown stays without one instead of being guessed.
- While Emby does not list its users, because the API key is missing or wrong, someone new who logs in could be on the known server or on another one. Nothing is stored and that login is refused, because a wrong decision would be permanent. A known user or a working key settles it.
- Until Emby has answered once, no ID is taken from or sent to it. Otherwise plays of a further server could be recorded without their prefix.
- API keys and the configured addresses never go into the database, because backups contain it.
