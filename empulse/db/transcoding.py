"""Queries of the page "Transcoding"."""

import json

import aiosqlite

from empulse.db.cached import cached
from empulse.db.persons import with_person_names
from empulse.period import Period
from empulse.play_scope import PlayScope
from empulse.transcode_causes import Causes, find_causes


@cached
async def get_transcode_causes(db: aiosqlite.Connection, scope: PlayScope, period: Period) -> Causes:
    plays = await db.execute_fetchall(
        f"""SELECT id, person AS user_id, user_id AS emby_user_id, user_name, server_id, client, device_name, started_at, duration_seconds,
                  transcode_video_codec, stream_info, ip_scope(ip_address) = 'remote' AS is_from_outside
           FROM recorded_plays
           WHERE started_at >= ? AND started_at < ?{scope.sql} AND stream_kind = 'VideoTranscode'""",
        [*period.bounds, *scope.params],
    )
    found = find_causes(await with_person_names(db, [dict(play) for play in plays]))

    # Only these need the titles, which come from a slower view
    names = {play["id"]: play["user_name"] for cause in found.causes for play in cause.latest}
    titles = await db.execute_fetchall(
        """SELECT id, session_key, server_id, item_id, item_name, item_type, series_name, series_id, season_number, episode_number,
                  year, started_at
           FROM counted_plays WHERE id IN (SELECT value FROM json_each(?))""",
        [json.dumps(list(names))],
    )
    by_id = {play["id"]: {**dict(play), "user_name": names[play["id"]]} for play in titles}
    for cause in found.causes:
        # One can be deleted in between
        cause.latest = [by_id[play["id"]] for play in cause.latest if play["id"] in by_id]
    return found
