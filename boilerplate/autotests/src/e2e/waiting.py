"""Ожидание долгих процессов вне страницы. Паузы фиксированной длины в тестах не пишем."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TypeVar

from playwright.sync_api import TimeoutError

T = TypeVar("T")


def poll_until(condition: Callable[[], T], *, timeout: float, step: float = 1.0, message: str) -> T:
    """Повторяет condition() с шагом step, пока она не вернёт истинное значение; его и возвращает.

    Срок вышел — TimeoutError с message и последним полученным значением.
    """
    deadline = time.monotonic() + timeout
    while True:
        result = condition()
        if result:
            return result
        if time.monotonic() >= deadline:
            raise TimeoutError(f"{message}: не дождались за {timeout:g} с, последнее значение — {result!r}")
        time.sleep(step)
