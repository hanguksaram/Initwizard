"""Общие фикстуры подключаются как плагины: тесты получают их без импортов."""

pytest_plugins = [
    "e2e.fixtures.browser",
    "e2e.fixtures.artifacts",
    "e2e.fixtures.guards",
    "e2e.fixtures.auth",
    "e2e.fixtures.data",
    "e2e.fixtures.requirements",
]
