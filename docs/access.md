# Login and access

Who may sign in, and who may see what. For changes to login, roles or visibility, and for new routes.

## Sessions

`AuthMiddleware` in `web/auth.py` checks HMAC-signed session tokens, the origin of requests that change something (CSRF) and the role (admin or viewer). Sign-ins are limited to 5 in 5 minutes per IP, with a lock per server and name besides. Of the Emby users, only admins of the first server are admins.

## Own plays

- Viewers read only their own plays. `get_scope` in `web/deps.py` gives a handler the `PlayScope`; `tests/test_own_data_only.py` tests every route.
- If an admin has linked them to other users, the plays of those are their own too. `PlayScope.user_ids` holds all users of the person and is looked up with every request (`tests/test_linked_users_access.py`).
- A user who is not in Emby any more opens no server (`PlayScope.gone_ids`), but their plays stay.

## Own display choice

`PUT /api/display-choice` saves the language and formats of whoever is signed in. It takes no user ID, so nobody can change those of others, not even an admin. `GET` answers with the dialog, also only for whoever asks. The login check reads them together with the session. The local admin has no row in `users`, so theirs are in a cookie, whose values are checked with every request.

## Several servers

- Viewers get nothing of servers other than their own. `PlayScope.may_see` tells by the prefix of an ID, and `require_visible` refuses before any cache is asked (`tests/test_access_per_server.py`).
- The server chosen in the navigation is a cookie that `get_scope` puts into the scope as `PlayScope.server`. It narrows queries but says nothing about access (`tests/test_choose_server.py`). `get_full_scope` ignores it.
