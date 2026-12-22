# Автотесты проекта {{PROJECT_NAME}}: репозиторий

Репозиторий: {{AUTOTEST_REPOS}}. Python, Playwright, pytest. **Начинай с его `README.md`**: там устройство каталогов, готовый общий код, запуск, переменные и правила; он главнее этого навыка. Здесь — как записать кодом то, что требуют навыки `test-design` и `autotests`.

## Порядок

1. Прочитай `README.md`, `e2e.toml` и соседние тесты. Какие требования уже покрыты: `uv run pytest --requirements` или джоба `lint` последнего прогона.
2. Посмотри экран: браузером из машины агента, если он в ней есть; нет — напиши тест и прочитай `page-1.txt` из его первого прогона.
3. Страница — класс в `src/e2e/pages/`, тест — в `tests/<область>/test_<о чём>.py`. Новая роль — строка в `[roles]` файла `e2e.toml` и две переменные CI: их заводит тот, у кого есть учётная запись.
4. До отправки: `uv run ruff check src tests && uv run ruff format src tests && uv run pytest --requirements`. Промежуточная отправка — `git push -o ci.skip`, последняя — без неё.
5. Прогон — в CI (навык `gitlab`, «Запустить проверку самому»): свой тест — `E2E_MARK=all` и `E2E_ARGS=tests/<область>/<файл>`; область — `E2E_AREAS`; стенд — `E2E_STAND`.

## Тест

```python
@pytest.mark.req("orders-3")
@pytest.mark.parametrize("name", ["", "   ", "я" * 256], ids=["пусто", "пробелы", "длиннее предела"])
def test_bad_name_is_rejected(page_as, cleanup, name) -> None:
    orders = OrdersPage(page_as("user")).open()
    order = unique_name("заказ")
    orders.create(order)
    cleanup(lambda: orders.open().delete(order))

    orders.rename(order, name)

    expect(orders.error).to_have_text("Введите название до 255 знаков")
    orders.open()
    expect(orders.row(order)).to_have_count(1)
```

- Один случай — один тест или одна строка `parametrize` с понятным `ids`. Успех и отказ — разные тесты.
- Метка `smoke` — на отдельный тест, а не на файл.
- Тесты, которые делят один ресурс, — `@pytest.mark.xdist_group("<имя>")`: набор идёт в несколько потоков.
- Ошибка продукта, которая была и до дела: `@pytest.mark.known_issue("что не так")`. Ответ 5xx ожидаем по требованию — `@pytest.mark.allow_5xx` и рядом почему.

## Элементы

- `get_by_role` с именем → `get_by_label` → `get_by_placeholder` → `get_by_text` → `get_by_test_id`; CSS — последнее средство, XPath не нужен.
- Сужай область: `row.get_by_role(…)`, `locator.filter(has_text=…)`. `first`, `last` и `nth()` — только если порядок задан требованием.

## Ожидания

- Состояние страницы — только через `expect(…)`: он повторяет проверку сам. `assert page.inner_text(…)` и `is_visible()` читают один раз и врут.
- Содержание, а не видимость: `to_have_text`, `to_have_value`, `to_have_count`, `to_have_url`; список целиком — `to_have_text([...])`.
- Действие, которое шлёт запрос, — внутри `page.expect_response(…)`; условие вне страницы — `poll_until(…)`.
- Нельзя: `time.sleep`, `wait_for_timeout`, `networkidle`, больший таймаут «на всякий случай».
- Запрет по правам проверяй и запросом: `page.request.post(…)` под той же ролью. Сначала тот же запрос должен пройти под ролью, которой можно: `page.request` несёт только cookie. Не прошёл — добавь заголовки, которые шлёт само приложение (токен входа, защита от подделки), иначе отказ получит любая роль и тест ничего не докажет.
- Свои сервисы не подменяй: `page.route` — только для внешних адресов.

## Разбор упавшего

`test-results/<тест>/page-1.txt` — что было на экране: роли, имена, значения. Не нашёлся элемент — возьми имя отсюда. Роль не вошла — `test-results/login-<стенд>-<роль>.txt`. Обе папки — в артефактах джобы `e2e`.
