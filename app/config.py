"""Settings, read from environment variables (and an optional .env file).

Every path is configurable so that the repository never contains machine specific paths.
"""
from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass, field
from pathlib import Path

PREFIX = "VLP_"


def load_dotenv(path: Path) -> None:
    """Minimal .env loader: KEY=VALUE lines, # comments, optional quotes. Existing env wins."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        os.environ.setdefault(key, value)


def _bool(value: str | None, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    data_dir: Path
    database_path: Path
    media_root: Path
    inbox_dir: Path
    secret_key: str
    admin_password: str
    admin_networks: list = field(default_factory=list)
    admin_plain_http: bool = False  # allow admin over plain HTTP from the allowed networks (trial use on a trusted LAN)
    cookie_secure: bool = False
    material_origin: str = ""
    use_x_accel: bool = False
    x_accel_prefix: str = "/_protected_media"
    trusted_proxies: int = 0
    duration_tolerance: float = 0.5
    site_name: str = "MANABI"
    public_origin: str = ""

    @classmethod
    def from_env(cls, env: dict | None = None) -> "Settings":
        if env is None:
            load_dotenv(Path(os.environ.get(PREFIX + "ENV_FILE", ".env")))
            env = dict(os.environ)

        def get(name: str, default: str | None = None) -> str | None:
            return env.get(PREFIX + name, default)

        data_dir = Path(get("DATA_DIR") or "./data").expanduser().resolve()
        networks = []
        for item in (get("ADMIN_ALLOWED_NETWORKS") or "127.0.0.1/32,::1/128").split(","):
            item = item.strip()
            if item:
                networks.append(ipaddress.ip_network(item, strict=False))
        return cls(
            data_dir=data_dir,
            database_path=Path(get("DATABASE_PATH") or data_dir / "app.db").expanduser().resolve(),
            media_root=Path(get("MEDIA_ROOT") or data_dir / "media").expanduser().resolve(),
            inbox_dir=Path(get("INBOX_DIR") or data_dir / "inbox").expanduser().resolve(),
            secret_key=get("SECRET_KEY") or "",
            admin_password=get("ADMIN_PASSWORD") or "",
            admin_networks=networks,
            admin_plain_http=_bool(get("ADMIN_ALLOW_PLAIN_HTTP")),
            cookie_secure=_bool(get("COOKIE_SECURE")),
            material_origin=(get("MATERIAL_ORIGIN") or "").rstrip("/"),
            use_x_accel=_bool(get("USE_X_ACCEL")),
            x_accel_prefix=(get("X_ACCEL_PREFIX") or "/_protected_media").rstrip("/"),
            trusted_proxies=int(get("TRUSTED_PROXIES") or 0),
            duration_tolerance=float(get("DURATION_TOLERANCE") or 0.5),
            site_name=get("SITE_NAME") or "MANABI",
            public_origin=(get("PUBLIC_ORIGIN") or "").rstrip("/"),
        )

    def problems(self) -> list[str]:
        """Settings that make the service unsafe to start."""
        out = []
        if len(self.secret_key) < 32 or self.secret_key == "change-me":
            out.append("VLP_SECRET_KEY must be a random string of 32+ characters")
        if not self.admin_password or self.admin_password == "change-me":
            out.append("VLP_ADMIN_PASSWORD is not set")
        return out
