"""Настройки прогона: e2e.toml (стенды, роли, вход), переменные окружения и .env (стенд прогона, учётки)."""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Account:
    login: str
    password: str

    def __repr__(self) -> str:  # пароль не должен попасть в логи и отчёты
        return f"Account(login={self.login!r})"


@dataclass(frozen=True)
class LoginForm:
    path: str
    username: str
    password: str
    submit: str
    error: str
    landing: str


@dataclass(frozen=True)
class BrowserOptions:
    locale: str
    timezone: str
    width: int
    height: int
    ignore_https_errors: bool
    api_hosts: tuple[str, ...]
    blocked_hosts: tuple[str, ...]


@dataclass(frozen=True)
class Settings:
    stand: str
    base_url: str
    roles: tuple[str, ...]
    login: LoginForm | None  # None — входа в приложении нет
    browser: BrowserOptions

    def account(self, role: str) -> Account:
        if role not in self.roles:
            raise RuntimeError(f"Роли {role!r} нет в e2e.toml: есть {', '.join(self.roles)}")
        names = [f"E2E_{role.upper()}_{part}" for part in ("LOGIN", "PASSWORD")]
        values = [os.environ.get(name, "") for name in names]
        missing = [name for name, value in zip(names, values, strict=True) if not value]
        if missing:
            raise RuntimeError(f"Не заданы учётные данные роли {role!r}: {', '.join(missing)}")
        return Account(*values)


def load_config() -> dict:
    return tomllib.loads((ROOT / "e2e.toml").read_text(encoding="utf-8"))


def _load_dotenv(path: Path) -> None:
    """Значения из .env не перекрывают уже заданные переменные окружения."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.split(" #", 1)[0].strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    _load_dotenv(ROOT / ".env")
    config = load_config()
    stands = config["stands"]
    stand = os.environ.get("E2E_STAND") or config["default_stand"]
    base_url = os.environ.get("E2E_BASE_URL")
    if base_url:  # своя копия приложения: имя — её адрес, чтобы не взять сессию, сохранённую для стенда
        stand = re.sub(r"[^\w.]+", "-", urlsplit(base_url).netloc)
    else:
        base_url = stands.get(stand)
    if not base_url:
        raise RuntimeError(f"Стенда {stand!r} нет в e2e.toml (там {', '.join(stands)}), нет и E2E_BASE_URL")
    browser = {key: tuple(v) if isinstance(v, list) else v for key, v in config["browser"].items()}
    return Settings(
        stand=stand,
        base_url=base_url.rstrip("/"),
        roles=tuple(config.get("roles", {})),
        login=LoginForm(**config["login"]) if "login" in config else None,
        browser=BrowserOptions(**browser),
    )
