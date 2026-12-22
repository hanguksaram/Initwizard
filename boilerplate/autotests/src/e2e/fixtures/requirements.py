"""Связь тестов с требованиями спецификации и выбор набора по областям.

Каждый тест называет требования, которые он проверяет: @pytest.mark.req("orders-3"). «orders» — область:
имя файла спецификации. Поэтому регресс выбирается по областям, а не по памяти:

    pytest --areas orders,reports      тесты этих областей и быстрый набор smoke
    pytest --requirements              какие есть области, требования и известные ошибки; ничего не запуская
"""

from __future__ import annotations

import re
from collections import defaultdict

import allure
import pytest
from playwright.sync_api import TimeoutError

REQUIREMENT = re.compile(r"^\S+-\d+$")
AREAS = pytest.StashKey[list[str]]()
# Чем падает проверка. Не открылся стенд или не вошла роль — это не известная ошибка, и тест краснеет.
EXPECTED = (AssertionError, TimeoutError, pytest.fail.Exception)


def requirements_of(item: pytest.Item) -> list[str]:
    return [str(number) for mark in item.iter_markers("req") for number in mark.args]


def area_of(requirement: str) -> str:
    return requirement.rsplit("-", 1)[0]


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("требования")
    group.addoption("--areas", default="", help="области через запятую: их тесты и быстрый набор smoke")
    group.addoption("--requirements", action="store_true", help="напечатать области и «требование: тесты»")


def pytest_configure(config: pytest.Config) -> None:
    if config.option.requirements:
        config.option.collectonly = True
        config.option.verbose = -2  # без дерева тестов: нужен только список


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    wrong = []
    for item in items:
        numbers = requirements_of(item)
        if [number for number in numbers if not REQUIREMENT.match(number)]:
            wrong.append(f"{item.nodeid}: номер требования — «<имя спецификации>-<номер>», а не {numbers}")
        elif not numbers and item.get_closest_marker("smoke") is None:
            wrong.append(f"{item.nodeid}: не сказано, какое требование он проверяет, — @pytest.mark.req(…)")
        for number in numbers:
            item.add_marker(allure.label("requirement", number))
        for issue in known_issues_of(item):
            reason = f"известная ошибка: {issue}"
            item.add_marker(pytest.mark.xfail(reason=reason, raises=EXPECTED, strict=True))
    if wrong:
        raise pytest.UsageError("\n".join(wrong))

    have = sorted({area_of(number) for item in items for number in requirements_of(item)})
    config.stash[AREAS] = have
    areas = {area.strip() for area in config.option.areas.split(",") if area.strip()}
    if empty := sorted(areas.difference(have)):
        # Молча взять один быстрый набор нельзя: зелёный прогон выглядел бы регрессом, которого не было.
        raise pytest.UsageError(f"Нет автотестов в областях: {', '.join(empty)}. Есть: {', '.join(have)}")
    if areas:
        chosen = [
            item
            for item in items
            if item.get_closest_marker("smoke") or areas.intersection(map(area_of, requirements_of(item)))
        ]
        config.hook.pytest_deselected(items=[item for item in items if item not in chosen])
        items[:] = chosen


def known_issues_of(item: pytest.Item) -> list[str]:
    return [str(mark.args[0]) for mark in item.iter_markers("known_issue")]


def pytest_report_collectionfinish(config: pytest.Config, items: list[pytest.Item]) -> list[str]:
    if not config.option.requirements or AREAS not in config.stash:  # тест не собрался — список не готов
        return []
    table = defaultdict(list)
    for item in items:
        for number in requirements_of(item):
            table[number].append(item.nodeid)
    order = sorted(table, key=lambda number: (area_of(number), int(number.rsplit("-", 1)[1])))
    lines = [f"Области: {', '.join(config.stash[AREAS]) or 'пока ни одной'}"]
    lines += [f"{number}: {', '.join(table[number])}" for number in order]
    lines += [f"известная ошибка: {what} — {item.nodeid}" for item in items for what in known_issues_of(item)]
    return lines
