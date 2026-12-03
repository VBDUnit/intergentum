# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Окно настроек ядра и модулей (арх gui, «Настройки», канон v26.131–v26.133; ТЗ gui §13; `protocol.md` §5).

Файлов модуль gui не трогает: всё — тулами настроек модуля базовых тулов лентой своей GUI-активности.

- **`settings_list`** (функция): файлы настроек — ядро и загруженные модули; `read` / `write` — есть ли у
  GUI-активности право на тулы `read_settings` / `write_settings` (`recognizer_is_tool_allowed`; нет распознавателя
  или тула — нет); `title` — название модуля на всех языках из `.gui/about.toml`;
  `icon` / `icon_type` — иконка настроек модуля из его `.gui/settings_icon.svg|png`.
- **`read_settings`** (команда-тул): тул `read_settings(target, full = true)` — копия настроек YAML-ом со всей
  разметкой на всех языках (канон v26.133). Ответ тула разбирается дверью ядра и уходит фронтенду списками в порядке
  файла: ключ строкой (как в ответе тула), путь частями, разметка, значение, умолчание, «изменено», класс применения
  (у ядра); у секрета — только «задан ли» (значения в копии нет — ядро). Секции — с разметкой, шапка файла — как есть.
- **`write_settings`** (команда-тул): изменения списком пар «ключ → значение» (`None` — вернуть умолчание) → тул
  `write_settings(target, changes)` YAML-словарём. Тул пишет изменения поверх свежих настроек (свою копию читает сам),
  поэтому «изменилось между чтением и записью» окну не грозит. Итог тула — текст для модели; применилось ли, gui
  узнаёт не по тексту, а перечитыванием: каждое изменение сверяется со свежей копией. Всё легло — `done` и свежие
  настройки; нет — `refused` / `not_applied`, текст тула и свежие настройки.
- **`write_secret_setting`** (команда-тул): одно секретное поле (`field` — ключ строкой, как в ответе чтения), значение
  — секретным аргументом тула `write_secret_setting` (распознаватель прячет его в ленте); `""` — стереть. Проверка —
  так же перечитыванием: «задан ли» стал таким, как просили.

