# Series follow their Emby name

Statistics group by series name. When a series is identified again in Emby, its name changes but its ID does not, so earlier plays would stay behind under the old name. We store the current name in a separate `series_identity` table that the `current_history` view joins, instead of rewriting `history.series_name`. `counted_plays` reads from that view. Everything that shows or groups by a series name reads the views. Totals that need neither that name nor the movie key read `recorded_plays`, the counted plays without these joins, or `history`, because SQLite would run the joins for every row.

- An old name belongs to a series ID together with the name that was played, because another Emby server gives the same IDs to other series.
- One episode whose file is still in Emby, recognised by its exact runtime, is proof for every play under that ID and name, including plays of deleted episodes.
- Without proof a series keeps its old name. A name once found stays when the evidence for it disappears later.
- Deleting the rows of `series_identity` restores the recorded names until the next sync.
