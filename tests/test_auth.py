import pytest
from urllib.parse import parse_qs, urlparse

from yandex_book import auth


def test_callback_decoding_and_error():
    assert auth.extract_token('https://example.test/#access_token=y0_Test%2D123&token_type=bearer') == 'y0_Test-123'
    with pytest.raises(auth.OAuthResponseError, match='access_denied'):
        auth.extract_token('https://example.test/#error=access_denied')
    with pytest.raises(ValueError):
        auth.extract_token('https://example.test/y0_unrelated')


@pytest.mark.parametrize('suffix', ['#access_token=y0_correct&state=current', '?access_token=y0_correct&state=current'])
def test_callback_matches_current_state(suffix):
    assert auth.extract_token(f'https://{auth.CALLBACK_HOST}/{suffix}', 'current') == 'y0_correct'


@pytest.mark.parametrize('value', [
    f'https://{auth.CALLBACK_HOST}/#access_token=y0_old&state=previous',
    f'https://{auth.CALLBACK_HOST}/#access_token=y0_old',
    f'https://{auth.CALLBACK_HOST}/#access_token=y0_old&state=current&state=current',
    f'https://{auth.CALLBACK_HOST}/?state=current#access_token=y0_old&state=current',
    f'https://{auth.CALLBACK_HOST}/#access_token=y0_old&state=%D1%82%D0%B5%D1%81%D1%82',
    'https://example.test/#access_token=y0_old&state=current',
    f'http://{auth.CALLBACK_HOST}/#access_token=y0_old&state=current',
    'y0_old',
])
def test_callback_rejects_other_authorizations(value):
    with pytest.raises(ValueError):
        auth.extract_token(value, 'current')


def test_oauth_error_with_matching_state():
    with pytest.raises(auth.OAuthResponseError, match='access_denied'):
        auth.extract_token(f'https://{auth.CALLBACK_HOST}/#error=access_denied&state=current', 'current')


def test_safari_ignores_other_sites(monkeypatch):
    monkeypatch.setattr(auth.platform, 'system', lambda: 'Darwin')
    urls = iter([
        'https://example.test/#access_token=y0_unrelated',
        f'https://{auth.CALLBACK_HOST}/#access_token=y0_correct',
    ])
    monkeypatch.setattr(auth, 'read_safari_url', lambda: next(urls))
    monkeypatch.setattr(auth.time, 'sleep', lambda _: None)
    assert auth.wait_for_safari_token(10) == 'y0_correct'


def test_manual_mode_retries_invalid_link(monkeypatch, capsys):
    monkeypatch.setattr(auth.sys.stdin, 'isatty', lambda: False)
    monkeypatch.setattr(auth.sys, 'argv', ['yandex-book-token', '--manual'])
    monkeypatch.setattr(auth.platform, 'system', lambda: 'Linux')
    opened = []
    monkeypatch.setattr(auth.webbrowser, 'open', lambda url: opened.append(url) or True)
    state = 'current-authorization'
    monkeypatch.setattr(auth.secrets, 'token_urlsafe', lambda _: state)
    values = iter(['invalid', f'https://{auth.CALLBACK_HOST}/#access_token=y0_correct&state={state}'])
    monkeypatch.setattr('builtins.input', lambda _: next(values))
    assert auth.main() == 0
    output = capsys.readouterr().out
    assert 'Ссылка не подходит' in output
    assert 'y0_correct' in output
    assert parse_qs(urlparse(opened[0]).query)['state'] == [state]


@pytest.fixture
def private_login(monkeypatch):
    monkeypatch.setattr(auth.sys, 'argv', ['yandex-book-token', '--no-print'])
    monkeypatch.setattr(auth.platform, 'system', lambda: 'Windows')
    monkeypatch.setattr(auth.webbrowser, 'open', lambda url: True)
    monkeypatch.setattr(auth.secrets, 'token_urlsafe', lambda _: 'current')
    monkeypatch.setattr('builtins.input', lambda _: pytest.fail('visible input'))
    return f'https://{auth.CALLBACK_HOST}/#state=current&access_token=y0_fixture'


def assert_private(capsys):
    out, err = capsys.readouterr()
    for value in ('y0_fixture', 'access_token=', auth.CALLBACK_HOST):
        assert value not in out + err


def test_authorize_returns_token_in_memory(private_login, monkeypatch, capsys):
    monkeypatch.setattr(auth.getpass, 'getpass', lambda _: private_login)
    assert auth.authorize(manual=True) == 'y0_fixture'
    assert_private(capsys)


def test_private_retry(private_login, monkeypatch, capsys):
    answers = iter([private_login.replace('current', 'other'), private_login])
    monkeypatch.setattr(auth.getpass, 'getpass', lambda _: next(answers))
    assert auth.main() == 0
    assert_private(capsys)


def test_private_oauth_error(private_login, monkeypatch, capsys):
    value = private_login + '&error=y0_fixture&error_description=y0_fixture'
    monkeypatch.setattr(auth.getpass, 'getpass', lambda _: value)
    assert auth.main() == 1
    assert_private(capsys)


def test_private_no_visible_fallback(private_login, monkeypatch, capsys):
    def fallback(prompt):
        auth.warnings.warn('visible fallback', auth.getpass.GetPassWarning)
        pytest.fail('read after warning')

    monkeypatch.setattr(auth.getpass, 'getpass', fallback)
    assert auth.main() == 1
    assert_private(capsys)


def test_private_safari(private_login, monkeypatch, capsys):
    monkeypatch.setattr(auth.platform, 'system', lambda: 'Darwin')
    monkeypatch.setattr(auth.webbrowser, 'get', lambda _: auth.webbrowser)
    monkeypatch.setattr(auth, 'read_safari_url', lambda: private_login)
    assert auth.main() == 0
    assert_private(capsys)
