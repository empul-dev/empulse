# Movies are grouped beside the history, not in it

Emby gives each version of a movie its own item ID and a new one when a file is imported again, so grouping by item ID splits one movie into several. We store the movie key per item ID in a separate `movie_identity` table that the `counted_plays` view joins, instead of rewriting `history.item_id`. The history keeps what was really played, a wrong match corrects itself on the next sync, and dropping the table restores the old behaviour.

A wrong match is worse than a missing one, because it silently adds up two different movies. An ID that is gone from Emby is therefore matched by title and year only if exactly one movie fits, and otherwise stays on its own.
