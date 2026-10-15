# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Реестр сторожей ядра (навык `kernel` §13; ТЗ 1.16 §2) — данными, не кодом.

Сторож — пара «гейт в коде + contract-тест»: сторож без теста — не сторож. Каждая запись говорит, где стоит проверка,
что она ловит и каким contract-тестом это доказано (`файл::Класс::метод`). Тесты живут при своих компонентах — реестр
на них ссылается, а не копирует их; сверку реестра с папкой тестов делает
`tests/contract/kernel/errors_and_guards/test_guards_registry.py`. Свойства всех сторожей (навык `kernel` §13):
дёшевы на горячем пути, без ложных срабатываний на единичном лаге, ошибка — диагностируемая, с именами.
"""
import dataclasses


@dataclasses.dataclass(frozen=True, slots=True)
class Guard:
    """Сторож: имя, где стоит (`файл:место`), что ловит словами, contract-тест."""

    name: str
    where: str
    catches: str
    test: str


GUARDS = (
    Guard('await_under_lock', 'kernel/atomic.py:assert_allowed_here',
          'ожидание примитива, асинхронное, долгая атомарная и ожидание задачи из-под замка ядра или синхронного '
          'обработчика — диагностируемая ошибка с именем операции и обработчика (гейт З-10)',
          'tests/contract/kernel/kernel_lock_and_context/test_gates_and_context.py::GateTest::'
          'test_every_forbidden_kind_is_refused_under_atomic_operation'),
    Guard('render_under_lock', 'kernel/render/renderer.py:TextRenderer',
          'рендер текста из-под замка ядра или синхронного обработчика (гейт З-10, вид «рендер»)',
          'tests/contract/kernel/text_render_and_fs/test_render_gate.py::RenderGateTest::test_atomic_operation'),
    Guard('iterative_search_from_sync', 'kernel/activities/manager.py:KernelActivityManager',
          'итеративный поиск по лентам из синхронного контекста (гейт З-10, вид «итеративный поиск»)',
          'tests/contract/kernel/data_units/test_search.py::AscendingSearchTest::'
          'test_iterative_search_is_refused_under_the_lock'),
    Guard('atomic_act_honesty', 'kernel/acts/guard.py:HonestyGuard',
          'акт, объявленный атомарным, систематически дольше порога: N превышений за окно — WARNING '
          '`acts.atomic_lies`, единичное — тишина',
          'tests/contract/kernel/acts_manager/test_guard_and_secrets.py::HonestyGuardTest::'
          'test_single_exceed_is_silent_n_in_window_warns'),
    Guard('abandoned_session', 'kernel/workers/pool.py:WorkerLease',
          'брошенный объект на арендованном воркере (сеанс не закрыт до возврата аренды) — воркер списывается, '
          'утечка не переезжает к следующему арендатору',
          'tests/contract/kernel/worker_pool/test_lease.py::LeaseTest::'
          'test_leaked_object_discards_worker_under_any_policy'),
    Guard('lock_hierarchy', 'sync/debug.py:_held_stack',
          'захват замка нижнего уровня при удержании верхнего (иерархия `KernelLock` → коллекция → мета) — '
          'диагностируемая ошибка с именами замков в отладочном режиме',
          'tests/contract/sync/test_hierarchy_and_graph.py::HierarchyGuardTest::'
          'test_acquiring_a_lower_level_while_holding_a_higher_one_is_an_error_in_minimal'),
    Guard('event_cascade', 'kernel/events/manager.py:KernelEventManager',
          'каскад событий глубже порога (16) и повтор блока в цепочке — обрыв с хвостом цепочки и доклад '
          '`event_recursion`',
          'tests/contract/kernel/events_manager/test_cascade_and_echo.py::CascadeDepthTest::'
          'test_depth_limit_error_names_tail_and_depth_restored'),
    Guard('dead_context', 'kernel/modules/context.py:ModuleContext',
          'вызов через контекст выгруженного модуля — «контекст мёртв» с именем модуля-зомби',
          'tests/contract/kernel/modules_manager/test_context.py::ContextTest::test_dead_context_refuses_everything'),
    Guard('long_lock_hold', 'kernel/lock.py:KernelLock',
          'удержание `KernelLock` дольше порога — WARNING с именем операции (два чтения монотонных часов на '
          'внешний захват)',
          'tests/contract/kernel/kernel_lock_and_context/test_lock_and_decorators.py::LongHoldGuardTest::'
          'test_holding_longer_than_threshold_warns_with_operation_name'),
    Guard('block_fingerprint', 'kernel/blocks/manager.py:KernelBlockManager',
          'размер и время изменения файла под блоком разошлись с запечатлёнными до или после чтения — флаг '
          '«ошибочный» и оповещение',
          'tests/contract/kernel/block_manager/test_corrupted_flag.py::FingerprintTest::'
          'test_fingerprint_mismatch_before_read_marks_corrupted'),
)
