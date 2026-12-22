"""Уборка за тестом."""

from __future__ import annotations

from collections.abc import Callable, Iterator

import pytest
from playwright.sync_api import BrowserContext

Action = Callable[[], object]


@pytest.fixture
def cleanup(new_context: Callable[..., BrowserContext]) -> Iterator[Callable[[Action], None]]:
    """cleanup(действие) — сразу после создания записи. Выполнится в обратном порядке, даже если тест упал.

    Действие начинает с открытия нужного экрана: тест мог упасть на любом другом.
    Зависимость от new_context не случайна: пока идёт уборка, страницы теста ещё открыты.
    """
    actions: list[Action] = []
    yield actions.append
    errors = []
    for action in reversed(actions):
        try:
            action()
        except Exception as error:  # остальное всё равно надо убрать
            errors.append(f"{type(error).__name__}: {error}")
    if errors:
        # Не pytest.fail: под меткой known_issue он сошёл бы за известную ошибку, и мусор остался бы.
        raise RuntimeError("Уборка не удалась:\n" + "\n".join(errors))
