"""Параметры браузера, общие для всех тестов. Значения — раздел [browser] файла e2e.toml."""

from __future__ import annotations

from collections.abc import Callable

import pytest
from playwright.sync_api import BrowserContext, expect

from e2e.settings import Settings, get_settings

DEFAULT_TIMEOUT_MS = 15_000
NAVIGATION_TIMEOUT_MS = 45_000

# Первая загрузка приложения занимает секунды: 5 с по умолчанию для expect недостаточно.
expect.set_options(timeout=DEFAULT_TIMEOUT_MS)


def configure_context(context: BrowserContext) -> BrowserContext:
    """Единые пределы ожидания для любого контекста."""
    context.set_default_timeout(DEFAULT_TIMEOUT_MS)
    context.set_default_navigation_timeout(NAVIGATION_TIMEOUT_MS)
    return context


@pytest.fixture(scope="session")
def settings() -> Settings:
    return get_settings()


@pytest.fixture(scope="session")
def base_url(settings: Settings) -> str:
    """Адрес стенда: относительные пути в page.goto() идут от него."""
    return settings.base_url


@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args: dict, settings: Settings) -> dict:
    hosts = settings.browser.blocked_hosts
    if not hosts:
        return browser_type_launch_args
    rules = ", ".join(f"MAP {host} 127.0.0.1:9" for host in hosts)
    args = [*browser_type_launch_args.get("args", []), f"--host-resolver-rules={rules}"]
    return {**browser_type_launch_args, "args": args}


@pytest.fixture(scope="session")
def browser_context_args(browser_context_args: dict, settings: Settings) -> dict:
    options = settings.browser
    size = {"width": options.width, "height": options.height}
    args = {
        **browser_context_args,
        "viewport": size,
        "locale": options.locale,
        "timezone_id": options.timezone,
        "ignore_https_errors": options.ignore_https_errors,
    }
    if "record_video_dir" in args:
        args["record_video_size"] = size
    return args


@pytest.fixture
def new_context(new_context: Callable[..., BrowserContext]) -> Callable[..., BrowserContext]:
    """Фабрика контекстов pytest-playwright с едиными пределами (её же используют context и page)."""

    def _new_context(**kwargs: object) -> BrowserContext:
        return configure_context(new_context(**kwargs))

    return _new_context
