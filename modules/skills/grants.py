# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Права навыка — через Grant-API модуля ролей (ТЗ 2.7 §1.4 шаги 3–5; арх модуля §7, v26.120, v26.122).

Навык права сам не печатает (канон одного ответственного): каждое право — публичной функцией ролей по обязательной
процедуре 060 (модуль загружен → функция есть и класс тот → вызов дверью класса). Метки пачки — `skill_name=<имя>` и
`role_filepath=<путь текущей роли цели>` (роли нет — `""`: пачка уйдёт с первой установкой или снятием роли).

- тул, права на который у цели нет, — отдельное право пачки (`roles_set_tool_grant`, `upsert`: повторная загрузка и
  рестарт тула не плодят дублей);
- тул, право на который у цели уже есть, — расширение по каждому аргументу (`roles_extend_tool_argument_limit`):
  отдельное второе право сузило бы прежнее, а не расширило (права пересекаются по «И»);
- **`load_skill` — всегда отдельным правом**, никогда расширением: навык может только сузить, какие навыки грузятся
  (арх §7); расширение права роли на `load_skill` открыло бы навыки, которых роль не разрешала;
- запрет — отдельным сообщением пачки;
- право на тул с `only_direct_resolution` не выдаётся (его даёт только прямое право роли).

Отказ Grant-API по одному праву — строка в ответе и WARNING `skills.grant_refused`; прочие права ставятся. Нет модуля
ролей — ничего не выдаётся: строка в ответе и WARNING `skills.grant_api_unavailable` (раз на загрузку модуля)."""
from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from modules.skills import state, texts

ROLES = 'roles'
RECOGNIZER = 'recognizer'
LOAD_SKILL = 'load_skill'
SKILL_MARKER = 'skill_name'
ROLE_MARKER = 'role_filepath'
#: Метка задуманного сужения на право навыка на `load_skill` (канон 120, v26.178).
NARROWING_MARKER = 'grant_intended_narrowing'
ONLY_DIRECT = 'only_direct_resolution'
UNAVAILABLE = 'skills.grant_api_unavailable'
REFUSED = 'skills.grant_refused'
UPDATED = 'skills.grant_updated'
NARROWED = 'skills.narrowed_load_skill'
#: Функции ролей, без которых права не выдать, и их классы (обязательная процедура 060).
NEEDED = {'roles_identify': FUNCTION_ATOMIC, 'roles_get_tool_grants_list': FUNCTION_NON_ATOMIC,
          'roles_set_tool_grant': FUNCTION_ASYNC, 'roles_extend_tool_argument_limit': FUNCTION_ASYNC}
CHECK_CALL = 'recognizer_check_tool_call'
CHECK_RIGHTS = 'roles_check_rights'
REPLACE_GRANTS = 'roles_replace_skill_grants'
REFERENCE_MAX_LEN = 19_920


def _functions(ctx, module):
    if not ctx.kernel_module_exists_atomic(module):
        return {}
    return {item.name: item.function_class for item in ctx.kernel_get_module_public_functions_atomic(module)}


def _roles_ready(ctx):
    found = _functions(ctx, ROLES)
    return all(found.get(name) == function_class for name, function_class in NEEDED.items())


def _unavailable(ctx):
    if state.WARNED.try_add((UNAVAILABLE,), True):
        ctx.kernel_notify_atomic(SEVERITY_WARNING, UNAVAILABLE, 'права навыков не выдаются: нет Grant-API модуля ролей '
                                                                '(модуль не загружен или функции не те)')


def _tree(ctx, constraint):
    """Текст дерева ограничения (строгий YAML) → структура для расширения."""
    documents = ctx.kernel_parse_strict_yaml_non_atomic(constraint)
    if len(documents) != 1 or not isinstance(documents[0], dict):
        raise ValueError('the constraint is not one tree')
    return documents[0]


def folder_supports_context(ctx, restricted):
    settings = state.SETTINGS.grant
    if restricted or (settings.folder_tool, settings.folder_argument) != ('read_file', 'path'):
        return False
    found = ctx.kernel_find_tool_atomic(settings.folder_tool, True)
    return found is not None and any(arg.name == 'context' for arg in found[0].arguments)


def _reference_arguments(tool):
    """Параметры, которые получает новое автоправо на чтение материалов."""
    arguments = {arg.name: arg for arg in tool.arguments if arg.optional}
    trees = {}
    if 'max_len' in arguments:
        limit = {'assert': 'bool.all', 'inners': [
            {'assert': 'str.length_in_range', 'min': 1, 'max': len(str(REFERENCE_MAX_LEN))},
            {'assert': 'str.chars_only_from', 'chars': '0123456789'},
            {'assert': 'str.as_number', 'inner': {'assert': 'num.in_range', 'min': 1, 'max': REFERENCE_MAX_LEN}},
        ]}
        default = arguments['max_len'].default
        if default is not None and int(default) > REFERENCE_MAX_LEN:
            # Распознаватель проверяет и это значение, когда агент пропускает max_len.
            limit = {'assert': 'bool.at_least_n', 'n': 1, 'inners': [limit, {
                'assert': 'str.value_in', 'values': [default], 'case_sensitive': True,
            }]}
        trees['max_len'] = limit
    if 'format' in arguments:
        trees['format'] = {'assert': 'str.value_in', 'values': ['text'], 'case_sensitive': False}
    return trees


class Granting:
    """Выдача прав одного навыка одной цели: копит строки ответа."""

    def __init__(self, ctx, entry, target_id, *, folder_context):
        self.folder_context = folder_context
        self.ctx = ctx
        self.entry = entry
        self.target_id = target_id
        self.lines = []
        self.markers = ()

    def _refused(self, tool, reason):
        self.lines.append(texts.text('not_granted', tool=tool, reason=reason))
        self.ctx.kernel_notify_atomic(SEVERITY_WARNING, REFUSED, f'навык {self.entry.name}: право на «{tool}» активности '
                                                                 f'{self.target_id} не выдано — {reason}')

    def _has_right(self, tool):
        grants = self.ctx.kernel_call_module_function_non_atomic(ROLES, 'roles_get_tool_grants_list', self.target_id)
        return any(not grant.deny and grant.tool.casefold() == tool.casefold() for grant in grants)

    async def _right(self, spec, *, extra_on_create=None):
        tool = spec['tool']
        found = self.ctx.kernel_find_tool_atomic(tool, True)
        if found is not None and dict(found[0].meta).get(ONLY_DIRECT):
            self._refused(tool, texts.text('reason_direct'))
            return
        if tool.casefold() == LOAD_SKILL:
            # Задуманное сужение (арх навыков §7): метка — модулю ролей не считать это право повтором (канон v26.178).
            await self.ctx.kernel_call_module_function_async(ROLES, 'roles_set_tool_grant', self.target_id, tool,
                                                             dict(spec), 'upsert', False,
                                                             self.markers + ((NARROWING_MARKER, True),))
            return
        if not self._has_right(tool):
            if extra_on_create:
                spec = {**spec, 'arguments': {**spec['arguments'], **extra_on_create}}
            await self.ctx.kernel_call_module_function_async(ROLES, 'roles_set_tool_grant', self.target_id, tool,
                                                             dict(spec), 'upsert', False, self.markers)
            return
        for argument, rule in dict(spec.get('arguments') or {}).items():
            constraint = rule.get('constraint') if isinstance(rule, dict) else None
            if not isinstance(constraint, str):
                raise ValueError(f'argument «{argument}» has no constraint')
            await self.ctx.kernel_call_module_function_async(ROLES, 'roles_extend_tool_argument_limit', self.target_id,
                                                             tool, argument, _tree(self.ctx, constraint), None)

    async def _deny(self, tool):
        await self.ctx.kernel_call_module_function_async(ROLES, 'roles_set_tool_grant', self.target_id, tool,
                                                         {'tool': tool, 'deny': True}, 'upsert', False, self.markers)

    async def _folder(self):
        settings = state.SETTINGS.grant
        tool, argument = settings.folder_tool, settings.folder_argument
        found = self.ctx.kernel_find_tool_atomic(tool, False)
        if found is None:
            self.lines.append(texts.text('no_folder_tool', tool=tool))
            return
        trees = {argument: {'assert': 'path.inside', 'dir': self.entry.folder}}
        if self.folder_context:
            trees['context'] = {'assert': 'str.length_in_range', 'min': 1, 'max': 1992}
        arguments = {name: {'constraint': self.ctx.kernel_dump_strict_yaml_non_atomic(tree)}
                     for name, tree in trees.items()}
        extra = ({name: {'constraint': self.ctx.kernel_dump_strict_yaml_non_atomic(tree)}
                  for name, tree in _reference_arguments(found[0]).items()}
                 if self.folder_context and found[0].owner == 'files' else None)
        await self._right({'tool': tool, 'arguments': arguments}, extra_on_create=extra)

    async def _attempt(self, tool, step):
        try:
            await step()
        except ValueError as error:                      # GrantError ролей и разбор дерева — отказ этому праву
            self._refused(tool, str(error))
            return False
        return True

    def _set_markers(self):
        role = self.ctx.kernel_call_module_function_atomic(ROLES, 'roles_identify', self.target_id)
        self.markers = ((SKILL_MARKER, self.entry.name), (ROLE_MARKER, role[1] if role is not None else ''))

    async def replace(self, generation, *, first_load):
        """Применить полную декларацию. Ошибка прерывает загрузку навыка."""
        if _functions(self.ctx, ROLES).get(REPLACE_GRANTS) != FUNCTION_ASYNC:
            raise ValueError(texts.text('no_grant_api'))
        tools = []
        for spec in self.entry.file.tools:
            found = self.ctx.kernel_find_tool_atomic(spec['tool'], True)
            if found is not None and dict(found[0].meta).get(ONLY_DIRECT):
                self._refused(spec['tool'], texts.text('reason_direct'))
            else:
                tools.append(spec)
        await self.ctx.kernel_call_module_function_async(ROLES, REPLACE_GRANTS, self.target_id, self.entry.name,
                                                         tools, self.entry.file.deny, generation)
        if self.entry.file.dropped:
            self.lines.append(texts.text('dropped', tools=', '.join(self.entry.file.dropped)))
        if first_load and state.SETTINGS.grant.skill_folder_auto and _roles_ready(self.ctx):
            self._set_markers()
            await self._attempt(state.SETTINGS.grant.folder_tool, self._folder)
        return self.lines

    async def grant(self, *, folder_allowed=True):
        """Выдать права навыка и право на его папку → строки ответа."""
        ctx = self.ctx
        file = self.entry.file
        if not _roles_ready(ctx):
            _unavailable(ctx)
            if file.tools or file.deny or state.SETTINGS.grant.skill_folder_auto:
                self.lines.append(texts.text('no_grant_api'))
            return self.lines
        self._set_markers()
        granted = []
        for spec in file.tools:
            if await self._attempt(spec['tool'], lambda spec=spec: self._right(spec)):
                granted.append(spec['tool'])
        for tool in file.deny:
            await self._attempt(tool, lambda tool=tool: self._deny(tool))
        if file.dropped:
            self.lines.append(texts.text('dropped', tools=', '.join(file.dropped)))
        if folder_allowed and state.SETTINGS.grant.skill_folder_auto:
            await self._attempt(state.SETTINGS.grant.folder_tool, self._folder)
        if granted or file.deny:
            ctx.kernel_notify_atomic(SEVERITY_INFO, UPDATED, f'навык {self.entry.name}: права активности '
                                                             f'{self.target_id} — {", ".join(granted) or "—"}; запреты — '
                                                             f'{", ".join(file.deny) or "—"}')
        if any(name.casefold() == LOAD_SKILL for name in [*(spec['tool'] for spec in file.tools), *file.deny]):
            self._narrowed()
        return self.lines

    def _narrowed(self):
        """Вежливость (арх §7 шаг 4): навык сузил `load_skill` — какие навыки теперь заперты."""
        ctx = self.ctx
        if _functions(ctx, RECOGNIZER).get(CHECK_CALL) != FUNCTION_NON_ATOMIC:
            return
        locked = []
        for entry in state.CATALOG.skills:
            verdict = ctx.kernel_call_module_function_non_atomic(RECOGNIZER, CHECK_CALL, self.target_id, LOAD_SKILL,
                                                                 {'skill_name': entry.name})
            if verdict.get('checked') and not verdict.get('allowed'):
                locked.append(entry.name)
        if locked:
            self.lines.append(texts.text('now_unavailable', skills=', '.join(locked)))
            ctx.kernel_notify_atomic(SEVERITY_INFO, NARROWED, f'навык {self.entry.name} сузил load_skill активности '
                                                              f'{self.target_id}: теперь недоступны {", ".join(locked)}')
