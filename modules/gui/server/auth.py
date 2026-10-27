# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пароль интерфейса (ТЗ gui §5.4; решение архитектора 23.10): автотокен «слово-хвост» со спецсимволом внутри хвоста
(`harbor-k7$f2q`; решение архитектора 27.10) и проверка токена с паузой после неверных попыток.

Автотокен набирается руками и не подбирается по сети: слово из своего словаря модуля (2048 слов, 11 бит), хвост из
5 знаков без путаницы (~25 бит), спецсимвол одного из пяти (~2 бита) — ~38 бит; онлайн-подбор упирается в паузу, которая растёт вдвое
с каждым отказом подряд с одного адреса (потолок — минута), и на время паузы токен с этого адреса не проверяется вовсе.
Случайность — актом `sys.random.bytes`, выбор без перекоса (лишние значения отбрасываются). Сравнение — за постоянное
время (`hmac.compare_digest`), по всем токенам сразу."""
import hmac
import os

from sync.collections_concurrent import ConcurrentDict

from modules.gui import state

WORDS_FILE = os.path.join('data', 'token_words.txt')
#: Хвост: строчные буквы и цифры без похожих (`0 o 1 l i`).
TAIL_ALPHABET = 'abcdefghjkmnpqrstuvwxyz23456789'
TAIL_LENGTH = 5
#: Спецсимволы, которые в адресе ничего не значат и кодирования не требуют. Без `.` и `!`, и стоит спецсимвол внутри
#: хвоста, не в конце: в конце ссылки терминалы и чаты считают их концом предложения и отрезают (решение архитектора
#: 27.10.2026).
SPECIALS = '@$*~_'
#: Сколько знаков хвоста до спецсимвола.
SPECIAL_AT = 2
ENTROPY_ACT = 'sys.random.bytes'
CLOCK_ACT = 'sys.time.monotonic'
#: Пауза после первого отказа и её потолок, секунды; дальше — вдвое на каждый отказ подряд.
PAUSE_FIRST = 0.5
PAUSE_MAX = 60.0
#: Сколько адресов с отказами помнить: больше — память очищается (защита — от подбора, не от потопа адресов).
FAILURES_MAX = 10000

VERDICT_OK = 'ok'
VERDICT_DENIED = 'denied'
VERDICT_PAUSED = 'paused'


async def load_words(ctx):
    """Словарь автотокенов модуля — один раз на процесс (данные поставки, неизменны)."""
    if state.TOKEN_WORDS is None:
        folder = ctx.kernel_get_module_info_atomic('gui').path
        data = (await ctx.kernel_get_act_atomic('fs.file.read_async').run_async(os.path.join(folder, WORDS_FILE))).value
        words = tuple(line.strip() for line in data.decode('utf-8').splitlines()
                      if line.strip() and not line.startswith('#'))
        state.TOKEN_WORDS = words
    return state.TOKEN_WORDS


def _index(ctx, size):
    """Случайный индекс `0..size-1` без перекоса: двухбайтовое значение за кратным размеру — отбрасывается."""
    limit = 65536 - 65536 % size
    entropy = ctx.kernel_get_act_atomic(ENTROPY_ACT)
    while True:
        value = int.from_bytes(entropy.run(2).value, 'big')
        if value < limit:
            return value % size


async def auto_token(ctx):
    words = await load_words(ctx)
    word = words[_index(ctx, len(words))]
    tail = ''.join(TAIL_ALPHABET[_index(ctx, len(TAIL_ALPHABET))] for _ in range(TAIL_LENGTH))
    special = SPECIALS[_index(ctx, len(SPECIALS))]
    return f'{word}-{tail[:SPECIAL_AT]}{special}{tail[SPECIAL_AT:]}'


def random_hex(ctx, count):
    """Случайный идентификатор (сессии, загрузки) — `count` байт актом, hex."""
    return ctx.kernel_get_act_atomic(ENTROPY_ACT).run(count).value.hex()


class TokenGate:
    """Проверка токена запроса: пользователь или отказ; пауза после отказов — по адресу клиента."""

    def __init__(self, ctx, config):
        self._ctx = ctx
        tokens = list(config.users)
        if not tokens:
            tokens.append((None, config.auto_token))
        self._tokens = tuple((name, token.encode('utf-8')) for name, token in tokens)
        self._failures = ConcurrentDict(name='gui-token-failures')

    def _now(self):
        # Срок внешней среды (браузер паузе мира не подчинён): настоящие часы законны — подсказка линтера
        # `module_deadline_by_hand` здесь ожидаема (навык `modules` §11а).
        return self._ctx.kernel_get_act_atomic(CLOCK_ACT).run().value

    def check(self, token, address):
        """→ `(вердикт, имя пользователя)`; имя `None` — автотокен."""
        found, failure = self._failures.try_get(address)
        if found and failure[1] > self._now():
            return VERDICT_PAUSED, None
        if not token:
            return VERDICT_DENIED, None                         # без пароля — не попытка подбора: паузы нет
        offered = token.encode('utf-8')
        matched = None
        for name, expected in self._tokens:                     # все сравнения — время не выдаёт, какой совпал
            if hmac.compare_digest(offered, expected) and matched is None:
                matched = (name,)
        if matched is not None:
            if found:
                self._failures.try_remove(address)
            return VERDICT_OK, matched[0]
        count = failure[0] + 1 if found else 1
        if self._failures.size() >= FAILURES_MAX:
            self._failures.clear()
        self._failures.set(address, (count, self._now() + min(PAUSE_MAX, PAUSE_FIRST * 2 ** (count - 1))))
        return VERDICT_DENIED, None
