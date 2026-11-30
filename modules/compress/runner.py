# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Исполнитель политики сжатия над набором сообщений (концепт «Механика работы», «Фаза», «Действие сжатия»; арх
справки §5).

Работает над своей рабочей копией набора — живые сообщения и снимки не мутирует. Итог — раскладка: сообщения, которые
остались как были; сообщения с новыми чанками; новые сообщения (результаты слияния) — по порядку. Как её применить,
решает вызывающий: вне ленты — новыми сообщениями, в ленте — заменой куска (этап С3).

Порядок исполнения — дословно концепт: перед каждым действием проверка целей (достигнуты — выход из всей процедуры);
после итерации фазы — флаги «результат пачки» снимаются, пустые сообщения удаляются, бесполезность считается по
метрикам «стала ли хоть одна строго меньше». Несжимаемые (`compress.disable` активен — `Meta.is_in_scope` ядра: число
> 0, `true` руками или живая запись скоупа) машина не трогает: они стоят на своих местах, их чанки в метрики не входят. Результат слияния встаёт на место первого сообщения пачки.
# CANON-QUESTION: место результата слияния канон не называет; выбрано «на месте первого слитого» — так незатронутое
# сообщение (слот тула) остаётся после дайджеста, в который ушёл его вызов.

Отсутствующее утверждение, анализатор или обработчик — инструкция `on_missing` (действие → фаза → политика) и запись
в отчёт с WARNING `compress.missing_entity`; сбой эффектора на одном чанке — WARNING `compress.effector_failed` и чанк
как был (анализатор — неизмеримое значение, верхний край диапазона): один битый чанк не ломает сжатие всей ленты."""
import dataclasses
import decimal
import itertools

from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.modules import FUNCTION_NON_ATOMIC
from kernel.multimodal.effectors import accepts_input
from kernel.multimodal.errors import EffectorExecutionError, EffectorNotRegisteredError, StructureError
from kernel.notifications import SEVERITY_INFO, SEVERITY_WARNING
from kernel.render import TextRenderOptions
from modules.compress import aggregators, originals
from modules.compress import policy as model
from modules.compress import report as reports
from modules.compress import state
from modules.compress.window import context_window

DISABLE_KEY = 'compress.disable'
MISSING = 'compress.missing_entity'
EFFECTOR_FAILED = 'compress.effector_failed'
_TEMPLATE_OPTIONS = TextRenderOptions(substitute_globals=True, substitute_variants=True, missing_policy='empty')
#: Строковые параметры эффектора с `{{…}}` рендерятся данными чанка (арх §8: правила политики видят
#: `{{chunk.meta.*}}` — так промпт ответа тула доходит до LLM); фигурные скобки текста промпта не трогаются.
_PARAMETER_OPTIONS = TextRenderOptions(substitute_globals=False, substitute_variants=False, missing_policy='empty')
TEMPLATE_MARK = '{{'
RESULT_BUDGET_PATH = 'compression.targets.'
CONTEXT_OVERFLOW = 'context_window'
#: Имя двери ядра «токены чанка» в отчёте и оповещениях — когда цель или триплет мерит `tokens: true`.
TOKENS_DOOR = 'kernel_get_chunk_tokens_non_atomic'
_EFFECTOR_ERRORS = (EffectorExecutionError, StructureError)
MAX_ATTACHMENT_CAPTION = 600
#: Кто говорит в сообщении слияния (ТЗ «Порядок 04.11» §6): метку даёт инференс — публичной функцией по процедуре 060;
#: правило подписи — одно, у инференса. Нет инференса или функции — куски без меток и INFO, раз на прогон.
INFERENCE = 'inference'
FLAT_CHUNKS = 'inference_flat_chunks'
NO_LABELS = 'compress.no_speaker_labels'


class _Skip(Exception):
    """Сигнал пайплайна: `skip_action` / `skip_phase` нештатной ситуации."""

    def __init__(self, level):
        super().__init__(level)
        self.level = level


class PolicyFailed(Exception):
    """Нештатная ситуация с инструкцией `fail_policy`: сжатие завершено с ошибкой, результата нет."""


@dataclasses.dataclass
class Entry:
    """Элемент раскладки результата: `origin` — исходное сообщение (живое или снимок) либо `None` у нового;
    `chunks` — текущие чанки; `changed` — чанки отличаются от исходных; `excluded` — несжимаемое."""
    origin: object
    chunks: list
    author: object = None
    excluded: bool = False
    appending: bool = False
    changed: bool = False
    has_meta: bool = False

    @property
    def is_new(self):
        return self.origin is None


@dataclasses.dataclass
class RunResult:
    entries: tuple
    report: reports.CompressionReport


def _origin_chunks(message):
    chunks = message.chunks_non_atomic() if hasattr(message, 'chunks_non_atomic') else message.chunks
    for chunk in chunks:
        if not isinstance(chunk, (TextChunk, BinaryChunk)):
            raise TypeError(f'сообщение {message.id.value}: чанк {type(chunk).__name__} — снимок облегчённый? '
                            f'сжатию нужны настоящие чанки')
    return list(chunks)


def _has_meta(message):
    """Есть ли у сообщения видимая мета: у живого — двери меты, у снимка — его пары."""
    return bool(message.meta.keys() if hasattr(message.meta, 'keys') else message.meta)


def is_disabled(message):
    """Несжимаемо ли живое сообщение: `compress.disable` активен по правилу ядра (счётчик держателей > 0, `true`
    руками, живая запись скоупа — `Meta.is_in_scope`)."""
    return message.meta.is_in_scope(AREA_GLOBAL, DISABLE_KEY)


def _size(chunk):
    return len(chunk.text) if isinstance(chunk, TextChunk) else chunk.size


def _empty(entry):
    return not entry.chunks or all(_size(chunk) == 0 for chunk in entry.chunks)


class CompressionRun:
    """Один прогон эффективной политики над набором сообщений. `context_meta` — мета контекста вызова (что хотели
    узнать): шаблоны видят её как `{{chunk.meta.*}}` поверх меты чанка; `model_selector` — модель LLM-действий на
    этот вызов поверх политики (TODO арх §18 v26.36); `target_activity_id` — чью ленту жмут: LLM-действиям он уходит
    параметром, по нему `same_as_target` берёт модель этого агента (арх inference_effectors §9, v26.142)."""

    def __init__(self, ctx, policy, messages, *, excluded=None, context_meta=None, model_selector=None,
                 target_activity_id=None, track_originals=False):
        """`messages` — живые или свободные сообщения либо снимки ленты; у снимков несжимаемые называет вызывающий
        (`excluded` — id, решённые по живым сообщениям): у снимка нет двери меты, правило ядра на нём не спросить."""
        self._ctx = ctx
        self._policy = policy
        self._context_meta = dict(context_meta or {})
        self._model_selector = model_selector
        self._target_activity_id = target_activity_id
        self._track_originals = track_originals
        self._flat = None                   # публичная функция инференса «куски с меткой»: есть ли — раз на прогон
        self._limits = None                 # числа целей фиксируются по исходному состоянию прогона
        self._entries = []
        for message in messages:
            protected = message.id in excluded if excluded is not None else is_disabled(message)
            self._entries.append(Entry(origin=message, chunks=_origin_chunks(message), author=message.author,
                                       excluded=protected, has_meta=_has_meta(message)))
        self._trees = {}
        self._measures = {}
        self._checks = {}
        #: Чанки, которые текущее действие не трогает (`except_latest_by`): id последних в своих группах.
        self._spared = frozenset()
        self.report = reports.CompressionReport(policy=policy.name, composition=policy.composition,
                                                messages_in=len(self._entries),
                                                excluded=sum(entry.excluded for entry in self._entries))

    # --- исполнение ---

    async def run_async(self):
        watch = self._ctx.kernel_create_stopwatch_atomic(None)
        try:
            initial = await self._target_values_async()
            self._limits = self._target_limits(initial)
            self.report.metrics_before = self._metrics(initial)
            outcome = await self._phases_async(initial)
        except PolicyFailed as error:
            self.report.outcome, self.report.reason = reports.FAILED, str(error)
        else:
            self.report.outcome = outcome
        self.report.metrics_after = (self._metrics(await self._target_values_async()) if self.report.success
                                     else self.report.metrics_before)
        self.report.duration = watch.elapsed
        self.report.messages_out = len(self._entries)
        return RunResult(tuple(self._entries), self.report)

    async def _phases_async(self, initial):
        if self._reached(initial):
            return reports.DONE
        for index, phase in enumerate(self._policy.phases):
            stat = reports.PhaseStat(name=str(phase.meta.get('name', index + 1)))
            self.report.phases.append(stat)
            try:
                if await self._phase_async(phase, stat):
                    return reports.DONE
            except _Skip as skip:
                stat.outcome = 'skipped'
                if skip.level != model.SKIP_PHASE:
                    raise
        self.report.reason = 'фазы кончились, цели не достигнуты'
        return reports.PHASES_EXHAUSTED

    async def _phase_async(self, phase, stat):
        """Фаза: до `max_iterations` повторений набора действий; `True` — цели достигнуты (выход из всей процедуры)."""
        for iteration in range(phase.max_iterations):
            before = await self._values_async()
            stat.iterations += 1
            for action in phase.actions:
                if iteration and action.once_per_phase:
                    continue
                if await self._reached_async():
                    stat.outcome = reports.DONE
                    return True
                try:
                    await self._action_async(phase, action)
                except _Skip as skip:
                    if skip.level == model.SKIP_PHASE:
                        raise
            self._end_iteration()
            if await self._reached_async():
                stat.outcome = reports.DONE
                return True
            after = await self._values_async()
            if any(now < was for now, was in zip(after, before)):
                stat.useless = 0
            else:
                stat.useless += 1
                if stat.useless >= phase.max_useless_iterations:
                    stat.outcome = 'failed'
                    return False
        stat.outcome = 'exhausted'
        return False

    def _end_iteration(self):
        for entry in self._entries:
            entry.appending = False
        self._entries = [entry for entry in self._entries if entry.excluded or not _empty(entry)]

    # --- действие ---

    async def _action_async(self, phase, action):
        behavior = self._policy.missing_for(phase, action)
        where = self._where(phase, action)
        tree = self._tree(action.chunk_assertion, behavior, where)
        processor_missing = action.kind != model.DELETE and not self._ctx.kernel_effector_exists_atomic(action.effector)
        if processor_missing:
            self._missing('processor', action.effector, where, behavior.processor)
            if behavior.processor in (model.SKIP_ACTION, model.SKIP_PHASE):
                raise _Skip(behavior.processor)
            if behavior.processor == model.FAIL_POLICY:
                raise PolicyFailed(f'нет обработчика {action.effector} ({where})')
        self._spared = await self._spared_async(action, behavior, tree, where)
        visited = set()
        while True:
            batch = await self._batch_async(action, behavior, tree, where, visited)
            if not batch:
                return
            visited.update(id(entry) for entry in batch)
            if processor_missing:
                await self._orphans_async(batch, tree, behavior, where)
            elif action.kind == model.REPLACE_EACH:
                await self._replace_each_async(batch, action, tree, where)
            elif action.kind == model.MERGE_TO_ONE:
                await self._merge_async(batch, action, tree, where)
            else:
                await self._delete_async(batch, action, tree)
            self._drop_emptied(batch)

    async def _spared_async(self, action, behavior, tree, where):
        """Вторая ступень отбора (`except_latest_by`): из отобранных утверждением чанков всего набора — в каждой группе
        (ключ — анализатор действия) последний по положению; их действие не трогает. Считается один раз на действие,
        до пачек: «последний в группе» — свойство всего набора, а не пачки. Нет анализатора — инструкция (`assume_zero`:
        одна группа на всех — нетронутым остаётся последний в наборе); сбой на чанке — чанк сам себе группа (не тронут):
        ошибиться можно только в сторону «сжато меньше»."""
        source = action.except_latest_by
        if source is None:
            return frozenset()
        latest = {}
        for entry in self._entries:
            if not self._eligible(entry):
                continue
            for chunk in entry.chunks:
                if await self._check_async(tree, chunk, behavior):
                    latest[await self._group_key_async(source, chunk, behavior, where)] = id(chunk)
        return frozenset(latest.values())

    async def _group_key_async(self, source, chunk, behavior, where):
        analyzer = source.analyzer
        if not self._ctx.kernel_effector_exists_atomic(analyzer):
            return ('value', self._absent(analyzer, behavior, where))
        try:
            answer = await self._ctx.kernel_get_effector_atomic(analyzer).invoke_async(chunk, dict(source.parameters))
        except EffectorNotRegisteredError:
            return ('value', 0)
        except _EFFECTOR_ERRORS as error:
            self._effector_failed(analyzer, where, error)
            return ('alone', id(chunk))
        value = answer['value'] if isinstance(answer, dict) and 'value' in answer else None
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            self._effector_failed(analyzer, where, StructureError(
                f'анализатор {analyzer} вернул не ключ группы (строку или целое): {value!r}'))
            return ('alone', id(chunk))
        return ('value', value)

    def _eligible(self, entry):
        return not entry.excluded and not entry.appending

    async def _batch_async(self, action, behavior, tree, where, visited):
        """Жадный отбор очередной пачки по триплетам из ещё не охваченных сообщений, по порядку: кандидат добавляется,
        пока ни один триплет не сказал «переполнено». Пачка не бывает пустой при наличии сообщений: сообщение,
        переполняющее пачку в одиночку, идёт одно — иначе действие не продвинулось бы."""
        limits = [(limit, self._tree(limit.overflow_assertion, behavior, where), None) for limit in action.batch_limits]
        batch = []
        for entry in list(self._entries):
            if not self._eligible(entry) or id(entry) in visited:
                continue
            chunks = [chunk for chunk in entry.chunks if await self._matches_async(tree, chunk, behavior)]
            grown = []
            overflow = False
            for limit, overflow_tree, accumulated in limits:
                for chunk in chunks:
                    value = await self._measure_async(limit, chunk, behavior, where)
                    accumulated = limit.aggregator.fold(accumulated, value)
                grown.append((limit, overflow_tree, accumulated))
                total = limit.aggregator.result(accumulated)
                if await self._check_async(overflow_tree, total, behavior):
                    overflow = True
            if overflow and batch:
                break
            batch.append(entry)
            limits = grown
            if overflow:
                break
        return batch

    async def _matching(self, entry, tree):
        return [chunk for chunk in entry.chunks if await self._matches_async(tree, chunk, None)]

    async def _replace_each_async(self, batch, action, tree, where):
        for entry in batch:
            out = []
            for chunk in entry.chunks:
                if not await self._matches_async(tree, chunk, None):
                    out.append(chunk)
                    continue
                result = await self._process_async(action, chunk, where)
                if result is None:
                    out.append(chunk)
                    continue
                source = self._attachment_source(entry, chunk)
                carried_caption = originals.attachment_value(chunk, originals.CAPTION)
                items = result if isinstance(result, (list, tuple)) else (result,)
                for item in items:
                    caption = carried_caption
                    if action.attachment_caption_template is not None and isinstance(item, BinaryChunk):
                        caption = (await self._render_async(action.attachment_caption_template, chunk,
                                                            result=item)).strip()[:MAX_ATTACHMENT_CAPTION]
                    out.append(self._mark_result(action, item, source, {id(chunk)}, caption))
                if action.per_chunk_caption_template is not None:
                    out.append(TextChunk(await self._render_async(action.per_chunk_caption_template, chunk)))
                entry.changed = True
            entry.chunks = out

    async def _merge_async(self, batch, action, tree, where):
        # Пары «исходные куски сообщения → куски для эффектора» (слова владельца 04.11): эффектору — расширенные (с
        # меткой говорящего от инференса), в учёт съеденного — исходные: куска-метки в ленте нет.
        effector = self._ctx.kernel_get_effector_atomic(action.effector)
        accepts_text = effector is not None and accepts_input(effector, 'text/plain', is_text=True)
        sources = []
        for entry in batch:
            matching = await self._matching(entry, tree)
            shown = self._expanded(entry, matching) if accepts_text else matching
            if accepts_text and action.input_caption_template is not None and matching:
                shown = shown[:-len(matching)]
                for chunk in matching:
                    caption = (await self._render_async(action.input_caption_template, chunk)).strip()
                    if caption:
                        shown.append(TextChunk(caption))
                    shown.append(chunk)
            sources.append((entry, matching, shown))
        budgets = await self._result_budgets_async(action, sources)
        try:
            await self._merge_batch_async(sources, action, where, budgets,
                                          split_on_overflow=action.on_context_overflow == model.SPLIT_ONCE)
        except EffectorExecutionError as error:
            if getattr(error, 'reason', None) != CONTEXT_OVERFLOW:
                raise
            await self._split_merge_async(sources, action, where, budgets)

    async def _split_merge_async(self, sources, action, where, budgets):
        """Один раздел по границе сообщений; оценка определяет только место раздела и доли бюджета."""
        if any(budget < 2 for budget in budgets.values()):
            return
        counts = [sum(max(1, self._ctx.kernel_get_chunk_tokens_non_atomic(chunk)) for chunk in matching)
                  for _entry, matching, _shown in sources]
        total = sum(counts)
        boundaries = ((index, prefix) for index, prefix in enumerate(itertools.accumulate(counts), 1)
                      if 0 < prefix < total)
        boundary = min(boundaries, key=lambda item: abs(total - 2 * item[1]), default=None)
        if boundary is None:
            return
        index, prefix = boundary
        left = {key: max(1, min(value - 1, value * prefix // total)) for key, value in budgets.items()}
        right = {key: value - left[key] for key, value in budgets.items()}
        await self._merge_batch_async(sources[:index], action, where, left)
        await self._merge_batch_async(sources[index:], action, where, right)

    async def _merge_batch_async(self, sources, action, where, budgets, *, split_on_overflow=False):
        taken = [chunk for _entry, matching, _shown in sources for chunk in matching]
        if not taken:
            return
        shown = [chunk for _entry, _matching, expanded in sources for chunk in expanded]
        result = await self._process_async(action, shown, where, budgets=budgets, split_on_overflow=split_on_overflow)
        if result is None:
            return
        absorbed = {id(chunk) for chunk in taken}
        for entry, _matching, _shown in sources:
            out = []
            for chunk in entry.chunks:
                if id(chunk) in absorbed:
                    entry.changed = True
                    if action.placeholder_template is not None:
                        out.append(TextChunk(await self._render_async(action.placeholder_template, chunk)))
                else:
                    out.append(chunk)
            entry.chunks = out
        source = originals.common_attachment(self._attachment_source(entry, chunk)
                                             for entry, matching, _shown in sources for chunk in matching)
        caption = originals.attachment_value(taken[0], originals.CAPTION) if len(taken) == 1 else None
        items = result if isinstance(result, (list, tuple)) else (result,)
        chunks = [self._mark_result(action, item, source, absorbed, caption) for item in items]
        if action.result_caption_template is not None:
            names = ', '.join(chunk.visible_name for chunk in taken)
            chunks.append(TextChunk(await self._render_async(action.result_caption_template, chunks[0], names=names)))
        made = Entry(origin=None, chunks=chunks, appending=True, changed=True)
        self._entries.insert(self._entries.index(sources[0][0]), made)

    async def _delete_async(self, batch, action, tree):
        for entry in batch:
            out = []
            for chunk in entry.chunks:
                if await self._matches_async(tree, chunk, None):
                    entry.changed = True
                    if action.placeholder_template is not None:
                        out.append(TextChunk(await self._render_async(action.placeholder_template, chunk)))
                else:
                    out.append(chunk)
            if not out and entry.changed and action.keep_if_meta and entry.has_meta:
                out = [TextChunk(await self._render_async(action.keep_if_meta_template, None))]
            entry.chunks = out

    async def _orphans_async(self, batch, tree, behavior, where):
        """Обработчика нет, инструкция — заглушка или удаление: чанки, к которым его собирались применить."""
        for entry in batch:
            out = []
            for chunk in entry.chunks:
                if not await self._matches_async(tree, chunk, None):
                    out.append(chunk)
                    continue
                entry.changed = True
                if behavior.processor == model.REPLACE_WITH_STUB:
                    out.append(TextChunk(await self._render_async(behavior.stub_template, chunk)))
            entry.chunks = out

    def _expanded(self, entry, matching):
        """Куски сообщения слияния для эффектора: метка говорящего (кусок от инференса — `inference_flat_chunks`,
        впереди) и подходящие куски. Новое сообщение прошлого слияния, сжатие без цели («в вакууме»: ответ тула,
        публичная функция) и нет подходящих — без метки."""
        if not matching or entry.origin is None or self._target_activity_id is None:
            return list(matching)
        if not self._flat_available():
            return list(matching)
        flat = self._ctx.kernel_call_module_function_non_atomic(INFERENCE, FLAT_CHUNKS, entry.origin,
                                                                self._target_activity_id)
        labels = list(flat[:len(flat) - len(_origin_chunks(entry.origin))])
        return labels + list(matching)

    def _flat_available(self):
        """Есть ли у инференса функция «куски с меткой» (процедура 060: модуль есть, функция есть, класс тот); нет —
        INFO один раз на прогон."""
        if self._flat is None:
            self._flat = self._ctx.kernel_module_exists_atomic(INFERENCE) and any(
                info.name == FLAT_CHUNKS and info.function_class == FUNCTION_NON_ATOMIC
                for info in self._ctx.kernel_get_module_public_functions_atomic(INFERENCE))
            if not self._flat:
                self._ctx.kernel_notify_atomic(SEVERITY_INFO, NO_LABELS, {
                    'text': f'нет функции {INFERENCE}.{FLAT_CHUNKS}: компактору слияния — куски без меток говорящего',
                    'policy': self._policy.name})
        return self._flat

    def _drop_emptied(self, batch):
        """Опустевшие сообщения пачки удаляются сразу (концепт, действие п.4); новые — нет: они результат."""
        doomed = {id(entry) for entry in batch if not entry.chunks}
        if doomed:
            self._entries = [entry for entry in self._entries if id(entry) not in doomed]

    def _attachment_source(self, entry, chunk):
        if not self._track_originals:
            return None
        return originals.attachment_source(chunk, entry.origin, self._policy.preserve_binary_originals)

    def _mark_result(self, action, chunk, source, inputs, caption):
        if id(chunk) not in inputs:
            marks = []
            for key, value in ((originals.ATTACHMENT, source),
                               (originals.CAPTION, (caption or None) if isinstance(chunk, BinaryChunk) else None)):
                if key == originals.ATTACHMENT and not self._track_originals:
                    continue
                own = originals.attachment_value(chunk, key)
                if value != own and (own is not None or value and not chunk.meta.has(AREA_SEMILOCAL, key)):
                    marks.append((key, value))
            if marks:
                chunk = self._ctx.kernel_copy_chunk_atomic(chunk)
                for key, value in marks:
                    if value is not None:
                        chunk.meta.set(AREA_SEMILOCAL, key, value)
                    else:
                        chunk.meta.delete(AREA_SEMILOCAL, key)
        for key, value in action.result_meta_pairs.items():
            chunk.meta.set(AREA_GLOBAL, key, value)
        return chunk

    # --- эффекторы, утверждения, шаблоны ---

    async def _parameters_async(self, action, chunk, budgets):
        parameters = {}
        data = None
        for key, value in action.parameters.items():
            if isinstance(value, str) and TEMPLATE_MARK in value:
                if data is None:
                    data = {'chunk': self._chunk_data(chunk, None)}
                    if budgets:
                        data['compression'] = {
                            'targets': {index: {'result_budget': budget} for index, budget in budgets.items()}}
                value = await self._ctx.kernel_render_text_async(value, data, _PARAMETER_OPTIONS)
            parameters[key] = value
        selector = self._model_selector if self._model_selector is not None else action.model_selector
        if action.model_selector is not None and selector is not None:
            parameters['model_selector'] = selector
            if self._target_activity_id is not None:
                parameters['target_activity_id'] = self._target_activity_id.value
        return parameters

    async def _process_async(self, action, chunks, where, *, budgets=None, split_on_overflow=False):
        """Обработчик над чанком (замена) или набором (слияние); сбой — `None` (чанки остаются как были)."""
        try:
            first = chunks[0] if isinstance(chunks, (list, tuple)) else chunks
            effector = self._ctx.kernel_get_effector_atomic(action.effector)
            if effector is None:
                raise EffectorNotRegisteredError(action.effector)
            return await effector.invoke_async(chunks, await self._parameters_async(action, first, budgets))
        except EffectorNotRegisteredError:
            self._missing('processor', action.effector, where, 'снят посреди прогона — чанки как были')
            return None
        except _EFFECTOR_ERRORS as error:
            self._effector_failed(action.effector, where, error)
            if split_on_overflow and isinstance(error, EffectorExecutionError) \
                    and getattr(error, 'reason', None) == CONTEXT_OVERFLOW:
                raise
            return None

    async def _measure_async(self, source, chunk, behavior, where):
        """Значение метрики на чанке (с кешем: чанк неизменяем) по цели или триплету `source`: анализатором либо
        дверью ядра «токены чанка» (`tokens`, наравне с анализатором — решение архитектора 28.10). Нет анализатора
        (у двери — «не посчитать»: у типа нет анализатора токенов) — по инструкции; сбой — неизмеримое (верхний край
        диапазона у обобщения)."""
        analyzer, parameters = source.analyzer, source.parameters
        key = (TOKENS_DOOR if source.tokens else analyzer, repr(sorted(parameters.items())) if parameters else '',
               id(chunk))
        cached = self._measures.get(key)
        if cached is not None and cached[0] is chunk:
            return cached[1]
        if source.tokens:
            value = self._ctx.kernel_get_chunk_tokens_non_atomic(chunk)
            if value < 0:
                value = self._absent(TOKENS_DOOR, behavior, where)
        elif not self._ctx.kernel_effector_exists_atomic(analyzer):
            value = self._absent(analyzer, behavior, where)
        else:
            try:
                answer = await self._ctx.kernel_get_effector_atomic(analyzer).invoke_async(chunk, dict(parameters))
                value = answer['value'] if isinstance(answer, dict) and 'value' in answer else None
                if not isinstance(value, (int, float, decimal.Decimal)):
                    raise StructureError(f'анализатор {analyzer} вернул не число: {value!r}')
            except EffectorNotRegisteredError:
                value = 0
            except _EFFECTOR_ERRORS as error:
                self._effector_failed(analyzer, where, error)
                value = float('nan')
        self._measures[key] = (chunk, value)
        return value

    def _absent(self, analyzer, behavior, where):
        """Мерить нечем — инструкция нештатной ситуации для анализатора: значение (`assume_zero` — 0) либо сигнал."""
        self._missing('analyzer', analyzer, where, behavior.analyzer)
        if behavior.analyzer in (model.SKIP_ACTION, model.SKIP_PHASE) and where != 'targets':
            raise _Skip(behavior.analyzer)
        if behavior.analyzer == model.FAIL_POLICY:
            raise PolicyFailed(f'нет анализатора {analyzer} ({where})')
        return 0

    def _tree(self, source, behavior, where):
        """Дерево утверждения на прогон (из структуры политики). Нет утверждения — инструкция нештатной ситуации:
        `assume_*` — константа, `error_assertion` — дерево с заглушкой ядра (провал с причиной), `skip_*` / `fail_policy`
        — сигнал пайплайну. Возврат — дерево либо `True` / `False`."""
        spec = {'assert': source} if isinstance(source, str) else source
        key = repr(spec)
        tree = self._trees.get(key)
        if tree is None:
            tree = self._ctx.kernel_parse_assertion_tree_non_atomic(spec, 'structure')
            self._trees[key] = tree
        if not tree.issues:
            return tree
        names = ', '.join(sorted({issue.name or issue.message for issue in tree.issues}))
        outcome = behavior.assertion
        self._missing('assertion', names, where, outcome)
        if outcome in (model.SKIP_ACTION, model.SKIP_PHASE) and where != 'targets':
            raise _Skip(outcome)
        if outcome == model.FAIL_POLICY:
            raise PolicyFailed(f'нет утверждения {names} ({where})')
        if outcome == model.ASSUME_TRUE:
            return True
        if outcome == model.ERROR_ASSERTION:
            return tree
        return False

    async def _matches_async(self, tree, chunk, behavior):
        if id(chunk) in self._spared:
            return False
        return await self._check_async(tree, chunk, behavior)

    async def _check_async(self, tree, data, behavior):
        if isinstance(tree, bool):
            return tree
        if isinstance(data, (TextChunk, BinaryChunk)):
            key = (id(tree), id(data))
            cached = self._checks.get(key)
            if cached is not None and cached[0] is data:
                return cached[1]
            verdict = await self._ctx.kernel_check_assertion_tree_async(tree, data) is True
            self._checks[key] = (data, verdict)
            return verdict
        return await self._ctx.kernel_check_assertion_tree_async(tree, data) is True

    async def _render_async(self, template, chunk, *, names=None, result=None):
        data = {'chunk': self._chunk_data(chunk, names)}
        options = _TEMPLATE_OPTIONS
        if result is not None:
            data['chunk']['attachment_caption'] = originals.attachment_value(chunk, originals.CAPTION) or ''
            data['result'] = self._chunk_data(result, None, context_meta={})
            known = {f'result.meta.{key}': value for key, value in data['result']['meta'].items()}
            options = dataclasses.replace(options, known_values=known)
        return await self._ctx.kernel_render_text_async(template, data, options)

    def _chunk_data(self, chunk, names, *, context_meta=None):
        meta = dict(self._context_meta if context_meta is None else context_meta)
        if chunk is None:
            return {'id': '', 'type_help': '', 'type': '', 'meta': meta, 'names': names or ''}
        meta.update((key.name, value) for key, value in chunk.meta.pairs())
        return {'id': chunk.id.value, 'type_help': chunk.type_hint or '',
                'type': 'text' if isinstance(chunk, TextChunk) else 'binary', 'meta': meta, 'names': names or ''}

    # --- метрики ---

    async def _target_value_async(self, target, chunks):
        behavior = self._policy.on_missing
        tree = self._tree(target.chunk_assertion, behavior, 'targets')
        accumulated = None
        for chunk in chunks:
            if await self._check_async(tree, chunk, behavior):
                value = await self._measure_async(target, chunk, behavior, 'targets')
                accumulated = target.aggregator.fold(accumulated, value)
        return target.aggregator.result(accumulated)

    async def _target_values_async(self):
        return [await self._target_value_async(target, (chunk for entry in self._entries if not entry.excluded
                                                       for chunk in entry.chunks))
                for target in self._policy.targets]

    async def _result_budgets_async(self, action, sources):
        if not any(isinstance(value, str) and RESULT_BUDGET_PATH in value for value in action.parameters.values()):
            return {}
        absorbed = {(id(entry), id(chunk)) for entry, matching, _shown in sources for chunk in matching}
        retained = [chunk for entry in self._entries if not entry.excluded for chunk in entry.chunks
                    if (id(entry), id(chunk)) not in absorbed]
        budgets = {}
        for index, (target, limit) in enumerate(zip(self._policy.targets, self._limits)):
            if isinstance(target.target_value, model.InputTokensShare):
                remaining = limit - await self._target_value_async(target, retained)
                budgets[str(index)] = remaining if remaining > 0 else limit
        return budgets

    async def _values_async(self):
        return await self._target_values_async()

    async def _reached_async(self):
        return self._reached(await self._target_values_async())

    def _reached(self, values):
        return all(value <= limit for value, limit in zip(values, self._limits))

    def _metrics(self, values):
        return tuple((str(target.meta.get('name', index + 1)), value, limit)
                     for index, (value, target, limit) in enumerate(zip(values, self._policy.targets, self._limits)))

    def _target_limits(self, initial):
        """Зафиксировать абсолютные цели по окну и исходным метрикам."""
        window = None
        limits = []
        for target, value in zip(self._policy.targets, initial):
            specification = target.target_value
            if isinstance(specification, model.ContextShare):
                if window is None:
                    window = context_window(self._ctx, self._target_activity_id)[0]
                limit = aggregators.coerce(window * specification.share, target.aggregator.type)
            elif isinstance(specification, model.InputTokensShare):
                limit = min(specification.max_tokens, max(specification.min_tokens, int(value * specification.share)))
                limit = aggregators.coerce(limit, target.aggregator.type)
            else:
                limit = specification
            limits.append(limit)
        return tuple(limits)

    # --- отчёт ---

    def _where(self, phase, action):
        phase_name = phase.meta.get('name', self._policy.phases.index(phase) + 1)
        action_name = action.meta.get('name', phase.actions.index(action) + 1)
        source = f' [{action.source}]' if action.source else ''
        return f'фаза {phase_name}, действие {action_name}{source}'

    def _missing(self, what, name, where, outcome):
        entry = (what, name, where, outcome)
        if entry in self.report.missing:
            return
        self.report.missing.append(entry)
        self._ctx.kernel_notify_atomic(SEVERITY_WARNING, MISSING, {
            'text': f'сжатие ({self._policy.name}): отсутствует {what} «{name}» — {where}; поступаю так: {outcome}',
            'what': what, 'name': name, 'where': where, 'outcome': outcome})

    def _effector_failed(self, name, where, error):
        entry = (name, where, str(error))
        if any(item[0] == name and item[1] == where for item in self.report.effector_errors):
            self.report.effector_errors.append(entry)
            return
        self.report.effector_errors.append(entry)
        self._ctx.kernel_notify_atomic(SEVERITY_WARNING, EFFECTOR_FAILED, {
            'text': f'сжатие ({self._policy.name}): эффектор {name} упал — {where}: {error}; чанк оставлен как был',
            'effector': name, 'where': where})
