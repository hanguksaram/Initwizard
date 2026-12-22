"""Имена тестовых данных: свои на каждое создание, узнаваемые при уборке."""

from __future__ import annotations

from uuid import uuid4

PREFIX = "e2e-"


def unique_name(what: str) -> str:
    """«e2e-заказ-1f3a9c20»: параллельные тесты и соседние прогоны не столкнутся."""
    return f"{PREFIX}{what}-{uuid4().hex[:8]}"
