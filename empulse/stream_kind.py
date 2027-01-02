"""The stream kind: what Emby did to a stream, by its most expensive part. See GLOSSARY.md."""

import json
import re
from collections.abc import Mapping

from empulse.i18n import mark

# The texts are translated when shown. From the cheapest to the most expensive. "Transcode" is one of which nothing else is known.
STREAM_KINDS = {
    "DirectPlay": mark("Direct Play"),
    "DirectStream": mark("Direct Stream"),
    "Transcode": mark("Transcode"),
    "Remux": mark("Remux"),
    "AudioTranscode": mark("Audio transcode"),
    "VideoTranscode": mark("Video transcode"),
}
# For queries of the history: whether Emby converted something, and its reasons as JSON, NULL if there are none
IS_TRANSCODE_SQL = "stream_kind NOT IN ('DirectPlay', 'DirectStream')"
REASONS_SQL = "CASE WHEN json_valid(stream_info) THEN stream_info -> '$.transcode.reasons' END"
NO_REASON = "Unknown"  # stands for a transcode of which Emby gave no reason
# What the kind of a play depends on
KIND_COLUMNS = ("play_method", "video_decision", "audio_decision", "stream_info", "item_type")
MIGRATION_COLUMNS = (*KIND_COLUMNS, "duration_seconds", "stopped_at")
# When the play method began to be corrected in the history: the version, and the earliest time (UTC) a test version did
_METHOD_CORRECTED_BY = (0, 2, 27)
_METHOD_CORRECTED_SINCE = "2026-12-26T20:58"
_IS_DIRECT = {"Direct Stream": True, "Transcode": False}  # "Direct Play" is also recorded if Emby told nothing


def _details(stream_info: str | None) -> dict:
    try:
        info = json.loads(stream_info or "{}")
    except ValueError:
        return {}
    details = info.get("transcode") if isinstance(info, dict) else None
    return details if isinstance(details, dict) else {}


def stream_kind(play: Mapping[str, str | None]) -> str | None:
    """Of an active stream or a play, from its KIND_COLUMNS. None if Emby did not say how it plays."""
    method = play.get("play_method")
    if method not in ("Transcode", "DirectStream"):
        # Emby sends details while it still calls a stream "DirectPlay" at the start
        return "DirectPlay" if method == "DirectPlay" else None

    # The details come first: until 0.2.26, they were renewed during a play, but the decisions were not
    details = _details(play.get("stream_info"))
    is_direct = {}
    for part in ("video", "audio"):
        told = details.get(f"is_{part}_direct")
        is_direct[part] = _IS_DIRECT.get(play.get(f"{part}_decision")) if told is None else told
    if play.get("item_type") == "Audio":
        is_direct["video"] = None  # music has no picture

    if is_direct["video"] is False:
        return "VideoTranscode"
    if is_direct["audio"] is False:
        return "AudioTranscode"
    if method == "DirectStream":
        return "DirectStream"
    return "Remux" if True in is_direct.values() else "Transcode"


def corrects_method(release: str | None) -> bool:
    """Whether the version that last used a database corrected the play method. None if it did not leave its number."""
    number = re.match(r"(\d+)\.(\d+)\.(\d+)", release or "0.0.0")
    return number is None or tuple(map(int, number.groups())) >= _METHOD_CORRECTED_BY


def earlier_stream_kind(play: Mapping, was_corrected: bool) -> str | None:
    """Of a play that was recorded without its kind, from its MIGRATION_COLUMNS.

    was_corrected: corrects_method() of the version that recorded last. If it did not, no play was corrected.
    Otherwise it is only known of those from before the first version that did.

    Until 0.2.26, the play method stayed that of the first sighting, when Emby can call any stream
    "DirectPlay". It corrects that within seconds. If a longer play still had details of a conversion
    when it was last seen, it was one."""
    is_mistaken = (
        play["play_method"] == "DirectPlay" and (not was_corrected or play["stopped_at"] < _METHOD_CORRECTED_SINCE)
        and (play["duration_seconds"] or 0) >= 60 and _details(play["stream_info"])
    )
    return stream_kind({**play, "play_method": "Transcode"} if is_mistaken else play)


def cost(kind: str | None) -> int:
    """The higher, the more expensive. -1 if it is unknown."""
    return list(STREAM_KINDS).index(kind) if kind in STREAM_KINDS else -1


def cost_sql(kind: str) -> str:
    """The same as an expression, for a column or parameter. Also ranks play methods, whose names are among the kinds."""
    ranks = " ".join(f"WHEN '{name}' THEN {cost(name)}" for name in STREAM_KINDS)
    return f"CASE {kind} {ranks} ELSE -1 END"
