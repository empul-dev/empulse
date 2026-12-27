# Compare two versions

Runs an earlier version and the current checkout side by side against a simulated Emby, then checks that both answer every page and endpoint alike and stay responsive under load.

```bash
tools/bench/run.sh /path/to/a/copy/of/empulse.db              # against origin/main
tools/bench/run.sh /path/to/a/copy/of/empulse.db v0.2.25 100000
tools/bench/run.sh empulse.db origin/main 100000 '/api/charts/plays-by-type?days=365'
```

The database is only read. The second argument is the version to compare with, the third the number of plays to build from the database (default 100,000). Paths after it are also asked under load: name the endpoints whose queries you changed. The run takes less than a minute; everything it creates is in `build/bench/` and gets replaced by the next run. That directory holds a copy of real playback data, so delete it when you are done.

| File | Purpose |
|---|---|
| `run.sh` | Runs everything below and stops the servers again |
| `make_db.py` | Two databases that end today: `small` with the real plays, `big` with many |
| `fake_emby.py` | Emby with fixed latency, 5,000 titles, 50,000 episodes and three streams |
| `compare.py` | Same answers? Is a write visible at once? Does a logout count? |
| `load.py` | Nine connections at the same time while plays are recorded. Finds deadlocks and requests that wait too long |

- `DIFFERENT` means a different answer. That is a bug unless the change intends it.
- `only the order differs` is harmless for equal plays, but usually a sort key is missing.
- With `load.py`, compare the slowest answer (`max`) of both versions, not only the median. Two runs of the same code differ by up to a factor of three, so only larger differences count.
