"""Форма входа. Адрес и элементы — из раздела [login] файла e2e.toml.

Вход устроен иначе (два шага, код, внешняя страница) — меняй методы здесь, остальному каркасу хватает
open, login и wait_landing.
"""

from __future__ import annotations

import re

import allure
from playwright.sync_api import Error, Page

from e2e.pages.base_page import BasePage
from e2e.settings import Account, LoginForm


class LoginPage(BasePage):
    def __init__(self, page: Page, form: LoginForm) -> None:
        super().__init__(page)
        self.path = form.path
        self.landing = re.compile(form.landing)
        self.username = page.locator(form.username).first
        self.password = page.locator(form.password).first
        self.submit = page.locator(form.submit).first
        self.error = page.locator(form.error).first

    def login(self, account: Account) -> None:
        with allure.step(f"Войти как {account.login}"):  # пароль в отчёт не попадает
            try:
                self.username.fill(account.login)
                self.password.fill(account.password)
            except Error:  # в тексте этой ошибки — введённое значение, то есть пароль
                raise RuntimeError(
                    f"Форма входа не заполнилась: на {self.page.url} нет полей из раздела [login] в e2e.toml"
                ) from None
            self.submit.click()

    def wait_landing(self) -> None:
        """Вход закончен: формы больше нет, открыт адрес для вошедших."""
        self.password.wait_for(state="hidden")
        self.page.wait_for_url(self.landing)
