import os
import re
from pathlib import Path

from dotenv import load_dotenv
from pydantic import Field
from pydantic_settings import BaseSettings

from empulse.emby.server import EmbyServer

# Find .env by walking up from this file
_THIS_DIR = Path(__file__).resolve().parent
for _candidate in [_THIS_DIR.parent, _THIS_DIR, Path.cwd()]:
    _env_file = _candidate / ".env"
    if _env_file.exists():
        load_dotenv(_env_file)
        break

_PROJECT_DIR = _THIS_DIR.parent


def _external_url(name: str, url: str) -> str:
    """Checked, because pages link to it."""
    url = url.strip()
    if url and not re.match(r"https?://[^/\s]", url, re.IGNORECASE):
        raise ValueError(f"{name} must begin with http:// or https://")
    return url


class Settings(BaseSettings):
    emby_url: str = "http://localhost:8096"
    emby_api_key: str = ""
    emby_external_url: str = ""
    empulse_host: str = "127.0.0.1"
    empulse_port: int = 8189
    poll_interval: int = 10
    db_path: str = str(_PROJECT_DIR / "empulse.db")
    backup_retention: int = Field(default=3, ge=1)
    auth_password: str = ""
    secret_key: str = ""
    disable_update_check: bool = False
    update_check_interval: int = 43200
    api_rate_limit_per_minute: int = 120
    # EMBY_URL safety overrides (see empulse.emby.client.validate_emby_url).
    # LAN/loopback over plain HTTP is allowed by default (normal self-hosting);
    # these only unlock the genuinely risky cases.
    emby_allow_insecure: bool = False  # allow http:// to a public host (key in clear)
    emby_allow_private: bool = False  # allow link-local/metadata (169.254.0.0/16)

    @property
    def servers(self) -> list[EmbyServer]:
        servers = [EmbyServer(
            self.emby_url, self.emby_api_key, _external_url("EMBY_EXTERNAL_URL", self.emby_external_url))]
        numbers = {int(match[1]) for name in os.environ
                   if (match := re.fullmatch(r"EMBY_(?:URL|API_KEY)_([1-9]\d*)", name))}
        for number in sorted(numbers - {1}):
            url = os.getenv(f"EMBY_URL_{number}", "").strip()
            key = os.getenv(f"EMBY_API_KEY_{number}", "").strip()
            if not url and not key:
                continue  # Docker Compose and Unraid pass on variables that were left empty
            if not url or not key:
                missing = "URL" if not url else "API_KEY"
                raise ValueError(f"Missing EMBY_{missing}_{number} for Emby server {number}")
            name = f"EMBY_EXTERNAL_URL_{number}"
            servers.append(EmbyServer(url, key, _external_url(name, os.getenv(name, ""))))
        if len(servers) > 1 and not self.emby_api_key:
            raise ValueError("Missing EMBY_API_KEY for the first Emby server")
        return servers

    model_config = {"env_file_encoding": "utf-8"}


settings = Settings()

# Auto-generate a persistent secret key if not provided
if not settings.secret_key:
    import logging as _logging
    import secrets as _secrets
    _secret_file = Path(settings.db_path).parent / ".empulse_secret"
    try:
        if _secret_file.exists():
            settings.secret_key = _secret_file.read_text().strip()
        if not settings.secret_key:
            settings.secret_key = _secrets.token_hex(32)
            # Create with 0600 so the key is never readable under the umask default.
            _fd = os.open(_secret_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(_fd, "w") as _f:
                _f.write(settings.secret_key + "\n")
            _secret_file.chmod(0o600)  # an existing empty file keeps its old mode
    except OSError as _e:
        _logging.getLogger("empulse.config").warning(
            "Cannot persist secret key to %s: %s. "
            "Sessions will not survive restarts.",
            _secret_file, _e,
        )
        settings.secret_key = _secrets.token_hex(32)
