# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции модуля ролей (ТЗ 2.5 §2.11; арх модуля §8): имя роли по конвенции и поиск ролей.

Функции имени — атомарно-быстрые и чистые (разбор короткой строки): соседям не нужно ни считать точки в имени роли
самим, ни знать конвенцию. `roles_list` — асинхронная: поиск читает диск при каждом вызове."""
from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
from modules.roles import catalog, extend, grants, install, names, rolefile, state
from modules.roles.public import describe, gui
from modules.roles.build import assemble, descriptions
from modules.roles.build import rights as rights_texts


def roles_description_settings():
    settings = state.SETTINGS.descriptions
    return settings.inference_language, settings.secret_notice


def roles_render_tool_description(info, language, *, node=None, argument=None, lod=1.0, constraints=None, caller=None):
    """Тот же снимок регистрации и условий, по которому читатель выбрал раздел."""
    return descriptions.render(state.CTX, info, language, node=node, argument=argument, lod=lod,
                               constraints=constraints, caller=caller)


def roles_name_depth(name):
    """Уровень вложенности имени роли (число точек); не имя — `ValueError`."""
    return names.depth(name)


def roles_name_chain(name):
    """Полные имена предков и самого имени, от верхнего; не имя — `ValueError`."""
    return names.chain(name)


def roles_name_is_valid(name):
    """Имя роли по конвенции."""
    return names.is_valid(name)


async def roles_list(search_working_dir):
    """Роли с диска: кортеж (адрес, источник, путь, названия, описание); рабочая папка — при включённой настройке и
    `search_working_dir`."""
    found = await catalog.scan_async(state.CTX, bool(search_working_dir))
    return tuple((entry.address, entry.source, entry.path, dict(entry.titles), dict(entry.description))
                 for entry in found.roles)


async def roles_build(role, params=None, additional_roles=None):
    """Набор сообщений роли, не ставя его (ТЗ §2.6): кортеж свободных сообщений «права и запреты → проза →
    additionalmessages», затем пачки доп-ролей (права и запреты); не роль — `RoleBuildError` с причиной."""
    return (await assemble.build_async(state.CTX, role, params, additional=additional_roles or ())).messages


async def roles_build_rights(rights, strong=True):
    """Права в формате секции `tools:` файла роли → свободные сообщения-права, ничего не ставя (решение 23.10 по письму
    GUI §3): кладёт их в свою ленту сам вызывающий — доверенный код инструментальной активности (110 §4). Сильные —
    без `extended_tool`; не список прав или битое право — `ValueError` с причиной."""
    try:
        checked = roles_prepare_rights(rights)
    except rolefile.RoleFileError as error:
        raise ValueError(str(error)) from None
    built = await assemble.extra_rights_async(state.CTX, checked, strong=bool(strong), source='build_rights')
    return built.messages


def roles_prepare_rights(rights):
    """Проверить форму деклараций и исключить аргументы с grant: none до выдачи или расширения."""
    if not isinstance(rights, (list, tuple)):
        raise ValueError(f'права — список прав в формате секции tools: файла роли, получено {type(rights).__name__}')
    return tuple(rolefile.check_right(state.CTX, right, index) for index, right in enumerate(rights))


def roles_check_rights(rights, deny=()):
    """Права в формате секции `tools:` файла роли и запреты → кортеж изъянов по-английски, пустой — годны; ничего не
    собирает и не ставит (решение владельца 29.10: проверка прав навыка до того, как его положат на полку)."""
    return rights_texts.problems(state.CTX, rights, deny)


async def roles_set(activity_id, role, params=None, additional_roles=None):
    """Собрать роль (с доп-ролями) и поставить её активности одной операцией ядра → `(имя, путь)`."""
    installed = await install.set_async(state.CTX, activity_id, role, params, additional=additional_roles or ())
    return installed.name, installed.path


def roles_remove(activity_id):
    """Снять роль активности одной операцией → было ли что снимать."""
    return install.remove(state.CTX, activity_id)


def roles_identify(activity_id):
    """`(имя, путь)` роли активности или `None`."""
    return install.identify(state.CTX, activity_id)


def roles_find_by(role, room_id, mode, limit):
    """Агенты с ролью (имя без учёта регистра или путь к файлу) в комнате: режимы `current` / `nested` / `all` →
    кортеж id, не больше `limit`; процессные комнаты не сканируются. Диска не читает: сравнение по меткам набора."""
    return install.find(state.CTX, room_id, mode, limit, (role,), role)


FUNCTIONS = (
    ('roles_name_depth', roles_name_depth, FUNCTION_ATOMIC,
     'Уровень вложенности имени роли — число точек в нём; не имя роли — ValueError.'),
    ('roles_name_chain', roles_name_chain, FUNCTION_ATOMIC,
     'Полные имена предков имени роли и само имя, от верхнего: a.b.c → (a, a.b, a.b.c); не имя роли — ValueError.'),
    ('roles_name_is_valid', roles_name_is_valid, FUNCTION_ATOMIC,
     'Имя роли по конвенции: сегменты через точку, сегмент — латиница, цифры и «_», первый символ не цифра.'),
    ('roles_list', roles_list, FUNCTION_ASYNC,
     'Роли с диска (.roles модулей и, по настройке и просьбе, рабочей папки): кортеж (адрес, источник, путь, '
     'названия, описание); имя однозначно — из двух ролей с одним именем берётся найденная раньше.'),
    ('roles_build', roles_build, FUNCTION_ASYNC,
     'Собрать набор сообщений роли (по имени или абсолютному пути), не ставя его: кортеж свободных сообщений — права '
     'и запреты, проза роли, additionalmessages тулов, затем права и запреты доп-ролей additional_roles (список '
     'имён или путей; проза доп-ролей не ставится); params — данные рендера прозы (task и др.).'),
    ('roles_render_tool_description', roles_render_tool_description, FUNCTION_NON_ATOMIC,
     'Готовое описание тула, главы или аргумента с подстановками владельца и ограничениями на предлагаемые значения.'),
    ('roles_description_settings', roles_description_settings, FUNCTION_NON_ATOMIC,
     'Язык описаний тула и напоминание о секретах для читателя права.'),
    ('get_tool_description_variable_value', describe.get_tool_description_variable_value, FUNCTION_NON_ATOMIC,
     'Резолвер подстановок в описаниях тулов модуля ролей (конвенция 060): role_announces — роли, разрешённые '
     'ограничением аргумента role права, адрес и описание.'),
    *((name, function, FUNCTION_ASYNC, 'Договор с модулем GUI (арх gui §8): палитра «Роли» и вкладка «Права».')
      for name, function in gui.FUNCTIONS),
    ('roles_build_rights', roles_build_rights, FUNCTION_ASYNC,
     'Собрать сообщения-права из списка прав в формате секции tools: файла роли (тул, ограничения аргументов, '
     'taboo_kept), ничего не ставя: кладёт их в свою ленту сам вызывающий (доверенный код инструментальной '
     'активности); strong — сильные (по умолчанию), иначе слабые extended_tool.'),
    ('roles_prepare_rights', roles_prepare_rights, FUNCTION_NON_ATOMIC,
     'Подготовить декларации прав к выдаче: проверить формат и убрать авторские отметки grant: none.'),
    ('roles_check_rights', roles_check_rights, FUNCTION_NON_ATOMIC,
     'Проверить права в формате секции tools: файла роли и запреты (имена тулов), ничего не собирая: кортеж изъянов '
     'по-английски (форма, нет тула, обязательный аргумент без ограничения, дерево не загружается, нет аргумента), '
     'пустой — годны.'),
    ('roles_set', roles_set, FUNCTION_ASYNC,
     'Собрать роль (имя или абсолютный путь в папке модуля) и поставить её активности одной атомарной операцией: '
     'все сообщения прежней роли (и её доп-ролей) заменяются набором; additional_roles — доп-роли (только права '
     'и запреты) → (имя, путь).'),
    ('roles_remove', roles_remove, FUNCTION_ATOMIC,
     'Снять роль активности одной операцией → было ли что снимать; права extended_tool не трогаются.'),
    ('roles_identify', roles_identify, FUNCTION_ATOMIC,
     'Роль активности по её ленте: (имя, путь) или None — без роли.'),
    ('roles_get_tool_grant', grants.get_tool_grant, FUNCTION_NON_ATOMIC,
     'Grant-API: право на тул в ленте активности ровно с этими метками (markers — пары «ключ меты, значение»; без '
     'меток — вольное) → ToolGrant (тул, запрет, сила, ограничения аргументов как есть, метки, носитель, история '
     'правок) или None.'),
    ('roles_set_tool_grant', grants.set_tool_grant, FUNCTION_ASYNC,
     'Grant-API: записать право (формат секции tools: файла роли или {tool, deny: true}) с метками: mode add / '
     'replace (правка того же сообщения) / upsert; extended — слабое; служебные метки и ролевую пачку не тронуть '
     '→ id сообщения-права.'),
    ('roles_remove_tool_grant', grants.remove_tool_grant, FUNCTION_NON_ATOMIC,
     'Grant-API: снять право на тул с этими метками → было ли; ролевое — отказ (его снимает установка роли).'),
    ('roles_get_tool_grants_list', grants.get_tool_grants_list, FUNCTION_NON_ATOMIC,
     'Grant-API: все права ленты активности по порядку (ToolGrant с метками).'),
    ('roles_replace_skill_grants', grants.replace_skill_grants, FUNCTION_ASYNC,
     'Grant-API модуля навыков: атомарно заменить декларацию навыка при указанном поколении ленты.'),
    ('roles_extend_tool_argument_limit', extend.extend, FUNCTION_ASYNC,
     'Grant-API: разрешить активности ещё значение аргумента (или условие — дерево структурой с assert): все её права '
     'на тул расширяются, права предков не трогаются; права нет — создаётся сильное, прочим аргументам ограничения '
     'даёт others — словарь «имя аргумента → дерево»; запрет по цепочке или у неё только слабое право — отказ.'),
    ('roles_check_extend_tool_argument_limit', extend.check_extend, FUNCTION_NON_ATOMIC,
     'Grant-API: пробный прогон расширения без записи → None (получилось бы) или причина отказа.'),
    ('roles_retract_tool_argument_limit', extend.retract, FUNCTION_NON_ATOMIC,
     'Grant-API: отозвать то, что раздало расширение (только наши конструкции) → RetractOutcome: retracted / '
     'still_allowed / retracted_no_guarantee (условие) / refused.'),
    ('roles_find_by', roles_find_by, FUNCTION_NON_ATOMIC,
     'Агенты с ролью (имя без учёта регистра или путь к файлу) в комнате: mode current — её жильцы, nested — и '
     'вложенных комнат процесса, all — всё дерево комнат процесса; процессные комнаты не сканируются → кортеж id, не '
     'больше limit.'),
)
