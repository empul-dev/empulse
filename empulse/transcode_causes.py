"""What makes a server convert video. See "Transcode cause" in GLOSSARY.md."""

import json
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from statistics import median

from empulse.formatting import _arrow, _bitrate, _channels, _join, _resolution
from empulse.i18n import exact_number, mark, t

MIN_PLAYS = 3  # of a cause, or it is only counted
MIN_DEVICES = 3  # with the same app and reasons, to be one cause
LATEST_PLAYS = 10

BITRATE = "ContainerBitrateExceedsLimit"


@dataclass
class Fact:
    """What was converted from and to. A query remembers it for every language, so describe() makes the text later."""
    aspect: Callable[[dict], tuple]
    examples: list[dict]  # details of a play for each of the most frequent conversions, for bitrates only the medians
    has_others: bool = False


@dataclass
class Cause:
    app: str | None
    devices: tuple[str | None, ...]  # the names, the one with the longest plays first, like the users
    users: tuple[tuple[str | None, int | None], ...]  # name and server, None if it is unknown or there are several
    reasons: tuple[str, ...]  # of Emby, empty if it gave none
    facts: tuple[Fact, ...]  # what the reasons are about, as far as it was recorded
    plays: int
    seconds: int
    latest: list[Mapping]  # the last plays, newest first
    users_outside: tuple[tuple[str, int | None], ...]  # IDs in Emby and server of those with plays from outside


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


def _fps(rate: float | None) -> str:
    # That of the file is recorded with one decimal
    return exact_number(f"{rate:.1f}".removesuffix(".0")) + " fps" if rate else ""


def _framerate(info: dict) -> tuple[str, str]:
    return _fps(info["video"].get("framerate")), _fps(info["transcode"].get("framerate"))


def _sound(info: dict) -> tuple[str, str]:
    source, target = info["audio"], info["transcode"]
    return (
        _join(" ", source.get("codec"), _channels(source.get("channels"))),
        _join(" ", target.get("audio_codec"), _channels(target.get("audio_channels"))),
    )


def _sound_bitrate(info: dict) -> tuple[str, str]:
    return _bitrate(info["audio"].get("bitrate")), _bitrate(info["transcode"].get("audio_bitrate"))


def _container(info: dict) -> tuple[str, str]:
    return info["media"].get("container") or "", info["transcode"].get("container") or ""


def _bitrates(info: dict) -> tuple[int, int]:
    return info["video"].get("bitrate") or 0, info["transcode"].get("video_bitrate") or info["transcode"].get("bitrate") or 0


def _subtitles(info: dict) -> tuple:
    return ()  # nothing to compare


def _known(plays: list[dict], aspect: Callable) -> list[tuple[tuple, dict]]:
    """Source and target of each play with its details. Only the plays with both, if there are any."""
    found = [(aspect(info), info) for info in plays]
    return [entry for entry in found if all(entry[0])] or [entry for entry in found if any(entry[0])]


def _conversion(source: str, target: str) -> str:
    return _arrow(source, target) if source else t("to %(format)s", format=target)


def _fact(plays: list[dict], aspect: Callable) -> Fact | None:
    """The most frequent conversions, or for bitrates the medians. None if nothing is known."""
    known = _known(plays, aspect)
    if not known:
        return None
    if aspect is _bitrates:
        source, target = (median(rates) if (rates := list(filter(None, side))) else 0 for side in zip(*(pair for pair, _ in known)))
        return Fact(aspect, [{"video": {"bitrate": source}, "transcode": {"video_bitrate": target}}])
    texts = [_conversion(*pair) for pair, _ in known]
    found = [text for text, _ in Counter(texts).most_common()]
    return Fact(aspect, [known[texts.index(text)][1] for text in found[:3]], has_others=len(found) > 3)


def describe(fact: Fact) -> str:
    """In the language of the request."""
    if fact.aspect is _subtitles:
        return t("video converted to show subtitles")
    if fact.aspect is _bitrates:
        source, target = map(_bitrate, _bitrates(fact.examples[0]))
        if source and target:
            return t("files %(source)s, players get %(target)s", source=source, target=target)
        return t("files %(source)s", source=source) if source else t("players get %(target)s", target=target)
    found = ", ".join(_conversion(*fact.aspect(info)) for info in fact.examples)
    return t("%(conversions)s and others", conversions=found) if fact.has_others else found


