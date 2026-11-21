# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`KernelRulesEngine` — движок деревьев утверждений (концепт 042; арх 042; каталог 042_builtin; записка).

Шасси (навык `kernel` §9): хранит зарегистрированные типы утверждений, принуждает канон гейтами регистрации,
собирает деревья и отдаёт их проверяющему. Ни одно встроенное утверждение движок не знает по имени: встроенные
регистрируются тем же путём от имени ядра (поставщик `kernel/rules/builtin/`). Свои экземпляры у движка — только
у классов, которые он обязан знать по канону: отрицание (цель нормализации `[не]`), константы (замена асинхронных
узлов), заглушка (судьба ошибок загрузки).

Реестр — `EntityRegistry` ядра (RW-словарь внутри плюс опубликованный снимок): мутации — атомарные операции под `KernelLock`,
парсер и проверка читают снимок без замков. Модулям движок доступен через `ctx` (1.13); до него — методы
подсистемы с идентичностью из `ActionContext`.
"""
import dataclasses

from kernel import system_acts
from kernel.action_context import KERNEL_IDENTITY, current_identity, identity_of
from kernel.acts import names as act_names
from kernel.atomic import atomic_operation
from kernel.events import EventPayload, declare_operation_events
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from kernel.render.options import RULES_PARAMETERS
from kernel.rules import gates, parser as tree_parser
from kernel.rules.builtin._base import proses
from kernel.rules.errors import AssertionRegistrationError
from kernel.language import REQUIRED_LANGUAGES
from kernel.rules.model import (NOT_PROVIDED, AssertionNode, AssertionTree, AsyncAssertion,
                                CompositeAssertion, ConstantAssertion, ErrorAssertion, FunctionAssertion, NotAssertion,
                                TreeEnvironment)
from kernel.rules.schema import AssertionParameter, AssertionSchema
from kernel.rules.errors import AssertionRaisedError, AssertionStubError
from kernel.subsystem import KernelSubsystem
from sync.collections_concurrent import ConcurrentDict
from kernel.registry import EntityRegistry, emit_registry_after, emit_registry_before

#: Производные события реестра (050 §2: у каждой мутирующей операции ядра — пара «перед/после»).
BEFORE_REGISTER, AFTER_REGISTER = declare_operation_events('kernel_register_assertion_atomic')
BEFORE_DELETE, AFTER_DELETE = declare_operation_events('kernel_delete_assertion_atomic')

#: Акт чтения глобальной переменной для живых параметров `{{global.*}}` (арх 042 §6: атомарный акт —
#: разрешённое исключение белого списка синхронных контекстов).
GLOBAL_READ_ACT = act_names.GLOBAL_VAR_TRY_GET_ACT_NAME


@dataclasses.dataclass(frozen=True, slots=True, kw_only=True)
class AssertionRegistryPayload(EventPayload):
    """Нагрузка производных событий реестра утверждений."""

    assertion: str = ''
    owner: str = ''
    operation: str = ''


class KernelRulesEngine(KernelSubsystem):
    """Подсистема движка правил: реестр типов, гейты, загрузка и сохранение деревьев, асинхронная проверка."""

    def __init__(self, kernel):
        super().__init__(kernel, 'rules')
        settings = kernel.settings
        self._registry = EntityRegistry('rules.registry')         # снимок для чтений без замка публикует сам реестр
        #: Рендерер текста ядра (заход 1.12) для флага полного рендера параметров: до 1.12 его нет — проверка узла с
        #: плейсхолдером внутри текста при включённом флаге честно бросает «недоступно».
        self._env = TreeEnvironment(self._read_global, settings.rules_max_reason_bytes,
                                    settings.rules_sync_check_warning, None, self._notify,
                                    full_render=settings.rules_full_render_parameters,
                                    render=lambda text: kernel.kernel_try_render_text_non_atomic(
                                        text, None, RULES_PARAMETERS),
                                    render_async=lambda text: kernel.kernel_render_text_async(
                                        text, None, RULES_PARAMETERS),
                                    show_templates=settings.rules_reasons_show_templates,
                                    language=lambda: kernel.language, multimodal=self._multimodal,
                                    activities=lambda: kernel.activities)
        self._global_act = None
        #: Какие пары «утверждение — язык» уже дали предупреждение об отсутствии языка прозы (раз на пару).
        self._prose_warned = ConcurrentDict('rules.prose_warned')
        self._not = None
        self._stub = None
        self._true = None
        self._false = None

    def _multimodal(self):
        """Менеджер мультимодального контента или `None`: он стартует позже движка, поэтому берётся при проверке."""
        kernel = self._kernel
        return kernel.subsystem('multimodal') if 'multimodal' in kernel.subsystem_names() else None

    # --- сборка ---

    def _start(self):
        from kernel.rules import builtin
        self._global_act = self._kernel.acts.kernel_get_act_atomic(GLOBAL_READ_ACT)
        self._env.clock = system_acts.monotonic
        self._register_intrinsics()
        for spec in builtin.SPECS:
            self.kernel_register_assertion_atomic(
                spec.name, spec.body, spec.schema, spec.sync_allowed, spec.description, prose=spec.prose,
                can_run_sync=spec.can_run_sync, body_async=spec.body_async,
                awaits=spec.awaits, history_safe=builtin.history_safe(spec))

    def _shutdown(self):
        self._registry.clear()

    def _register_intrinsics(self):
        """Классы, которые движок обязан знать сам (записка §2.1), — через ту же внутреннюю точку `_register`."""
        inner = AssertionSchema((AssertionParameter('inner', 'assertion'),))
        empty = AssertionSchema(())
        self._not = NotAssertion('bool.not', KERNEL_IDENTITY, inner,
                                 'отрицание: цель нормализации всех [не] (арх 042 §4)')
        # Проза пуста (ТЗ «Порядок 04.11» §7; белый список — `docs_ru/dev/silent_assertions.md`): «всегда верно»
        # ничего не ограничивает, хвост «Ограничение: всегда верно» в описании аргумента — шум.
        self._true = ConstantAssertion('const.true', KERNEL_IDENTITY, empty, 'всегда верное утверждение', True,
                                       proses('', ''))
        self._false = ConstantAssertion('const.false', KERNEL_IDENTITY, empty, 'всегда ложное утверждение', False,
                                        proses('всегда ложно', 'always false'))
        details = AssertionSchema((AssertionParameter('details', 'str', default=''),))
        self._stub = ErrorAssertion('error.missing_assertion', KERNEL_IDENTITY, details,
                                    'заглушка ненайденного типа: при проверке всегда исключение', AssertionStubError,
                                    'details', proses('утверждение недоступно ({details}) — проверка всегда падает с '
                                                      'ошибкой', 'assertion unavailable ({details}) — checking always '
                                                                 'raises an error'))
        text = AssertionSchema((AssertionParameter('text', 'str'),))
        always = ErrorAssertion('error.always_raise', KERNEL_IDENTITY, text, 'всегда исключение с заданным текстом',
                                AssertionRaisedError, 'text', proses('всегда ошибка: «{text}»',
                                                                     'always an error: «{text}»'))
        for assertion in (self._not, self._true, self._false, self._stub, always):
            self._register(assertion, history_safe=True)

    # --- служебное ---

    def _missing_prose_language(self, name, language):
        """Прозы на языке нет: предупреждение раз на пару «утверждение — язык», откат делает сам тип (арх 042 §3)."""
        if self._prose_warned.try_add((name, language), True):
            self._notify(SEVERITY_WARNING, 'rules.prose_language_missing',
                         f'у утверждения «{name}» нет прозы на языке «{language}»: взята английская (или первая '
                         f'имеющаяся)')

    def _read_global(self, name):
        found, value = self._global_act.run(name).value
        if not found:
            raise LookupError(name)
        return value

    def _register(self, assertion, *, history_safe=False):
        """Единственная внутренняя точка регистрации — и для встроенных, и для модульных."""
        key = assertion.name
        taken = self._registry.get(key)
        if taken is not None:
            raise AssertionRegistrationError(f'имя утверждения «{key}» занято (владелец «{taken.owner}»)')
        object.__setattr__(assertion, 'history_safe', history_safe)
        self._registry_event(BEFORE_REGISTER, key, assertion.owner, 'регистрация')
        if not self._registry.try_add(key, assertion):
            raise AssertionRegistrationError(f'имя утверждения «{key}» занято')
        self._registry_event(AFTER_REGISTER, key, assertion.owner, 'регистрация', after=True)
        return assertion

    def _registry_event(self, event, name, owner, operation, *, after=False):
        def payload():
            return AssertionRegistryPayload(assertion=name, owner=owner, operation=operation)
        if after:
            return emit_registry_after(self._kernel.events, event, payload, self._notify, 'rules.veto_ignored')
        return emit_registry_before(self._kernel.events, event, payload, AssertionRegistrationError,
                                    f'{operation} утверждения «{name}»')

    # --- API реестра (атомарные) ---

    @atomic_operation('rules.register')
    def kernel_register_assertion_atomic(self, name, body, schema, sync_allowed, description, *, prose=None,
                                         can_run_sync=None, body_async=None, awaits=False,
                                         disable_code_protection_because_author_guarantees_safety=False,
                                         history_safe=False):
        """Зарегистрировать утверждение от имени вызывающего (идентичность из контекста); гейты — записка §7.

        Флаг `disable_code_protection_because_author_guarantees_safety` снимает защиту «в теле нет регулярок и
        исполнения кода» для этого утверждения: автор (модуль с безопасным интерпретатором) гарантирует безопасность;
        снятие фиксируется оповещением `rules.code_protection_disabled`."""
        key = gates.check_name(name)
        gates.check_prose(key, prose, REQUIRED_LANGUAGES)
        if not isinstance(sync_allowed, bool):
            raise AssertionRegistrationError(f'утверждение «{key}»: sync_allowed — булево (самодекларация автора)')
        if not isinstance(description, str):
            raise AssertionRegistrationError(f'утверждение «{key}»: описание — строка')
        if not isinstance(awaits, bool):
            raise AssertionRegistrationError(f'утверждение «{key}»: awaits — булево')
        waived = disable_code_protection_because_author_guarantees_safety
        if not isinstance(waived, bool):
            raise AssertionRegistrationError(f'утверждение «{key}»: {gates.DISABLE_CODE_PROTECTION} — булево')
        schema = AssertionSchema(schema)
        composite = gates.check_body(key, body, schema)
        asynchronous = gates.check_async_hooks(key, schema, can_run_sync, body_async)
        if composite and asynchronous:
            raise AssertionRegistrationError(f'утверждение «{key}»: асинхронный вид (can_run_sync + body_async) — для '
                                             f'листьев; составному асинхронные данные даёт kit.fetch при awaits=True')
        if awaits and not composite:
            raise AssertionRegistrationError(f'утверждение «{key}»: awaits=True — только у составного (генератор)')
        if not isinstance(history_safe, bool) or (history_safe and (asynchronous or awaits)):
            raise AssertionRegistrationError(f'утверждение «{key}»: history_safe — только для синхронных утверждений')
        owner = current_identity()
        missing = self._missing_prose_language
        if waived:
            self._notify(SEVERITY_INFO, 'rules.code_protection_disabled',
                         f'утверждение «{key}» от «{owner}» зарегистрировано без защиты кода: автор гарантирует '
                         f'безопасность ({gates.DISABLE_CODE_PROTECTION})')
        else:
            gates.check_code(key, owner, (body, *prose.values(), can_run_sync, body_async))
        if composite:
            assertion = CompositeAssertion(key, owner, schema, sync_allowed, description, prose, body, awaits,
                                           missing)
        elif asynchronous:
            assertion = AsyncAssertion(key, owner, schema, sync_allowed, description, prose, body, can_run_sync,
                                       body_async, missing)
        else:
            assertion = FunctionAssertion(key, owner, schema, sync_allowed, description, prose, body, missing)
        return self._register(assertion, history_safe=history_safe)

    @atomic_operation('rules.delete')
    def kernel_delete_assertion_atomic(self, name):
        """Удалить утверждение — только владелец."""
        identity = current_identity()
        key = name.casefold() if isinstance(name, str) else name
        assertion = self._registry.get(key)
        if assertion is None:
            raise AssertionRegistrationError(f'утверждение «{name}» не зарегистрировано')
        if assertion.owner != identity:
            raise AssertionRegistrationError(f'утверждение «{name}» принадлежит «{assertion.owner}»: удаляет только '
                                             f'владелец')
        self._registry_event(BEFORE_DELETE, key, identity, 'удаление')
        self._registry.try_remove(key)
        self._registry_event(AFTER_DELETE, key, identity, 'удаление', after=True)

    @atomic_operation('rules.delete_all_of')
    def kernel_delete_all_assertions_of_atomic(self, module):
        """Снять все утверждения модуля при его выгрузке (зовёт менеджер модулей); вернуть число снятых."""
        identity = identity_of(module)
        removed = [key for key, _ in self._registry.remove_where(lambda key, assertion: assertion.owner == identity)]
        if removed:
            self._notify(SEVERITY_WARNING, 'rules.assertions_auto_removed',
                         f'модуль «{module}»: снято утверждений {len(removed)} ({", ".join(removed[:10])}); деревья с '
                         f'ними при следующей загрузке получат заглушки')
        return len(removed)

    @atomic_operation('rules.exists')
    def kernel_assertion_exists_atomic(self, name):
        return isinstance(name, str) and self._registry.contains(name.casefold())

    @atomic_operation('rules.get_all')
    def kernel_get_assertions_atomic(self):
        """Кортеж зарегистрированных типов (неизменяемые объекты)."""
        return tuple(self._registry.values())

    @atomic_operation('rules.get_history_settings')
    def kernel_get_rules_history_settings_atomic(self):
        """Параметры движка, относящиеся к вычислению дерева по снимку."""
        return self._kernel.code_hash, self._env.full_render

    # --- деревья ---

    def kernel_parse_assertion_tree_non_atomic(self, source, format='toml', *, name=None, strict=False):
        """Собрать дерево из TOML-текста или готовой структуры (неатомарная: дерево бывает в миллион узлов)."""
        if name is not None and not isinstance(name, str):
            raise TypeError(f'имя дерева — строка или None, получено {type(name).__name__}')
        builder = tree_parser.TreeParser(self._registry, self._not, self._stub, self._env)
        return builder.parse(source, format, name=name, strict=strict)

    def kernel_serialize_assertion_tree_non_atomic(self, tree, format='toml'):
        """Дерево → TOML-текст или структура (каноническая форма; заглушки — исходной структурой)."""
        self._require_tree(tree)
        return tree_parser.serialize_tree(tree, format)

    async def kernel_check_assertion_tree_async(self, tree, data=NOT_PROVIDED, context=None):
        """Асинхронная проверка дерева (умеет и синхронные узлы; арх 042 §cb)."""
        self._require_tree(tree)
        return await tree.check_async(data, context)

    @atomic_operation('rules.tree_has_async_nodes')
    def kernel_assertion_tree_has_async_nodes_atomic(self, tree):
        """Есть ли в дереве асинхронные узлы — из кеша загрузки, мгновенно."""
        self._require_tree(tree)
        return tree.has_async_nodes

    def kernel_assertion_tree_replace_async_nodes_non_atomic(self, tree, const_or_decision):
        """Новое дерево: асинхронные узлы заменены константой (`const.true` / `const.false`); исходное не тронуто.
        Вместо константы — функция «узел → True/False» (решение по каждому узлу, ТЗ 1.12 §1 п.6): зовётся вне замка
        (функция неатомарная), её исключение пролетает к вызывающему."""
        self._require_tree(tree)
        constants = {True: AssertionNode(self._true, {}), False: AssertionNode(self._false, {})}
        if isinstance(const_or_decision, bool):
            def decide(node):
                return const_or_decision
        elif callable(const_or_decision):
            decide = const_or_decision
        else:
            raise TypeError(f'замена — True, False или функция «узел → bool», получено {const_or_decision!r}')

        def rebuild(node):
            if node.issue is None and node.assertion.is_async:
                answer = decide(node)
                if not isinstance(answer, bool):
                    raise TypeError(f'решение по узлу «{node.assertion.name}» — True или False, получено {answer!r}')
                return constants[answer]
            changed = False
            params = {}
            for key, value in node.params.items():
                parameter = node.assertion.schema.get(key)
                if parameter is not None and parameter.kind == 'assertion_ref':
                    params[key] = value
                elif isinstance(value, AssertionNode):
                    params[key] = rebuild(value)
                    changed = changed or params[key] is not value
                elif isinstance(value, tuple) and value and isinstance(value[0], AssertionNode):
                    params[key] = tuple(rebuild(item) for item in value)
                    changed = changed or any(new is not old for new, old in zip(params[key], value))
                else:
                    params[key] = value
            if not changed:
                return node
            return AssertionNode(node.assertion, params, raw=node.raw, issue=node.issue)
        return AssertionTree(rebuild(tree.root), tree.name, tree.issues, self._env)

    @staticmethod
    def _require_tree(tree):
        if not isinstance(tree, AssertionTree):
            raise TypeError(f'ожидалось AssertionTree, получено {type(tree).__name__}')

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot['assertions'] = self._registry.size()
        snapshot['by_owner'] = {}
        for assertion in self._registry.values():
            snapshot['by_owner'][assertion.owner] = snapshot['by_owner'].get(assertion.owner, 0) + 1
        return snapshot
