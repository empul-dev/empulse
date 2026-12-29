"""Centralized date/time formatting functions.

All display-related formatting goes through this module. DB storage and API
responses always use raw UTC ISO 8601 strings — these helpers are only for
server-rendered HTML and chart labels.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from babel.dates import format_date as babel_date, format_skeleton

from empulse.i18n import language, mark, number, t, tn


# ── Defaults ────────────────────────────────────────────────────────────────

DEFAULT_DISPLAY = {
    "date_format": "YYYY-MM-DD",
    "time_format": "24h",
    "week_start": "monday",
    "timezone": "UTC",
}


# The formats someone can choose
FORMATS = {
    "date_format": ("YYYY-MM-DD", "DD.MM.YYYY", "DD/MM/YYYY", "MM/DD/YYYY"),
    "time_format": ("24h", "12h"),
    "week_start": ("monday", "sunday"),
}
FORMAT_EXAMPLES = {
    "YYYY-MM-DD": "2026-02-28", "DD.MM.YYYY": "28.02.2026", "DD/MM/YYYY": "28/02/2026", "MM/DD/YYYY": "02/28/2026",
    "24h": "14:30", "12h": "2:30 PM", "monday": mark("Monday"), "sunday": mark("Sunday"),
}

# The item types that have a library page
LIBRARY_LABELS = {"Movie": mark("Movies"), "Episode": mark("TV Shows"), "Audio": mark("Music")}
# The charts have the same names in TYPE_LABELS of app.js
TYPE_LABELS = {**LIBRARY_LABELS, "TvChannel": mark("Live TV"), "MusicVideo": mark("MusicVideo")}
# What Emby calls a new title, which is shown as it is in English
_ITEM_TYPES = (
    mark("Movie"), mark("Series"), mark("Episode"), mark("Audio"), mark("MusicAlbum"), mark("MusicVideo"), mark("TvChannel"),
)
# The same for the types of libraries
_LIBRARY_TYPES = (
    mark("movies"), mark("tvshows"), mark("music"), mark("musicvideos"), mark("homevideos"), mark("audiobooks"), mark("books"),
    mark("photos"), mark("livetv"), mark("playlists"), mark("boxsets"), mark("unknown"),
)


def type_label(item_type: str | None) -> str:
    return t(TYPE_LABELS.get(item_type) or item_type or mark("Other"))


# ── Timezone conversion ────────────────────────────────────────────────────


def convert_tz(iso_str: str, tz_name: str) -> datetime:
    """Parse an ISO 8601 string (assumed UTC) and convert to *tz_name*."""
    dt = datetime.fromisoformat(iso_str)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(ZoneInfo(tz_name))


# ── Date formatting ────────────────────────────────────────────────────────


def _to_dt(iso_str: str, settings: dict) -> datetime:
    tz_name = settings.get("timezone", "UTC")
    return convert_tz(iso_str, tz_name)


def format_date(iso_str: str, settings: dict) -> str:
    """Full date: ``2026-02-28`` / ``28.02.2026`` / ``28/02/2026`` / ``02/28/2026``."""
    if not iso_str:
        return ""
    dt = _to_dt(iso_str, settings)
    fmt = settings.get("date_format", "YYYY-MM-DD")
    if fmt == "DD.MM.YYYY":
        return dt.strftime("%d.%m.%Y")
    if fmt == "DD/MM/YYYY":
        return dt.strftime("%d/%m/%Y")
    if fmt == "MM/DD/YYYY":
        return dt.strftime("%m/%d/%Y")
    return dt.strftime("%Y-%m-%d")


def format_day(day: str, settings: dict) -> str:
    """A date from Emby without a time, such as ``2026-02-28``. No timezone may move it to another day."""
    try:
        return format_date(day, {**settings, "timezone": "UTC"})
    except ValueError:
        return day


def format_date_short(iso_str: str, settings: dict) -> str:
    """Short date for chart labels: ``02-28`` / ``28.02.`` / ``28/02`` / ``02/28``."""
    if not iso_str:
        return ""
    dt = _to_dt(iso_str, settings)
    fmt = settings.get("date_format", "YYYY-MM-DD")
    if fmt == "DD.MM.YYYY":
        return dt.strftime("%d.%m.")
    if fmt == "DD/MM/YYYY":
        return dt.strftime("%d/%m")
    if fmt == "MM/DD/YYYY":
        return dt.strftime("%m/%d")
    return dt.strftime("%m-%d")


def format_month(iso_str: str, settings: dict) -> str:
    """Month only: ``Feb 2026``."""
    return babel_date(_to_dt(iso_str, settings), "LLL yyyy", language()) if iso_str else ""


# ── Sizes ───────────────────────────────────────────────────────────────────


def format_size(size: int) -> str:
    """Decimal like the capacity of a disk: ``3.2 TB``."""
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 999.95:
            return f"{number(value, 0 if unit == 'B' else 1)} {unit}"
        value /= 1000
    return f"{number(value, 1)} TB"


# ── Durations ───────────────────────────────────────────────────────────────


def format_hours(seconds: int) -> str:
    """A sum of play time: ``34 h``, ``2.5 h`` or ``40 min``."""
    if (minutes := round(seconds / 60)) < 60:
        return f"{minutes} min"
    hours = seconds / 3600
    return f"{number(hours, 0 if hours >= 10 or round(hours, 1).is_integer() else 1)} h"


def format_duration(seconds: int) -> str:
    """The time of a play: ``1h 5m``, or ``5m 3s`` below an hour."""
    minutes, seconds = divmod(seconds, 60)
    if minutes < 60:
        return t("%(minutes)sm %(seconds)ss", minutes=minutes, seconds=seconds)
    return t("%(hours)sh %(minutes)sm", hours=number(minutes // 60), minutes=minutes % 60)


# ── Time formatting ─────────────────────────────────────────────────────────


def format_time(iso_str: str, settings: dict) -> str:
    """Time only: ``14:30`` or ``2:30 PM``."""
    if not iso_str:
        return ""
    dt = _to_dt(iso_str, settings)
    if settings.get("time_format") == "12h":
        return dt.strftime("%-I:%M %p")
    return dt.strftime("%H:%M")


def format_datetime(iso_str: str, settings: dict) -> str:
    """Date + time combined."""
    if not iso_str:
        return ""
    return f"{format_date(iso_str, settings)} {format_time(iso_str, settings)}"


def format_last_seen(iso_str: str, settings: dict) -> str:
    """Friendly last-seen: ``Feb 28, 2026 14:30``, ``28 Feb 2026 14:30`` or in German ``28. Feb. 2026 14:30``."""
    if not iso_str:
        return t("Never")
    dt = _to_dt(iso_str, settings)
    # English has two orders, the other languages one
    day_first = language() == "en" and settings.get("date_format", "").startswith("DD")
    date = format_skeleton("yMMMd", dt, locale="en_GB" if day_first else language())
    return f"{date} {format_time(iso_str, settings)}"


# ── Day-of-week helpers ─────────────────────────────────────────────────────

_DOW_LABELS_MON = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
_DOW_LABELS_SUN = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]

_DOW_SHORT_MON = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
_DOW_SHORT_SUN = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"]


def get_dow_labels(settings: dict, short: bool = False) -> list[str]:
    """Ordered day-of-week labels starting from the configured week start."""
    monday = settings.get("week_start", "monday") == "monday"
    if short:
        return list(_DOW_SHORT_MON if monday else _DOW_SHORT_SUN)
    return list(_DOW_LABELS_MON if monday else _DOW_LABELS_SUN)


def get_dow_order(settings: dict) -> list[int]:
    """SQLite ``strftime('%w')`` indices (0=Sun) in display order.

    Monday start → [1,2,3,4,5,6,0]
    Sunday start → [0,1,2,3,4,5,6]
    """
    if settings.get("week_start", "monday") == "monday":
        return [1, 2, 3, 4, 5, 6, 0]
    return [0, 1, 2, 3, 4, 5, 6]


# ── Hour label ──────────────────────────────────────────────────────────────


def get_hour_label(hour: int, settings: dict) -> str:
    """Label for a given hour (0-23): ``14:00`` or ``2PM``."""
    if settings.get("time_format") == "12h":
        if hour == 0:
            return "12AM"
        if hour < 12:
            return f"{hour}AM"
        if hour == 12:
            return "12PM"
        return f"{hour - 12}PM"
    return f"{hour:02d}:00"


# ── Transcode reason labels ─────────────────────────────────────────────────

# Known Emby TranscodeReasons values, mapped to a readable label. Anything not
# in this dict falls back to splitting the PascalCase code into words.
_TRANSCODE_REASON_LABELS = {
    "ContainerNotSupported": mark("Container not supported"),
    "VideoCodecNotSupported": mark("Video codec not supported"),
    "AudioCodecNotSupported": mark("Audio codec not supported"),
    "SubtitleCodecNotSupported": mark("Subtitle codec not supported"),
    "ContainerBitrateExceedsLimit": mark("Bitrate exceeds limit"),
    "AudioBitrateNotSupported": mark("Audio bitrate not supported"),
    "AudioChannelsNotSupported": mark("Audio channel count not supported"),
    "VideoResolutionNotSupported": mark("Video resolution not supported"),
    "VideoBitrateNotSupported": mark("Video bitrate not supported"),
    "VideoBitDepthNotSupported": mark("Video bit depth not supported"),
    "VideoFramerateNotSupported": mark("Video framerate not supported"),
    "VideoLevelNotSupported": mark("Video level not supported"),
    "VideoProfileNotSupported": mark("Video profile not supported"),
    "VideoRangeNotSupported": mark("Video range (HDR/SDR) not supported"),
    "VideoRangeTypeNotSupported": mark("Video range (HDR/SDR) not supported"),
    "RefFramesNotSupported": mark("Reference frame count not supported"),
    "AnamorphicVideoNotSupported": mark("Anamorphic video not supported"),
    "InterlacedVideoNotSupported": mark("Interlaced video not supported"),
    "SecondaryAudioNotSupported": mark("Secondary audio not supported"),
    "DirectPlayError": mark("Direct play error"),
    "UnknownVideoStreamInfo": mark("Unknown video stream info"),
    "UnknownAudioStreamInfo": mark("Unknown audio stream info"),
    "AudioBitDepthNotSupported": mark("Audio bit depth not supported"),
    "AudioProfileNotSupported": mark("Audio profile not supported"),
    "AudioSampleRateNotSupported": mark("Audio sample rate not supported"),
    "SubtitleContentOptionsEnabled": mark("Subtitle content options enabled"),
    "AudioIsExternal": mark("External audio track"),
}

_PASCAL_CASE_SPLIT = re.compile(r"(?<!^)(?=[A-Z])")


def format_transcode_reason(reason: str) -> str:
    return t(english_transcode_reason(reason))


def english_transcode_reason(reason: str) -> str:
    """Humanize an Emby TranscodeReasons code, e.g. ``VideoBitrateNotSupported``
    -> ``Video bitrate not supported``. Unknown codes fall back to splitting
    the PascalCase into words rather than showing the raw code."""
    if not reason:
        return ""
    if reason in _TRANSCODE_REASON_LABELS:
        return _TRANSCODE_REASON_LABELS[reason]
    words = _PASCAL_CASE_SPLIT.split(reason)
    return " ".join(words[:1] + [w.lower() for w in words[1:]])


def derive_transcode_summary(info: dict) -> list[dict]:
    """At-a-glance summary of what actually changed source -> stream, derived
    from the captured stream info. Fills the gap when Emby reports no
    TranscodeReasons: each stream gets one badge saying direct vs. what changed.
    Returns [{"kind": "direct" or one of STREAM_KINDS, "text": str}]."""
    video = info.get("video") or {}
    audio = info.get("audio") or {}
    media = info.get("media") or {}
    tc = info.get("transcode") or {}
    out: list[dict] = []
    if not tc:
        return out

    src_c = (media.get("container") or "").upper()
    dst_c = (tc.get("container") or "").upper()
    if src_c and dst_c and src_c != dst_c:
        out.append({"kind": "Remux", "text": t("Container: %(source)s → %(target)s", source=src_c, target=dst_c)})

    if video:
        if tc.get("is_video_direct"):
            out.append({"kind": "direct", "text": t("Video: %(changes)s", changes=t("Direct Stream"))})
        else:
            changes = []
            sc = (video.get("codec") or "").upper()
            dc = (tc.get("video_codec") or "").upper()
            if sc and dc and sc != dc:
                changes.append(f"{sc} → {dc}")
            sh, dh = video.get("height"), tc.get("height")
            if sh and dh and dh < sh:
                changes.append(t("Downscale %(source)sp → %(target)sp", source=sh, target=dh))
            sb, db = video.get("bitrate"), tc.get("video_bitrate")
            if sb and db and db < sb:
                changes.append(t("Bitrate %(source)s → %(target)s kbps", source=sb // 1000, target=db // 1000))
            text = t("Video: %(changes)s", changes=", ".join(changes) or t("Transcode"))
            kind = "VideoTranscode" if tc.get("is_video_direct") is False else "Transcode"
            out.append({"kind": kind, "text": text})

    if audio:
        if tc.get("is_audio_direct"):
            out.append({"kind": "direct", "text": t("Audio: %(changes)s", changes=t("Direct"))})
        else:
            changes = []
            sc = (audio.get("codec") or "").upper()
            dc = (tc.get("audio_codec") or "").upper()
            if sc and dc and sc != dc:
                changes.append(f"{sc} → {dc}")
            sch, dch = audio.get("channels"), tc.get("audio_channels")
            if sch and dch and dch != sch:
                changes.append(tn("Downmix %(source)s → %(num)sch", "Downmix %(source)s → %(num)sch", dch, source=sch))
            sb, db = audio.get("bitrate"), tc.get("audio_bitrate")
            if sb and db and db < sb:
                changes.append(t("Bitrate %(source)s → %(target)s kbps", source=sb // 1000, target=db // 1000))
            # Same codec/channels/bitrate but still transcoding -> Emby did it for
            # container/track/compatibility reasons it didn't spell out.
            if not changes:
                changes.append(t("compatibility / track"))
            kind = "AudioTranscode" if tc.get("is_audio_direct") is False else "Transcode"
            out.append({"kind": kind, "text": t("Audio: %(changes)s", changes=", ".join(changes))})

    return out


# ── Resolution ──────────────────────────────────────────────────────────────


def video_format(width: int | None, height: int | None) -> str:
    """"4K", "1440p", "1080p" or "720p", or "" if it is smaller.

    Wide formats are cut at the top and bottom, so a 4K movie can have a height of 1600."""
    width, height = width or 0, height or 0
    if height > width > 0:  # filmed upright
        width, height = height, width
    for label, full_width, full_height in (
        ("4K", 3840, 2160), ("1440p", 2560, 1440), ("1080p", 1920, 1080), ("720p", 1280, 720),
    ):
        # Black bars are often cut off at the sides too
        if width >= full_width * 0.9 or height >= full_height * 0.9:
            return label
    return ""


# ── Active streams ──────────────────────────────────────────────────────────


def _resolution(width: int | None, height: int | None) -> str:
    return video_format(width, height) or (f"{height}p" if height else "")


def _channels(count: int | None) -> str:
    if not count:
        return ""
    return {1: "Mono", 2: "Stereo", 6: "5.1", 8: "7.1"}.get(count) or tn("%(num)sch", "%(num)sch", count)


def _bitrate(bits_per_second: int | None) -> str:
    if not bits_per_second:
        return ""
    if (kbps := round(bits_per_second / 1000)) < 1000:
        return f"{kbps}\u00a0kbps"
    mbps = round(bits_per_second / 1_000_000, 1)
    return f"{number(mbps, 0 if mbps.is_integer() else 1)}\u00a0Mbps"


def _join(separator: str, *parts: str | None) -> str:
    return separator.join(filter(None, parts))


def _arrow(source: str, target: str) -> str:
    return source if source == target else _join(" → ", source, target)


def describe_stream(info: dict, play_method: str | None) -> dict:
    """What the card of an active stream says: the picture (for music the sound) with its bitrate,
    the sound if it is converted, and why Emby transcodes.

    An arrow leads from the file to what the player gets."""
    video = info.get("video") or {}
    audio = info.get("audio") or {}
    # Emby sends these details while it still calls the stream "DirectPlay"
    tc = (info.get("transcode") or {}) if play_method != "DirectPlay" else {}
    converts_video = tc.get("is_video_direct") is False
    converts_audio = tc.get("is_audio_direct") is False

    picture = _join(" ", _resolution(video.get("width"), video.get("height")), video.get("codec"))
    if video and converts_video:
        size = tc if tc.get("width") or tc.get("height") else video
        picture = _arrow(picture, _join(
            " ", _resolution(size.get("width"), size.get("height")), tc.get("video_codec") or video.get("codec"),
        ))
    sound = file_sound = _join(" ", audio.get("codec"), _channels(audio.get("channels")))
    if audio and converts_audio:
        sound = _arrow(sound, _join(
            " ", tc.get("audio_codec") or audio.get("codec"), _channels(tc.get("audio_channels") or audio.get("channels")),
        ))

    # Not the recorded sum of both: for some files, the bitrate of the picture already is that of the whole file
    main, target, is_converted = (
        (video, tc.get("video_bitrate"), converts_video) if video else (audio, tc.get("audio_bitrate"), converts_audio)
    )
    bitrate = _bitrate(main.get("bitrate"))
    if is_converted:
        bitrate = _arrow(bitrate, _bitrate(target or tc.get("bitrate")) or bitrate)

    lines = [_join(" · ", picture if video else sound, bitrate)]
    if video and sound != file_sound:
        lines.append(sound)
    return {
        "lines": [line for line in lines if line],
        "reasons": list(dict.fromkeys(map(format_transcode_reason, tc.get("reasons") or []))),
    }


# ── Curated timezone list ──────────────────────────────────────────────────

COMMON_TIMEZONES = [
    "UTC",
    "US/Eastern",
    "US/Central",
    "US/Mountain",
    "US/Pacific",
    "US/Alaska",
    "US/Hawaii",
    "Canada/Atlantic",
    "America/Mexico_City",
    "America/Sao_Paulo",
    "America/Argentina/Buenos_Aires",
    "Europe/London",
    "Europe/Paris",
    "Europe/Berlin",
    "Europe/Moscow",
    "Europe/Istanbul",
    "Africa/Cairo",
    "Africa/Johannesburg",
    "Asia/Dubai",
    "Asia/Kolkata",
    "Asia/Bangkok",
    "Asia/Shanghai",
    "Asia/Tokyo",
    "Asia/Seoul",
    "Australia/Sydney",
    "Australia/Perth",
    "Pacific/Auckland",
    "Pacific/Honolulu",
]
