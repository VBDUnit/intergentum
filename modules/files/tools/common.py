# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Общее тулов модуля работы с файлами (арх §7, «Общие свойства всех тулов»): аргументы, разбор чисел и флагов,
мета, группы, таймауты, `virt_`-двойники, ответ агенту отказом.

Все тулы опциональные, с флагом внешнего взаимодействия, регистрация обычная. Метки потоков: всем —
`auto_export_mark=("filesystem",)` (путь утекает в драйвер ФС всегда), читающим ещё `auto_import_mark` (прочитанное
пришло снаружи). Сжатие большого ответа — пометкой-шаблоном `compress.result_prompt` (тул сам не жмёт).

Отказ по вине вызвавшего — ТЕКСТОМ ответа (навык `tools` §15): тело поднимает `Refusal(текст)`, обёртка `answers`
возвращает текст; ответ мира от актов (`OSError`) — тоже текстом с путём. Прочее — баг тела: пусть падает.

Ответ данными (решение архитектора 27.10): у тула с аргументом `format` значение `yaml` — ответ одним YAML-отображением
(дверь ядра `kernel_dump_yaml_non_atomic`), отказ и ответ мира — `{refused: текст}`; по умолчанию — `text`, как был."""
import contextlib
import contextvars
import functools

from kernel.tools import ToolArgument
from modules.files import state, texts

MARK = ('filesystem',)
GROUP_LISTING = 'file_listing'
GROUP_READING = 'file_reading'
GROUP_WRITING = 'file_writing'
GROUP_SEARCH = 'file_search'
GROUP_BINARY = 'binary'
GROUP_VDISK = 'vdisk'
GROUP_VDISK_GLOBAL = 'vdisk_global'
#: Двойник тула только для виртуальных носителей (арх §7): `virt_<имя>`, аргументы те же.
VIRTUAL_PREFIX = 'virt_'
#: Таймауты жизни по `APPENDIX_tool_timeouts`: локальные файловые — 300 с, тяжёлые (деревья, гигабайты) — 3600 с.
TIMEOUT_LOCAL = 300
TIMEOUT_HEAVY = 3600
#: Восстановление тула после загрузки снимка (арх §16): рестарт либо обрыв; «со сверкой» — рестарт, тело знает.
RESTART = 'restart'
ABORT = 'abort'
#: Тело запущено повтором после загрузки снимка (рестарт со сверкой: `delete_file` «нет пути» → удалён).
RESTARTED = contextvars.ContextVar('files_tool_restarted', default=False)
#: Вид ответа (аргумент `format`): текст для модели (по умолчанию) либо YAML — данные для программ.
FORMAT_TEXT = 'text'
FORMAT_YAML = 'yaml'
FORMATS = (FORMAT_TEXT, FORMAT_YAML)

VIRTUAL_NOTE = {
    'ru': ' Двойник только для виртуальных носителей: вложения ленты (/mnt/feed, /mnt/temp, /mnt/results) и '
          'виртуальные диски; настоящие диски ему недоступны.',
    'en': ' Twin for virtual media only: feed attachments (/mnt/feed, /mnt/temp, /mnt/results) and virtual drives; '
          'real disks are not available to it.',
}
FEED_NOTE = {
    'ru': ' Вложения сообщений ленты доступны как файлы: /mnt/feed — то, что дал вызвавший (только чтение), /mnt/temp '
          '— твои черновики, /mnt/results — что положишь, вернётся вызвавшему. Относительный путь — от рабочей папки.',
    'en': ' Feed message attachments are available as files: /mnt/feed — what the caller gave (read only), /mnt/temp — '
          'your drafts, /mnt/results — what you put there goes back to the caller. A relative path is taken from the '
          'working folder.',
}


class Refusal(Exception):
    """Отказ по вине вызвавшего: текст — ответ агенту; `data` — ключи, которые ответ данными кладёт рядом с `refused`,
    чтобы программа различала отказы, не разбирая прозу (`changed` с текущим штампом, `not_text`)."""

    def __init__(self, text, data=None):
        super().__init__(text)
        self.text = text
        self.data = data or {}


def refuse(key, **values):
    return Refusal(texts.text(key, **values))


def answers(body, refusal_render=None):
    """Тело тула: `Refusal` и ответ мира `OSError` → текст ответа агенту (при `format=yaml` — `{refused: текст}`);
    остальное — как есть (баг тела)."""
    @functools.wraps(body)
    async def wrapper(**arguments):
        try:
            return await body(**arguments)
        except Refusal as refusal:
            answer = _refused(refusal.text, arguments.get('format'), refusal.data)
        except OSError as error:
            answer = _refused(world_text(error), arguments.get('format'))
        return refusal_render(answer, arguments) if refusal_render is not None else answer
    return wrapper


def _refused(text, form, data=None):
    return as_yaml({'refused': text, **(data or {})}) if _is_yaml(form) else text


def _is_yaml(value):
    return value is not None and str(value).strip().casefold() == FORMAT_YAML


def as_format(value):
    """Аргумент `format` → `FORMAT_TEXT` / `FORMAT_YAML`; пусто — текст; иное — отказ текстом."""
    if value is None or not str(value).strip():
        return FORMAT_TEXT
    return as_choice('format', value, FORMATS)


def as_yaml(data):
    """Данные ответа → текст YAML дверью ядра (одна структура — всегда одни и те же байты)."""
    return state.CTX.kernel_dump_yaml_non_atomic(data)


def data_answer(located, **values):
    """Ответ данными: путь и значения тула."""
    data = {'path': located.path}
    data.update(values)
    return as_yaml(data)


@contextlib.asynccontextmanager
async def locked(*targets):
    """Замки файлов целей модуля (`state.file_locks`: без повторов, в одном порядке) на время операции: сверка
    штампа `expect` и запись — без окна между ними."""
    held = []
    try:
        for lock in state.file_locks(*targets):
            await lock.acquire(state.alive)
            held.append(lock)
        yield
    finally:
        for lock in reversed(held):
            lock.release()


def joined(*parts):
    """Части ответа построчно; пустые (`None`, '') — пропускаются (отчёт о попадании бывает не всегда)."""
    return '\n'.join(part for part in parts if part)


def world_text(error):
    """Ответ ОС агенту: путь и текст системы, без класса исключения."""
    path = error.filename or ''
    reason = error.strerror or str(error)
    return texts.text('os_error', path=path, reason=reason) if path else reason


def argument(name, ru, en, *, optional=False, default=None, kind='text', secret=False):
    return ToolArgument(name, kind, {'ru': ru, 'en': en}, optional=optional, secret=secret,
                        default=None if default is None else str(default).lower() if isinstance(default, bool) else
                        str(default))


def format_argument():
    return argument('format', 'вид ответа: text — текст (по умолчанию), yaml — данные для программ',
                    'answer form: text — text (default), yaml — data for programs', optional=True, default=FORMAT_TEXT)


def context_argument():
    return argument('context', 'зачем — что хотим узнать (для сжатия большого ответа)',
                    'why — what we want to learn (used to compress a large answer)', optional=True)


# --- разбор аргументов ---

def as_int(name, value, *, low=None, high=None):
    try:
        number = int(str(value).strip())
    except ValueError:
        number = None
    if number is None or (low is not None and number < low) or (high is not None and number > high):
        bounds = ''
        if low is not None and high is not None:
            bounds = texts.text('bounds_range', low=low, high=high)
        elif low is not None:
            bounds = texts.text('bounds_ge', low=low)
        raise refuse('bad_int', name=name, bounds=bounds, value=value)
    return number


TRUE = frozenset(('true', 'yes', '1', 'on', 'да'))
FALSE = frozenset(('false', 'no', '0', 'off', 'нет'))


def as_bool(name, value):
    text = str(value).strip().casefold()
    if text in TRUE:
        return True
    if text in FALSE:
        return False
    raise refuse('bad_bool', name=name, value=value)


def as_choice(name, value, choices):
    text = str(value).strip().casefold()
    if text not in choices:
        raise refuse('bad_choice', name=name, choices=', '.join(choices), value=value)
    return text


# --- регистрация ---

def meta(*, reading, compress=None, direct=False):
    pairs = [('auto_export_mark', MARK)]
    if direct:
        pairs.append(('only_direct_resolution', True))
    if reading:
        pairs.append(('auto_import_mark', MARK))
    if compress is not None:
        pairs.append(('compress.result_prompt', compress))
    return tuple(pairs)


def tool(body, group, ru, en, arguments, *, reading, contract, timeout=TIMEOUT_LOCAL, compress=None, direct=False,
         refusal_render=None):
    """Пара «дескриптор регистрации, тело» и контракт восстановления; описание — со справкой о лентовых точках."""
    description = {'ru': ru + FEED_NOTE['ru'], 'en': en + FEED_NOTE['en']}
    descriptor = dict(name=body.__name__, description=description, arguments=tuple(arguments), group=group,
                      external=True, meta=meta(reading=reading, compress=compress, direct=direct), required=False,
                      default_timeout=timeout)
    return descriptor, answers(body, refusal_render), contract


def virtual_twin_descriptor(descriptor):
    """Дескриптор `virt_`-двойника: имя с приставкой, описание с пометкой «только виртуальное», остальное то же."""
    twin = dict(descriptor)
    twin['name'] = VIRTUAL_PREFIX + descriptor['name']
    twin['description'] = {language: text + VIRTUAL_NOTE[language]
                           for language, text in descriptor['description'].items()}
    return twin


async def virtual_twin(**arguments):
    """Тело всех `virt_`-двойников: тело оригинала под скоупом «только виртуальные носители» (арх §8, §12 —
    обёртка затенённых актов отказывает настоящим носителям)."""
    name = state.CTX.kernel_find_current_tool_atomic()
    body = state.TOOL_BODIES[name[len(VIRTUAL_PREFIX):]]
    with state.virtual_drives_only():
        return await body(**arguments)
