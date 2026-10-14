# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Линтер границ слоёв внутри ядра (ТЗ 1.15ж, пакет 5.3; вердикт 9.1: тесты-грёпы → линтер).

Четыре правила, которые раньше жили тестами, читавшими исходники (`test_layer_purity` пакетов транспорта, пула и
мультимодальности): сторона без ядра не тянет сборку ядра; подсистемы ядра смотрят вниз по слоям, а не вверх;
`splitlines` не ходит в транспорт; канал на дескрипторах не открывает файлов. Правило живёт в одном месте и бьёт по
всему ядру, а не по одному каталогу, которому повезло с тестом.

Все таблицы — данные: строка называет файл или каталог, чего там нет, и откуда это взято. Исключений-подавлений нет.
"""
import ast

from tools.lint.core import (
    AREA_KERNEL, AREA_KERNEL_ACT_BODIES, AREA_SYNC, Rule, Violation, dotted, import_nodes, is_under,
)

SRC_045_SIDE = ('architecture_045_worker_pool §1 (исполнитель — процесс без ядра, менеджеров, актов и модулей); '
                'architecture_043_multimodal §«Сеанс» (файлы сеанса, схем и паспортов — сторона без ядра); '
                'architecture_075_stdio_protocol §1 (DescriptorChannel — только в процессе без ядра)')
SRC_LAYERS = ('architecture_045_worker_pool §1 (сериализатор, канал и приёмопередатчик о задачах не знают; '
              'примитив пула о воркерах не знает); architecture_006_sync_primitives (слой примитивов ниже ядра); '
              'ТЗ 1.11в §4 п.7, ТЗ 1.11г §4 п.11, ТЗ 1.11б §4 п.11 (направление слоёв: пул не знает эффекторов, '
              'менеджер мультимодального не зовёт движок правил)')
SRC_075_SPLITLINES = 'architecture_075_stdio_protocol §3.2 (str.splitlines() в транспорте запрещён: рвёт по \\v)'
SRC_075_CHANNEL = ('architecture_075_stdio_protocol §4 (DescriptorChannel: сырые дескрипторы процесса без ядра — '
                   'читает и пишет, файлов не открывает); concept_041_external_acts правило 1 (белый список поимённо)')

# --- сторона без ядра -------------------------------------------------------------------------------------------

#: Сборка ядра, менеджеры и акты: чего на стороне без ядра нет. Сторона — это воркер и канал, живущие в процессе, где
#: ядра нет; импорт любого из этих имён втянул бы его в процесс, а канал и сеансы «обязаны работать там, где ядра нет».
KERNEL_ASSEMBLY = (
    'kernel.kernel', 'kernel.acts', 'kernel.system_acts', 'kernel.atomic', 'kernel.lock', 'kernel.activities',
    'kernel.events', 'kernel.tools', 'kernel.globals', 'kernel.rules', 'kernel.multimodal.manager',
    'kernel.multimodal.execution', 'kernel.workers.worker', 'kernel.workers.pool',
)
#: Сторона воркера читает тела чанков только сама (`detached`): менеджера блоков у неё тоже нет.
WORKER_SIDE_BANNED = KERNEL_ASSEMBLY + ('kernel.blocks',)
#: Файл стороны без ядра → чего он не импортирует. Отвязанный чанк (`detached_chunk.py`) — вещь вакуума со своим
#: правилом `detached_chunk_vacuum` (в нём же запрет дверей `kernel_*`); здесь его нет, чтобы не было двух правд.
KERNELLESS_SIDE_FILES = {
    'kernel/transport/channel.py': KERNEL_ASSEMBLY,
    'kernel/workers/executor.py': WORKER_SIDE_BANNED,
    'kernel/workers/tasks.py': WORKER_SIDE_BANNED,
    'kernel/workers/errors.py': WORKER_SIDE_BANNED,
    'kernel/multimodal/session.py': KERNEL_ASSEMBLY,
    'kernel/multimodal/schema.py': KERNEL_ASSEMBLY,
    'kernel/multimodal/effectors.py': KERNEL_ASSEMBLY,
    'kernel/multimodal/errors.py': KERNEL_ASSEMBLY,
    'kernel/serialization/structural/detached.py': KERNEL_ASSEMBLY,
}


def _check_kernelless_side(unit):
    banned = KERNELLESS_SIDE_FILES.get(unit.rel)
    if banned is None:
        return []
    out = []
    for node, names in import_nodes(unit.tree):
        hit = next((full for full in names for ban in banned if is_under(full, ban)), None)
        if hit is not None:
            out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_KERNELLESS_SIDE, f'import {hit}'))
    return out


# --- направление слоёв ------------------------------------------------------------------------------------------

FORBID, ONLY = 'forbid', 'only'
#: (каталог или файл, режим, имена, почему). `forbid` — перечисленные имена в каталоге не импортируются (слой выше);
#: `only` — из ядра (`kernel.*`) в каталоге импортируется только перечисленное.
LAYER_RULES = (
    ('kernel/multimodal/', FORBID, ('kernel.rules',),
     'менеджер мультимодального контента не импортирует движок правил: движок зовёт менеджер, не наоборот'),
    ('kernel/workers/', FORBID, ('kernel.multimodal',), 'пул воркеров не знает эффекторов: он ниже менеджера мультимодального'),
    ('kernel/serialization/', FORBID, ('kernel.workers',), 'сериализатор о задачах и воркерах не знает'),
    ('kernel/transport/', FORBID, ('kernel.workers',), 'канал и приёмопередатчик о задачах и воркерах не знают'),
    ('sync/', FORBID, ('kernel', 'modules'), 'слой примитивов стоит ниже ядра и модулей'),
    ('kernel/acts/builtin/stdio/', ONLY, ('kernel.acts', 'kernel.transport.pipe_wait'),
     'тела актов stdio берут из ядра только пакет актов и лист ожидания трубы (вердикт 3.3)'),
    ('kernel/acts/builtin/proc/', ONLY, ('kernel.acts',), 'тела актов proc берут из ядра только пакет актов'),
)


def _only_targets(node, names):
    """Что именно импортирует узел для режима `only`: `from kernel import x` — это `kernel.x`, остальное — модуль."""
    if isinstance(node, ast.ImportFrom) and (node.module or '') == 'kernel':
        return names[1:]
    return names[:1] if isinstance(node, ast.ImportFrom) else names


def _check_layer_direction(unit):
    out = []
    for prefix, mode, names_rule, why in LAYER_RULES:
        if not (unit.rel.startswith(prefix) if prefix.endswith('/') else unit.rel == prefix):
            continue
        for node, names in import_nodes(unit.tree):
            if mode == FORBID:
                hit = next((full for full in names for ban in names_rule if is_under(full, ban)), None)
                if hit is not None:
                    out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_LAYER_DIRECTION,
                                         f'import {hit} ({why})'))
            else:
                for full in _only_targets(node, names):
                    if is_under(full, 'kernel') and not any(is_under(full, ok) for ok in names_rule):
                        out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_LAYER_DIRECTION,
                                             f'import {full} ({why})'))
    return out


# --- splitlines в транспорте -------------------------------------------------------------------------------------

#: Где `splitlines` запрещён: транспорт и тела актов `stdio.*` / `proc.*`, через которые идёт его поток.
SPLITLINES_FORBIDDEN_IN = ('kernel/transport/', 'kernel/acts/builtin/stdio/', 'kernel/acts/builtin/proc/')


def _check_no_splitlines(unit):
    if not unit.rel.startswith(SPLITLINES_FORBIDDEN_IN):
        return []
    return [Violation(unit.rel, node.lineno, node.col_offset, RULE_NO_SPLITLINES, ast.unparse(node))
            for node in ast.walk(unit.tree) if isinstance(node, ast.Attribute) and node.attr == 'splitlines']


# --- канал на дескрипторах не открывает файлов --------------------------------------------------------------------

DESCRIPTOR_CHANNEL_FILE = 'kernel/transport/channel.py'
#: Открытие файла любым способом, кроме `os.*` дескрипторов, ради которых канал и существует.
OPEN_CALLS = ('open', 'io.open', 'codecs.open', 'builtins.open')


def _check_channel_no_open(unit):
    if unit.rel != DESCRIPTOR_CHANNEL_FILE:
        return []
    out = []
    for node in ast.walk(unit.tree):
        if isinstance(node, ast.Call):
            full = dotted(node.func) or (node.func.id if isinstance(node.func, ast.Name) else None)
            if full in OPEN_CALLS:
                out.append(Violation(unit.rel, node.lineno, node.col_offset, RULE_CHANNEL_NO_OPEN, f'{full}()'))
    return out


RULE_KERNELLESS_SIDE = Rule(
    'kernelless_side_no_kernel', SRC_045_SIDE, (AREA_KERNEL,),
    'сторона без ядра (канал на дескрипторах, исполнитель воркера, файлы сеанса и схем эффекторов, источник тела в '
    'файле) импортирует сборку ядра, менеджер или акты: в процессе воркера их нет, модуль обязан работать там, где '
    'ядра нет',
    _check_kernelless_side)
RULE_LAYER_DIRECTION = Rule(
    'kernel_layer_direction', SRC_LAYERS, (AREA_KERNEL, AREA_KERNEL_ACT_BODIES, AREA_SYNC),
    'импорт против направления слоёв: нижний слой не знает верхнего (слой примитивов — ядра; сериализатор и '
    'транспорт — пула воркеров; пул — менеджера мультимодального контента; менеджер — движка правил); тела актов '
    'stdio и proc берут из ядра только перечисленное таблицей LAYER_RULES',
    _check_layer_direction)
RULE_NO_SPLITLINES = Rule(
    'no_splitlines_in_transport', SRC_075_SPLITLINES, (AREA_KERNEL, AREA_KERNEL_ACT_BODIES),
    'str.splitlines() в транспорте и телах stdio/proc: он рвёт строку по \\v (в протоколе это перенос внутри '
    'сообщения) и по другим разделителям; границу единицы режут по \\n явно',
    _check_no_splitlines)
RULE_CHANNEL_NO_OPEN = Rule(
    'descriptor_channel_no_open', SRC_075_CHANNEL, (AREA_KERNEL,),
    'канал на дескрипторах открывает файл: он читает и пишет данные ему дескрипторы (os.read / os.write, белый '
    'список поимённо), а открытие файла — внешний мир, только актом',
    _check_channel_no_open)

RULES = [RULE_KERNELLESS_SIDE, RULE_LAYER_DIRECTION, RULE_NO_SPLITLINES, RULE_CHANNEL_NO_OPEN]
