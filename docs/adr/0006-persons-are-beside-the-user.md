# Persons are stored beside the user

An admin can link users who are the same person, most often one user on each of several servers. A person counts once in the statistics, but which user played something is a fact from Emby that a wrong link must not destroy. So linking never changes `history.user_id`. `users.person_id` says who is linked, and `history.person_id` repeats it, because the statistics group by it and a covering index cannot reach into another table.

- `person_id` is the ID of the main user: the one on the first of the servers. Their name and picture stand for the person. It is NULL for everyone who is not linked, so unlinking restores the state before, and going back to an earlier release works.
- `history.person_id` can always be derived again (`SETTLE` in `db/persons.py`). That happens after every change of who is linked and at every start, because an earlier release can have recorded plays or deleted a main user meanwhile. Because nothing can be lost, linking makes no backup, but it uses the transaction and the lock of `safe_write.py`.
- Only users who are not linked can be linked. Adding a third user to a person means unlinking first. Otherwise it would be open which state unlinking restores. For the same reason, an equal name is only suggested among users who are not linked.
- Equal names are only suggested. A link gives access to the plays of someone else, so a wrong one would show them to a stranger.
- What a linked user may see is asked for with every request and every WebSocket message, never stored in the session, so that unlinking takes it away at once. A user keeps the role of their own login: linked to an admin, they see the admin's plays but do not become one.
- A linked user who was removed from their server no longer opens it, but their plays still belong to the person. Whether someone may sign in to Empulse as a user (`users.enabled`) does not matter for the link: it is off for everyone at first, and the admin has linked them on purpose.
- Queries about one user take any `user_id` of the person and look up the others. Rankings group by `person`, a column of the views.
- A title hidden from the year in review is stored for every user of the person at that time. This is the one thing unlinking does not take back: what was hidden or shown meanwhile stays so for each of them, also after the data of one is deleted.
- Deleting the data of a removed user takes them out of their person first. If they were the main user, another one takes that place.
