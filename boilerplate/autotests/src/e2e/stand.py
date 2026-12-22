"""Отвечает ли стенд: python -m e2e.stand. Узнаём за секунды, до установки браузера и зависимостей."""

from __future__ import annotations

import ssl
import sys
import urllib.error
import urllib.request

from e2e.settings import get_settings


def main() -> int:
    settings = get_settings()
    context = ssl.create_default_context()
    if settings.browser.ignore_https_errors:
        context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
    try:
        with urllib.request.urlopen(settings.base_url, timeout=20, context=context) as response:
            status = response.status
    except urllib.error.HTTPError as error:
        status = error.code  # ответил — значит, доступен
    except OSError as error:
        print(f"СТЕНД НЕДОСТУПЕН: отсюда не открывается {settings.base_url} — {error}")
        return 1
    print(f"Стенд {settings.stand}: {settings.base_url} отвечает {status}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
