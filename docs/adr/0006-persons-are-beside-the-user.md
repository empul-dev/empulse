# Persons are stored beside the user

An admin can link users who are the same person, most often one user on each of several servers. A person counts once in the statistics, but which user played something is a fact from Emby that a wrong link must not destroy. So `history.user_id` is never changed. `users.person_id` says who is linked, and `history.person_id` repeats it, because the statistics group by it and a covering index cannot reach into another table.

- `person_id` is the ID of the main user: the one on the first of the servers. Their name and picture stand for the person. It is NULL for everyone who is not linked, so unlinking restores the state before exactly, and going back to an earlier release works.
- `history.person_id` can always be derived again (`SYNC_PLAYS` in `db/persons.py`). That happens after every link and at every start, for plays an earlier release recorded meanwhile. Because nothing can be lost, linking makes no backup, but it uses the transaction and the lock of `safe_write.py`.
- Only users who are not linked can be linked. Adding a third user to a person means unlinking first. Otherwise it would be open which state unlinking restores.
- Equal names are only suggested. A link gives access to the plays of someone else, so a wrong one would show them to a stranger.
- What a linked user may see is asked for with every request and every WebSocket message, never stored in the session, so that unlinking takes it away at once. A user keeps the role of their own login: linked to an admin, they see the admin's plays but do not become one.
- Queries about one user take any `user_id` of the person and look up the others. Rankings group by `person`, a column of the views.
- A title hidden from the year in review is stored for every user of the person at that time. It stays hidden for each of them after unlinking, and after the data of one is deleted.
- Deleting the data of a removed user takes them out of their person first. If they were the main user, another one takes that place.