Как узнать «задан ли» у секрета: ответ тула пишет признак словом на языке системы («задан» / «set»). Пока у ответа
`full` нет признака значением (вопрос к сессии базовых тулов), слово сверяется с обоими языками; незнакомое — «не
известно» (`None`)."""
from kernel.modules import FUNCTION_ASYNC, STATE_LOADED, Settings

from modules.gui.contributions.contracts import contributions
from modules.gui.server.calls import DONE, REFUSED
from modules.gui.server.commands import FUNCTION, TOOL, Refused
from modules.gui.server.channel import notice

split_key = Settings.parse_path

KERNEL = 'kernel'
READ_TOOL = 'read_settings'
WRITE_TOOL = 'write_settings'
SECRET_TOOL = 'write_secret_setting'
IS_ALLOWED = 'recognizer_is_tool_allowed'
#: Поля, которые окно показывает только для чтения: выключатель модуля тул настроек не пишет (письмо головной 02.11 —
#: выключенный модуль пропадает из системы, вернуть его из окна было бы нечем; включают и выключают правкой файла).
READ_ONLY = frozenset({('module', 'disabled')})
#: Признак «секрет задан» в ответе тула чтения — словом языка системы (банк текстов модуля базовых тулов).
SECRET_SET_WORDS = frozenset(('set', 'задан'))
SECRET_UNSET_WORDS = frozenset(('not set', 'не задан'))


def secret_flag(word):
    """Слово «задан / не задан» ответа тула → `True` / `False`; незнакомое — `None`."""
    word = str(word).strip().casefold()
    if word in SECRET_SET_WORDS:
        return True
    if word in SECRET_UNSET_WORDS:
        return False
    return None


def _plain(value):
    """Значение из YAML → то, что уходит фронтенду 078 как есть (кортежи — списками)."""
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def window_shape(answer):
    """Разобранный ответ тула чтения (`full = true`) → форма для окна. Не тот ответ — `ValueError`."""
    if not isinstance(answer, dict) or not isinstance(answer.get('settings'), dict):
        raise ValueError('ответ тула — не копия настроек')
    settings = []
    for key, entry in answer['settings'].items():
        if not isinstance(entry, dict):
            raise ValueError(f'ключ «{key}»: не словарь')
        item = {'key': str(key), 'path': list(split_key(str(key))), 'markup': _plain(entry.get('markup') or {})}
        if tuple(item['path']) in READ_ONLY and isinstance(item['markup'], dict):
            item['markup']['readonly'] = True
        if 'secret' in entry:
            item['secret'] = True
            item['secret_set'] = secret_flag(entry['secret'])
        else:
            item.update(value=_plain(entry.get('value')), default=_plain(entry.get('default')),
                        changed=bool(entry.get('changed')))
            if entry.get('apply') is not None:
                item['apply'] = str(entry['apply'])
            if isinstance(entry.get('secrets'), dict):
                item['secrets'] = {str(name): secret_flag(word) for name, word in entry['secrets'].items()}
            if isinstance(entry.get('bindings'), dict):
                item['bindings'] = _plain(entry['bindings'])
            if isinstance(entry.get('entity_write'), dict):
                item['entity_write'] = _plain(entry['entity_write'])
        settings.append(item)
    sections = [{'path': list(split_key(str(section['path']))), 'markup': _plain(section.get('markup') or {})}
                for section in answer.get('sections') or () if isinstance(section, dict) and section.get('path')]
    result = {'target': str(answer.get('target') or ''), 'changed_since_start': bool(answer.get('changed_since_start')),
              'header': _plain(answer.get('header') or {}), 'sections': sections, 'settings': settings}
    if isinstance(answer.get('catalogs'), dict):
        result['catalogs'] = _plain(answer['catalogs'])
    return result


def coerced(shape, key, value):
    """Целое из браузера там, где настройка дробная, — дробным (в JS у 1.0 и 1 одно представление, на проводе — целое).
    Дробная — значение или умолчание копии дробные либо разметка `type = "float"`."""
    if type(value) is not int or shape is None:
        return value
    entry = next((item for item in shape['settings'] if item['key'] == key), None)
    if entry is not None and (isinstance(entry.get('value'), float) or isinstance(entry.get('default'), float)
                              or (entry.get('markup') or {}).get('type') == 'float'):
        return float(value)
    return value


def applied(shape, key, value):
    """Легло ли изменение: `None` — ключ вернулся к умолчанию; иначе значение свежей копии равно просимому."""
    entry = next((item for item in shape['settings'] if item['key'] == key), None)
    if entry is None or entry.get('secret'):
        return False
    if value is None:
        return not entry.get('changed')
    return _same(entry.get('value'), _plain(value))


def _same(a, b):
    if isinstance(a, bool) or isinstance(b, bool):
        return a is b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[key], b[key]) for key in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    return a == b


def _entity_value(shape, path, value):
    """Значение для проверки записи с учётом умолчания поля сущности."""
    for entry in (shape or {}).get('settings', ()):
        if entry['path'] != list(path[:-2]):
            continue
        spec = (entry.get('markup') or {}).get('template', {}).get(path[-1], {})
        if 'default' in spec and not spec.get('readonly') and spec.get('type') != 'secret':
            rows = entry.get('value') or {}
            if isinstance(rows, dict):
                row = rows.get(path[-2], {})
                if isinstance(row, dict):
                    return _same(row.get(path[-1], spec['default']), spec['default'] if value is None else value)
    return False


def _edit_applied(shape, edit):
    path = edit['path']
    if 'sources' not in edit:
        return _entity_value(shape, path, edit['value'])
    missing = object()
    before, wanted = edit['before'], edit['value']
    current = next((e.get('value') for e in shape['settings'] if e['path'] == list(path)), None)
    if not all(isinstance(item, dict) for item in (current, before, wanted, edit['sources'])):
        return False
    return all(_same(current.get(n, missing), wanted.get(n, missing))
               for n in before.keys() | wanted.keys() if n in edit['sources'] or
               not _same(before.get(n, missing), wanted.get(n, missing)))


def secret_state(shape, key):
    """Задан ли секрет по ключу: поле верхнего уровня или поле сущности набора (`набор.имя.поле`)."""
    path = split_key(key)
    for entry in shape['settings']:
        if entry['key'] == key and entry.get('secret'):
            return entry.get('secret_set')
        if entry.get('secrets') and tuple(entry['path']) == path[:len(entry['path'])]:
            rest = path[len(entry['path']):]
            for name, flag in entry['secrets'].items():
                if split_key(name) == rest:
                    return flag
    return None


class SettingsWindow:
    def __init__(self, ctx, server):
        self._ctx = ctx
        self._server = server
        #: Последняя прочитанная копия по цели — как понять, что целое из браузера на деле дробное (`coerced`).
        self._last = {}

    def register(self, commands):
        commands.add('default_provider_status', FUNCTION, self.default_provider_status)
        commands.add('settings_list', FUNCTION, self.settings_list)
        commands.add('read_settings', TOOL, self.read_settings)
        commands.add('write_settings', TOOL, self.write_settings)
        commands.add('write_secret_setting', TOOL, self.write_secret_setting)

    async def default_provider_status(self, args, command):
        ctx = self._ctx
        module, name = 'inference', 'inference_default_provider_status'
        if not ctx.kernel_module_exists_atomic(module) or not any(
                info.name == name and info.function_class == FUNCTION_ASYNC
                for info in ctx.kernel_get_module_public_functions_atomic(module)):
            raise Refused('no_function')
        return await ctx.kernel_call_module_function_async(module, name)

    def _allowed(self, tool):
        if not self._ctx.kernel_tool_exists_atomic(tool):
            return False
        verdict = self._server.reach.recognizer(IS_ALLOWED, self._server.activity_id, tool)
        return bool(isinstance(verdict, dict) and verdict.get('allowed'))

    async def settings_list(self, args, command):
        catalog = contributions()
        titles = {item.module: item.title for item in catalog.about}
        files = [{'name': KERNEL, 'kind': KERNEL, 'pending': None, 'icon': None, 'icon_type': None}]
        for info in sorted(self._ctx.kernel_get_modules_atomic(STATE_LOADED), key=lambda item: item.name):
            icon_type, icon = catalog.settings_icons.get(info.name, (None, None))
            files.append({'name': info.name, 'kind': 'module', 'title': titles.get(info.name),
                          'pending': None, 'icon': icon, 'icon_type': icon_type})
        return {'files': files, 'read': self._allowed(READ_TOOL), 'write': self._allowed(WRITE_TOOL)}

    # --- команды-тулы ---

    @staticmethod
    def _target(args):
        target = args.get('target')
        if not isinstance(target, str) or not target.strip():
            raise Refused('bad_target')
        return target.strip()

    def _accept(self, command, job):
        """Итог — личным уведомлением `command_result` в сессию-источник (как у прочих команд-тулов)."""
        async def run():
            status, reason, text, value = await job()
            payload = {'request': command.request_id, 'status': status, 'reason': reason, 'text': text, 'value': value}
            self._server.broadcaster.send_result(command.session, command.request_id,
                                                 notice(None, 'command_result', payload))
        self._server.spawn(run(), f'gui-command:{command.request_id}')
        return None

    async def _read(self, target):
        """Тул чтения → (форма для окна | None, итог вызова)."""
        outcome = await self._server.calls.run(READ_TOOL, (('target', target), ('full', 'true')))
        if outcome.status != DONE:
            return None, outcome
        try:
            shape = window_shape(self._ctx.kernel_load_yaml_non_atomic(outcome.text))
        except ValueError:                          # ответ тула — не YAML-копия: отказ тула текстом
            return None, outcome
        self._last[target] = shape
        return shape, outcome

    async def read_settings(self, args, command):
        target = self._target(args)

        async def job():
            shape, outcome = await self._read(target)
            if shape is None:
                return (outcome.status if outcome.status != DONE else REFUSED,
                        outcome.reason or 'bad_settings', outcome.text, None)
            return DONE, None, None, shape
        return self._accept(command, job)

    async def write_settings(self, args, command):
        target = self._target(args)
        pairs = args.get('changes', ())
        edits = args.get('entity_changes', ())
        if not isinstance(pairs, (list, tuple)) or not isinstance(edits, (list, tuple)) or not (pairs or edits):
            raise Refused('bad_changes')
        changes = {}
        for pair in pairs:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2 or not isinstance(pair[0], str):
                raise Refused('bad_changes')
            try:
                split_key(pair[0])
            except ValueError as error:
                raise Refused('bad_changes', str(error)) from None
            changes[pair[0]] = coerced(self._last.get(target), pair[0], _plain(pair[1]))
        sparse = []
        for edit in edits:
            if not isinstance(edit, dict) or set(edit) not in (
                    {'path', 'before', 'value'}, {'path', 'before', 'value', 'sources'},
                    {'path', 'before', 'value', 'sources', 'bindings'}):
                raise Refused('bad_changes')
            path = edit['path']
            if not isinstance(path, (list, tuple)) or len(path) < (1 if 'sources' in edit else 3) or not all(
                    isinstance(part, str) and part for part in path):
                raise Refused('bad_changes')
            sparse.append(_plain(edit))
        operations = [{'key': key, 'value': value} for key, value in changes.items()] + sparse if sparse else changes
        text = self._ctx.kernel_dump_yaml_non_atomic(operations)

        async def job():
            receipt = any('sources' in edit for edit in sparse)
            arguments = [('target', target), ('changes', text)]
            if receipt:
                arguments.append(('receipt', 'true'))
            outcome = await self._server.calls.run(WRITE_TOOL, tuple(arguments))
            if outcome.status != DONE:
                return outcome.status, outcome.reason, outcome.text, None
            shape, _ = await self._read(target)
            if receipt and not self._confirmed(outcome, {'written': True}):
                return REFUSED, 'not_applied', outcome.text, {'settings': shape}
            if shape is not None and all(applied(shape, key, value) for key, value in changes.items()) and all(
                    _edit_applied(shape, edit) for edit in sparse):
                return DONE, None, outcome.text, {'settings': shape}
            return REFUSED, 'not_applied', outcome.text, {'settings': shape}
        return self._accept(command, job)

    def _confirmed(self, outcome, expected):
        try:
            return self._ctx.kernel_load_yaml_non_atomic(outcome.text) == expected
        except ValueError:
            return False

    async def write_secret_setting(self, args, command):
        target = self._target(args)
        field, value = args.get('field'), args.get('value')
        if not isinstance(field, str) or not isinstance(value, str):
            raise Refused('bad_changes')
        try:
            split_key(field)
        except ValueError as error:
            raise Refused('bad_changes', str(error)) from None

        async def job():
            arguments = [('target', target), ('field', field), ('value', value)]
            binding = args.get('binding')
            if binding is not None:
                arguments.append(('binding', binding))
            outcome = await self._server.calls.run(SECRET_TOOL, tuple(arguments))
            if outcome.status != DONE:
                return outcome.status, outcome.reason, outcome.text, None
            shape, _ = await self._read(target)
            if binding is not None and not self._confirmed(outcome, {'written': True, 'binding': binding}):
                return REFUSED, 'not_applied', outcome.text, {'settings': shape}
            if shape is not None and secret_state(shape, field) is bool(value):
                return DONE, None, outcome.text, {'settings': shape}
            return REFUSED, 'not_applied', outcome.text, {'settings': shape}
        return self._accept(command, job)
