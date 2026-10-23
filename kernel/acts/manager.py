# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""`KernelExternalActsManager` — единственная дверь между внутренней средой и внешним миром (концепт 041; арх 041).

Догмы (навык `acts-manager` §1): всё внешнее — только через `run`/`run_async` зарегистрированного акта;
дисциплина тела принуждается конструкцией (гейт замыканий, граница в обе стороны, карантин подставляется);
менеджер — шасси, доменов не знает (встроенные домены регистрируются через тот же API с идентичностью «ядро»
из поставщиков `kernel/acts/builtin/`); одна пара событий на вызов, ленивая нагрузка; сам ни на что не
подписывается.

Реестр — `EntityRegistry` ядра (RW-словарь внутри плюс опубликованный снимок для горячего пути); мутации — атомарные операции
под `KernelLock`, путь вызова акта глобальный лок не трогает. Карантины — по модулю, лениво. Сторож честности
меряет атомарные акты телом акта времени (он сам не меряется).
"""
import inspect
import re
import types

from kernel.acts import boundary
from kernel.acts import scope as acts_scope
from kernel.acts import names as act_names
from kernel.acts.act import ExternalAct, WrappedExternalAct, wants_parameter, ORIGINAL_PARAMETER, _Shadow
from kernel.acts.errors import ActNotRegisteredError, ActRegistrationError, ActProtocolError, ActVetoedError
from kernel.acts.guard import HonestyGuard
from kernel.lib import wildcards
from kernel.acts.model import (ACT_PROTOCOL_ERROR, ACT_RUN_AFTER, ACT_RUN_BEFORE, ARGUMENT_KINDS, ASYNC,
                               ASYNC_ACT_CANCEL_AFTER, ASYNC_ACT_CANCEL_BEFORE, ASYNC_ACT_RUN_AFTER,
                               ASYNC_ACT_RUN_BEFORE, ATOMIC_ACT_RUN_AFTER, ATOMIC_ACT_RUN_BEFORE, KIND_ATOMIC,
                               KIND_BARE, KIND_WRAPPED, KINDS, KNOWN_CATEGORIES, PUBLIC, SYNC, SYNCS, VISIBILITIES,
                               ActAfterPayload, ActArgument, ActBeforePayload, ActCancelPayload,
                               ActProtocolErrorPayload, ActRegistryPayload)
from kernel.acts.quarantine import QuarantineStore
from kernel.action_context import KERNEL_IDENTITY, current_identity, identity_of
from kernel.atomic import atomic_operation, in_atomic_operation, in_silent_acts, silent_acts_scope
from kernel import system_acts
from kernel.entities.random import process_random_bytes
from kernel.events import (SCOPE_OUTSIDE_LOCK, SCOPE_UNDER_LOCK, declare_event_kind,
                           declare_operation_events)
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from kernel.lib.callables import free_variables
from kernel.subsystem import KernelSubsystem
from sync.atomic import Atomic
from kernel.registry import EntityRegistry, emit_registry_after, emit_registry_before
from sync.collections_rw import ReadWriteDict

#: Имя акта — `домен.объект.операция`: латиница, цифры, `_`, `.`; не с цифры; не меньше двух сегментов.
_NAME = re.compile(r'^[a-z_][a-z0-9_]*(\.[a-z_][a-z0-9_]*)+$')
#: Алфавит категории (арх 041 §8: менеджер валидирует только алфавит).
_CATEGORY = re.compile(r'^[a-z][a-z0-9_]*(\.[a-z0-9_]+)*$')
_SECRET_CATEGORY = re.compile(r'^secret\.\d+$')
#: Байт случайности на жетон блокировки акта: 16 = 128 бит, как у талонов карантина (арх 041 §5).
BLOCK_TOKEN_BYTES = 16

#: Производные события реестра (арх 041 §7; 050 §2): объявляются при импорте, типы заводит менеджер событий.
BEFORE_REGISTER, AFTER_REGISTER = declare_operation_events('kernel_register_act_atomic')
BEFORE_DELETE, AFTER_DELETE = declare_operation_events('kernel_delete_act_atomic')
BEFORE_SHADOW, AFTER_SHADOW = declare_operation_events('kernel_shadow_act_atomic')
BEFORE_UNSHADOW, AFTER_UNSHADOW = declare_operation_events('kernel_unshadow_act_atomic')

#: Типы событий исполнения (арх 041 §7): объявляются на уровне процесса при импорте — менеджер актов стартует
#: раньше менеджера событий, и типы заводит менеджер событий при своём старте.
_EXECUTION_KINDS = (
    (ACT_RUN_BEFORE, SCOPE_OUTSIDE_LOCK, 'перед выполнением синхронного акта вне замка (вето, подмена аргументов)'),
    (ACT_RUN_AFTER, SCOPE_OUTSIDE_LOCK, 'после выполнения синхронного акта вне замка (вето, подмена результата)'),
    (ATOMIC_ACT_RUN_BEFORE, SCOPE_UNDER_LOCK, 'перед выполнением атомарного акта под замком'),
    (ATOMIC_ACT_RUN_AFTER, SCOPE_UNDER_LOCK, 'после выполнения атомарного акта под замком'),
    (ASYNC_ACT_RUN_BEFORE, SCOPE_OUTSIDE_LOCK, 'перед выполнением асинхронного акта'),
    (ASYNC_ACT_RUN_AFTER, SCOPE_OUTSIDE_LOCK, 'после выполнения асинхронного акта'),
    (ASYNC_ACT_CANCEL_BEFORE, SCOPE_OUTSIDE_LOCK, 'перед отменой асинхронного акта'),
    (ASYNC_ACT_CANCEL_AFTER, SCOPE_OUTSIDE_LOCK, 'после отмены асинхронного акта'),
    (ACT_PROTOCOL_ERROR, SCOPE_OUTSIDE_LOCK, 'ошибка протокола акта (типы, размеры)'),
)
for _name, _scope, _description in _EXECUTION_KINDS:
    declare_event_kind(_name, _scope, _description)


class KernelExternalActsManager(KernelSubsystem):
    """Подсистема актов: реестр, гейты, конвейер, карантины, затенение, события, сторож честности."""

    def __init__(self, kernel):
        super().__init__(kernel, 'acts')
        self._registry = EntityRegistry('acts.registry')          # снимок для горячего пути публикует сам реестр
        self._quarantines = ReadWriteDict('acts.quarantines')
        #: Жетоны блокировок (ТЗ блокировки актов): жетон → (ключ акта, держатель); сами держатели живут на акте.
        self._block_tokens = ReadWriteDict('acts.block_tokens')
        settings = kernel.settings
        self._max_objects = settings.act_max_objects
        self._max_bytes = settings.act_max_bytes
        self._guard = HonestyGuard(settings.atomic_act_threshold, settings.atomic_act_lies_count,
                                   settings.atomic_act_lies_window, self._notify)
        self._events = None
        self._events_live = False
        self._clock_act = None
        self._clock = None
        self._measure = settings.guards_measure
        # Счётчики диагностики (арх 041 §1).
        self._calls = Atomic(0)
        self._vetoes = Atomic(0)
        self._protocol_errors = Atomic(0)
        self._payloads_built = Atomic(0)
        self._substitutions = Atomic(0)

    def _apply_config(self, changes):
        if 'debug' in changes:
            self._measure = self._kernel.settings.guards_measure

    def _start(self):
        from kernel.acts.builtin import providers
        # Менеджер событий стартует позже (арх 040 §1.1): до его старта подписчиков нет по построению; ссылка
        # берётся при первом эмите после его старта (см. `_subscribers`).
        # Встроенные домены — тем же API, идентичность «ядро» (кадра модуля в `_start()` нет).
        for provider in providers.PROVIDERS:
            for spec in provider.ACTS(self._kernel):
                self.kernel_register_act_atomic(spec.name, spec.body, spec.categories, spec.arguments, spec.sync,
                                                spec.description, kind=spec.kind, visibility=spec.visibility,
                                                wrapper=spec.wrapper)
        self._clock_act = self._registry.get(act_names.CLOCK_ACT_NAME)
        self._clock_act._measured = False                 # акт времени сам не замеряется — иначе бесконечность
        self._clock = self._clock_act.run
        # Дверь ядра к системным актам: с этого момента у ядра есть время и случайность (арх 041_builtin «sys»).
        get = self._registry.get
        system_acts.bind(self._clock_act, get(act_names.WORK_CLOCK_ACT_NAME), get(act_names.WALL_CLOCK_ACT_NAME),
                         get(act_names.LOCAL_TIME_ACT_NAME),
                         get(act_names.ENTROPY_ACT_NAME), get(act_names.PID_ACT_NAME),
                         get(act_names.PROCESS_ALIVE_ACT_NAME), get(act_names.PROCESS_START_TOKEN_ACT_NAME))

    def _shutdown(self):
        system_acts.unbind()
        for act in self._registry.values():
            act._kill()
        self._registry.clear()
        self._quarantines.clear()
        self._block_tokens.clear()

    # --- служебное ---

    def _tick(self):
        """Тики сторожа честности — актом монотонных часов ядра: внутри замера событий не рождается, ограничение
        актов (скоуп тула) на собственный замер ядра не действует."""
        with silent_acts_scope(), acts_scope.unrestricted_acts_scope():
            return self._clock().value

    def _live_events(self):
        """Менеджер событий, если события актов сейчас возможны, иначе `None`: до старта менеджера событий
        (акты стартуют раньше) подписчиков нет по построению; внутри доставки событий другого акта или замера
        сторожей событий нет (иначе бесконечность)."""
        if in_silent_acts():
            return None
        if not self._events_live:
            if not self._kernel.is_started('events'):
                return None
            self._events = self._kernel.events
            self._events_live = True                      # раз стартовал — навсегда: обратно не бывает
        return self._events

    def _subscribers(self, event):
        events = self._live_events()
        return events is not None and events.has_subscribers(event)

    def _quarantine_for(self, module, private=False):
        """Карантин владельца (один на владельца): телам публичных актов — как есть (талоны привязаны к
        вызывающему); телам приватных — представление владельца (талоны от его имени: вызывающий приватного
        акта по построению он сам, модуль на стеке — инициатор)."""
        found, store = self._quarantines.try_get(module)
        if not found:
            # Талоны — из процессного генератора ядра (засеян актом один раз за жизнь процесса; арх 005).
            store = self._quarantines.get_or_add(module, lambda: QuarantineStore(module, process_random_bytes))
        return store.owner_view() if private else store

    def has_quarantine(self, module):
        return self._quarantines.contains(module)

    def quarantine_for_kernel(self):
        """Карантин ядра — для подсистем ядра, кладущих живые объекты телам своих встроенных актов (арх 040 §5.2:
        «хендлы сегментов и замков тело видит через карантин ядра»). Модулям не выдаётся."""
        return self._quarantine_for(KERNEL_IDENTITY)

    def _visible(self, name, identity):
        """Акт по casefold-имени, если он виден вызывающему; иначе `None` (чужой приватный неотличим от отсутствия)."""
        act = self._registry.get(name)
        if act is None or not act.visible_to(identity):
            return None
        return act

    # --- гейты регистрации (навык §3) ---

    @staticmethod
    def _check_body(name, body, sync, label='тело'):
        if not isinstance(body, types.FunctionType):
            raise ActRegistrationError(f'акт «{name}»: {label} — функция (def / async def), получено '
                                       f'{type(body).__name__}')
        captured = free_variables(body)
        if captured or body.__closure__ is not None:
            raise ActRegistrationError(f'акт «{name}»: {label} с замыканием ({", ".join(captured)}) '
                                       f'— тело акта работает только с аргументами, карантином и внешней средой')
        is_async = inspect.iscoroutinefunction(body)
        if sync == SYNC and is_async:
            raise ActRegistrationError(f'акт «{name}» синхронный, а {label} — async def')
        if sync == ASYNC and not is_async:
            raise ActRegistrationError(f'акт «{name}» асинхронный, а {label} — def: тело асинхронного акта — '
                                       f'async def')

    def _check_passport(self, name, categories, arguments, sync, description, kind, visibility):
        if not isinstance(name, str) or not _NAME.match(name.casefold()):
            raise ActRegistrationError(f'имя акта {name!r} не по канону «домен.объект.операция» (латиница, цифры, '
                                       f'«_», «.», не с цифры, не меньше двух сегментов)')
        if sync not in SYNCS:
            raise ActRegistrationError(f'акт «{name}»: синхронность — одно из {SYNCS}, получено {sync!r}')
        if kind not in KINDS:
            raise ActRegistrationError(f'акт «{name}»: ступень — одно из {KINDS}, получено {kind!r}')
        if visibility not in VISIBILITIES:
            raise ActRegistrationError(f'акт «{name}»: видимость — одно из {VISIBILITIES}, получено {visibility!r}')
        if not isinstance(description, str):
            raise ActRegistrationError(f'акт «{name}»: описание — строка')
        if not isinstance(categories, tuple):
            raise ActRegistrationError(f'акт «{name}»: категории — кортеж строк, получено {type(categories).__name__}')
        for category in categories:
            if not isinstance(category, str) or not _CATEGORY.match(category):
                raise ActRegistrationError(f'акт «{name}»: категория {category!r} — не строка конвенции '
                                           f'(латиница, цифры, «_», «.»)')
            if category not in KNOWN_CATEGORIES and not _SECRET_CATEGORY.match(category):
                self._notify(SEVERITY_WARNING, 'acts.unknown_category',
                             f'акт «{name}»: категория «{category}» вне конвенции концепта 041 — зарегистрирован, '
                             f'но надзор её не знает')
        if not isinstance(arguments, tuple):
            raise ActRegistrationError(f'акт «{name}»: дескриптор аргументов — кортеж ActArgument')
        seen = set()
        for argument in arguments:
            if not isinstance(argument, ActArgument):
                raise ActRegistrationError(f'акт «{name}»: элемент дескриптора — ActArgument, получено '
                                           f'{type(argument).__name__}')
            if not isinstance(argument.name, str) or not argument.name.isidentifier():
                raise ActRegistrationError(f'акт «{name}»: имя аргумента {argument.name!r} — идентификатор')
            if argument.name in seen:
                raise ActRegistrationError(f'акт «{name}»: аргумент «{argument.name}» в дескрипторе дважды')
            seen.add(argument.name)
            if not isinstance(argument.secret, bool):
                raise ActRegistrationError(f'акт «{name}»: секретность аргумента «{argument.name}» — булево')
            if argument.kind not in ARGUMENT_KINDS:
                raise ActRegistrationError(f'акт «{name}»: словесный тип {argument.kind!r} аргумента '
                                           f'«{argument.name}» вне набора {sorted(ARGUMENT_KINDS)}')

    def _check_kind(self, name, kind, sync, wrapper):
        if kind == KIND_ATOMIC:
            if sync != SYNC:
                raise ActRegistrationError(f'акт «{name}»: атомарный акт — только синхронный')
            if wrapper is not None:
                raise ActRegistrationError(f'акт «{name}»: атомарных обёрнутых актов не бывает')
        if kind == KIND_WRAPPED:
            if wrapper is None:
                raise ActRegistrationError(f'акт «{name}»: обёрнутый акт регистрируется с обёрткой (wrapper=)')
            if not callable(wrapper):
                raise ActRegistrationError(f'акт «{name}»: обёртка — вызываемая')
            if sync == SYNC and inspect.iscoroutinefunction(wrapper):
                raise ActRegistrationError(f'акт «{name}» синхронный, а обёртка — async def')
        elif wrapper is not None:
            raise ActRegistrationError(f'акт «{name}»: обёртка только у ступени «wrapped», получена у «{kind}»')

    def _registry_event(self, event, act_name, owner, operation, *, after=False):
        """Производное событие реестра общим контрактом ядра (`kernel/registry.py`) плюс счётчики диагностики:
        «перед» — вето есть отказ операции; «после» (`after=True`) — вето даёт предупреждение."""
        if not self._subscribers(event):
            return None
        self._payloads_built.increment()

        def payload():
            return ActRegistryPayload(act=act_name, owner=owner, operation=operation)
        if after:
            return emit_registry_after(self._events, event, payload, self._notify, 'acts.veto_ignored')
        try:
            return emit_registry_before(self._events, event, payload, ActRegistrationError,
                                        f'{operation} акта «{act_name}»')
        except ActRegistrationError:
            self._vetoes.increment()
            raise

    # --- API реестра (атомарные, через ctx) ---

    @atomic_operation('acts.register')
    def kernel_register_act_atomic(self, name, body, categories, arguments, sync, description, *, kind=KIND_BARE,
                                   visibility=PUBLIC, wrapper=None):
        """Зарегистрировать акт от имени вызывающего (идентичность из контекста); гейты навыка §3."""
        self._check_passport(name, categories, arguments, sync, description, kind, visibility)
        self._check_kind(name, kind, sync, wrapper)
        self._check_body(name, body, sync)
        owner = current_identity()
        key = name.casefold()
        if self._registry.contains(key):
            raise ActRegistrationError(f'имя акта «{name}» занято')       # без раскрытия чужого приватного
        self._registry_event(BEFORE_REGISTER, key, owner, 'регистрация')
        if kind == KIND_WRAPPED:
            act = WrappedExternalAct(self, key, body, wrapper, categories, arguments, sync, description, visibility,
                                     owner)
        else:
            act = ExternalAct(self, key, body, categories, arguments, sync, description, kind, visibility, owner)
        if not self._registry.try_add(key, act):
            raise ActRegistrationError(f'имя акта «{name}» занято')
        self._registry_event(AFTER_REGISTER, key, owner, 'регистрация', after=True)
        return act

    @atomic_operation('acts.get_or_register')
    def kernel_get_or_register_act_atomic(self, name, body, categories, arguments, sync, description, *,
                                          kind=KIND_BARE, visibility=PUBLIC, wrapper=None):
        """Видимый акт с таким именем есть — вернуть его; нет — зарегистрировать."""
        found = self._visible(name.casefold() if isinstance(name, str) else name, current_identity())
        if found is not None:
            return found
        return self.kernel_register_act_atomic(name, body, categories, arguments, sync, description, kind=kind,
                                               visibility=visibility, wrapper=wrapper)

    @atomic_operation('acts.delete')
    def kernel_delete_act_atomic(self, name):
        """Удалить акт — только владелец; затенённый акт ядра затенитель не удаляет, а расстеняет."""
        identity = current_identity()
        key = name.casefold()
        act = self._visible(key, identity)
        if act is None:
            raise ActNotRegisteredError(f'акт «{name}» не зарегистрирован')
        if act.is_shadowed:
            raise ActRegistrationError(f'акт «{name}» затенён модулем «{act.owner}»: затенённый акт ядра '
                                       f'расстеняется (kernel_unshadow_act_atomic), а не удаляется')
        if act.owner != identity:
            raise ActRegistrationError(f'акт «{name}» принадлежит «{act.owner}»: удаляет только владелец')
        self._registry_event(BEFORE_DELETE, key, identity, 'удаление')
        act._kill()
        self._forget_blocks(act)
        self._registry.try_remove(key)
        self._registry_event(AFTER_DELETE, key, identity, 'удаление', after=True)

    @atomic_operation('acts.delete_all_of')
    def kernel_delete_all_acts_of_atomic(self, module):
        """Снять все акты модуля при его выгрузке (зовёт менеджер модулей); вернуть число снятых."""
        identity = identity_of(module)
        removed = self._registry.remove_where(lambda key, act: act.owner == identity and not act.is_shadowed)
        for key, act in removed:
            act._kill()
            self._forget_blocks(act)
            self._notify(SEVERITY_WARNING, 'acts.act_auto_removed', f'акт «{key}» модуля «{module}» снят при выгрузке')
        return len(removed)

    # --- блокировка актов (ТЗ блокировки актов §2–§4; вердикты 19.10) ---

    def _forget_blocks(self, act):
        """Удаляемый акт уносит свои блокировки: жетоны из индекса вон (зарегистрированный заново — не заблокирован)."""
        if act._blocks is None:
            return
        for owner, tokens in act._blocks.snapshot():
            for token in tokens:
                self._block_tokens.try_remove(token)

    @atomic_operation('acts.block')
    def kernel_block_act_atomic(self, name):
        """Заблокировать видимый вызывающему акт (чужой приватный неотличим от отсутствия — вердикт В1); блокируется
        любой, включая акты жизнедеятельности ядра (вердикт В2: блокируют только модули, доверенный код). Держатель —
        вызывающий из контекста; у одного держателя жетонов может быть несколько (разные поводы). Вернуть жетон —
        16 байт из процессного генератора, как талоны карантина. Заблокированный акт отказывает новым вызовам
        (`ActBlockedError`), идущие доигрывают; блокировка висит на акте и переживает затенение."""
        owner = current_identity()
        key = name.casefold() if isinstance(name, str) else name
        act = self._visible(key, owner)
        if act is None:
            raise ActNotRegisteredError(f'акт «{name}» не зарегистрирован')
        while True:
            token = process_random_bytes(BLOCK_TOKEN_BYTES).hex()
            if self._block_tokens.try_add(token, (key, owner)):
                break
        act._add_block(owner, token)
        return token

    @atomic_operation('acts.unblock')
    def kernel_unblock_act_atomic(self, token):
        """Снять свою блокировку по жетону: `True` — снята; чужой, неизвестный или уже снятый жетон — `False`, чужие
        блокировки целы (без раскрытия, существует ли жетон)."""
        found, record = self._block_tokens.try_get(token)
        if not found:
            return False
        key, owner = record
        if owner != current_identity():
            return False
        act = self._registry.get(key)
        self._block_tokens.try_remove(token)
        return act is not None and act._remove_block(owner, token)

    @atomic_operation('acts.get_blockers')
    def kernel_get_act_blockers_atomic(self, name):
        """Имена модулей, держащих видимый вызывающему акт заблокированным (пусто — не заблокирован); жетонов нет."""
        act = self._visible(name.casefold() if isinstance(name, str) else name, current_identity())
        if act is None:
            raise ActNotRegisteredError(f'акт «{name}» не зарегистрирован')
        return act._blockers()

    @atomic_operation('acts.unblock_all_of')
    def kernel_unblock_acts_of_atomic(self, module):
        """Снять все блокировки модуля (страховка выгрузки, зовёт менеджер модулей); вернуть число снятых."""
        owner = identity_of(module)
        count = 0
        for token, (key, who) in self._block_tokens.snapshot():
            if who != owner:
                continue
            self._block_tokens.try_remove(token)
            act = self._registry.get(key)
            if act is not None and act._remove_block(owner, token):
                count += 1
        return count

    @atomic_operation('acts.exists')
    def kernel_act_exists_atomic(self, name):
        return self._visible(name.casefold(), current_identity()) is not None

    @atomic_operation('acts.find')
    def kernel_find_acts_atomic(self, pattern, max_results=1):
        """Видимые акты по шаблону `?`/`*` (сопоставитель либы ядра, без регулярок), по имени, не больше `max_results`."""
        if not isinstance(pattern, str) or not pattern:
            raise ValueError('шаблон поиска актов — непустая строка')
        if not isinstance(max_results, int) or max_results < 1:
            raise ValueError('max_results — целое ≥ 1')
        identity = current_identity()
        pattern = pattern.casefold()
        out = []
        for key, act in self._registry.items():
            if wildcards.matches(pattern, key):
                if act.visible_to(identity):
                    out.append(act)
                    if len(out) >= max_results:
                        break
        return tuple(out)

    @atomic_operation('acts.get')
    def kernel_get_act_atomic(self, name):
        act = self._visible(name.casefold(), current_identity())
        if act is None:
            raise ActNotRegisteredError(f'акт «{name}» не зарегистрирован — не загружен модуль-поставщик?')
        return act

    @atomic_operation('acts.get_all')
    def kernel_get_acts_atomic(self):
        identity = current_identity()
        return tuple(act for key, act in self._registry.items() if act.visible_to(identity))

    # --- затенение (арх 041 §3.1) ---

    @atomic_operation('acts.shadow')
    def kernel_shadow_act_atomic(self, name, body, *, wrapper=None, kind=None):
        """Затенить видимый акт ЯДРА слоем модуля: тело (и обёртка — у ступени «wrapped»). Оригинал — акт ядра
        целиком (его обёртка и тело): подставляется параметром `original` телу и обёртке, объявившим его; 0 или 1
        вызов на вызов акта в сумме (концепт 041 «Затенение актов»)."""
        identity = current_identity()
        key = name.casefold() if isinstance(name, str) else name
        act = self._visible(key, identity)
        if act is None:
            raise ActNotRegisteredError(f'акт «{name}» не зарегистрирован')
        if not act.is_kernel_act:
            raise ActRegistrationError(f'акт «{name}» — акт модуля «{act.owner}»: затенять можно только акты ядра'
                                       + (' (уже затенён)' if act.is_shadowed else ''))
        if identity == KERNEL_IDENTITY:
            raise ActRegistrationError(f'акт «{name}»: ядро само себя не затеняет — затенение делает модуль')
        if kind is None:
            # Ступень слоя затенителя — его собственная (концепт 041: «акт любого типа может затенять акт любого
            # типа»): с обёрткой — обёрнутый; над атомарным — атомарный; иначе — голый. Оригинал целиком живёт под ним.
            new_kind = KIND_WRAPPED if wrapper is not None else (KIND_ATOMIC if act.kind == KIND_ATOMIC else KIND_BARE)
        else:
            new_kind = kind
        if new_kind not in KINDS:
            raise ActRegistrationError(f'акт «{name}»: ступень — одно из {KINDS}, получено {kind!r}')
        if new_kind == KIND_WRAPPED and wrapper is None:
            raise ActRegistrationError(f'акт «{name}»: затенение обёрнутым — с обёрткой')
        if new_kind != KIND_WRAPPED and wrapper is not None:
            raise ActRegistrationError(f'акт «{name}»: обёртка только у ступени «wrapped»')
        self._check_kind(key, new_kind, act.sync, wrapper)
        self._check_body(key, body, act.sync, 'затеняющее тело')
        if new_kind == KIND_ATOMIC and act.kind != KIND_ATOMIC and wants_parameter(body, ORIGINAL_PARAMETER):
            raise ActRegistrationError(f'акт «{name}»: атомарный, затеняющий {act.kind}, оригинал звать не может '
                                       f'(параметр «{ORIGINAL_PARAMETER}» недопустим)')
        self._registry_event(BEFORE_SHADOW, key, identity, 'затенение')
        act._set_shadow(_Shadow(identity, body, wrapper, new_kind))
        self._registry_event(AFTER_SHADOW, key, identity, 'затенение', after=True)
        return act

    @atomic_operation('acts.unshadow')
    def kernel_unshadow_act_atomic(self, name):
        """Снять своё затенение: акт ядра возвращается с исходным телом."""
        identity = current_identity()
        key = name.casefold()
        act = self._registry.get(key)
        if act is None or not act.is_shadowed:
            raise ActNotRegisteredError(f'акт «{name}» не затенён')
        if act.owner != identity:
            raise ActRegistrationError(f'акт «{name}» затенён модулем «{act.owner}»: расстеняет только затенитель')
        self._registry_event(BEFORE_UNSHADOW, key, identity, 'расстенение')
        act._set_shadow(None)
        self._registry_event(AFTER_UNSHADOW, key, identity, 'расстенение', after=True)

    @atomic_operation('acts.unshadow_all_of')
    def kernel_unshadow_all_of_atomic(self, module):
        """Расстенить всё, что затенил модуль (выгрузка); вернуть число."""
        count = 0
        identity = identity_of(module)
        for act in self._registry.values():
            if act.is_shadowed and act.owner == identity:
                act._set_shadow(None)
                count += 1
                self._notify(SEVERITY_INFO, 'acts.unshadowed', f'акт ядра «{act.name}» расстенён: модуль «{module}» выгружен')
        return count

    @atomic_operation('acts.drop_quarantine')
    def kernel_drop_quarantine_atomic(self, module):
        """Удалить карантин модуля после выгрузки (ресурсы закрывает сам модуль в `unload`)."""
        removed, store = self._quarantines.try_remove(identity_of(module))
        if removed:
            self._notify(SEVERITY_INFO, 'acts.quarantine_dropped',
                         f'карантин модуля «{module}» удалён: ключей {store.size()}, талонов {store.talon_count()}')
        return removed

    # --- шаги конвейера, общие для всех актов ---

    def _boundary(self, act, value, direction, caller):
        """Шаги 4 и 7: типы → размеры → клон; нарушение — оповещение, событие протокола, ошибка."""
        try:
            return boundary.pass_boundary(value, self._max_objects, self._max_bytes,
                                          where=f'акт «{act.name}», {"вход" if direction == "input" else "выход"}')
        except ActProtocolError as error:
            self._protocol_errors.increment()
            self._notify(SEVERITY_WARNING, 'acts.protocol_error', str(error))
            if not in_atomic_operation() and self._subscribers(ACT_PROTOCOL_ERROR):
                self._emit(ACT_PROTOCOL_ERROR, lambda: ActProtocolErrorPayload(act=act.name, caller=caller,
                                                                               direction=direction,
                                                                               reason=str(error)), False)
            raise

    def _inner_boundary(self, act, value):
        """Граница между обёрткой и телом: те же правила, без событий (внутренность акта)."""
        return boundary.pass_boundary(value, self._max_objects, self._max_bytes,
                                      where=f'акт «{act.name}», обёртка ↔ тело')

    def _emit(self, event, factory, locked):
        self._payloads_built.increment()
        with silent_acts_scope():
            if locked:
                return self._events.kernel_emit_lazy_atomic(event, factory)
            return self._events.kernel_emit_lazy_non_atomic(event, factory)

    def _veto(self, act, phase, result):
        self._vetoes.increment()
        error = ActVetoedError(act.name, phase, result.vetoes)
        self._notify(SEVERITY_WARNING, 'acts.vetoed', str(error))
        raise error

    def _before(self, events, act, args, hints, caller, locked):
        """Шаг 5: событие «перед» — при нуле подписчиков одна проверка счётчика."""
        event = ATOMIC_ACT_RUN_BEFORE if locked else (ASYNC_ACT_RUN_BEFORE if act.sync == ASYNC else ACT_RUN_BEFORE)
        if not events.has_subscribers(event):
            return args, (), ()

        def factory():
            return ActBeforePayload(act=act.name, kind=act.kind, sync=act.sync, categories=act.categories, hints=hints,
                                    caller=caller, arguments=act.describe_call(boundary.clone(args)))
        result = self._emit(event, factory, locked)
        if result.vetoes:
            self._veto(act, 'перед', result)
        if not result.substitutions:
            return args, (), result.tasks
        substituted = result.payload.arguments
        if not isinstance(substituted, tuple):
            raise ActProtocolError(f'акт «{act.name}»: подмена аргументов — кортеж, получено '
                                   f'{type(substituted).__name__}')
        self._substitutions.increment()
        args = self._boundary(act, act.restore_secrets(substituted, args), 'input', caller)
        return args, tuple(owner for owner, _ in result.substitutions), result.tasks

    def _after(self, events, act, args, value, touched, hints, caller, locked):
        """Шаг 8: событие «после» — вето на результат или подмена результата через границу."""
        event = ATOMIC_ACT_RUN_AFTER if locked else (ASYNC_ACT_RUN_AFTER if act.sync == ASYNC else ACT_RUN_AFTER)
        if not events.has_subscribers(event):
            return value, (), ()

        def factory():
            return ActAfterPayload(act=act.name, kind=act.kind, sync=act.sync, categories=act.categories, hints=hints,
                                   caller=caller, arguments=act.describe_call(boundary.clone(args)),
                                   result=boundary.clone(value), external_touched=touched)
        result = self._emit(event, factory, locked)
        if result.vetoes:
            self._veto(act, 'после', result)
        if not result.substitutions:
            return value, (), result.tasks
        self._substitutions.increment()
        value = self._boundary(act, result.payload.result, 'output', caller)
        return value, tuple(owner for owner, _ in result.substitutions), result.tasks

    def _cancelled(self, act, hints, caller):
        """Отмена асинхронного акта перехвачена: пара событий отмены (без вето)."""
        for event in (ASYNC_ACT_CANCEL_BEFORE, ASYNC_ACT_CANCEL_AFTER):
            if self._subscribers(event):
                self._emit(event, lambda: ActCancelPayload(act=act.name, categories=act.categories, hints=hints,
                                                           caller=caller), False)

    def debug_snapshot(self):
        snapshot = super().debug_snapshot()
        snapshot.update({'acts': self._registry.size(), 'quarantines': self._quarantines.size(),
                         'shadowed': sum(1 for act in self._registry.values() if act.is_shadowed),
                         'blocked': sum(1 for act in self._registry.values() if act.is_blocked),
                         'block_tokens': self._block_tokens.size(),
                         'calls': self._calls.get(), 'vetoes': self._vetoes.get(),
                         'protocol_errors': self._protocol_errors.get(), 'payloads_built': self._payloads_built.get(),
                         'substitutions': self._substitutions.get(), 'guard': self._guard.debug_snapshot()})
        return snapshot
