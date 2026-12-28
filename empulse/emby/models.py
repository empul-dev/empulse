from datetime import datetime, timezone
from typing import Annotated

from pydantic import AfterValidator, BaseModel, Field


def _known_date(value: datetime | None) -> datetime | None:
    """Emby writes some missing dates as the year 1."""
    if value is None or value.year <= 1970:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


EmbyDate = Annotated[datetime | None, AfterValidator(_known_date)]


class EmbyMediaStream(BaseModel):
    type: str = Field(alias="Type", default="")
    index: int | None = Field(alias="Index", default=None)
    codec: str | None = Field(alias="Codec", default=None)
    profile: str | None = Field(alias="Profile", default=None)
    level: int | None = Field(alias="Level", default=None)
    bit_rate: int | None = Field(alias="BitRate", default=None)
    bit_depth: int | None = Field(alias="BitDepth", default=None)
    width: int | None = Field(alias="Width", default=None)
    height: int | None = Field(alias="Height", default=None)
    channels: int | None = Field(alias="Channels", default=None)
    sample_rate: int | None = Field(alias="SampleRate", default=None)
    language: str | None = Field(alias="Language", default=None)
    display_title: str | None = Field(alias="DisplayTitle", default=None)
    average_frame_rate: float | None = Field(alias="AverageFrameRate", default=None)
    real_frame_rate: float | None = Field(alias="RealFrameRate", default=None)
    aspect_ratio: str | None = Field(alias="AspectRatio", default=None)
    video_range: str | None = Field(alias="VideoRange", default=None)
    is_default: bool = Field(alias="IsDefault", default=False)
    is_external: bool | None = Field(alias="IsExternal", default=None)

    model_config = {"populate_by_name": True}


class EmbyNowPlayingItem(BaseModel):
    id: str = Field(alias="Id", default="")
    name: str = Field(alias="Name", default="")
    type: str = Field(alias="Type", default="")
    series_name: str | None = Field(alias="SeriesName", default=None)
    series_id: str | None = Field(alias="SeriesId", default=None)
    parent_index_number: int | None = Field(alias="ParentIndexNumber", default=None)
    index_number: int | None = Field(alias="IndexNumber", default=None)
    production_year: int | None = Field(alias="ProductionYear", default=None)
    run_time_ticks: int | None = Field(alias="RunTimeTicks", default=None)
    container: str | None = Field(alias="Container", default=None)
    media_streams: list[EmbyMediaStream] = Field(alias="MediaStreams", default_factory=list)

    model_config = {"populate_by_name": True}


class EmbyRatedItem(BaseModel):
    id: str = Field(alias="Id")
    community_rating: float | None = Field(alias="CommunityRating", default=None)

    model_config = {"populate_by_name": True}


class EmbyMediaSource(BaseModel):
    """A file, or one of several versions."""

    id: str | None = Field(alias="Id", default=None)
    path: str | None = Field(alias="Path", default=None)
    size: int | None = Field(alias="Size", default=None)


class EmbyStoredItem(BaseModel):
    """A movie, series or episode with its files."""

    id: str = Field(alias="Id")
    name: str = Field(alias="Name", default="")
    production_year: int | None = Field(alias="ProductionYear", default=None)
    series_id: str | None = Field(alias="SeriesId", default=None)
    date_created: EmbyDate = Field(alias="DateCreated", default=None)
    location_type: str | None = Field(alias="LocationType", default=None)
    path: str | None = Field(alias="Path", default=None)
    size: int | None = Field(alias="Size", default=None)
    media_sources: list[EmbyMediaSource] = Field(alias="MediaSources", default_factory=list)  # only if asked for


class EmbyFoundItems(BaseModel):
    """The answer to a question for certain items. Without the ones Emby does not have."""

    items: list[dict] = Field(alias="Items")

    model_config = {"populate_by_name": True}


class EmbyUsedItem(BaseModel):
    """A movie or episode that a user played or started."""

    class UserData(BaseModel):
        last_played: EmbyDate = Field(alias="LastPlayedDate", default=None)

    id: str = Field(alias="Id")
    name: str = Field(alias="Name", default="")
    type: str = Field(alias="Type")
    production_year: int | None = Field(alias="ProductionYear", default=None)
    series_id: str | None = Field(alias="SeriesId", default=None)
    series_name: str | None = Field(alias="SeriesName", default=None)
    user_data: UserData = Field(alias="UserData", default_factory=UserData)


class PlaybackReportingRow(BaseModel):
    """A row of the plugin Playback Reporting, which sends every value as a string or null."""

    row_id: int
    started_at: str | None  # UTC, None if the time is broken
    date_created: str | None = Field(alias="DateCreated")
    user_id: str | None = Field(alias="UserId")
    item_id: str | None = Field(alias="ItemId")
    item_type: str | None = Field(alias="ItemType")
    item_name: str | None = Field(alias="ItemName")
    playback_method: str | None = Field(alias="PlaybackMethod")
    client_name: str | None = Field(alias="ClientName")
    device_name: str | None = Field(alias="DeviceName")
    play_duration: str | None = Field(alias="PlayDuration")
    pause_duration: str | None = Field(alias="PauseDuration")
    remote_address: str | None = Field(alias="RemoteAddress")
    transcode_reasons: str | None = Field(alias="TranscodeReasons")
    server_number: int | None = None  # set by EmbyClient, see KnownServer


