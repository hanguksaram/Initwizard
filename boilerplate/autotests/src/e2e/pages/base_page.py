"""Базовый класс страниц."""

from __future__ import annotations

from typing import Self

import allure
from playwright.sync_api import Page

from e2e.settings import get_settings


class BasePage:
    """Страница приложения.

    Правила для наследников:
    - элементы — Locator: get_by_role, get_by_label, get_by_text, get_by_test_id; без ElementHandle и пауз;
    - действия — методы с @allure.step, возвращают self или следующую страницу;
    - проверок (expect) в страницах нет: их пишут тесты.
    """

    path: str = "/"

    def __init__(self, page: Page) -> None:
        self.page = page

    def open(self) -> Self:
        with allure.step(f"Открыть {self.path}"):
            self.page.goto(get_settings().base_url + self.path)  # адрес стенда бывает и с путём: …/app
        return self
