# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тул `launch_gui` (арх gui §7; ТЗ gui §5): поднять веб-интерфейс — долгоживущая GUI-активность, бекенд браузера.
Тело — тонкая обвязка над `GuiServer`: конфиг → старт → ссылка в свою ленту → браузер → жить до отмены → стоп.

Тело void: ответом эмерджентно становится последнее сообщение ленты (ссылка). Отказ по вине вызвавшего (порт не число,
TLS без пары, битый список пользователей, порт занят) — текстом ответа. Снапшот-контракт — рестарт обвязки тем же
конфигом из I-состояния тула (`snapshot.py`): тот же автотокен, браузер повторно не открывается, ссылка повторно не
печатается (лента приехала со снимком)."""
import asyncio

from kernel.acts.errors import TalonError
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from kernel.tools import ToolArgument
from sync.errors import WaitExhaustedError

from modules.gui import state
from modules.gui import texts
from modules.gui.server import auth
from modules.gui.server.config import build
from modules.gui.server.server import GuiServer

NAME = 'launch_gui'
GROUP = 'gui'
BROWSER_ACT = 'gui.browser.open'
HIDE_FROM_KEY = 'inference.hide_from'


def _say(text):
    activity = state.CTX.kernel_get_current_activity_atomic()
    activity.feed.add_message_atomic(Message((TextChunk(text),), author=activity.id))


def link(server):
    config = server.config
    host = '127.0.0.1' if config.bind in ('0.0.0.0', '::', '') else config.bind
    base = f'{server.scheme}://{host}:{config.port}/'
    return base, (f'{base}?token={config.auto_token}' if config.auto_token else base)


def _link_text(server):
    base, url = link(server)
    names = ', '.join(name for name, _ in server.config.users)
    lines = [texts.text('link_users', url=base, names=names) if names else texts.text('link', url=url)]
    if not server.config.loopback:
        lines.append(texts.text('lan_hint', host='127.0.0.1'))
    return '\n'.join(lines), url


def _forget(registry, key, server):
    """Снять запись, только если она — этот сервер (рестарт того же исполнения мог уже положить свой)."""
    registry.update_or_remove(key, lambda found, value: (found and value is not server, value))


async def _port_released(ctx, port):
    """Прежний сервер этого процесса на том же порту ещё гаснет (вливание снимка заменило мир: старое тело отменено,
    новое уже стартует) — дождаться, пока он закроет слушатель; иначе порт «занят» самим собой."""
    found, previous = state.PORTS.try_get(port)
    if not found:
        return True
    await previous.stopped.wait(lambda: ctx.is_alive)
    return previous.port_released


async def _restore_failed(ctx, port, phase, reason):
    ctx.kernel_notify_atomic(SEVERITY_ERROR, 'gui.restore_failed', {'port': port, 'phase': phase, 'reason': reason})
    # Окончание тела корневого тула завершает комнату. Сохраняем восстановленную комнату до отмены тела.
    await asyncio.get_running_loop().create_future()


async def run(config, *, fresh, wait_port=False):
    """Поднять сервер конфигом и жить; `fresh` — первый старт (ссылка в ленту, браузер), иначе рестарт обвязки.
    `wait_port` — тело воскрешения из снимка: прежний сервер этого процесса на том же порту ещё может гаснуть (ядро
    стартует новое тело, пока старое отменяется), — сначала дождаться порта."""
    ctx = state.CTX
    activity = ctx.kernel_get_current_activity_atomic()
    # Почтовые тулы переносят этот признак с GUI на реплики человека.
    if activity.meta.try_get(AREA_GLOBAL, HIDE_FROM_KEY)[1] is not True:
        activity.meta.set(AREA_GLOBAL, HIDE_FROM_KEY, True)
    activity_id = activity.id
    server = GuiServer(ctx, config, state.SETTINGS, activity_id, activity.room_id)
    try:
        if wait_port and not await _port_released(ctx, config.port):
            await _restore_failed(ctx, config.port, 'release', 'закрытие прежнего слушателя не подтверждено')
        try:
            await server.start()
        except OSError as error:
            if wait_port:
                await _restore_failed(ctx, config.port, 'listen', str(error))
            return texts.refusal('port_busy', port=config.port, error=error)
        state.SERVERS.set(activity_id, server)
        state.PORTS.set(config.port, server)
        if fresh:
            from modules.gui.server import rights
            await rights.grant(ctx, activity_id)                    # права — до первого вызова и до ссылки
            text, url = _link_text(server)
            _say(text)
            if config.open_browser and not _open_browser(url):
                ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.browser_failed', {'port': config.port})
                _say(texts.text('browser_failed'))
        await server.serve()
        return None
    finally:
        _forget(state.SERVERS, activity_id, server)
        try:
            await server.stop()
        except (OSError, TalonError, WaitExhaustedError) as error:
            ctx.kernel_notify_atomic(SEVERITY_ERROR, 'gui.stop_failed', {'port': config.port, 'reason': str(error)})
        finally:
            if server.port_released:
                _forget(state.PORTS, config.port, server)


def _open_browser(url):
    return bool(state.CTX.kernel_get_act_atomic(BROWSER_ACT).run(url).value)


async def body(port, bind, open_browser, tls_cert=None, tls_key=None, users=None, context=None):
    return await _launch(port, bind, open_browser, tls_cert, tls_key, users, wait_port=False)


async def resume(port, bind, open_browser, tls_cert=None, tls_key=None, users=None, context=None):
    """Тело воскрешения без состояния тула (снимок снят до старта сервера): как первый старт, но порт — дождаться."""
    return await _launch(port, bind, open_browser, tls_cert, tls_key, users, wait_port=True)


async def _launch(port, bind, open_browser, tls_cert, tls_key, users, *, wait_port):
    config, refusal = build(port, bind, open_browser, tls_cert, tls_key, users)
    if refusal:
        return refusal
    if not config.users:
        config = config.with_auto_token(await auth.auto_token(state.CTX))
    return await run(config, fresh=True, wait_port=wait_port)


def _argument(name, ru, en, *, default=None, secret=False):
    return ToolArgument(name, 'text', {'ru': ru, 'en': en}, optional=True, secret=secret, default=default)


def descriptor(settings):
    """Регистрация тула; умолчания необязательных аргументов — из настроек модуля (навык `tools` §4)."""
    server = settings.server
    return dict(
        name=NAME,
        # операторский слой работает на паузе (арх gui §8б; перечень APPENDIX_pause_aware_tools.md): ядро не держит
        # старт тела сервера на паузе — ни при первом запуске, ни при воскрешении из снимка
        pause_aware=True,
        description={
            'ru': 'Поднять веб-интерфейс системы для человека: сервер в браузер с живой картиной мира и руками для '
                  'действий. Живёт, пока его не остановят. Ответ — ссылка для браузера с паролем.',
            'en': 'Start the web interface of the system for a human: a browser server with a live picture of the '
                  'world and hands for actions. Lives until stopped. The answer is a browser link with a password.'},
        arguments=(
            _argument('port', 'порт 1–65535', 'port 1–65535', default=str(server.port)),
            _argument('bind', 'адрес «уха»: 127.0.0.1 — только этот компьютер, 0.0.0.0 — сеть',
                      'listening address: 127.0.0.1 — this computer only, 0.0.0.0 — the network',
                      default=server.bind),
            _argument('open_browser', 'открыть системный браузер ссылкой: true / false',
                      'open the system browser with the link: true / false',
                      default='true' if server.open_browser else 'false'),
            _argument('tls_cert', 'путь к сертификату HTTPS (вместе с tls_key)', 'HTTPS certificate path (with tls_key)',
                      default=server.tls_cert or None),
            _argument('tls_key', 'путь к ключу HTTPS (вместе с tls_cert)', 'HTTPS key path (with tls_cert)',
                      default=server.tls_key or None),
            _argument('users', 'именованные токены: строгий YAML-список {name, token}; нет — один автотокен',
                      'named tokens: a strict YAML list of {name, token}; none — one automatic token', secret=True),
            _argument('context', 'зачем поднимается интерфейс', 'why the interface is started'),
        ),
        group=GROUP, required=False, external=True, meta={'only_direct_resolution': True},
        # Вечный: слушатель живёт до остановки (ответ архитектора 23.10 на В5; строка APPENDIX_tool_timeouts — за ним).
        default_timeout=0)


TOOLS = ((NAME, descriptor, body),)
