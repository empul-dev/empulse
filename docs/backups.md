# Backups and restore

| Backup | Created | Kept |
|---|---|---|
| `update-*` | before the first start of another version | the last 3, see `BACKUP_RETENTION` |
| `repair-*` | before a repair under "Settings > Database Check" | the last one |
| `deletion-*` | before an admin deletes a user | the last one |

They are in `/app/data/backups/empulse.db/`, in the same volume as the database. Copy the volume to another device too, or a broken disk takes the backups with it.

A backup contains the generated `.empulse_secret`, but not a `SECRET_KEY` that you have set yourself. Keep that one separately. Older backups still contain the data of deleted users.

If Empulse cannot create the backup, it does not start. It needs disk space for the backups and one more copy of the database.

## Move or restore a database in the browser

1. Download the database under "Settings > Backup".
2. Upload it under "Settings > Restore". Empulse checks the file.
3. Restart Empulse to apply it. Everyone has to sign in again.

If Empulse refuses to start afterwards, remove the `backups/empulse.db/pending-restore` directory that it names in the log.

## Go back to an earlier version

Use the image of 0.2.18 or later for the restore, even if you go back to an older one.

1. Stop Empulse and look up the name of the backup:

   ```bash
   docker compose stop empulse
   docker compose run --rm --no-deps --entrypoint ls empulse /app/data/backups/empulse.db
   ```

2. Restore it:

   ```bash
   docker compose run --rm --no-deps --entrypoint python empulse \
     -m empulse.restore --db /app/data/empulse.db \
     /app/data/backups/empulse.db/update-NAME
   ```

3. Set the earlier version as `image` in `docker-compose.yml`, for example `ghcr.io/empul-dev/empulse:0.2.18`. The `source_version` in the manifest of the backup names it. `legacy` means a version before 0.2.18. With the newer image, the update would run again.
4. Run `docker compose up -d empulse`.

Skip step 3 for a `repair-*` or `deletion-*` backup. Every restore also takes back the plays recorded since the backup.

The replaced files stay in an `empulse.db.before-restore-*` directory beside the database. Delete it when everything works.

## An interrupted restore

Empulse does not start while `.empulse.db.restore-in-progress` exists beside the database. This file names a directory with the previous files and a `recovery.json`.

1. Leave all containers stopped.
2. Copy the files that `recovery.json` lists as `original_files` from that directory back beside the database.
3. Beside the database, delete the `managed_files` that are not among the `original_files`.
4. Delete `.empulse.db.restore-in-progress` last, then start the restore again.
