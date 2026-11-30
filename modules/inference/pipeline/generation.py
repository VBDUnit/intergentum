# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Задача генерации (арх §6.2, канон v26.55; ТЗ 2.2 §2.5): по кругу, пока гейт взводил перепроверку, — выбор
провайдера → снимок ленты → сборка (хвост-ассистент — генерации нет) → источник порций (`pipeline/sources.py`: тройка актов или
внутренний генератор семейства без внешнего мира) → запись ответа → М-5.

Задача — вне замка ядра; мутации ленты — одиночные атомарные операции. Одна задача на агента (замок `state.LOCKS`):
конец круга снимает замок либо, если гейт взвёл перепроверку, переоценивает ленту заново по актуальному состоянию.
Удаление агента отменяет задачу (обработчик «перед удалением»): поток закрывается `abort`, в мёртвую ленту не пишем.
Ответ внешнего мира (`OSError` из акта) — обрыв: дописанное остаётся с пометкой `inference.interrupted` (М-5), дальше
политика ретрая (`[generation].retry_policy`): `same` — повтор у того же с бэкоффом, `chain` — следующий кандидат
цепочки селекторов, `leave` — оставить; судьба полуответа при повторе — `half_answer_on_retry`. Не ретраемые ответы
(`pipeline/retry.py`) — оповещение и конец; генерации по этому триггеру нет до следующего события ленты.
Четыре момента замера (арх §9.3) — отправка, порция, финал, обрыв — пишут банк метрик агента и зовут публичные
события (арх §8а) в своих точках: `before_send` до `begin`, `after_send` — `begin` удался, `before_receive` — первая
порция, `after_receive_completed` / `after_receive_interrupted` — конец."""
import asyncio
import dataclasses

from kernel.entities.meta import AREA_GLOBAL
from kernel.notifications import SEVERITY_DEBUG, SEVERITY_ERROR, SEVERITY_INFO, SEVERITY_WARNING
from modules.inference import state
from modules.inference.agents import regulations, self_info
from modules.inference.build import request as request_builder
from modules.inference.build import sampling
from modules.inference.conversion import prepare
from modules.inference.metrics import bank
from modules.inference.metrics.speed import SpeedSampler
from modules.inference.pipeline import gate, phase, reasoning_tags, retry, slots, sources, stop, window
from modules.inference.pipeline.answer import AnswerWriter
from modules.inference.providers import manager, selection
from modules.inference.providers.families import base as families
from modules.inference.public import events

MODE_COMPLETED = 'completed'
MODE_ABORT = 'abort'
FINISH_LENGTH = 'length'
FIT_CONTEXT_WINDOW = 'inference.fit_context_window'
REASON_CONTEXT_INPUT_POLICY = 'context_input_policy'
#: Причины обрыва в событии `after_receive_interrupted` (арх §8а): сеть, сторож, отмена, смерть движка.
REASON_NETWORK = 'network'
REASON_WATCHDOG = 'watchdog'
REASON_CANCELLED = 'cancelled'
REASON_PAUSE_OVERFLOW = 'pause_overflow'
POLICY_SAME = 'same'
POLICY_CHAIN = 'chain'
POLICY_LEAVE = 'leave'
POLICY_CONTINUATION = 'continuation'
HALF_DROP = 'drop'
FALLBACK_RESTART = 'restart'
#: Исход попытки «поток кончился, а ответа нет»: по тому же якорю не повторяется (лента та же — ответ мира тот же).
KIND_EMPTY = 'empty'
#: Сервер отверг запрос с полем `tools` (ТЗ «Порядок 04.11» §5): та же попытка сразу текстом, без счёта попыток.
KIND_TOOLS_REFUSED = 'tools_refused'
PLACEMENT_FIELD = 'field'
PLACEMENT_TEXT = 'system_text'


async def run(ctx, agent_id, token):
    """Круги генерации, пока гейт взводил перепроверку. Провалившаяся серия и пустой ответ запоминают последнее
    сообщение, которое видел запрос (якорь): перепроверка по той же ленте их не повторяет — новых событий ленты не было,
    ответ мира тот же."""
    failed_at = None
    epoch = state.EPOCH.get()
    try:
        while True:
            try:
                token.check()
                failed_at = await _generate(ctx, agent_id, failed_at, token)
                token.check()
            except stop.GenerationStopped:
                break                                    # явная остановка — без перепроверки
            finally:
                if state.EPOCH.get() == epoch and ctx.is_alive:
                    phase.clear(ctx, agent_id)          # генерации нет — ключа фазы нет
            if not _release(agent_id):
                break
    finally:
        state.TASKS.update_or_remove(agent_id, lambda found, value: (False, None) if found and value[0] is token
                                     else (found, value))
        if state.EPOCH.get() == epoch:                  # замки новой жизни мира — не наши
            # Замок — этой задачи, пока она жива: отмена (остановка, сторож) или сбой посреди круга оставляет его и в
            # `RECHECK` (свои же сообщения ответа взвели перепроверку) — снимаем в обоих видах, иначе гейт навсегда
            # считает, что генерация идёт, и агент больше не отвечает. Перепроверку не исполняем: остановка — воля
            # звонящего; новое сообщение ленты позовёт гейт само.
            state.LOCKS.update_or_remove(agent_id, lambda found, value: (False, None)
                                         if found and value in (state.BUSY, state.RECHECK) else (found, value))


def _release(agent_id):
    """Конец круга: перепроверка взведена — снова занять и переоценить; иначе снять замок."""
    _found, previous = state.LOCKS.update_or_remove(
        agent_id, lambda found, value: (True, state.BUSY) if value == state.RECHECK else (False, None))
    return previous == state.RECHECK


async def _generate(ctx, agent_id, failed_at, control):
    """Одна генерация с политикой ретрая: кандидаты — цепочка селекторов; попытка — `_attempt`. Возврат — якорь
    провалившейся серии или пустого ответа (`None` — серии не было или она удалась)."""
    if ctx.kernel_is_world_paused_atomic():
        gate.park(ctx, agent_id)                         # пауза мира: новая генерация — после снятия
        return None
    if not gate.wants_generation(ctx, agent_id):
        return None
    phase.set_phase(ctx, agent_id, phase.PREPARING)      # генерация решена: с этого момента её можно остановить
    regs = regulations.of(ctx, agent_id)
    now = bank.now(ctx)
    await state.PROVIDERS.refresh_remote(ctx)
    fresh = await selection.discover(ctx, selection.lists_to_refresh(ctx, regs, now), now)
    again = selection.lists_to_ask_again(ctx, regs, fresh, now)
    if again:
        await selection.discover(ctx, again, now, on_miss=True)
    candidates, reason = selection.chain(ctx, regs, defer_active=True)
    if not candidates:
        _provider_unavailable(ctx, agent_id, reason)
        return None
    generation = state.SETTINGS.generation
    position = 0
    attempt = 0
    while True:
        control.check()
        provider, model = candidates[position]
        slot = await slots.take(ctx, agent_id, provider)
        if slot is slots.GONE:
            return None
        try:
            reason = None
            if isinstance(model, selection.ActiveChoice):
                phase.set_phase(ctx, agent_id, phase.PREPARING)
                model, reason = await selection.active_model(ctx, provider, model)
            control.check()
            if reason is None:
                failure = await _attempt(ctx, agent_id, regs, provider, model, attempt,
                                         failed_at if attempt == 0 else None, control)
        finally:
            if slot is not None:
                slot.release()                           # место — на попытку: пауза перед повтором его не держит
        control.check()
        if reason is not None:
            if position + 1 < len(candidates) and (attempt == 0 or generation.retry_policy == POLICY_CHAIN):
                position += 1
                continue
            _provider_unavailable(ctx, agent_id, reason)
            return None
        if failure is None:
            return None
        kind, error, message_id, anchor = failure
        if kind == KIND_EMPTY:
            return anchor
        if kind == KIND_TOOLS_REFUSED:
            continue                                     # пара помечена: следующая попытка — тулы текстом
        if kind in retry.FINAL:
            _refused(ctx, agent_id, provider, model, kind, error)
            phase.set_failure(ctx, agent_id, kind, provider.name, model, attempt + 1, _detail(error))
            return anchor
        if generation.retry_policy == POLICY_LEAVE:
            return anchor
        last = attempt >= generation.retry_max or (generation.retry_policy == POLICY_CHAIN
                                                   and position + 1 >= len(candidates))
        if last:
            _exhausted(ctx, agent_id, provider, kind, attempt + 1)
            phase.set_failure(ctx, agent_id, kind, provider.name, model, attempt + 1, _detail(error))
            return anchor
        if message_id is not None and generation.half_answer_on_retry == HALF_DROP \
                and generation.retry_policy != POLICY_CONTINUATION and ctx.kernel_activity_exists_atomic(agent_id):
            ctx.kernel_remove_message_atomic(agent_id, message_id)     # continuation полуответ доделывает
        if generation.retry_policy == POLICY_CHAIN:
            position += 1
        phase.set_phase(ctx, agent_id, phase.WAITING_RETRY)
        await asyncio.sleep(_backoff(ctx, generation.retry_backoff_sec, attempt))
        attempt += 1
        if not gate.wants_generation(ctx, agent_id):
            return None


def _provider_unavailable(ctx, agent_id, reason):
    ctx.kernel_notify_atomic(SEVERITY_ERROR, 'inference.provider_unavailable',
                             f'инференс не настроен: {reason} (агент {agent_id.value})')


def _backoff(ctx, base, attempt):
    """Пауза перед повтором: экспонента от попытки с джиттером до +50 % (повторы многих агентов не идут стеной).
    Срок внешней среды — провайдеру наша пауза мира не указ."""
    spread = 1 + ctx.kernel_random_float_atomic() / 2
    return base * (2 ** attempt) * spread


def _detail(error):
    """Ответ мира для следа провала: тело ошибки провайдера, иначе текст исключения."""
    return getattr(error, 'body', '') or f'{type(error).__name__}: {error}'


def _refused(ctx, agent_id, provider, model, kind, error):
    """Запрос отвергнут окончательно: оповещение по виду — ERROR с id агента (генерация оставлена, решение владельца
    10.11); сведения поставщика о моделях устарели — переспросить перед следующей генерацией (окно могли сменить
    перезагрузкой модели, ТЗ 2.2д §7 п.2)."""
    selection.forget(provider)
    body = getattr(error, 'body', '')
    who = f'агент {agent_id.value}'
    if kind == retry.KIND_CONFIGURATION:
        ctx.kernel_notify_atomic(SEVERITY_ERROR, 'inference.provider_configuration_error',
                                 f'настройки провайдера «{provider.name}»: {error} ({who})')
    elif kind == retry.KIND_TEMPLATE:
        ctx.kernel_notify_atomic(SEVERITY_ERROR, 'inference.template_error',
                                 f'ошибка рендера шаблона на стороне движка: {provider.name}/{model}; {body} ({who})')
    elif kind == retry.KIND_BODY:
        ctx.kernel_notify_atomic(SEVERITY_ERROR, 'inference.stream_body_error',
                                 f'событие ошибки в теле потока: {provider.name}/{model}; {body} ({who})')
    else:
        ctx.kernel_notify_atomic(SEVERITY_ERROR, 'inference.request_rejected',
                                 f'запрос отвергнут: {provider.name}/{model}, HTTP {getattr(error, "status", "?")}; '
                                 f'{body} ({who})')


def _exhausted(ctx, agent_id, provider, kind, attempts):
    if kind == retry.KIND_UNREACHABLE:
        ctx.kernel_notify_atomic(SEVERITY_ERROR, 'inference.provider_unreachable',
                                 f'инференс не настроен: провайдер «{provider.name}» не отвечает ({provider.base_url}) '
                                 f'после {attempts} попыток; запустите LM Studio или выберите провайдера '
                                 f'(агент {agent_id.value})')
    elif kind == retry.KIND_THROTTLED:
        bank.cool(ctx, provider.name, state.SETTINGS.generation.cooling_sec)
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'inference.provider_cooling',
                                 f'провайдер «{provider.name}» остывает после {attempts} ответов 429 '
                                 f'(агент {agent_id.value})')
    else:
        ctx.kernel_notify_atomic(SEVERITY_ERROR, 'inference.retry_exhausted',
                                 f'генерация оставлена с ошибкой: провайдер «{provider.name}», попыток {attempts} '
                                 f'(агент {agent_id.value})')


async def _attempt(ctx, agent_id, regs, provider, model, attempt, failed_at, control):
    """Одна попытка генерации: `None` — дело сделано или делать нечего; иначе `(вид сбоя, ошибка, id полуответа,
    якорь)`. `failed_at` — якорь прошлой провалившейся серии: лента не сдвинулась — делать нечего."""
    quirks = state.DIALECTS.get(provider.dialect)
    family = families.family_of(provider.family)
    if quirks is None or family is None:
        ctx.kernel_notify_atomic(SEVERITY_ERROR, 'inference.provider_unavailable',
                                 f'провайдер «{provider.name}»: семейство {provider.family} / диалект '
                                 f'{provider.dialect} не поддержаны этой сборкой модуля')
        return None
    info = selection.info_of(provider, model)
    if info is not None and info.tools_placement == PLACEMENT_FIELD \
            and state.NATIVE_TOOLS_REFUSED.try_get((provider.name, model))[0]:
        info = dataclasses.replace(info, tools_placement=PLACEMENT_TEXT)    # сервер поле `tools` отверг (§5)
    activity = ctx.kernel_find_activity_atomic(agent_id)
    if activity is None:
        return None
    guarded = activity.meta.try_get(AREA_GLOBAL, FIT_CONTEXT_WINDOW)[1] is True
    common = {'activity_id': agent_id, 'provider': provider.name, 'model': model}
    if guarded and (info is None or not info.context_window_known):
        events.publish(ctx, events.AFTER_RECEIVE_INTERRUPTED,
                       {**common, 'message_id': None, 'usage': {}, 'reason': window.UNKNOWN_WINDOW})
        return None
    epoch = state.EPOCH.get()
    phase.set_phase(ctx, agent_id, phase.PREPARING)
    if state.SETTINGS.agents.tell_self:
        self_info.tell(ctx, agent_id, regs, provider, model)
    try:
        request, reason, anchor, messages = await _build_async(ctx, agent_id, regs, provider, model, quirks, info,
                                                               failed_at)
    except prepare.PolicyChunkError:
        if guarded:
            events.publish(ctx, events.AFTER_RECEIVE_INTERRUPTED,
                           {**common, 'message_id': None, 'usage': {}, 'reason': REASON_CONTEXT_INPUT_POLICY})
        return None                                      # чанк диапазона — ошибка политики: громко уже сказано
    if request is None and reason == request_builder.REASON_CONTINUATION_UNAVAILABLE:
        return KIND_EMPTY, None, None, anchor            # как пустой ответ: по тому же полуответу — не повторять
    if request is None:
        ctx.kernel_notify_atomic(SEVERITY_DEBUG, 'inference.trailing_assistant_skipped',
                                 f'генерация не нужна: {reason} (агент {agent_id.value})')
        return None
    if failed_at is not None and anchor == failed_at:
        return None
    effective = sampling.effective(ctx, agent_id, regs, provider, quirks, messages, info)
    if effective:
        request['sampling'] = effective
    limit = sampling.max_tokens(regs)
    if guarded:
        protocol_default = quirks.default_max_tokens if family.requires_max_tokens else None
        limit, reason, estimate = window.generation_limit(ctx, request, info, limit, protocol_default)
        if reason is not None:
            events.publish(ctx, events.AFTER_RECEIVE_INTERRUPTED,
                           {**common, 'message_id': None, 'usage': {}, 'reason': reason, 'context_fit': estimate})
            return None
    elif limit is None and family.requires_max_tokens:
        limit = info.max_output or quirks.default_max_tokens   # протокол требует предел: модель, затем диалект
        if not limit:
            ctx.kernel_notify_atomic(SEVERITY_ERROR, 'inference.max_tokens_required',
                                     f'провайдер «{provider.name}»: протокол {provider.family} требует предел ответа, '
                                     f'а его нет ни в регулировке, ни у модели «{model}» ([models].max_output), ни у '
                                     f'диалекта {provider.dialect} (default_max_tokens); запрос не отправлен')
            return None
    if limit is not None:
        request['max_tokens'] = limit
    stamp = provider.stamp(model)
    send = _sent(ctx, agent_id, stamp, request, messages, anchor, common)
    if send is None:
        return None
    events.publish(ctx, events.BEFORE_SEND, send)
    generation = state.SETTINGS.generation
    request['stream'] = provider.streaming
    options = {'chunk_tokens': generation.chunk_tokens, 'streaming': provider.streaming, 'extra': provider.extra,
               'attempt': attempt, 'connect_timeout': generation.connect_timeout_sec,
               'read_timeout': generation.read_timeout_sec, 'wire': family.wire_options(quirks),
               'transport': state.SETTINGS.transport.options()}
    source = sources.source_of(ctx, family, agent_id)
    body = family.serialize(request, quirks)
    talon, failure = await _open(ctx, agent_id, provider, model, source, body, options, control)
    if failure is not None:
        kind = retry.classify(failure, quirks)
        if kind == retry.KIND_REJECTED and request.get('tools') and _tools_refused(ctx, provider, model, failure):
            return KIND_TOOLS_REFUSED, failure, None, anchor
        return kind, failure, None, anchor
    phase.set_phase(ctx, agent_id, phase.PREFILL)
    record = state.StreamRecord(talon, ctx.kernel_create_stopwatch_atomic(generation.watchdog_timeout_sec),
                                provider.streaming)
    control.reading(record)
    state.STREAMS.set(agent_id, record)
    speed = SpeedSampler(ctx, activity, epoch, provider.streaming, state.SETTINGS.metrics)
    meter = bank.Meter(ctx, provider.name, model, bank.now(ctx), speed)
    writer = AnswerWriter(ctx, agent_id, stamp, anchor, alive=lambda: state.EPOCH.get() == epoch)
    context_tokens = sum(send['tokens'][part] for part in ('tools', 'system', 'messages'))
    meter.sent_input = context_tokens
    stream = _Stream(ctx, agent_id, record, writer, meter, common)
    mode = MODE_ABORT
    closed = False
    try:
        if request.get('continuation'):
            writer.resume(anchor)                        # continuation: порции — в полуответ
        else:
            writer.open()                                # ответ рождается при отправке (на паузе — после снятия)
        record.message_id = writer.message_id
        events.publish(ctx, events.AFTER_SEND, {**send, 'sent_at': meter.started})
        while True:
            control.check()
            portion = await source.next(talon)
            record.stopwatch.restart()
            at = bank.now(ctx)
            if 'reported_model' in portion:
                meter.reported_model = portion['reported_model']
            meter.portion(portion['events'], at)
            if state.EPOCH.get() != epoch or not ctx.kernel_activity_exists_atomic(agent_id):
                return None                              # мир сменился или агента нет: писать некуда
            if ctx.kernel_is_world_paused_atomic():
                # Накопление не паузится, изъятие в ленту — стоит; фору сторожу даёт событие «сняли паузу».
                if stream.queue(portion['events']) and not portion['done']:
                    await _finish(source, talon, MODE_ABORT, control)
                    closed = True
                    break
                if portion['done']:
                    mode = MODE_COMPLETED
                    break
                continue
            stream.pour(portion['events'])
            if writer.received:
                speed.publish(writer.message_id, at)
            if limit is not None and meter.output >= limit and not portion['done']:
                meter.finish = FINISH_LENGTH                 # лимит ответа: «достаточно» провайдеру, не обрыв
                break
            if portion['done']:
                mode = MODE_COMPLETED
                break
        if stream.queued or ctx.kernel_is_world_paused_atomic():
            await ctx.kernel_wait_world_resumed_async()     # пауза: вставка в ленту ждёт снятия
            if state.EPOCH.get() != epoch or not ctx.kernel_activity_exists_atomic(agent_id):
                return None
            stream.pour(())
        stream.flush()
        if stream.overflow:
            _interrupted(ctx, agent_id, stamp, meter, writer, common, context_tokens, REASON_PAUSE_OVERFLOW)
            return None
        passport = meter.passport(bank.now(ctx))
        _unreported(ctx, meter, passport)
        received = writer.received
        writer.finish(passport)                          # без единой порции — пустое сообщение удаляется
        _closed(ctx, agent_id, stamp, passport, context_tokens, interrupted=False)
        events.publish(ctx, events.AFTER_RECEIVE_COMPLETED, {**common, 'message_id': writer.message_id,
                                                             'usage': passport,
                                                             'output_limit_reached': _output_limit_reached(
                                                                 family.name, passport['finish'])})
        if meter.blocked:
            message = (f'Провайдер {provider.name} заблокировал ответ: {meter.finish}'
                       if regulations.language(ctx) == 'ru' else
                       f'Provider {provider.name} blocked the response: {meter.finish}')
            ctx.kernel_notify_atomic(SEVERITY_WARNING, 'inference.response_blocked', message)
            return None
        if received:
            phase.clear_failure(ctx, agent_id)           # удалась — следа прошлого провала нет
            return None
        return KIND_EMPTY, None, None, anchor
    except OSError as error:
        kind = retry.classify(error, quirks)
        if writer.received:
            ctx.kernel_notify_atomic(SEVERITY_WARNING, 'inference.stream_interrupted',
                                     f'поток генерации оборван ответом мира: {type(error).__name__} '
                                     f'(агент {agent_id.value})')
        else:
            ctx.kernel_notify_atomic(SEVERITY_DEBUG, 'inference.attempt_failed',
                                     f'попытка {attempt + 1} не дала ни порции: {type(error).__name__} '
                                     f'({provider.name}/{model}, агент {agent_id.value})')
        stream.flush()
        _interrupted(ctx, agent_id, stamp, meter, writer, common, context_tokens, REASON_NETWORK)
        return kind, error, writer.message_id, anchor
    except (asyncio.CancelledError, stop.GenerationStopped):
        hit = control.take_watchdog(record)
        if state.CTX is not ctx or not ctx.is_alive or state.EPOCH.get() != epoch:
            raise                                        # модуль выгружен или мир сменился
        if hit:
            # Отменил сторож (§6.4): обрыв — обычный сбой потока, дальше политика ретрая этой же задачи; отмену
            # снимаем — её просили мы, и только чтобы прервать ожидание порции.
            asyncio.current_task().uncancel()
            stream.flush()
            _interrupted(ctx, agent_id, stamp, meter, writer, common, context_tokens, REASON_WATCHDOG)
            return retry.KIND_NETWORK, TimeoutError('сторож: поток молчит'), writer.message_id, anchor
        _interrupted(ctx, agent_id, stamp, meter, writer, common, context_tokens, REASON_CANCELLED)
        raise
    finally:
        try:
            speed.close(writer.message_id if writer.received else None)
        finally:
            writer.release()
            control.closing()
            state.STREAMS.update_or_remove(agent_id, lambda found, value: (False, None) if found and value is record
                                           else (found, value))
            if not closed and state.CTX is ctx and ctx.is_alive:           # модуль выгружен — актов его уже нет
                await _finish(source, talon, mode, control)


async def _open(ctx, agent_id, provider, model, source, body, options, control):
    """Открыть поток → `(талон, None)` либо `(None, ответ мира)`. Пока ждём акт открытия, остановка задачу не
    отменяет (открытый поток закрыть было бы некому), а помечает: поток открылся — закрываем сами и выходим
    (`pipeline/stop.py`)."""
    try:
        secret = await manager.token_async(ctx, provider)
    except OSError as error:
        return None, error
    talon = failure = None
    control.protect()                                    # без ожиданий до входа в акт
    try:
        phase.set_phase(ctx, agent_id, phase.SENDING)
        talon = await source.begin(provider, model, body, options, secret)
    except OSError as error:
        failure = error
    finally:
        stopped = control.unprotect()
    if stopped:
        if failure is None:
            await _finish(source, talon, MODE_ABORT, control)
        raise stop.GenerationStopped(f'генерация агента {agent_id.value} остановлена при подключении')
    return talon, failure


async def _finish(source, talon, mode, control):
    """Не отменять завершающий акт: он единственный владелец освобождения потока."""
    control.closing()
    try:
        await source.finish(talon, mode)
    finally:
        control.unprotect()


async def _forms_async(ctx, messages, regs, provider, info, activity_id):
    """Формы чанков ленты по политике конвертации (арх §7.3): уровень экономии — регулировка агента, иначе провайдера."""
    found, economy = regs.try_get(regulations.ECONOMY)
    if not found:
        economy = regulations.provider_economy(provider)
    forms = await prepare.prepare_async(ctx, messages, provider, info, economy, activity_id=activity_id)
    if not info.modalities_source and any(form.converted for form in forms.values()):
        ctx.kernel_notify_atomic(SEVERITY_INFO, 'inference.model_modalities_unknown',
                                 f'«{provider.name}/{info.name}»: модальности модели неизвестны, '
                                 'вложения подготовлены по консервативной политике')
    return forms


async def _build_async(ctx, agent_id, regs, provider, model, quirks, info, failed_at):
    """Сборка по снимку ленты → `(запрос, причина, якорь, снимок)`; чанки сперва проходят политику конвертации (её
    `error` — `PolicyChunkError`). Политика `continuation` (арх §17а): оборванный ответ в хвосте доделывается; способа у
    модели нет — `[generation].continuation_fallback`: `error` — полуответ цел, ERROR (раз на полуответ: тот же якорь
    не повторяется), `restart` — полуответ прочь, сборка заново."""
    generation = state.SETTINGS.generation
    continuation = generation.retry_policy == POLICY_CONTINUATION
    _asked, requested = state.CONTINUE.try_remove(agent_id)      # «доделай этот ответ» — на одну сборку
    messages = ctx.kernel_get_feed_snapshot_non_atomic(agent_id).messages
    forms = await _forms_async(ctx, request_builder.in_range(messages), regs, provider, info, agent_id)
    request, reason, anchor = request_builder.build(ctx, messages, agent_id, provider, model, quirks, info,
                                                    state.SETTINGS, continuation=continuation, forms=forms,
                                                    requested=requested)
    if reason != request_builder.REASON_CONTINUATION_UNAVAILABLE:
        return request, reason, anchor, messages
    if generation.continuation_fallback == FALLBACK_RESTART:
        ctx.kernel_remove_message_atomic(agent_id, anchor)
        messages = ctx.kernel_get_feed_snapshot_non_atomic(agent_id).messages
        forms = await _forms_async(ctx, request_builder.in_range(messages), regs, provider, info, agent_id)
        return (*request_builder.build(ctx, messages, agent_id, provider, model, quirks, info, state.SETTINGS,
                                       forms=forms), messages)
    if failed_at != anchor:
        ctx.kernel_notify_atomic(SEVERITY_ERROR, 'inference.continuation_unavailable',
                                 f'оборванный ответ не доделать: у модели {provider.name}/{model} нет способа '
                                 f'continuation ({info.continuation_style}); полуответ оставлен как есть '
                                 f'(агент {agent_id.value})')
    return request, reason, anchor, messages


class _Stream:
    """Порции потока на пути в ленту: на паузе — в очередь (потолок `pause_queue_cap_mb`), после — в ленту по порядку."""

    def __init__(self, ctx, agent_id, record, writer, meter, common):
        self._ctx = ctx
        self._agent = agent_id
        self._record = record
        self._writer = writer
        self._meter = meter
        self._common = common
        self._cap = int(state.SETTINGS.generation.pause_queue_cap_mb * 1024 * 1024)
        self._tags = reasoning_tags.ReasoningTags(state.SETTINGS.thinking.tags)
        self.queued = []
        self._bytes = 0
        self.overflow = False

    def queue(self, items):
        """Принять порцию в очередь; переполнена — `True` (поток пора закрыть), оповещение один раз."""
        self.queued.extend(items)
        self._bytes += sum(len(str(item.get('text') or item.get('arguments') or '').encode('utf-8')) for item in items)
        if self._bytes > self._cap and not self.overflow:
            self.overflow = True
            self._ctx.kernel_notify_atomic(SEVERITY_WARNING, 'inference.pause_queue_overflow',
                                           f'очередь потока на паузе мира переполнена ({self._bytes} байт): поток '
                                           f'закрыт, накопленное ляжет после снятия (агент {self._agent.value})')
        return self.overflow

    def flush(self):
        """Конец потока: придержанный разборщиком тегов хвост — в ответ (на паузе мира лента не меняется — нет)."""
        if not self._ctx.kernel_is_world_paused_atomic():
            self._writer.apply(self._tags.flush())

    def pour(self, items):
        pending = []
        for item in self.queued + list(items):
            if item.get('kind') == 'progress':
                phase.set_progress(self._ctx, self._agent, item.get('fraction', 0))
            else:
                pending.append(item)
        pending = self._tags.feed(pending)
        self.queued = []
        self._bytes = 0
        first = self._writer.writes == 0
        self._writer.apply(pending)
        self._record.message_id = self._writer.message_id
        if first and self._writer.writes:                # первая порция запроса (у продолжения — тоже своя)
            phase.set_phase(self._ctx, self._agent, phase.RECEIVING)
            events.publish(self._ctx, events.BEFORE_RECEIVE, {**self._common, 'message_id': self._writer.message_id,
                                                              'ttft_ms': self._meter.ttft_ms})


def _tools_refused(ctx, provider, model, error):
    """Окончательный отказ запроса, где было поле `tools` (ТЗ «Порядок 04.11» §5): этой паре «провайдер, модель» до
    конца жизни модуля — тулы текстом, сказать раз. По тексту ошибки не угадываем — у серверов он разный: решает успех
    того же запроса без поля. `False` — пара уже помечена, а отказ повторился: это отказ не из-за тулов."""
    if not state.NATIVE_TOOLS_REFUSED.try_add((provider.name, model), True):
        return False
    body = str(getattr(error, 'body', '') or error)[:200]
    ctx.kernel_notify_atomic(SEVERITY_WARNING, 'inference.native_tools_refused',
                             f'провайдер «{provider.name}», модель «{model}»: запрос с полем tools отвергнут '
                             f'({getattr(error, "status", "?")}: {body}) — тулы этой модели описываются текстом')
    return True


def _unreported(ctx, meter, passport):
    """Провайдер довёл поток до финала, а учёт входа не прислал (ТЗ «Порядок 04.11» §4) — вход в паспорте уже оценкой
    по сборке; сказать раз на пару «провайдер, модель» за жизнь модуля. Только у завершённой генерации: оборванная
    финала не дождалась, провайдер не успел сказать. Правило одно для любого провайдера."""
    if passport.get('input', {}).get('accuracy') != bank.ESTIMATED:
        return
    if state.USAGE_WARNED.try_add((meter.provider, meter.model), True):
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'inference.usage_not_reported',
                                 f'провайдер «{meter.provider}», модель «{meter.model}»: число входных токенов не '
                                 f'прислано — вход считается оценкой по сборке запроса (счётчик токенов ядра)')


def _sent(ctx, agent_id, stamp, request, messages, anchor, common):
    """Момент (а) — отправка: ссылки и счётчики сборки, новизна против прошлой отправки, запись в банк. Агента уже нет —
    `None` (банк, заведённый после удаления агента, снимается тут же: обработчик удаления его уже не увидит)."""
    at = bank.now(ctx)
    refs, counts = bank.sent_refs(ctx, request, messages, anchor)
    found, previous = state.BANKS.try_get(agent_id)
    novelty = bank.novelty(previous.last_send if found else None, refs, at)
    state.BANKS.update_or_remove(agent_id, lambda found, old: (True, bank.with_send(old if found else None, stamp,
                                                                                    refs, counts, at)))
    if not ctx.kernel_activity_exists_atomic(agent_id):
        state.BANKS.try_remove(agent_id)
        return None
    return {**common, 'messages': messages, 'tokens': counts, 'novelty': novelty,
            'cache_prediction': {'value': None, 'accuracy': bank.ABSENT}, 'timestamp': at}


def _closed(ctx, agent_id, stamp, passport, context_tokens, *, interrupted):
    """Моменты (в)/(г): паспорт — в банк агента (если агент ещё есть), кольца разреза, счётчики."""
    ring = state.SETTINGS.metrics.averager_count
    length_hit = passport.get('finish') == FINISH_LENGTH
    state.BANKS.update_or_remove(agent_id, lambda found, old: (
        (True, bank.with_generation(old, stamp, passport, context_tokens, interrupted=interrupted,
                                    length_hit=length_hit, ring_size=ring)) if found else (False, None)))


def _output_limit_reached(family, finish):
    if finish == FINISH_LENGTH:
        return True
    reasons = {'OPENAI_RESPONSES': 'max_output_tokens', 'ANTHROPIC': 'max_tokens', 'BEDROCK': 'max_tokens',
               'GEMINI': 'MAX_TOKENS', 'COHERE': 'MAX_TOKENS'}
    return finish is not None and reasons.get(family) == finish


def _interrupted(ctx, agent_id, stamp, meter, writer, common, context_tokens, reason):
    """Обрыв: дописанное остаётся, паспорт с накопленным (заплачено же) и причиной, М-5, событие обрыва."""
    passport = {**meter.passport(bank.now(ctx)), 'interrupted_by': reason}   # вход оценкой, но без WARNING: финала
                                                                            # не было — провайдер не успел сказать
    if ctx.kernel_activity_exists_atomic(agent_id):
        writer.finish(passport, interrupted=True)
    _closed(ctx, agent_id, stamp, passport, context_tokens, interrupted=True)
    bank.count_failure(meter.provider)
    events.publish(ctx, events.AFTER_RECEIVE_INTERRUPTED, {**common, 'message_id': writer.message_id,
                                                           'usage': passport, 'reason': reason})
