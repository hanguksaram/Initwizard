"""Сторож сети: ответ 5xx самого приложения роняет тест, даже если экран выглядит целым.

Ожидаемый 5xx разрешает метка @pytest.mark.allow_5xx с комментарием. Ошибки страницы (исключения JavaScript)
прикладываются к отчёту, но тест не роняют.
"""

from __future__ import annotations

from collections.abc import Callable
from urllib.parse import urlsplit

import allure
import pytest
from playwright.sync_api import BrowserContext, Page, Response

from e2e.fixtures.artifacts import PAGES
from e2e.settings import Settings

SERVER_ERROR = 500


@pytest.fixture
def new_context(
    new_context: Callable[..., BrowserContext], settings: Settings, request: pytest.FixtureRequest
) -> Callable[..., BrowserContext]:
    """Фабрика контекстов под наблюдением сторожа."""
    own = {urlsplit(url).netloc or url for url in (settings.base_url, *settings.browser.api_hosts)}
    failed: list[str] = []
    broken: list[str] = []
    request.node.stash[FAILED], request.node.stash[BROKEN] = failed, broken
    pages = request.node.stash.setdefault(PAGES, [])

    def on_response(response: Response) -> None:
        if response.status >= SERVER_ERROR and urlsplit(response.url).netloc in own:
            failed.append(f"{response.status} {response.request.method} {response.url}")

    def on_page(page: Page) -> None:
        pages.append(page)
        page.on("pageerror", lambda error: broken.append(str(error)))

    def _new_context(**kwargs: object) -> BrowserContext:
        context = new_context(**kwargs)
        context.on("response", on_response)
        context.on("page", on_page)
        return context

    return _new_context


FAILED = pytest.StashKey[list[str]]()
BROKEN = pytest.StashKey[list[str]]()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item: pytest.Item) -> object:
    result = yield  # тест упал сам — его ошибка и остаётся
    if broken := item.stash.get(BROKEN, []):
        allure.attach("\n".join(broken), name="Ошибки страницы", attachment_type=allure.attachment_type.TEXT)
    failed = item.stash.get(FAILED, [])
    if failed and item.get_closest_marker("allow_5xx") is None:
        pytest.fail("Приложение ответило ошибкой сервера:\n" + "\n".join(failed), pytrace=False)
    return result
