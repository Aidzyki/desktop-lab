"""Read public TikTok LIVE comments in a separate uv environment."""
import asyncio
import json
import sys
from contextlib import suppress

from TikTokLive import TikTokLiveClient
from TikTokLive.events import CommentEvent, ConnectEvent, RoomUserSeqEvent


def send(kind, login='', text='', **tags):
    print(json.dumps([kind, login, text, tags]), flush=True)


def clean(value, limit):
    return ' '.join((value or '').replace('\0', '').split())[:limit]


async def watch(channel):
    delay = 5
    while True:
        send('STATUS', text='Подключение')
        client = TikTokLiveClient(unique_id='@' + channel)

        @client.on(ConnectEvent)
        async def connected(event):
            nonlocal delay
            delay = 5
            send('HUD', live=True, viewers=None)
            send('STATUS')

        @client.on(RoomUserSeqEvent)
        async def viewers(event):
            send('VIEWERS', viewers=event.total)

        @client.on(CommentEvent)
        async def comment(event):
            user = event.user
            login = clean(getattr(user, 'unique_id', ''), 64)
            name = clean(getattr(user, 'nickname', ''), 64) or login or 'Гость'
            mid = getattr(getattr(event, 'common', None), 'msg_id', None)
            badge = 'broadcaster/1' if login.lower() == channel else ''
            send('PRIVMSG', login or name, clean(event.comment, 500),
                 **{'display-name': name, 'badges': badge, 'id': str(mid or '')})

        status = 'Связь прервана'
        try:
            await client.connect()
        except Exception as exc:
            error = type(exc).__name__.lower()
            if 'offline' in error or 'notlive' in error:
                status = 'Жду эфир'
                delay = 30
            elif 'ratelimit' in error or '429' in str(exc):
                status = 'Лимит запросов'
                delay = 120
            elif 'usernotfound' in error:
                status = 'Проверь ник'
                delay = 60
            else:
                status = 'Нет связи'
                print(type(exc).__name__, file=sys.stderr)
        finally:
            with suppress(Exception):
                await client.close()
        send('HUD', live=False, viewers=None)
        send('STATUS', text=f'{status} · {delay} с')
        await asyncio.sleep(delay)
        delay = min(120, delay * 2)


if __name__ == '__main__':
    asyncio.run(watch(sys.argv[1]))
