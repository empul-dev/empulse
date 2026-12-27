"""What makes a server convert video. See "Transcode cause" in GLOSSARY.md."""

import json
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from statistics import median

from empulse.formatting import _arrow, _bitrate, _channels, _join, _resolution

MIN_PLAYS = 3  # of a cause, or it is only counted
MIN_DEVICES = 3  # with the same app and reasons, to be one cause
LATEST_PLAYS = 10


@dataclass
class Cause:
    app: str | None
    devices: tuple[str | None, ...]  # the names, the one with the longest plays first, like the users
    users: tuple[str | None, ...]
    reasons: tuple[str, ...]  # of Emby, empty if it gave none
    facts: tuple[str, ...]  # what the reasons are about, as far as it was recorded
    plays: int
    seconds: int
    latest: list[Mapping]  # the last plays, newest first


@dataclass
class Causes:
    causes: list[Cause]  # longest first
    other_plays: int  # of causes with too few of them
    seconds: int  # of all plays


def _details(play: Mapping) -> dict[str, dict]:
    """What was recorded about the file and what Emby made of it. A part that is missing or damaged is empty."""
    try:
        info = json.loads(play["stream_info"] or "{}")
    except ValueError:
        info = {}
    found = info if isinstance(info, dict) else {}
    parts = {name: found.get(name) for name in ("video", "audio", "media", "transcode")}
    details = {name: part if isinstance(part, dict) else {} for name, part in parts.items()}
    details["transcode"].setdefault("video_codec", (play["transcode_video_codec"] or "").upper())
    return details


# What a play was converted from and to, "" where that is unknown


def _codec(video: dict, detail: str | None = "") -> str:
    return _join(" ", video["codec"], detail) if video.get("codec") else ""


def _format(info: dict) -> tuple[str, str]:
    video = info["video"]
    depth = video.get("bit_depth") or 0
    return _codec(video, f"{depth} bit" if depth > 8 else ""), info["transcode"].get("video_codec") or ""


def _profile(info: dict) -> tuple[str, str]:
    return _codec(info["video"], info["video"].get("profile")), _format(info)[1]


def _range(info: dict) -> tuple[str, str]:
    dynamic_range = info["video"].get("video_range")
    # "SDR" is also recorded if Emby told nothing
    return _codec(info["video"], dynamic_range if dynamic_range != "SDR" else ""), _format(info)[1]


def _size(info: dict) -> tuple[str, str]:
    return tuple(_resolution(part.get("width"), part.get("height")) for part in (info["video"], info["transcode"]))


def _framerate(info: dict) -> tuple[str, str]:
    return tuple(f"{part['framerate']:g} fps" if part.get("framerate") else "" for part in (info["video"], info["transcode"]))


def _sound(info: dict) -> tuple[str, str]:
    source, target = info["audio"], info["transcode"]
    return (
        _join(" ", source.get("codec"), _channels(source.get("channels"))),
        _join(" ", target.get("audio_codec"), _channels(target.get("audio_channels"))),
    )


def _container(info: dict) -> tuple[str, str]:
    return info["media"].get("container") or "", info["transcode"].get("container") or ""


def _bitrates(info: dict) -> tuple[int, int]:
    return info["video"].get("bitrate") or 0, info["transcode"].get("video_bitrate") or info["transcode"].get("bitrate") or 0


def _known(plays: list[dict], aspect: Callable) -> list[tuple]:
    """Only the plays with both source and target, if there are any."""
    pairs = [aspect(info) for info in plays]
    return [pair for pair in pairs if all(pair)] or [pair for pair in pairs if any(pair)]


def _describe(plays: list[dict], aspect: Callable) -> str:
    """The most frequent conversions, or for bitrates the medians."""
    pairs = _known(plays, aspect)
    if aspect is _bitrates:
        source, target = (_bitrate(median(known)) if (known := list(filter(None, side))) else ""
                          for side in (zip(*pairs) if pairs else ((), ())))
        return _join(", ", source and f"files {source}", target and f"players get {target}")
    texts = [_arrow(source, target) if source else f"to {target}" for source, target in pairs]
    found = [text for text, _ in Counter(texts).most_common()]
    return ", ".join(found[:3]) + (" and others" if len(found) > 3 else "")


_ABOUT = {
    "ContainerBitrateExceedsLimit": _bitrates,
    "VideoBitrateNotSupported": _bitrates,
    "VideoCodecNotSupported": _format,
    "VideoLevelNotSupported": _format,
    "VideoBitDepthNotSupported": _format,
    "VideoProfileNotSupported": _profile,
    "VideoRangeNotSupported": _range,
    "VideoRangeTypeNotSupported": _range,
    "VideoResolutionNotSupported": _size,
    "VideoFramerateNotSupported": _framerate,
    "ContainerNotSupported": _container,
}


def _facts(reasons: tuple[str, ...], plays: list[Mapping]) -> tuple[str, ...]:
    details = [play["details"] for play in plays]
    aspects = [_sound if "Audio" in reason else _ABOUT.get(reason) for reason in reasons]
    facts = [_describe(details, aspect) for aspect in dict.fromkeys(filter(None, aspects))]
    if "SubtitleCodecNotSupported" in reasons:
        facts.append("video converted to show subtitles")
    elif not any(aspects):
        facts = [_describe(details, aspect) for aspect in (_format, _size, _bitrates)]
    return tuple(filter(None, facts))


def _reasons(details: dict) -> tuple[str, ...]:
    """Without those for sound and container, if there is one for the picture."""
    reasons = set(details["transcode"].get("reasons") or ())
    about_picture = {r for r in reasons if "Audio" not in r and r != "ContainerNotSupported"}
    return tuple(sorted(about_picture or reasons))


def _seconds(plays: Iterable[Mapping]) -> int:
    return sum(play["duration_seconds"] for play in plays)


def _by_length(groups: Mapping) -> list[tuple]:
    """The keys and plays, longest first."""
    return sorted(groups.items(), key=lambda group: (-_seconds(group[1]), str(group[0])))


def _cause(app: str | None, devices: tuple[str | None, ...], reasons: tuple[str, ...], plays: list[Mapping]) -> Cause:
    plays = sorted(plays, key=lambda play: (play["started_at"], play["id"]), reverse=True)
    by_user = defaultdict(list)
    for play in plays:
        by_user[play["user_id"]].append(play)
    users = tuple(group[0]["user_name"] for _, group in _by_length(by_user))
    return Cause(app, devices, users, reasons, _facts(reasons, plays), len(plays), _seconds(plays), plays[:LATEST_PLAYS])


def find_causes(plays: Iterable[Mapping]) -> Causes:
    """From video transcodes."""
    by_app = defaultdict(lambda: defaultdict(list))
    for play in ({**play, "details": _details(play)} for play in plays):
        by_app[play["client"], _reasons(play["details"])][play["device_name"]].append(play)

    causes, other_plays, seconds = [], 0, 0
    for (app, reasons), by_device in by_app.items():
        devices = _by_length(by_device)
        if app and len(devices) >= MIN_DEVICES:
            groups = [(tuple(name for name, _ in devices), [play for _, group in devices for play in group])]
        else:
            groups = [((name,), group) for name, group in devices]
        for names, group in groups:
            seconds += _seconds(group)
            if len(group) < MIN_PLAYS:
                other_plays += len(group)
            else:
                causes.append(_cause(app, names, reasons, group))
    causes.sort(key=lambda cause: (-cause.seconds, str((cause.app, cause.devices, cause.reasons))))
    return Causes(causes, other_plays, seconds)
