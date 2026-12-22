"""Что остаётся от упавшего теста в test-results/<тест>/ и в отчёте Allure. Секреты вычищаются до этого.

page-<n>.txt — адрес страницы и её элементы текстом: роль, имя, значение. С него и начинай разбор: по нему
видно, что было на экране и как назвать элемент в get_by_role. Видео, трассу и снимок пишет pytest-playwright.
"""

from __future__ import annotations

import json
import os
import re
import zipfile
from collections.abc import Iterator
from pathlib import Path

import allure
import pytest
from playwright.sync_api import Error, Page

from e2e.settings import ROOT

RESULTS = ROOT / "test-results"
PAGES = pytest.StashKey[list[Page]]()  # страницы, открытые тестом
KINDS = {
    ".txt": allure.attachment_type.TEXT,
    ".webm": allure.attachment_type.WEBM,
    ".png": allure.attachment_type.PNG,
    ".zip": "application/zip",
}
REDACTED = b"<redacted>"
# Трасса хранит заголовки запросов: имя остаётся, значение вычищается.
SECRET_HEADER = re.compile(
    rb'("name":"(?:cookie|set-cookie|authorization)","value":")(?:[^"\\]|\\.)*(")', re.IGNORECASE
)
# И cookie списком: своим и ответов сервера.
COOKIES = re.compile(rb'"cookies":\[(?:[^"\]]|"(?:[^"\\]|\\.)*")*\]')
TOKEN = re.compile(r"[\w.~+/-]{20,}")  # токен входа, который приложение держит в localStorage


def _known_secrets() -> list[bytes]:
    values = [v for k, v in os.environ.items() if k.startswith("E2E_") and k.endswith("_PASSWORD")]
    for state in (ROOT / ".auth").glob("*.json"):
        try:
            saved = json.loads(state.read_text("utf-8"))
            values += [cookie["value"] for cookie in saved["cookies"]]
            for origin in saved["origins"]:
                for entry in origin["localStorage"]:
                    values += TOKEN.findall(entry["value"])
        except (OSError, ValueError, KeyError):
            continue  # файл как раз пишет соседний процесс
    return [value.encode() for value in values if len(value) >= 6]


def save_text(page: Page, file: Path) -> None:
    """Страница текстом — для того, кто картинку не увидит."""
    try:
        text = f"{page.url}\n{page.title()}\n\n{page.locator('body').aria_snapshot(timeout=5_000)}\n"
    except Error as error:
        text = f"{page.url}\nстраница не прочиталась: {error.message.splitlines()[0]}\n"
    data = text.encode()
    for secret in _known_secrets():
        data = data.replace(secret, REDACTED)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(data)


def scrub(trace: Path) -> None:
    """Убирает из trace.zip пароли учёток, cookie, заголовок Authorization и токены входа."""
    secrets = _known_secrets()
    clean = trace.with_suffix(".clean")
    with zipfile.ZipFile(trace) as source, zipfile.ZipFile(clean, "w", zipfile.ZIP_DEFLATED) as target:
        for info in source.infolist():
            data = source.read(info)
            if b"\x00" not in data[:8192]:  # картинки и шрифты не трогаем
                data = SECRET_HEADER.sub(rb"\1<redacted>\2", data)
                data = COOKIES.sub(b'"cookies":[]', data)
                for secret in secrets:
                    data = data.replace(secret, REDACTED)
            target.writestr(info.filename, data)
    clean.replace(trace)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo) -> Iterator[None]:
    report = yield
    folder = getattr(item, "funcargs", {}).get("output_path")
    if call.when == "call" and call.excinfo is not None and folder:
        for number, page in enumerate(item.stash.get(PAGES, []), 1):
            if not page.is_closed():
                save_text(page, Path(folder) / f"page-{number}.txt")
    # После teardown pytest-playwright уже закрыл контекст и сложил файлы, а тест в Allure ещё открыт.
    done = call.when == "teardown" and folder and Path(folder).is_dir()
    for file in sorted(Path(folder).iterdir()) if done else []:
        if file.suffix == ".zip":
            scrub(file)
            allure.attach.file(file, name=f"{file.name} (playwright show-trace)", extension="zip")
        elif file.suffix in KINDS:
            allure.attach.file(file, name=file.name, attachment_type=KINDS[file.suffix])
    return report
