"""Проверка каркаса: приложение открывается, вход работает. С неё начинается любой прогон."""

import allure
import pytest
from playwright.sync_api import Page, expect

from e2e.pages.login_page import LoginPage
from e2e.settings import Account, Settings, load_config

pytestmark = [pytest.mark.smoke, allure.feature("Вход")]
ROLES = list(load_config().get("roles", {}))


@allure.title("Приложение открывается")
def test_app_opens(page: Page, settings: Settings) -> None:
    response = page.goto(settings.base_url + "/")

    assert response is not None
    assert response.ok, f"главная страница ответила {response.status}"
    expect(page.locator("body")).not_to_be_empty()


@allure.title("Несуществующего пользователя приложение не впускает")
def test_unknown_user_is_rejected(login_page: LoginPage) -> None:
    login_page.login(Account(login="e2e-no-such-user", password="wrong-password"))

    expect(login_page.error).to_be_visible()
    expect(login_page.password).to_be_visible()


@allure.title("Тестовая учётная запись входит через форму")
@pytest.mark.parametrize("role", ROLES)
def test_login(login_page: LoginPage, settings: Settings, role: str) -> None:
    login_page.login(settings.account(role))
    login_page.wait_landing()

    expect(login_page.page).to_have_url(login_page.landing)
    expect(login_page.password).to_be_hidden()
