#!/usr/bin/env python3
from __future__ import annotations

import argparse
import getpass
import platform
import re
import secrets
import subprocess
import sys
import time
import urllib.parse
import warnings
import webbrowser


CLIENT_ID = "4483e97bab6e486a9822973109a14d05"
AUTHORIZE_URL = (
    "https://oauth.yandex.ru/authorize"
    f"?response_type=token&client_id={CLIENT_ID}"
)
TOKEN_PATTERN = re.compile(r"y0_[A-Za-z0-9._~-]+")
SAFARI_WAIT_SECONDS = 180
CALLBACK_HOST = f'yx{CLIENT_ID}.oauth.yandex.ru'


class OAuthResponseError(ValueError):
    pass


def extract_token(value: str, expected_state: str | None = None) -> str:
    value = value.strip()
    if not value:
        raise ValueError("Ввод пустой.")

    if expected_state is None and TOKEN_PATTERN.fullmatch(value):
        return value

    parsed = urllib.parse.urlparse(value)
    if expected_state is not None:
        if parsed.scheme != 'https' or parsed.hostname != CALLBACK_HOST:
            raise ValueError('Нужна ссылка возврата Яндекса из текущей авторизации.')
        states = []
        for component in (parsed.fragment, parsed.query):
            states.extend(urllib.parse.parse_qs(component, keep_blank_values=True).get('state', []))
        if len(states) != 1 or not secrets.compare_digest(states[0].encode(), expected_state.encode()):
            raise ValueError('Ссылка относится к другому запуску. Завершите текущую авторизацию.')
    for component in (parsed.fragment, parsed.query):
        params = urllib.parse.parse_qs(component, keep_blank_values=True)
        if "error" in params:
            # Even error descriptions can contain the callback or a credential.
            if params["error"][0] == "access_denied":
                raise OAuthResponseError("Яндекс OAuth: access_denied")
            raise OAuthResponseError("Ошибка авторизации Яндекса.")
        token = params.get("access_token", [""])[0].strip()
        if token:
            return token

    raise ValueError(
        "В ссылке не найден access_token. Нужна полная ссылка возврата "
        "из адресной строки браузера."
    )


def read_safari_url() -> str | None:
    if platform.system() != "Darwin":
        return None
    try:
        result = subprocess.run(
            ["osascript", "-e", 'tell application "Safari" to get URL of front document'],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def wait_for_safari_token(timeout: int = SAFARI_WAIT_SECONDS,
                          expected_state: str | None = None) -> str | None:
    if platform.system() != "Darwin":
        return None

    deadline = time.monotonic() + timeout
    next_status = time.monotonic() + 10
    while time.monotonic() < deadline:
        current_url = read_safari_url()
        if current_url and urllib.parse.urlparse(current_url).hostname == CALLBACK_HOST:
            try:
                return extract_token(current_url, expected_state)
            except OAuthResponseError:
                raise
            except ValueError:
                pass

        if time.monotonic() >= next_status:
            print("Вход ещё не завершён, продолжаю ждать…")
            next_status = time.monotonic() + 10
        time.sleep(1)
    return None


def _read_callback(prompt: str) -> str:
    # Never fall back to visible stdin when terminal echo cannot be disabled.
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            return getpass.getpass(prompt)
        except (getpass.GetPassWarning, OSError):
            raise OAuthResponseError("Нужен терминал со скрытым вводом.") from None


def authorize(*, manual: bool = False, timeout: int = SAFARI_WAIT_SECONDS) -> str:
    """Вернуть токен вызывающему коду без вывода токена и записи в файл."""
    return _authorize(manual, timeout, _read_callback)


def _authorize(manual, timeout, read_callback) -> str:
    if timeout <= 0:
        raise ValueError("Таймаут должен быть положительным.")
    state = secrets.token_urlsafe(32)
    authorize_url = AUTHORIZE_URL + '&' + urllib.parse.urlencode({'state': state})
    print("Запрашиваю авторизацию Яндекса…")
    try:
        browser = webbrowser.get('safari') if platform.system() == 'Darwin' else webbrowser
        opened = browser.open(authorize_url)
    except webbrowser.Error:
        opened = False
    if not opened:
        print("Не удалось открыть браузер автоматически. Откройте эту ссылку вручную:")
        print(authorize_url)
    else:
        print("Страница авторизации открыта в браузере.")

    if platform.system() == "Darwin" and not manual:
        print("Ожидаю завершения входа и возврата в Safari…")
        token = wait_for_safari_token(timeout, state)
        if token:
            return token
    while True:
        callback_url = read_callback("Скопируйте и вставьте сюда полную ссылку из браузера: ")
        try:
            return extract_token(callback_url, state)
        except OAuthResponseError:
            raise
        except ValueError:
            print("Ссылка не подходит. Используйте адрес возврата из текущей вкладки.")


def main() -> int:
    parser = argparse.ArgumentParser(description='Получение OAuth-токена Яндекс Книг')
    parser.add_argument('--no-print', action='store_true', help='Проверить вход без вывода токена')
    parser.add_argument('--manual', action='store_true', help='Ввести ссылку вручную')
    parser.add_argument('--timeout', type=int, default=SAFARI_WAIT_SECONDS,
                        help='Время ожидания Safari в секундах (по умолчанию 180)')
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error('--timeout должен быть больше нуля')
    try:
        if args.no_print or sys.stdin.isatty():
            token = authorize(manual=args.manual, timeout=args.timeout)
        else:
            # Preserve piped input for existing CLI consumers.
            token = _authorize(args.manual, args.timeout, input)
    except (EOFError, KeyboardInterrupt):
        print("\nАвторизация отменена.", file=sys.stderr)
        return 1
    except OAuthResponseError as exc:
        print(exc, file=sys.stderr)
        return 1
    except (ValueError, OSError):
        print("Ошибка авторизации.", file=sys.stderr)
        return 1

    if args.no_print:
        print("Авторизация завершена. Токен не сохранён.")
    else:
        print("\nАвторизация завершена успешно. Токен получен:")
        print(token)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
