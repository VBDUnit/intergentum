# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Опора contract-тестов менеджера глобальных переменных (ТЗ 1.8 §3; навык `globals-manager` §12).

Ядро теста — корень: создаёт хранилища. Дочерние процессы — полноценные ядра, подключённые к сегменту корня ПО
ИМЕНИ (как комната «в отдельном процессе», арх 030 §4.2): `spawn`, тело — функция уровня модуля, задача — по имени
из `CHILD_TASKS`. Кластеры в тестах маленькие (64 КиБ), чтобы «кластер заполнился → следующий» и «толстая
переменная» были видны на килобайтах; фон корня обслуживает пул каждые 5 мс.

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""
import asyncio
import multiprocessing
import threading

from kernel.kernel import Kernel
from tests._support import world
from tests._support.frames import as_module
from tests._support.waiting import CHILD_DEADLINE
from tests.contract.kernel.kernel_lock_and_context._support import (KernelAsyncContractCase, KernelContractCase,
                                                                     settings)

KIB = 1024
#: Объём кластера в тестах: 64 КиБ — «заполнился → следующий» виден на сотне переменных по килобайту.
CLUSTER = 64 * KIB
#: Настройки глобальных в тестах (и корень, и дети берут одни и те же — раскладка сегмента общая).
GLOBALS = dict(globals_cluster_bytes=CLUSTER, globals_min_free_clusters=2, globals_max_free_clusters=4,
               globals_max_clusters=64, globals_catalog_capacity=4096, globals_maintenance_period=0.005)
#: Событие изменения глобальной переменной (реестр имён, арх 050).
CHANGED = 'global_var_changed_non_atomic'


def act(kernel, name, *args):
    """Позвать акт `global.var.*` напрямую (дверь, которой пользуются и модули) → значение результата."""
    return kernel.acts.kernel_get_act_atomic(name).run(*args).value


def globals_settings(**overrides):
    values = dict(GLOBALS)
    values.update(overrides)
    return settings(**values)


# --- дочерние задачи: функции уровня модуля (переезжают при спавне) ---

def _task_increment(kernel, name, threads, rounds):
    run = kernel.acts.kernel_get_act_atomic('global.var.increment').run
    errors = []

    def worker():
        try:
            for _ in range(rounds):
                run(name)
        except BaseException as error:           # поток теста: ошибку отдаём родителю, не глотаем
            errors.append(repr(error))
    workers = [threading.Thread(target=worker) for _ in range(threads)]
    for thread in workers:
        thread.start()
    for thread in workers:
        thread.join(CHILD_DEADLINE)
    if errors:
        raise RuntimeError('; '.join(errors))
    return threads * rounds


def _task_create_and_die(kernel, name, value):
    act(kernel, 'global.var.set', name, value)
    world.exit_now(0)                                   # смерть без финализации: сегмент не наш — переменная обязана жить


def _task_try_set(kernel, name, value):
    """Записать и вернуть «ok» либо имя класса ошибки (вердикт — у родителя)."""
    try:
        act(kernel, 'global.var.set', name, value)
    except RuntimeError as error:
        return type(error).__name__
    return 'ok'


def _task_write_versions(kernel, name, size, stop_name, ready):
    """Писатель «старого или нового»: версия v — список из `size` одинаковых чисел v; до флага `stop_name`."""
    version = 0
    while True:
        version += 1
        act(kernel, 'global.var.set', name, [version] * size)
        if version == 3:
            ready.set()
        if act(kernel, 'global.var.try_get', stop_name)[0]:
            return version


def _task_churn_until_killed(kernel, prefix, ready):
    """Под нагрузкой до убийства: создать/перерастить/удалить — все пути аллокатора и каталога."""
    step = 0
    while True:
        step += 1
        name = f'{prefix}{step % 17}'
        act(kernel, 'global.var.set', name, 'x' * (100 + (step * 997) % 20000))
        if step % 5 == 0:
            act(kernel, 'global.var.delete', f'{prefix}{(step * 7) % 17}')
        if step == 50:
            ready.set()


def _task_watch_pause(kernel, ready):
    """Ребёнок видит флаг паузы, поставленный корнем, «мгновенно» — физикой общего сегмента; вернуть момент."""
    ready.set()
    stop_at = world.monotonic() + CHILD_DEADLINE
    while world.monotonic() < stop_at:
        if act(kernel, 'global.var.try_get', 'kernel_pause') == (True, True):
            return world.monotonic()
    return None


def _task_pause_world(kernel):
    """Ребёнок ставит паузу мира: корень узнаёт о ней только флагом в общем сегменте — события у него нет."""
    kernel.globals.kernel_pause_world_atomic()
    return True


def _task_resume_world(kernel):
    """Ребёнок снимает паузу мира (корень событий о чужой записи не получает)."""
    kernel.globals.kernel_resume_world_atomic()
    return True


def _task_module_writes_kernel_name(kernel):
    with as_module('intruder'):
        try:
            act(kernel, 'global.var.set', 'KERNEL_X', 1)
        except PermissionError as error:
            return f'refused: {type(error).__name__}'
    return 'accepted'


