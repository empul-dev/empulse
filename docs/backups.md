# Backups and restore

| Backup | Created | Kept |
|---|---|---|
| `update-*` | before a different version opens an existing database | the last 3, see `BACKUP_RETENTION` |
| `repair-*` | before a repair under "Settings > Database Check" | the last one |
| `deletion-*` | before an admin deletes a user | the last one |
| `import-*` | before an import from Playback Reporting or its removal | the last one |
| `server-*` | before the earlier plays of an Emby server get new IDs, because the config has another one whose earlier plays use the same IDs, or one that has not answered yet and could be it | the last one |

They are in `/app/data/backups/empulse.db/`, in the same volume as the database. Keep a copy off the host so you can recover if the volume is lost.

Keep backups private. They can contain viewing history, IP addresses, deleted user data and the generated `.empulse_secret`. Store any `SECRET_KEY` you configured separately. The browser download contains only the database.

If the update backup fails, Empulse stops before migrating the database. Leave room for a temporary database copy and SQLite's working files.

## Move or restore a database in the browser

1. Download the database under "Settings > Backup".
2. Upload it under "Settings > Restore". Empulse checks the file and tests migrations on a copy.
3. Restart Empulse to apply it. Everyone has to sign in again.

If the log says the staged restore is invalid, remove the `backups/empulse.db/pending-restore` directory that it names in the log.

## Go back to an earlier version

Run the restore command with Empulse 0.2.18 or later. Stop every Empulse container that uses the database volume before restoring.

1. Stop the Compose service and list its backups.

   ```bash
   docker compose stop empulse
   docker compose run --rm --no-deps --entrypoint ls empulse /app/data/backups/empulse.db
   ```

2. Replace `update-NAME` with the backup directory you want to restore.

   ```bash
   docker compose run --rm --no-deps --entrypoint python empulse \
     -m empulse.restore --db /app/data/empulse.db \
     /app/data/backups/empulse.db/update-NAME
   ```

3. Set the earlier version as `image` in `docker-compose.yml`, for example `ghcr.io/empul-dev/empulse:0.2.18`. The `source_version` in the manifest of the backup names it. If it says `legacy`, use the image you ran before the update.
4. Run `docker compose up -d empulse`.

Skip step 3 for a `repair-*`, `deletion-*`, `import-*` or `server-*` backup. Restoring rolls back all database changes made since the backup, including new plays.

The replaced files stay in an `empulse.db.before-restore-*` directory beside the database. Automatic retention leaves that directory in place. Delete it after you verify the restore.

## An interrupted restore

Empulse does not start while `.empulse.db.restore-in-progress` exists beside the database. This file names a directory with the previous files and a `recovery.json`.

1. Leave all containers stopped.
2. Copy the files that `recovery.json` lists as `original_files` from that directory back beside the database.
3. Beside the database, delete the `managed_files` that are not among the `original_files`.
4. Delete `.empulse.db.restore-in-progress` last, then start the restore again.
