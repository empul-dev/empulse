# Empulse

Empulse is a playback dashboard for [Emby](https://emby.media). It shows what's playing now and keeps a history you can filter by user, title or player.

![Empulse dashboard with sample playback data](docs/images/dashboard.png)

## Playback history

Open a play to see the device, IP address, watch time and pauses. If Emby transcoded the stream, Empulse shows the reason Emby reported and the source and output formats.

![Playback details for a sample stream](docs/images/history.png)

Open **Graphs → Transcode Reasons by Client** to see which players keep requesting a transcode and why. Use **Unwatched** to find movies and series nobody has played since Empulse started tracking them. You can export the filtered history as CSV or JSON.

![Transcode reasons grouped by player](docs/images/graphs.png)

## Install

You need Docker and an API key from Emby. Create the key in Emby under "Settings > API Keys".

1. Save this as `docker-compose.yml`:

   ```yaml
   services:
     empulse:
       image: ghcr.io/empul-dev/empulse:latest
       ports:
         - "127.0.0.1:8189:8189"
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

This example publishes the dashboard on the Docker host's loopback interface. Empulse starts collecting playback history once it connects to Emby. Users who are not admins see only their own streams, history and statistics.

## Several Emby servers

Add a numbered address and key for every further server, then `_3` and so on:

```yaml
      environment:
        - EMBY_URL=http://your-emby-server:8096
        - EMBY_API_KEY=your-api-key
        - EMBY_URL_2=http://your-second-server:8096
        - EMBY_API_KEY_2=its-api-key
```

Choose between all servers and a single one in the navigation. A movie or series that is on several servers counts as one title.

The admins of the first server are the admins of Empulse. Everyone else signs in to their own server and sees nothing of the others. If you take a server out of the settings, its plays stay.

If someone has a user on more than one server, link these users under "Settings". They then count as one person and see their plays from all their servers, whichever they sign in to.

## Import earlier plays

If the Emby plugin [Playback Reporting](https://github.com/faush01/playback_reporting) is installed, Empulse can take over what it recorded before. Open **Settings → Import from Playback Reporting**.

By default, the plugin deletes plays after 3 months. Raise the retention in its settings early, even if you import later.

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
| `EMBY_URL_2`, `EMBY_API_KEY_2` | none | A second Emby server, then `_3` and so on |
| `DB_PATH` | `empulse.db` in the project directory | Path of the database |
| `POLL_INTERVAL` | `10` | Seconds between two requests for the active streams |
| `AUTH_PASSWORD` | none | Password for an admin login that also works while Emby is down |
| `SECRET_KEY` | generated | Key used to sign login sessions. Changing it signs everyone out. |
| `BACKUP_RETENTION` | `3` | Number of update backups to keep |
| `DISABLE_UPDATE_CHECK` | `false` | `true` stops the check for new releases |
| `EMPULSE_HOST` | `127.0.0.1` | Address that `python run.py` listens on, not used in Docker |
| `EMPULSE_PORT` | `8189` | Port that `python run.py` listens on, not used in Docker |

If no streams show up, check `docker compose logs empulse`. For an Emby server outside the Empulse container, use an address the container can reach.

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
