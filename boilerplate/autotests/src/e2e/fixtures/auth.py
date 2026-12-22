"""Вход под тестовыми учётками.

Вход через форму выполняется один раз на роль за прогон; состояние сессии хранится в .auth/ и подставляется
в новые контексты. Блокировка файла делает это безопасным для параллельного запуска.

Форму заполняем только в контексте без записи: трасса и видео хранят всё, что введено в поля.
Приложение держит вход в sessionStorage, и сохранённая сессия не подходит, — входи в page_as каждый раз.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from filelock import FileLock
from playwright.sync_api import Browser, BrowserContext, Page

from e2e.fixtures.artifacts import PAGES, RESULTS, save_text
from e2e.fixtures.browser import configure_context
from e2e.pages.login_page import LoginPage
from e2e.settings import ROOT, Settings

AUTH_DIR = ROOT / ".auth"
STATE_TTL_SECONDS = 20 * 60


@pytest.fixture
def login_page(
    browser: Browser,
    browser_context_args: dict,
    settings: Settings,
    output_path: str,  # сюда лягут снимки упавшего теста
    request: pytest.FixtureRequest,
) -> Iterator[LoginPage]:
    """Открытая форма входа без сессии и без записи: для тестов самого входа."""
    if settings.login is None:
        pytest.skip("входа в приложении нет: раздела [login] нет в e2e.toml")
    context = configure_context(browser.new_context(**_unrecorded(browser_context_args)))
    page = context.new_page()
    request.node.stash.setdefault(PAGES, []).append(page)
    yield LoginPage(page, settings.login).open()
    context.close()


@pytest.fixture(scope="session")
def auth_state(browser: Browser, browser_context_args: dict, settings: Settings) -> Callable[[str], Path]:
    """Путь к сохранённой сессии роли; при необходимости выполняет вход."""
    failed: dict[str, str] = {}  # не вошла один раз — больше не пробуем: приложение заблокирует учётку

    def _state(role: str) -> Path:
        if settings.login is None:
            raise RuntimeError("Входа в приложении нет (раздел [login] в e2e.toml): бери фикстуру page")
        account = settings.account(role)
        if role in failed:
            raise RuntimeError(failed[role])
        AUTH_DIR.mkdir(exist_ok=True)
        path = AUTH_DIR / f"{settings.stand}-{role}.json"
        with FileLock(f"{path}.lock"):
            if not (path.is_file() and time.time() - path.stat().st_mtime < STATE_TTL_SECONDS):
                context = configure_context(browser.new_context(**_unrecorded(browser_context_args)))
                page = context.new_page()
                try:
                    form = LoginPage(page, settings.login).open()
                    form.login(account)
                    form.wait_landing()
                    context.storage_state(path=path)
                except Exception as error:
                    screen = RESULTS / f"login-{settings.stand}-{role}"
                    save_text(page, screen.with_suffix(".txt"))
                    page.screenshot(path=screen.with_suffix(".png"))
                    failed[role] = f"Роль {role!r} не вошла: {error}\nЭкран: test-results/{screen.name}.txt"
                    raise RuntimeError(failed[role]) from None
                finally:
                    context.close()
        return path

    return _state


@pytest.fixture
def page_as(
    new_context: Callable[..., BrowserContext], auth_state: Callable[[str], Path]
) -> Callable[[str], Page]:
    """Страница под ролью из e2e.toml: page_as("user"). Ролей в тесте может быть несколько."""

    def _page(role: str) -> Page:
        return new_context(storage_state=auth_state(role)).new_page()

    return _page


def _unrecorded(context_args: dict) -> dict:
    return {key: value for key, value in context_args.items() if not key.startswith("record_")}
