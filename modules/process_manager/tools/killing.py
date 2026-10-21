# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Снятие процессов (арх §7, II.4): четыре тула — ветки одной функции `_kill`; пары «свои/любые» отличаются проверкой
дерева, пары «один/ветка» — обходом потомков (DRY, арх §7).

Снятие в два шага: мягкий сигнал → ожидание `[kill].grace_seconds` → жёсткий, если процесс ещё жив; ноль — сразу
жёстко. Ветка снимается от листьев к корню (иначе потомки осиротеют и уйдут из-под наблюдения); процессы, появившиеся
за время обхода у ещё живых членов ветки, подбираются одним повторным проходом, затем — отчёт, что осталось.

Ожидание — секундомером ядра квантами с проверкой актуальности модуля (Правило 3), не голым сном."""
from kernel.acts import names as act_names
from kernel.acts.errors import ActRefusedRuntimeError
from kernel.notifications import SEVERITY_WARNING
from modules.process_manager import handle, state, texts, tree
from modules.process_manager.tools.common import ACT_META, CONTEXT, PROCESS, descriptor, reason_of, refuse_outside_tree, resolve

#: Квант опроса «завершился ли»: процессу на мягкий сигнал нужны доли секунды, чаще спрашивать ОС незачем.
POLL_SECONDS = 0.1
#: Сколько ждать исчезновения после жёсткого сигнала: ОС снимает процесс сразу, запас — на уборку его ресурсов.
HARD_SETTLE_SECONDS = 2.0

GONE, SOFT, HARD, FAILED, ALIVE = 'gone', 'soft', 'hard', 'failed', 'alive'


async def _signal(member, hard):
    """Сигнал актом ядра `proc.terminate` → `(доставлен ли, текст ошибки | None, мягкого нет на платформе)`.

    Отказ «платформа не умеет» на мягком сигнале — штатный исход (Windows: сигнала завершения чужому процессу у неё
    нет), процесс снимется жёстко; на жёстком — причина неудачи. Аргументы проверены до вызова (ручка разобрана,
    `hard` — булево), поэтому иного отказа у акта нет."""
    try:
        outcome = await tree.act(act_names.async_twin(act_names.PROC_TERMINATE_ACT_NAME)).run_async(
            member.pid, member.start_token, hard)
    except ActRefusedRuntimeError:
        if not hard:
            return False, None, True
        return False, texts.text('platform_cannot'), False
    except OSError as error:
        return False, reason_of(error), False
    return outcome.value, None, False


async def _wait_gone(members, seconds):
    """Ждать, пока все `members` (личности процессов) завершатся, не дольше `seconds` рабочих секунд; → живые."""
    alive = [member for member in members if tree.is_current(member)]
    if not alive or seconds <= 0:
        return alive
    deadline = state.CTX.kernel_create_stopwatch_atomic(seconds)
    while alive and not deadline.expired:
        await state.CTX.kernel_create_stopwatch_atomic(POLL_SECONDS).wait_async(sanity=state.alive)
        alive = [member for member in alive if tree.is_current(member)]
    return alive


def _report_failure(member, reason):
    state.CTX.kernel_notify_atomic(SEVERITY_WARNING, 'process_manager.kill_failed',
                                   {'pid': member.pid, 'handle': handle.to_text(member), 'reason': reason})


async def _kill_members(members):
    """Снять процессы в данном порядке → `личность → (исход, причина | None)` и признак «мягкого нет»."""
    grace = state.SETTINGS.kill.grace_seconds
    outcome = {}
    no_soft = False
    soft_sent = []
    for member in members:
        if grace <= 0:
            break
        delivered, reason, unsupported = await _signal(member, False)
        if unsupported:
            no_soft = True          # мягкого способа на платформе нет (Windows) — снимется жёстко
            continue
        if reason is not None:
            outcome[member] = (FAILED, reason)
        elif delivered:
            soft_sent.append(member)
        else:
            outcome[member] = (GONE, None)
    survivors = set(await _wait_gone(soft_sent, grace))
    outcome.update((member, (SOFT, None)) for member in soft_sent if member not in survivors)
    hard_sent = []
    for member in members:
        if member in outcome:
            continue
        delivered, reason, _ = await _signal(member, True)
        if reason is not None:
            outcome[member] = (FAILED, reason)
        elif delivered:
            hard_sent.append(member)
        else:
            outcome[member] = (SOFT if member in soft_sent else GONE, None)
    still = set(await _wait_gone(hard_sent, HARD_SETTLE_SECONDS))
    outcome.update((member, (ALIVE if member in still else HARD, None)) for member in hard_sent)
    for member, (result, reason) in outcome.items():
        if result == FAILED:
            _report_failure(member, reason)
        elif result == ALIVE:
            _report_failure(member, texts.text('still_alive', handle=handle.to_text(member)))
    return outcome, no_soft


def _single_text(member, result, reason, no_soft):
    text = handle.to_text(member)
    grace = state.SETTINGS.kill.grace_seconds
    lines = {
        GONE: lambda: texts.variant('already_gone'),
        SOFT: lambda: texts.text('killed_soft', handle=text),
        HARD: lambda: texts.text('killed_hard', handle=text, grace=grace) if grace > 0 and not no_soft
        else texts.text('killed', handle=text),
        FAILED: lambda: texts.text('kill_failed', handle=text, reason=reason),
        ALIVE: lambda: texts.text('still_alive', handle=text),
    }
    answer = lines[result]()
    return answer + ('\n' + texts.text('soft_unsupported') if no_soft and result == HARD else '')


async def _subtree(root):
    """Члены ветки `root` от листьев к корню, личностями процессов; процессы без жетона пропускаются — без жетона
    их не снять надёжно."""
    infos = await tree.snapshot()
    if root.pid not in infos:
        return (root,)
    order = tree.leaves_first(infos, root.pid)
    members = (tree.identity_of(infos[pid]) for pid in order[:-1])
    return tuple(member for member in members if member is not None) + (root,)


async def _late_members(members):
    """Повторный проход один раз: потомки ещё живых членов ветки, появившиеся за время обхода."""
    known = set(members)
    alive = [member for member in members if tree.is_current(member)]
    if not alive:
        return ()
    infos = await tree.snapshot()
    late = []
    for parent in alive:
        if parent.pid not in infos or infos[parent.pid].start != parent.start_token:
            continue
        for child in tree.leaves_first(infos, parent.pid)[:-1]:
            member = tree.identity_of(infos[child])
            if member is not None and member not in known:
                known.add(member)
                late.append(member)
    return tuple(late)


async def _kill(tool, process, own_only, whole_tree):
    root, answer = resolve(process)
    if answer is not None:
        return answer
    if own_only and not tree.belongs(root):
        return refuse_outside_tree(tool, root)
    if not whole_tree:
        outcome, no_soft = await _kill_members((root,))
        result, reason = outcome[root]
        return _single_text(root, result, reason, no_soft)
    members = await _subtree(root)
    late = await _late_members(members)
    outcome, no_soft = await _kill_members(late + members)
    counts = {GONE: 0, SOFT: 0, HARD: 0, FAILED: 0, ALIVE: 0}
    for result, _reason in outcome.values():
        counts[result] += 1
    lines = [texts.text('tree_summary', handle=handle.to_text(root), killed=counts[SOFT] + counts[HARD],
                        gone=counts[GONE], failed=counts[FAILED] + counts[ALIVE])]
    lines += [texts.text('tree_failed_item', handle=handle.to_text(member), reason=reason)
              for member, (result, reason) in outcome.items() if result == FAILED]
    remaining = [handle.to_text(member) for member, (result, _reason) in outcome.items() if result == ALIVE]
    if remaining:
        lines.append(texts.text('tree_remaining', handles=', '.join(remaining)))
    if no_soft:
        lines.append(texts.text('soft_unsupported'))
    return '\n'.join(lines)


async def kill_my_process(process, context=None):
    return await _kill('kill_my_process', process, True, False)


async def kill_process(process, context=None):
    return await _kill('kill_process', process, False, False)


async def kill_my_process_tree(process, context=None):
    return await _kill('kill_my_process_tree', process, True, True)


async def kill_process_tree(process, context=None):
    return await _kill('kill_process_tree', process, False, True)


ARGUMENTS = (PROCESS, CONTEXT)

TOOLS = (
    descriptor(kill_my_process,
               'Снять один процесс, который породила агентная система (или её потомок). Чужой процесс — отказ. '
               'Потомки процесса не снимаются — для ветки есть kill_my_process_tree.',
               'Kill one process started by the agent system (or by its descendant). A foreign process is refused. '
               'Its descendants are not killed — kill_my_process_tree is for a whole tree.',
               ARGUMENTS, ACT_META),
    descriptor(kill_process,
               'Снять один любой процесс на машине, включая чужие программы, службы системы и саму агентную систему. '
               'Потомки процесса не снимаются — для ветки есть kill_process_tree.',
               'Kill any one process on the machine, including foreign programs, system services and the agent system '
               'itself. Its descendants are not killed — kill_process_tree is for a whole tree.',
               ARGUMENTS, ACT_META),
    descriptor(kill_my_process_tree,
               'Снять процесс, который породила агентная система, вместе со всеми его потомками. Чужой процесс — отказ.',
               'Kill a process started by the agent system together with all its descendants. A foreign process is '
               'refused.',
               ARGUMENTS, ACT_META),
    descriptor(kill_process_tree,
               'Снять любой процесс на машине вместе со всеми его потомками, включая чужие программы и службы системы.',
               'Kill any process on the machine together with all its descendants, including foreign programs and '
               'system services.',
               ARGUMENTS, ACT_META),
)
