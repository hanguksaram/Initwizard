#!/bin/sh
# Ставит зависимости в обычный образ Python. В образе, где браузер уже есть (официальный образ Playwright для Python
# той же версии, что в pyproject.toml), остаются только пакеты Python.
#   ci/prepare.sh            пакеты Python
#   ci/prepare.sh browser    ещё и Chromium с системными библиотеками
set -eu
command -v uv >/dev/null || pip install --quiet --no-cache-dir uv==0.13.6
# Без --frozen: с ним uv берёт адреса пакетов из uv.lock и не смотрит на своё зеркало (UV_DEFAULT_INDEX).
uv sync --quiet
[ "${1:-}" = browser ] || exit 0
if [ -d "$PLAYWRIGHT_BROWSERS_PATH" ]; then
  playwright install chromium
else
  # Из закрытых контуров наружу часто открыт только HTTPS. libatomic1 нужен Node.js внутри Playwright.
  sed -i 's#http://#https://#g' /etc/apt/sources.list.d/*.sources 2>/dev/null || true
  apt-get update -qq
  apt-get install -y -qq --no-install-recommends libatomic1 >/dev/null
  playwright install --with-deps chromium
fi