def _task_soak(kernel, prefix, threads, rounds):
    """Смешанная нагрузка стресса: счётчик, перезапись разных размеров (переезды), удаление, пачки, снимки."""
    runs = {name: kernel.acts.kernel_get_act_atomic(f'global.var.{name}').run
            for name in ('increment', 'set', 'get', 'try_get', 'delete', 'read_batch', 'keys')}
    acts = {name: (lambda run: lambda *args: run(*args).value)(run) for name, run in runs.items()}
    errors = []

    def worker(me):
        try:
            for step in range(rounds):
                acts['increment']('soak_counter')
                name = f'{prefix}{me}_{step % 23}'
                acts['set'](name, 'v' * (50 + (step * 7919) % 30_000))
                found, value = acts['try_get'](name)
                if found and set(value) != {'v'}:
                    raise AssertionError(f'{name}: порванное значение')
                if step % 3 == 0:
                    acts['delete'](f'{prefix}{me}_{(step * 5) % 23}')
                if step % 11 == 0:
                    acts['read_batch']((name, 'soak_counter'))
                if step % 97 == 0:
                    acts['keys']()
        except BaseException as error:           # поток теста: ошибку отдаём родителю, не глотаем
            errors.append(f'{type(error).__name__}: {error}')
    workers = [threading.Thread(target=worker, args=(i,)) for i in range(threads)]
    for thread in workers:
        thread.start()
    for thread in workers:
        thread.join(CHILD_DEADLINE * 10)
    if errors:
        raise RuntimeError('; '.join(errors[:5]))
    return threads * rounds


def _task_fill_until_full(kernel):
    """Ребёнок заполняет хранилище: исчерпание обязано прийти ошибкой, а не вечным ожиданием корня."""
    for i in range(10_000):
        try:
            act(kernel, 'global.var.set', f'child_fill{i}', chr(97 + i % 26) * 20_000)
        except RuntimeError as error:
            return type(error).__name__
    return 'never full'


def _task_set_get(kernel, name, value):
    act(kernel, 'global.var.set', name, value)
    return act(kernel, 'global.var.get', name)


CHILD_TASKS = {
    'set_get': _task_set_get,
    'fill_until_full': _task_fill_until_full,
    'soak': _task_soak,
    'increment': _task_increment,
    'create_and_die': _task_create_and_die,
    'try_set': _task_try_set,
    'write_versions': _task_write_versions,
    'churn': _task_churn_until_killed,
    'watch_pause': _task_watch_pause,
    'pause_world': _task_pause_world,
    'resume_world': _task_resume_world,
    'module_writes_kernel_name': _task_module_writes_kernel_name,
}


def _child_main(segment, task, args, out):
    """Тело дочернего процесса: ядро-ребёнок, подключённое к сегменту корня по имени."""
    kernel = Kernel(settings=globals_settings(globals_segment=segment))
    try:
        result = CHILD_TASKS[task](kernel, *args)
        out.put(('ok', result))
    except BaseException as error:               # отдаём родителю текст ошибки — ассерт у него
        out.put(('error', f'{type(error).__name__}: {error}'))
    finally:
        if kernel.is_alive():
            kernel.shutdown()


class Child:
    """Дочернее ядро теста: `start` → `result` / `kill`."""

    def __init__(self, test, segment, task, *args, with_ready=False):
        self.context = multiprocessing.get_context('spawn')
        self.out = self.context.Queue()
        self.ready = self.context.Event() if with_ready else None
        payload = tuple(args) + ((self.ready,) if with_ready else ())
        self.process = self.context.Process(target=_child_main, args=(segment, task, payload, self.out), daemon=True)
        self.test = test
        test.addCleanup(self._cleanup)

    def start(self):
        self.process.start()
        return self

    def wait_ready(self):
        self.test.assertTrue(self.ready.wait(CHILD_DEADLINE), 'дочернее ядро не дошло до готовности')

    def result(self, deadline=CHILD_DEADLINE):
        status, value = self.out.get(timeout=deadline)
        self.process.join(CHILD_DEADLINE)
        self.test.assertEqual(status, 'ok', f'дочерний процесс упал: {value}')
        return value

    def kill(self):
        self.process.kill()
        self.process.join(CHILD_DEADLINE)
        self.test.assertFalse(self.process.is_alive())

    def join(self):
        self.process.join(CHILD_DEADLINE)
        self.test.assertFalse(self.process.is_alive())

    def _cleanup(self):
        if self.process.is_alive():
            self.process.kill()
            self.process.join(CHILD_DEADLINE)


class _GlobalsMixin:
    def make_globals_kernel(self, **overrides):
        kernel = Kernel(settings=globals_settings(**overrides))
        self.addCleanup(lambda: kernel.shutdown() if kernel.is_alive() else None)
        if asyncio._get_running_loop() is not None:
            kernel.kernel_attach_event_loop_non_atomic()
        return kernel

    def snapshot(self, kernel, store='ordinary'):
        return kernel.globals.debug_snapshot()[store]


class GlobalsContractCase(_GlobalsMixin, KernelContractCase):
    pass


class GlobalsAsyncContractCase(_GlobalsMixin, KernelAsyncContractCase):
    pass
