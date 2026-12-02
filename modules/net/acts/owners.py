# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Обёртки актов `net` (навык `acts` §9): внутренняя среда до и после тела — владелец ресурса из контекста действия,
числа настроек модуля, оповещения оператору. Внешнего мира и карантина обёртки не трогают; тело зовётся ровно раз.

Обёртки открывающих актов собирает одна фабрика `opening` (`modules/net/DEVELOPING.md`): аргументы вызывающего
добиваются до паспорта, за ними — то, что просит акт из настроек (`SUPPLIES`), за ними — владелец `(модуль,
активность)`; занятый порт и битая пара TLS — оповещение оператору. Тело принимает их в том же порядке.

Владелец (арх net §10 «Владение ресурсами»): ближайший кадр с активностью — исполнение тула вызывающего; кадра с
активностью нет (задача модуля, обработчик) — модуль вызывающего (кадр акта)."""
from kernel.action_context import FRAME_ACT
from kernel.acts.errors import ActRefusedTypeError
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from modules.net import state
from modules.net.acts.sockets import TlsConfigError

#: Не чаще раза в столько секунд — оповещение о давлении на потолок соединений одного слушателя (это сигнал, не поток).
LIMIT_NOTICE_INTERVAL = 10.0
#: Ключ результата тела HTTP-клиента: соединение «как Chrome» ушло на запасной путь (решение владельца 10.11 В7) —
#: оповестить оператора. Тело оповещать не может (навык `acts` §8): обёртка вынимает ключ, вызывающий его не видит.
CHROME_FALLBACK = '_chrome_fallback'
#: Не чаще раза в столько секунд на пару (хост, что не поддержано) — оповещение о запасном пути.
FALLBACK_NOTICE_INTERVAL = 600.0


def owner():
    """Модуль вызывающего и конкретное исполнение, унаследованное контекстом действия."""
    ctx = state.CTX
    module = next((frame.module for frame in reversed(ctx.kernel_get_action_context_atomic())
                   if frame.kind == FRAME_ACT), None)
    return module, ctx.kernel_get_execution_lifetime_atomic()


def fill(args, count, act):
    """Позиционные аргументы акта, добитые `None` до полного паспорта (необязательные — в хвосте)."""
    if len(args) > count:
        raise ActRefusedTypeError(f'{act}: аргументов {len(args)}, паспорт — {count}')
    return tuple(args) + (None,) * (count - len(args))


#: Что обёртка может дописать телу из настроек модуля (тело настроек не читает — навык `acts` §8): имя → как взять.
SUPPLIES = {
    'server_numbers': lambda settings: settings.server_numbers(),
    'default_bind': lambda settings: settings.server.default_bind,
    'client_numbers': lambda settings: settings.client_numbers(),
    'proxy': lambda settings: settings.client.proxy,
}


def opening(act, count, supplies=(), *, owned=True, bind_notice=False):
    """Обёртка акта: `count` — аргументов в паспорте; `supplies` — имена из `SUPPLIES`, дописываемые за ними;
    `owned` — дописать владельца (акт открывает ресурс, переживающий вызов); `bind_notice` — акт занимает порт
    (аргументы `port, bind, …`): не занял — ERROR оператору (`net.tls_config_error` / `net.port_bind_failed`)."""
    unknown = [name for name in supplies if name not in SUPPLIES]
    if unknown:
        raise ValueError(f'{act}: обёртке нечего дописать по именам {unknown} (известны: {sorted(SUPPLIES)})')
    takes = tuple(SUPPLIES[name] for name in supplies)

    async def wrapper(*args, call_body, raise_external_touched):
        args = fill(args, count, act)
        settings = state.SETTINGS
        module, lifetime = owner() if owned else (None, None)
        if lifetime is not None and lifetime.ended:
            raise ConnectionAbortedError('исполнение владельца ресурса уже завершилось')
        execution = (lifetime.activity_id.value, lifetime.number) if lifetime is not None else None
        extra = tuple(take(settings) for take in takes) + ((module, execution) if owned else ())
        try:
            result = await call_body(*args, *extra)
        except OSError as error:
            if bind_notice:
                code = 'net.tls_config_error' if isinstance(error, TlsConfigError) else 'net.port_bind_failed'
                state.CTX.kernel_notify_atomic(SEVERITY_ERROR, code,
                                               f'{act}: порт {args[0]} ({args[1] or settings.server.default_bind}) занять '
                                               f'не удалось: {type(error).__name__}: {error.strerror or error}')
            raise
        finally:
            # Открытие могло пережить и тело тула, и первую уборку его ресурсов.
            if lifetime is not None and lifetime.ended:
                from modules.net.handlers.owners import release_execution
                await release_execution(lifetime.number)
        if isinstance(result, dict) and CHROME_FALLBACK in result:
            _fallback_notice(act, result.pop(CHROME_FALLBACK))
        return result

    wrapper.__qualname__ = wrapper.__name__ = f'opening[{act}]'
    return wrapper


async def accept_next_wrapper(*args, call_body, raise_external_touched):
    try:
        result = await call_body(*args)
    except ConnectionAbortedError as error:
        state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'net.listener_died', str(error))
        raise
    notices = result.pop('_notices', None)
    if notices and notices['limit_hits']:
        _limit_notice(notices)
    return result


def _fallback_notice(act, notice):
    """WARNING оператору: сайт открыт обычным соединением, потому что «как Chrome» не умеет того, что он требует."""
    key = (notice['host'], notice['what'])
    now = state.CTX.kernel_get_coarse_time_atomic().monotonic
    _found, last = state.FALLBACK_NOTICES.try_get(key)
    if last is not None and now - last < FALLBACK_NOTICE_INTERVAL:
        return
    state.FALLBACK_NOTICES.set(key, now)
    state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'net.chrome_fallback',
                                   f'{act}: {notice["host"]}:{notice["port"]} — соединение «как Chrome» не умеет '
                                   f'«{notice["what"]}», запрос ушёл обычным соединением (отпечаток Python)')


def _limit_notice(notices):
    key = (notices['address'], notices['port'])
    now = state.CTX.kernel_get_coarse_time_atomic().monotonic
    _found, last = state.LIMIT_NOTICES.try_get(key)
    if last is not None and now - last < LIMIT_NOTICE_INTERVAL:
        return
    state.LIMIT_NOTICES.set(key, now)
    state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'net.connection_limit',
                                   f'слушатель {key[0]}:{key[1]}: отвергнуто входящих сверх потолка — '
                                   f'{notices["limit_hits"]}')
