# Empulse

Empulse records who watches what on your [Emby](https://emby.media) server.

![Dashboard](docs/images/dashboard.png)

## What Empulse records

For every play, Empulse stores:

- user, player, device and IP address
- start, stop, pauses and the time actually watched
- direct play, direct stream or transcode, with the reason Emby gives
- container, codec, resolution, bitrate and audio channels, for the file and for the transcoded stream

![A play in the history](docs/images/history.png)

## What you can do with it

- **Find out why Emby transcodes.** "Graphs" lists the reasons for each player.
- **Check your upload.** "Local vs Remote" shows the plays from outside your network and their average bitrate, "Concurrent Streams" the peak of each day.
- **Clean up your library.** "Unwatched" lists the movies and series that nobody has played.
- **Look up a title or a user.** Each has a page with its plays. Several versions of a movie count as one.
- **Export the history** as CSV or JSON, with the filters you have set.
- **Stop a stream** from the dashboard.

In December and January, the dashboard links to a year in review for each user.

![Transcodes and their reasons for each player](docs/images/graphs.png)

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

2. Enter the address of your Emby server and the API key.
3. Run `docker compose up -d` and open [http://localhost:8189](http://localhost:8189).
4. Sign in with your Emby admin account. To let other users in, enable them under "Users".

Empulse only knows the plays since its installation. Users who are not admins see the dashboard and the graphs, but only their own history.

## Update

```bash
docker compose pull && docker compose up -d
```

Empulse backs up its database before each update. [Backups and restore](docs/backups.md) explains how to go back.

## Settings

Set these as environment variables, under `environment` in `docker-compose.yml` or in `.env` when you run Empulse without Docker.

| Variable | Default | Description |
|---|---|---|
| `EMBY_URL` | `http://localhost:8096` | Address of your Emby server |
| `EMBY_API_KEY` | none | API key from Emby |
| `DB_PATH` | `empulse.db` in the project directory | Path of the database |
| `POLL_INTERVAL` | `10` | Seconds between two requests for the active streams |
| `AUTH_PASSWORD` | none | Password for an admin login that also works while Emby is down |
| `SECRET_KEY` | generated | Key that signs the logins. Changing it signs everyone out. |
| `BACKUP_RETENTION` | `3` | Number of update backups to keep |
| `DISABLE_UPDATE_CHECK` | `false` | `true` stops the check for new releases |
| `EMPULSE_HOST` | `127.0.0.1` | Address that `python run.py` listens on, not used in Docker |
| `EMPULSE_PORT` | `8189` | Port that `python run.py` listens on, not used in Docker |

## Troubleshooting

- **You cannot sign in.** Use your Emby user name and password, not the API key.
- **Emby is down.** Sign in with the `AUTH_PASSWORD`, if you have set one.
- **No streams appear.** Check `EMBY_URL`. Inside the container, `localhost` is the container and not your server. `docker compose logs empulse` shows the errors.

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

[AGENTS.md](AGENTS.md) describes the architecture, [docs/releasing.md](docs/releasing.md) the releases.

## License

[MIT](LICENSE)