class PlaybackReportingAnswer(BaseModel):
    columns: list[str] = Field(alias="colums")  # spelled like this by the plugin
    results: list[list[str | None]]
    message: str | None = None


class EmbyPlayState(BaseModel):
    position_ticks: int | None = Field(alias="PositionTicks", default=0)
    is_paused: bool = Field(alias="IsPaused", default=False)
    play_method: str | None = Field(alias="PlayMethod", default=None)
    audio_stream_index: int | None = Field(alias="AudioStreamIndex", default=None)
    subtitle_stream_index: int | None = Field(alias="SubtitleStreamIndex", default=None)  # -1 is none

    model_config = {"populate_by_name": True}


class EmbyTranscodingInfo(BaseModel):
    video_codec: str | None = Field(alias="VideoCodec", default=None)
    audio_codec: str | None = Field(alias="AudioCodec", default=None)
    container: str | None = Field(alias="Container", default=None)
    bitrate: int | None = Field(alias="Bitrate", default=None)
    video_bitrate: int | None = Field(alias="VideoBitrate", default=None)
    audio_bitrate: int | None = Field(alias="AudioBitrate", default=None)
    width: int | None = Field(alias="Width", default=None)
    height: int | None = Field(alias="Height", default=None)
    framerate: float | None = Field(alias="Framerate", default=None)
    audio_channels: int | None = Field(alias="AudioChannels", default=None)
    is_video_direct: bool | None = Field(alias="IsVideoDirect", default=None)
    is_audio_direct: bool | None = Field(alias="IsAudioDirect", default=None)
    transcode_reasons: list[str] = Field(alias="TranscodeReasons", default_factory=list)
    video_decoder: str | None = Field(alias="VideoDecoder", default=None)
    video_encoder: str | None = Field(alias="VideoEncoder", default=None)
    video_decoder_is_hardware: bool | None = Field(alias="VideoDecoderIsHardware", default=None)
    video_encoder_is_hardware: bool | None = Field(alias="VideoEncoderIsHardware", default=None)

    model_config = {"populate_by_name": True}


class EmbySessionInfo(BaseModel):
    id: str = Field(alias="Id", default="")
    user_id: str | None = Field(alias="UserId", default=None)
    user_name: str | None = Field(alias="UserName", default=None)
    client: str | None = Field(alias="Client", default=None)
    device_name: str | None = Field(alias="DeviceName", default=None)
    device_id: str | None = Field(alias="DeviceId", default=None)
    remote_end_point: str | None = Field(alias="RemoteEndPoint", default=None)
    now_playing_item: EmbyNowPlayingItem | None = Field(alias="NowPlayingItem", default=None)
    play_state: EmbyPlayState | None = Field(alias="PlayState", default=None)
    transcoding_info: EmbyTranscodingInfo | None = Field(alias="TranscodingInfo", default=None)
    server_number: int | None = None  # set by EmbyClient, see KnownServer

    model_config = {"populate_by_name": True}


class EmbyPublicInfo(BaseModel):
    """What Emby tells without an API key."""

    server_id: str = Field(alias="Id", min_length=1)
    server_name: str | None = Field(alias="ServerName", default=None)


class EmbyUser(BaseModel):
    id: str = Field(alias="Id", default="")
    name: str = Field(alias="Name", default="")
    server_id: str | None = Field(alias="ServerId", default=None)
    has_password: bool = Field(alias="HasPassword", default=False)
    primary_image_tag: str | None = Field(alias="PrimaryImageTag", default=None)

    class Policy(BaseModel):
        is_administrator: bool = Field(alias="IsAdministrator", default=False)
        # Bits per second for plays from outside, 0 or None without a limit. Only for admins.
        remote_bitrate_limit: int | None = Field(alias="RemoteClientBitrateLimit", default=None)
        model_config = {"populate_by_name": True}

    policy: Policy | None = Field(alias="Policy", default=None)

    model_config = {"populate_by_name": True}


class EmbyLogin(BaseModel):
    """The answer to a name and password that are right."""

    user: EmbyUser = Field(alias="User")
    server_id: str | None = Field(alias="ServerId", default=None)

    model_config = {"populate_by_name": True}


class EmbyLibrary(BaseModel):
    id: str = Field(alias="Id", default="")
    name: str = Field(alias="Name", default="")
    collection_type: str | None = Field(alias="CollectionType", default=None)
    server_number: int | None = None  # set by EmbyClient, see KnownServer

    model_config = {"populate_by_name": True}