_ABOUT = {
    BITRATE: _bitrates,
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
    "AudioBitrateNotSupported": _sound_bitrate,
}


# What an admin can check. All other reasons have no clear cause.
_STEPS = (
    ({BITRATE}, mark('Check the quality setting in the Emby app: "Auto" can pick too little.')),
    ({"SubtitleCodecNotSupported"}, mark("Try an external SRT file or another subtitle track.")),
    (
        {f"Video{what}NotSupported" for what in ("Codec", "Profile", "Level", "BitDepth", "Range", "RangeType", "Resolution")},
        mark("Try another player or add a second version of the file."),
    ),
)


def steps(cause: Cause, limits: Mapping[str, str]) -> list[str]:
    """All that apply, because fixing one reason alone does not stop the transcode.

    *limits* are the names and bitrates of the users Emby limits outside its network, by ID."""
    found = [t(step) for reasons, step in _STEPS if not reasons.isdisjoint(cause.reasons)]
    own = [limits[user_id] for user_id, _ in cause.users_outside if user_id in limits]
    if own and BITRATE in cause.reasons:  # its step is the first
        found[0] += " " + t("Also check the limit in Emby for plays from outside: %(limits)s.", limits=", ".join(own))
    return found


def _facts(reasons: tuple[str, ...], plays: list[Mapping]) -> tuple[Fact, ...]:
    details = [play["details"] for play in plays]
    aspects = [_ABOUT.get(reason) or (_sound if "Audio" in reason else None) for reason in reasons]
    facts = [_fact(details, aspect) for aspect in dict.fromkeys(filter(None, aspects))]
    if "SubtitleCodecNotSupported" in reasons:
        facts.append(Fact(_subtitles, []))
    elif not any(aspects):
        facts = [_fact(details, aspect) for aspect in (_format, _size, _bitrates)]
    return tuple(filter(None, facts))


def _reasons(details: dict) -> tuple[str, ...]:
    """Without those for sound and container, if there is one for the picture."""
    reasons = set(details["transcode"].get("reasons") or ())
    others = {r for r in reasons if "Audio" not in r and r != "ContainerNotSupported"}
    has_one_for_picture = others - {"DirectPlayError"}  # which does not say what failed
    return tuple(sorted(others if has_one_for_picture else reasons))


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
    users = []
    for _, group in _by_length(by_user):
        servers = {play["server_id"] for play in group}
        users.append((group[0]["user_name"], servers.pop() if len(servers) == 1 else None))
    users_outside = dict.fromkeys(
        (play["emby_user_id"], play["server_id"]) for play in plays if play["is_from_outside"] and play["emby_user_id"])
    return Cause(
        app, devices, tuple(users), reasons, _facts(reasons, plays), len(plays), _seconds(plays), plays[:LATEST_PLAYS],
        tuple(users_outside),
    )


def find_causes(plays: Iterable[Mapping]) -> Causes:
    """From video transcodes."""
    by_app = defaultdict(lambda: defaultdict(list))
    for play in ({**play, "details": _details(play)} for play in plays):
        by_app[play["client"], _reasons(play["details"])][play["device_name"]].append(play)

    causes, other_plays, seconds = [], 0, 0
    for (app, reasons), by_device in by_app.items():
        devices = _by_length(by_device)
        named = [(name, group) for name, group in devices if name]
        groups = [((name,), group) for name, group in devices]
        if app and len(named) >= MIN_DEVICES:
            together = tuple(name for name, _ in named), [play for _, group in named for play in group]
            groups = [together, *(((name,), group) for name, group in devices if not name)]
        for names, group in groups:
            seconds += _seconds(group)
            if len(group) < MIN_PLAYS:
                other_plays += len(group)
            else:
                causes.append(_cause(app, names, reasons, group))
    causes.sort(key=lambda cause: (-cause.seconds, str((cause.app, cause.devices, cause.reasons))))
    return Causes(causes, other_plays, seconds)
