import os
import sys
import time

from yandex_book import Impression, NetworkError, YandexBookClient


def check(name, operation):
    failure = None
    for attempt in range(3):
        try:
            if not operation():
                raise ValueError('Ответ не содержит ожидаемых данных')
            print(f'OK {name}')
            return True
        except NetworkError as exc:
            failure = exc
            if attempt < 2:
                time.sleep(attempt + 1)
                continue
        except Exception as exc:
            failure = exc
        print(f'FAIL {name}: {type(failure).__name__}', file=sys.stderr)
        return False


def graphql_data(result):
    if result.get('errors'):
        raise ValueError('GraphQL вернул ошибки')
    return result.get('data') or {}


def serial_episodes(client):
    first = client.get_book_episodes('CcIvNwsk', page=1, per_page=2)
    second = client.get_book_episodes('CcIvNwsk', page=2, per_page=2)
    return (
        len(first) == len(second) == 2
        and all(episode.uuid and episode.position is not None for episode in first + second)
        and not {episode.uuid for episode in first} & {episode.uuid for episode in second}
    )


def public_checks():
    with YandexBookClient(timeout=15) as client:
        return [
            check('book', lambda: (book := client.get_book('mqK3FFjg')) is not None and bool(book.uuid)),
            check('author books', lambda: bool(client.get_person_books('Ou8YeCzE', per_page=1))),
            check('search', lambda: bool(graphql_data(
                client.search('Мастер и Маргарита')).get('search', {}).get('page'))),
            check('catalog', lambda: any(topic.get('uuid') for topic in client.get_catalog())),
            check('serial episodes', lambda: serial_episodes(client)),
        ]


def private_checks(token):
    with YandexBookClient(token, timeout=15) as client:
        profile = None

        def profile_shape():
            nonlocal profile
            profile = client.get_profile()
            return bool(profile and profile.login)

        if not check('profile', profile_shape):
            return [False]

        def card_shape():
            items = client._request.get(f'{client.base_url}/profile/library_cards',
                                        params={'page': 1, 'per_page': 1}).get('library_cards', [])
            cards = client.get_my_library(page=1, per_page=1)
            if not items or not cards:
                return not items and not cards
            card = cards[0]
            return ('progress' in items[0] and card.uuid == items[0].get('uuid')
                    and card.progress == card.reading_progress == items[0]['progress'])

        def impression_shape():
            url = client._user_url(profile.login, '/impressions')
            items = client._request.get(url,
                                        params={'page': 1, 'per_page': 1}).get('impressions', [])
            if not items:
                return True
            impression = Impression.de_json(items[0], client)
            return (impression is not None
                    and bool(impression.creator) == bool(items[0].get('creator'))
                    and len(impression.emotions or []) == len(items[0].get('emotions') or []))

        return [
            check('user books', lambda: isinstance(client.get_user_books(profile.login), list)),
            check('reading statistics', lambda: bool(graphql_data(client.get_reading_statistics()))),
            check('achievement sections', lambda: bool(
                graphql_data(client.get_achievement_sections(per_page=2)))),
            check('library card shape', card_shape),
            check('impression shape', impression_shape),
        ]


def main():
    results = public_checks()
    token = os.environ.get('YANDEX_BOOK_TOKEN')
    if token:
        results.extend(private_checks(token))
    else:
        print('SKIP private checks: YANDEX_BOOK_TOKEN не задан')
    return 0 if all(results) else 1


if __name__ == '__main__':
    raise SystemExit(main())
