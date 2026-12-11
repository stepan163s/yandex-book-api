from unittest.mock import AsyncMock, Mock

import pytest

from yandex_book import BookEpisode, InvalidOptionError, Quote, YandexBookClient
from yandex_book import YandexBookClientAsync, _graphql_documents


def test_serial_episodes_preserve_position_and_pagination():
    with YandexBookClient() as client:
        client._request.get = Mock(return_value={
            'episodes': [{'uuid': 'episode', 'position': 0, 'title': 'First'}],
        })
        episode, = client.get_book_episodes('serial', page=2, per_page=3)
        assert isinstance(episode, BookEpisode)
        assert episode.position == 0
        client._request.get.assert_called_once_with(
            f'{client.base_url}/books/serial/episodes', params={'page': 2, 'per_page': 3},
        )


def test_quote_detail_preserves_metadata():
    with YandexBookClient() as client:
        client._request.get = Mock(return_value={
            'quote': {
                'uuid': 'quote', 'kind': 'quote', 'all_quotes_count': 4,
                'creator': {'id': 42, 'login': 'reader'},
            },
        })
        item = client.get_quote('quote')
        assert isinstance(item, Quote)
        assert (item.uuid, item.kind, item.all_quotes_count, item.creator.login) == (
            'quote', 'quote', 4, 'reader',
        )


def test_book_quote_filters_keep_false():
    with YandexBookClient() as client:
        client._request.get = Mock(return_value={'quotes': []})
        assert client.get_book_quotes('book', user_login='reader', top=False) == []
        assert client._request.get.call_args.kwargs['params'] == {
            'page': 1, 'per_page': 20, 'user_login': 'reader', 'top': 'false',
        }


def test_invalid_reading_calendar_does_not_send_request():
    with YandexBookClient() as client:
        client._request.graphql = Mock()
        with pytest.raises(InvalidOptionError):
            client.get_reading_calendar('2026-12-11', '2026-12-01')
        client._request.graphql.assert_not_called()


@pytest.mark.asyncio
async def test_async_finished_books_preserve_cursor_and_graphql_errors():
    async with YandexBookClientAsync() as client:
        response = {'data': {'user': None}, 'errors': [{'message': 'partial response'}]}
        client._request.graphql = AsyncMock(return_value=response)
        assert await client.get_finished_books_for_year(2025, 'next', 3) is response
        client._request.graphql.assert_awaited_once_with(
            client.graphql_url, _graphql_documents.FinishedBooksForYear,
            {'login': None, 'year': 2025, 'cursor': 'next', 'step': 3}, 'FinishedBooksForYear',
        )


def test_existing_model_positional_constructors():
    from yandex_book import Book, Impression, LibraryCard, User

    book = Book(uuid='book')
    user = User(id=42)
    client = object()
    card = LibraryCard('card', 'reading', 10, 20, 30, book, None, None, client)
    impression = Impression('review', 'text', 1, 2, False, 0, 0, None,
                            book, None, user, [], client)

    assert card.book is book and card.client is client
    assert impression.book is book and impression.user is user and impression.client is client
