# Movies are grouped beside the history, not in it

Emby gives each version of a movie its own item ID and a new one when a file is imported again, so grouping by item ID splits one movie into several. We store movie keys in a separate `movie_identity` table that the `counted_plays` view joins, instead of rewriting `history.item_id`. The history keeps what was really played, and going back to a release without the table restores the old grouping.

A wrong match is worse than a missing one, because it silently adds up two different movies:

- A movie key belongs to an item ID together with the title and year that were played, because another Emby server gives the same IDs to other movies.
- An ID that is gone from Emby, or now belongs to another movie, is matched by title and year only while exactly one movie fits. This is decided anew on every sync.
- Provider IDs are remembered after a version is deleted. They also count as candidates for title matches, so a deleted movie does not pass its plays on to a remake.
- The movies of all servers are matched together, by the same rules. Two that both exist and have no provider ID in common stay apart, also with the same title and year.
- An ID is gone only if its own server says so. While that server is down or disconnected, its movies count as what they were: they keep their matches and still make a title ambiguous. Only links move, to a copy on a server that answered.
