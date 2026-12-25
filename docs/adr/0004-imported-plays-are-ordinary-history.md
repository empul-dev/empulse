# Imported plays are ordinary history, their origin is stored beside it

Plays from Playback Reporting go into `history` like any other play, so every statistic counts them without a second source. Which row of the plugin became part of which play is stored in a separate `play_origins` table instead of a column of `history`, because one play can consist of several rows, and a row must stay known after its play was deleted.

- A row is identified by its start time, user and item. Its row ID in the plugin changes when that database is compacted.
- The origin of a play an admin deleted stays, also when all imports are removed, so another import does not bring it back. Deleting a removed user deletes it.
- Only plays before the import boundary are imported, instead of comparing both sources play by play: Empulse and the plugin split and time plays differently, so a comparison would count some of them twice.
- The boundary stays where it is when the earliest play is deleted: `deleted_own_plays_start` keeps its time. Otherwise an import could bring the deleted play back.
- A later import never changes plays that are there already. A row the plugin gained in the meantime becomes a play of its own, even if it continues an imported one.
- An imported play that the user continued within a day, so that Empulse recorded the rest, can be left out when the imports are removed and imported again: by then it runs past the boundary.
- A play Empulse records itself never continues an imported one. Otherwise removing the import would take it along.
