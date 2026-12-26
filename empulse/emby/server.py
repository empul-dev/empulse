"""How to reach an Emby server."""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class EmbyServer:
    url: str
    api_key: str = field(default="", repr=False)

    @property
    def base_url(self) -> str:
        return self.url.rstrip("/")
