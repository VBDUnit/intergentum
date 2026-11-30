# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Защищённые настройки мира в контейнере — разметка запросов миру-родителю (ТЗ `TZ_kernel_protected_settings` §2.5;
черновик архитектуры §8; решение архитектора 26.10, вариант (а)).

У мира в контейнере своего хранилища нет: его двери идут запросами слоя запросов ядра (`040` §5а) миру-родителю.
Ключ сеанса вырабатывается обменом X25519 и по каналу не едет:

- `KIND_KEY` — открытый ключ родителя: пара X25519 у родителя одна на процесс, только в памяти; ответ — 32 байта
  открытым текстом (открытый ключ и есть то, что можно показать);
- `KIND_GET` / `KIND_SET` / `KIND_DELETE` / `KIND_RESET` — у каждого запроса разовая пара ребёнка: нагрузка — его
  открытый ключ и конверт набора шифров 1 с телом запроса (имя модуля, путь, значение) на ключе
  HKDF(X25519(разовый закрытый, открытый родителя)); ответ — конверт на том же ключе со свежими солью и
  одноразовыми числами: исход или отказ хранилища (класс и текст).

Здесь — только разметка, без ввода-вывода и случайности: свежие байты приходят аргументом. Ходит ли запрос, кому
отвечать и что исполнять — менеджер модулей."""
from kernel.lib.cipher import kdf, suite, x25519
from kernel.modules import errors
from kernel.serialization import (SerializationError, kernel_deserialize_value_non_atomic,
                                  kernel_serialize_value_non_atomic)

KIND_KEY = 'modules.protected_settings.key'
KIND_GET = 'modules.protected_settings.get'
KIND_SET = 'modules.protected_settings.set'
KIND_DELETE = 'modules.protected_settings.delete'
KIND_RESET = 'modules.protected_settings.reset'
#: Запросы с телом (у ключа тела нет).
SEALED_KINDS = (KIND_GET, KIND_SET, KIND_DELETE, KIND_RESET)
KINDS = (KIND_KEY,) + SEALED_KINDS

_LABEL = b'protected-settings/container/'
#: Отказы хранилища, которые едут к ребёнку своим классом; иное — «недоступно» с текстом.
_REFUSALS = {cls.__name__: cls for cls in (errors.ProtectedSettingsLimitError, errors.ProtectedSettingsCorruptedError,
                                           errors.ProtectedSettingsKeyError, errors.ProtectedSettingsUnavailableError,
                                           errors.ModuleNotLoadedError, errors.ModuleSettingsError, errors.SettingsValueError)}


def get_body(module, path, *, listing=False):
    """Тело «взять» (`listing` — «перечислить» имена детей узла)."""
    return {'module': module, 'path': path, 'listing': bool(listing)}


def set_body(module, path, value):
    return {'module': module, 'path': path, 'value': value}


def path_body(module, path):
    """Тело «удалить» (путь узла) и «сбросить» (путь пустой — весь словарь модуля)."""
    return {'module': module, 'path': path}


def ok(result):
    return {'result': result}


def refusal(error):
    return {'error': (type(error).__name__, str(error))}


def _session_key(kind, shared, child_public, parent_public):
    return kdf.hkdf(shared, child_public + parent_public, _LABEL + kind.encode(), suite.MASTER_BYTES)


def seal_request(kind, body, parent_public, private, fresh):
    """Сторона ребёнка: тело → `(нагрузка запроса, ключ сеанса)`; `private` — разовый закрытый ключ."""
    _check_sealed_kind(kind)
    public = x25519.public_key(private)
    key = _session_key(kind, x25519.shared_secret(private, parent_public), public, bytes(parent_public))
    return {'public': public, 'sealed': suite.seal(key, kernel_serialize_value_non_atomic(body), fresh)}, key


def open_request(kind, payload, private):
    """Сторона родителя: нагрузка → `(тело, ключ сеанса)`; `private` — закрытый ключ процесса. Не та форма, чужой
    ключ, подмена байтов — `ProtectedSettingsUnavailableError`."""
    _check_sealed_kind(kind)
    if not isinstance(payload, dict) or not isinstance(payload.get('public'), bytes) \
            or not isinstance(payload.get('sealed'), bytes):
        raise errors.ProtectedSettingsUnavailableError(f'запрос «{kind}» — не той формы: ждали открытый ключ и конверт')
    try:
        public = x25519.public_key(private)
        key = _session_key(kind, x25519.shared_secret(private, payload['public']), payload['public'], public)
        body = kernel_deserialize_value_non_atomic(suite.open_sealed(key, payload['sealed']))
    except (ValueError, SerializationError) as error:
        raise errors.ProtectedSettingsUnavailableError(f'запрос «{kind}» не вскрывается: {error}') from None
    if not isinstance(body, dict) or not isinstance(body.get('module'), str) or not isinstance(body.get('path'), tuple):
        raise errors.ProtectedSettingsUnavailableError(f'тело запроса «{kind}» — не той формы')
    return body, key


def seal_reply(key, outcome, fresh):
    """Сторона родителя: исход (`ok(…)` / `refusal(…)`) → конверт ответа."""
    return suite.seal(key, kernel_serialize_value_non_atomic(outcome), fresh)


def open_reply(key, sealed):
    """Сторона ребёнка: конверт ответа → результат; отказ родителя — исключение его класса."""
    if not isinstance(sealed, bytes):
        raise errors.ProtectedSettingsUnavailableError('ответ родителя — не конверт')
    try:
        outcome = kernel_deserialize_value_non_atomic(suite.open_sealed(key, sealed))
    except (ValueError, SerializationError) as error:
        raise errors.ProtectedSettingsUnavailableError(f'ответ родителя не вскрывается: {error}') from None
    if isinstance(outcome, dict) and 'result' in outcome:
        return outcome['result']
    if isinstance(outcome, dict) and isinstance(outcome.get('error'), tuple) and len(outcome['error']) == 2:
        name, text = outcome['error']
        raise _REFUSALS.get(name, errors.ProtectedSettingsUnavailableError)(f'мир-родитель: {text}')
    raise errors.ProtectedSettingsUnavailableError('ответ родителя — не той формы')


def _check_sealed_kind(kind):
    if kind not in SEALED_KINDS:
        raise ValueError(f'вид запроса защищённых настроек с телом — один из {SEALED_KINDS}, получено {kind!r}')
