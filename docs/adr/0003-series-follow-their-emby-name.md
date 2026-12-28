# Series follow their Emby name

Statistics group by series name. When a series is identified again in Emby, its name changes but its ID does not, so earlier plays would stay behind under the old name. We store the current name in a separate `series_identity` table that the `current_history` view joins, instead of rewriting `history.series_name`. `counted_plays` reads from that view. Everything that shows or groups by a series name reads the views. Totals that need neither that name nor the movie key read `recorded_plays`, the counted plays without these joins, or `history`, because SQLite would run the joins for every row.

- An old name belongs to a series ID together with the name that was played, because another Emby server gives the same IDs to other series.
- One episode whose file is still in Emby, recognised by its exact runtime, is proof for every play under that ID and name, including plays of deleted episodes.
- Without proof a series keeps its old name. A name once found stays when the evidence for it disappears later.
- Deleting the rows of `series_identity` restores the recorded names until the next sync.
- Every server is asked for the names of its own series. A series that has the same name on two servers is therefore one title, and one that has different names there stays two. The names of a server that is down or disconnected stay as they are.

## A series that was added again

A series that was removed from Emby and added again has another ID there, so the poster of the played one is gone. The same sync stores the ID it has now in `readded_series`, beside the history like the name. The diary uses it for poster and link only: titles are still grouped by name, and no entry or number depends on it.

- A wrong poster is worse than a placeholder. The ID is taken only if exactly one series on the same server has exactly the current name, and this is decided anew on every sync. Emby is asked for all its series instead of searching for the name, because a search can leave some out.
- An ID is gone only if its own server says so, as for movies in ADR 0002. While that server is down, disconnected, without any series or possibly a copy, what is known stays.
- An ID that Emby still has is kept, also if the series has another name there without proof that it is the same. It is more likely renamed than another one.
- The ID found is always on the server of the play, so whoever may see the one may see the other.
- When a server gets its prefix later (ADR 0005), what was found for IDs without one is dropped: it could be from either server. The next sync finds it again.
