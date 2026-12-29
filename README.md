# Empulse

Empulse is a playback dashboard for [Emby](https://emby.media), similar to Tautulli for Plex. It shows who is watching what right now, keeps a history of every play and has statistics for each user and library.

![Empulse dashboard with sample playback data](docs/images/dashboard.png)

## Features

- Active streams with player, progress and end time. If Emby transcodes, you see what it converts and why.
- Playback history that you can search and filter by user, media type and what Emby converted
- [Transcoding](#transcoding): which devices make your server convert video, why, and what you can check
- A [diary](#diary) for each user: what they watched and when, with posters
- Graphs of when your server is busy, how many streams run at once and what each player gets
- [Cleanup](#cleanup): the movies and series nobody has used for a long time, and how much space each takes
- [Several Emby servers](#several-emby-servers) in one dashboard
- [Import of earlier plays](#import-earlier-plays) from the plugin Playback Reporting
- Sign-in with the Emby account. Users who are not admins see only their own plays.
- English and German, with formats for dates and times that each user can choose
- A year in review for each user, as a short video

## Playback history

Open a play to see the device, IP address, watch time and pauses. If Emby transcoded the stream, you also see why and what was converted.

![Playback details for a sample stream](docs/images/history.png)

## Transcoding

Converting video is what keeps a server busy. This page lists the causes, the longest first: the device, the reason Emby gave and what the player got instead. If the reason has a clear cause, it also says what you can check, such as a bitrate limit or the subtitles. Only admins see it.

![Devices for which Emby converts video, with the reason and the hours](docs/images/transcoding.png)

## Diary

When did I see that movie, and which episode was I at? Every user finds what they watched as a timeline, as a calendar and as a list of all titles, down to the single episode. Admins can open the diary of any user.

![A movie in the diary, with the evenings before and after it](docs/images/diary.png)

## Graphs

See when your server is busy, and which players and users get the original file.

![What Emby converted for each player](docs/images/graphs.png)

## Cleanup

Find what you can delete when the disk is full. Cleanup also counts what your users watched before you installed Empulse, as far as Emby knows it. Sort by size or last use, filter by library or type, and open a title in Emby to delete it there.

![Movies and series that nobody has used for a year, with their size](docs/images/cleanup.png)

## Install

You need Docker and an API key from Emby. Create the key in Emby under "Settings > API Keys".

1. Save this as `docker-compose.yml`:

   ```yaml
   services:
     empulse:
       image: ghcr.io/empul-dev/empulse:latest
       ports:
         - "8189:8189"
       volumes:
         - empulse-data:/app/data
       environment:
         - EMBY_URL=http://your-emby-server:8096
         - EMBY_API_KEY=your-api-key
         - DB_PATH=/app/data/empulse.db
       restart: unless-stopped

   volumes:
     empulse-data:
   ```

2. Enter the API key and the address of your Emby server. Do not use `localhost`: inside the container, that is the container itself. If your browser opens Emby under a different address, add it as `EMBY_EXTERNAL_URL`, for example `https://emby.example.com`. Links to Emby then lead there.
3. Run `docker compose up -d` and open `http://your-docker-host:8189`.
4. Sign in with your Emby admin account. To let other users in, enable them under "Users".

Empulse records plays from now on. If you have the plugin Playback Reporting, you can [import earlier ones](#import-earlier-plays).

## Import earlier plays

If the Emby plugin [Playback Reporting](https://github.com/faush01/playback_reporting) is installed, Empulse can import what it recorded before. The dashboard shows how many plays it found. Open **Settings → Import from Playback Reporting** to check them per user and import them.

![Plays from Playback Reporting before the ones Empulse recorded](docs/images/import.png)

By default, the plugin deletes plays after 3 months. Raise the retention in its settings early, even if you import later.

## Several Emby servers

Add the address and key of the second server with `_2`, of a third one with `_3` and so on:

```yaml
      environment:
        - EMBY_URL=http://your-emby-server:8096
        - EMBY_API_KEY=your-api-key
        - EMBY_URL_2=http://your-second-server:8096
        - EMBY_API_KEY_2=its-api-key
```

Choose between all servers and a single one in the navigation. A movie or series that is on several servers counts as one title.

The admins of the first server are the admins of Empulse. Everyone else sees only the servers they have a user on. If you take a server out of the settings, its plays stay.

If someone has a user on more than one server, link these users under "Settings". They then count as one person and see their plays from all their servers, whichever password they use.

## Year in review

Empulse turns a user's year into a short video for their phone, with the hours watched, their top series and their movies.

<img src="docs/images/year-in-review.webp" width="200" alt="Clip of a year in review with sample data">

## Update

```bash
docker compose pull && docker compose up -d
```

On the first start with a different version, Empulse backs up the existing database. [Backups and restore](docs/backups.md) explains how to go back.

## Settings

Set these as environment variables, under `environment` in `docker-compose.yml` or in `.env` when you run Empulse without Docker.

| Variable | Default | Description |
|---|---|---|
| `EMBY_URL` | `http://localhost:8096` | Address of your Emby server |
| `EMBY_API_KEY` | none | API key from Emby |
| `EMBY_EXTERNAL_URL` | `EMBY_URL` | Address under which your browser opens Emby, for example `https://emby.example.com`. Links to Emby lead there. |
| `EMBY_URL_2`, `EMBY_API_KEY_2`, `EMBY_EXTERNAL_URL_2` | none | A second Emby server, then `_3` and so on |
| `DB_PATH` | `empulse.db` in the project directory | Path of the database |
| `POLL_INTERVAL` | `10` | Seconds between two requests for the active streams |
| `AUTH_PASSWORD` | none | Password for an admin login that also works while Emby is down |
| `SECRET_KEY` | generated | Key used to sign login sessions. Changing it signs everyone out. |
| `BACKUP_RETENTION` | `3` | Number of update backups to keep |
| `DISABLE_UPDATE_CHECK` | `false` | `true` stops the check for new releases |
| `EMPULSE_HOST` | `127.0.0.1` | Address that `python run.py` listens on, not used in Docker |
| `EMPULSE_PORT` | `8189` | Port that `python run.py` listens on, not used in Docker |

If no streams show up, check `docker compose logs empulse`.

## Development

You need [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/empul-dev/empulse.git
cd empulse
cp .env.example .env    # then enter EMBY_URL and EMBY_API_KEY
make dev                # http://localhost:8189, restarts after every change
make test
make lint
```

[AGENTS.md](AGENTS.md) describes the architecture, [docs/translating.md](docs/translating.md) how to add a language, [docs/releasing.md](docs/releasing.md) the releases.

## License

[MIT](LICENSE)
