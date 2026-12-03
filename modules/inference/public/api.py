# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Публичные функции инференса (арх инференса §8). Классы — самодекларация (060): селекция — долгие синхронные (деревья
утверждений вне замка, без побочек); метрики — атомарно-быстрые (чтение снимка банка из словаря слоя, без актов и
ожиданий)."""

from kernel.entities.activity import AgentActivity
from kernel.activities import ContentComparison
from kernel.entities.chunks import TextChunk
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from modules.inference import state
from modules.inference.agents import regulations
from modules.inference.metrics import bank
from modules.inference.pipeline import gate, stop
from modules.inference.pipeline.gate import DISABLE_KEY
from modules.inference.build import request as request_builder, view
from modules.inference.providers import knowledge, selection
from modules.inference.providers.families import base as families

REASON_NOT_AGENT = 'не агентная активность'
REASON_DISABLED = 'disable'


#: Полуответ не менялся с прочтения: те же чанки (сравнение по тождеству).
SAME_CHUNKS = ContentComparison(identity=True)


def inference_message_editor_rich():
    """Включено ли визуальное редактирование отправленных сообщений."""
    return state.SETTINGS.use_wysiwyg


def agent_activity(activity_id):
    """Агентная активность по id либо ошибка (не агент или её нет)."""
    activity = state.CTX.kernel_find_activity_atomic(activity_id)
    if not isinstance(activity, AgentActivity):
        raise ValueError(f'{activity_id!r}: {REASON_NOT_AGENT} или её нет')
    return activity


def inference_get_provider_for(activity_id):
    """Селекция провайдера агенту без побочек (арх §3.1): провайдер, модель и слитая карточка; не выбран — причина.
    `continuation` — умеет ли модель доделать полуответ (способ или `None`); `accepted_types` — типы, которые модель ест
    нативно (текст всегда и нативные типы семейства по модальностям карточки)."""
    agent_activity(activity_id)
    return _picked(regulations.of(state.CTX, activity_id))


def _picked(regs):
    """Первый кандидат цепочки селекторов по свёртке регулировок → сведения о провайдере и модели."""
    candidates, reason = selection.chain(state.CTX, regs)
    if not candidates:
        return {'provider': None, 'model': None, 'reason': reason}
    provider, model = candidates[0]
    info = selection.info_of(provider, model)
    return {'provider': provider.name, 'model': model, 'family': provider.family, 'dialect': provider.dialect,
            'placement': provider.placement, 'streaming': provider.streaming, 'advertise': provider.advertise,
            'context_window': info.context_window if info else knowledge.DEFAULT_CONTEXT_WINDOW,
            'context_window_known': info.context_window_known if info else False,
            'max_output': info.max_output if info else 0,
            'tools_placement': info.tools_placement if info else None, 'continuation': _continuation(provider, info),
            'modalities': list(info.modalities if info else knowledge.DEFAULT_MODALITIES),
            'modalities_source': info.modalities_source if info else '',
            'accepted_types': list(families.family_of(provider.family).accepted_types(
                info.modalities if info else knowledge.DEFAULT_MODALITIES)),
            'reason': None}


def _continuation(provider, info):
    """Способ доделать полуответ (`continuation_style` карточки модели, арх §17а), если семейство провайдера его
    умеет; иначе `None`."""
    if info is None or not families.family_of(provider.family).continues(info.continuation_style):
        return None
    return info.continuation_style


def _window(found):
    """Окно выбранной модели; не сказали ни оператор, ни поставщик — `None` («неизвестно»), а не консервативное
    умолчание: под выдуманное окно роль урезала бы детализацию (решение владельца 03.11, трасса porridge)."""
    if found['provider'] is None:
        raise ValueError(f'окно контекста не определить: {found["reason"]}')
    return found['context_window'] if found['context_window_known'] else None


def inference_get_context_window(activity_id):
    """Окно контекста модели агента по слитой карточке либо `None` — неизвестно; провайдер не выбирается — ошибка
    с причиной."""
    return _window(inference_get_provider_for(activity_id))


def inference_get_child_context_window(parent_activity_id, adjustments):
    """Окно модели, которую получит ребёнок `parent_activity_id` с регулировками `adjustments` (решение 23.10, В1):
    селекция без активности и без побочек — подбор детализации роли до рождения агента."""
    if state.CTX.kernel_find_activity_atomic(parent_activity_id) is None:
        raise ValueError(f'{parent_activity_id!r}: активности нет')
    return _window(_picked(regulations.of_child(state.CTX, parent_activity_id, adjustments)))


def inference_can_serve(activity_id):
    """«С этим агентом всё норм?» (стык idle_guard): `(True, None)` либо `(False, причина)`."""
    activity = state.CTX.kernel_find_activity_atomic(activity_id)
    if not isinstance(activity, AgentActivity):
        return False, REASON_NOT_AGENT
    if activity.meta.is_in_scope(AREA_GLOBAL, DISABLE_KEY):
        return False, REASON_DISABLED
    candidates, reason = selection.chain(state.CTX, regulations.of(state.CTX, activity_id))
    return (True, None) if candidates else (False, reason)


def inference_get_metrics(activity_id):
    """Снимок банка метрик агента: провайдеро-независимая секция и разрезы (провайдер, модель); банка нет — `{}`."""
    found, agent_bank = state.BANKS.try_get(activity_id)
    return agent_bank.summary() if found else {}


def inference_get_provider_metrics(provider):
    """Не-агентное провайдера: остывание после 429, остатки лимитов из заголовков, счёт обрывов."""
    known = state.PROVIDERS.get(provider)
    if known is None:
        raise ValueError(f'провайдера «{provider}» нет (известны: {", ".join(state.PROVIDERS.names()) or "—"})')
    found, stats = state.PROVIDER_STATS.try_get(known.name)
    stats = stats if found else {}
    return {'name': known.name, 'cooling': bank.is_cooling(state.CTX, known.name),
            'cooling_until': stats.get('cooling_until'), 'rate_limits': dict(stats.get('rate_limits') or {}),
            'failures': stats.get('failures', 0)}


async def inference_abort_generation(activity_id):
    """Вежливо прервать генерацию агента (стык loop_guard): поток закрывается `abort`, полученное остаётся, М-5,
    `inference.interrupted`; ретраев нет — прерывание воля звонящего. Генерации нет — `False`."""
    return await stop.abort(activity_id)


def inference_request_generation(activity_id):
    """Запустить генерацию агента, как будто в ленту пришла чужая реплика (решение владельца 12.11: остановить есть —
    запустить открыть; стык loop_guard — перезапуск шага без пломбы, регулировка агента генерацию не будит). Тот же путь,
    что у нового сообщения: гейт, замок, задача; на паузе мира — после снятия. → `True` — генерация поставлена;
    `False` — не нужна (выключен, незаполненный слот) или уже идёт (повтор не взводится: идущая и так видит ленту).
    Ответ за моделью и лентой: если лента кончается ответом самого агента, генерировать нечего — задача так и решит."""
    agent_activity(activity_id)
    ctx = state.CTX
    if state.LOCKS.contains(activity_id) or not gate.wants_generation(ctx, activity_id):
        return False
    gate.consider(ctx, activity_id)
    return True


def inference_continue_generation(activity_id, message_id, prefix=''):
    """Доделать полуответ агента (стык loop_guard, `FORCE_CLOSE_THINK`; ТЗ `TZ_loop_guard_12_11` §10): следующая
    генерация пишет в это же сообщение, продолжая его как есть сейчас, способом карточки модели — тем же путём, что у
    политики ретрая `continuation` (арх §17а), но по явной просьбе: причина обрыва не важна. Ответ должен быть
    последним в ленте агента и его собственным, иначе `ValueError`. → `True` — генерация поставлена; `False` — модель
    продолжать не умеет (`continuation` у `inference_get_provider_for` пуст), генерация не нужна или уже идёт, либо
    ответ поменялся, пока дописывался `prefix`.

    `prefix` — с чего начать продолжение: ложится в ответ чанком поля `content` (метка поля — инференса) и уходит
    модели частью полуответа (мостик стража зацикливаний, закрывающий размышление)."""
    agent_activity(activity_id)
    ctx = state.CTX
    messages = request_builder.in_range(ctx.kernel_get_feed_snapshot_non_atomic(activity_id).messages)
    last = messages[-1] if messages else None
    if last is None or last.id != message_id or not view.is_own(last, activity_id, view.meta(last)):
        raise ValueError(f'{message_id!r}: не последний собственный ответ агента {activity_id!r} — доделывать нечего')
    if _picked(regulations.of(ctx, activity_id)).get('continuation') is None:
        return False
    if state.LOCKS.contains(activity_id) or not gate.wants_generation(ctx, activity_id):
        return False
    if prefix and not _append_prefix(ctx, activity_id, message_id, prefix):
        return False
    state.CONTINUE.set(activity_id, message_id)
    gate.consider(ctx, activity_id)
    return True


def _append_prefix(ctx, activity_id, message_id, prefix):
    """Начало продолжения — чанк поля ответа в конец полуответа «сравнить и заменить» по тем же чанкам."""
    chunks = ctx.kernel_get_message_atomic(activity_id, message_id).chunks_non_atomic()
    chunk = TextChunk(prefix)
    chunk.meta.set(AREA_SEMILOCAL, view.FIELD_KEY, view.FIELD_CONTENT)
    exchanged, _current = ctx.kernel_compare_exchange_message_content_atomic(
        activity_id, message_id, tuple(chunks) + (chunk,), chunks, comparison=SAME_CHUNKS)
    return exchanged


def inference_get_provider_budget_info(provider):
    """Бюджет и квоты поставщика (стык budget_control): остатки лимитов из заголовков, остывание; квоты и окна
    подписки — что известно из настроек провайдера."""
    known = state.PROVIDERS.get(provider)
    if known is None:
        raise ValueError(f'провайдера «{provider}» нет (известны: {", ".join(state.PROVIDERS.names()) or "—"})')
    found, stats = state.PROVIDER_STATS.try_get(known.name)
    stats = stats if found else {}
    return {'name': known.name, 'placement': known.placement, 'rate_limits': dict(stats.get('rate_limits') or {}),
            'cooling': bank.is_cooling(state.CTX, known.name), 'quotas': {}, 'billing': {}}


def inference_get_model_prices(provider, model=None):
    """Цены модели провайдера за 1 млн токенов (заявка бюджетов 02.11 — «автоденьги»): `input`, `output`,
    `cached_read`, `cache_write` (что известно), `currency`, `date`, `source` (адрес карточки или `model` — запись
    оператора); модель не задана — модель провайдера по умолчанию; цен не знаем — `None`."""
    known = state.PROVIDERS.get(provider)
    if known is None:
        raise ValueError(f'провайдера «{provider}» нет (известны: {", ".join(state.PROVIDERS.names()) or "—"})')
    name = model or known.default_model
    if not name:
        return None
    info = selection.info_of(known, name)
    return dict(info.prices) if info is not None and info.prices else None


def inference_set_newborn_economy(provider, level):
    """Уровень экономии для новорождённых агентов провайдера (заявка бюджетов 02.11, решение владельца (б)):
    надстройка в памяти, без записи файла; `None` — снять. Живых агентов не задевает: уровень пишется агенту в
    регулировку только при рождении и только если он выше действующего."""
    known = state.PROVIDERS.get(provider)
    if known is None:
        raise ValueError(f'провайдера «{provider}» нет (известны: {", ".join(state.PROVIDERS.names()) or "—"})')
    if level is None:
        state.NEWBORN_ECONOMY.try_remove(known.name)
        return None
    if not isinstance(level, int) or isinstance(level, bool) or level < 0:
        raise ValueError(f'уровень экономии — целое ≥ 0, получено {level!r}')
    state.NEWBORN_ECONOMY.set(known.name, level)
    return level


def inference_choose_default_provider(name):
    """Текущий выбор мира. Политики меняют его без записи настроек оператора."""
    state.PROVIDERS.choose(name)


async def inference_default_provider_status():
    providers = state.PROVIDERS
    await providers.refresh_remote(state.CTX)
    return providers.status(providers.default)


def _announced():
    """Провайдеры, которые можно назвать агенту: пригодные (включён, у облачного — токен) и рекламируемые."""
    return tuple(provider for provider in map(state.PROVIDERS.get, state.PROVIDERS.names())
                 if provider.usable and provider.advertise)


def inference_get_provider_count():
    """Сколько провайдеров можно назвать агенту (анонс в описаниях тулов, ключ `inference.provider_count`)."""
    return len(_announced())


def inference_get_provider_list():
    """Провайдеры для анонса (ключ `inference.provider_list`): имя, семейство, размещение, модель по умолчанию, явный
    список моделей, умолчание ли это системы. Карточки моделей не сливаются — это селекция, не анонс."""
    return tuple({'name': provider.name, 'family': provider.family, 'placement': provider.placement,
                  'default_model': provider.default_model, 'models': provider.models,
                  'default': provider.name == state.PROVIDERS.default} for provider in _announced())


def inference_flat_chunks(message, self_agent_id):
    """Куски сообщения для плоского списка (ТЗ «Порядок 04.11» §6; клиент — сжатие): метка говорящего отдельным
    текстовым куском впереди всех кусков, потом куски сообщения как есть. `self_agent_id` — «кто есть я» (чьи реплики
    метятся «ты»); `None` — метки «ты» не бывает. Правило — одно с подписью отправителя в запросе (`build/speaker.py`).
    Сообщение — живое или снимок ленты; не сообщение — `ValueError`."""
    from kernel.entities.chunks import TextChunk
    from modules.inference.build import speaker
    if not hasattr(message, 'meta') or not hasattr(message, 'author'):
        raise ValueError(f'нужно сообщение (живое или снимок), получено {type(message).__name__}')
    chunks = message.chunks_non_atomic() if hasattr(message, 'chunks_non_atomic') else message.chunks
    words = speaker.Words(state.CTX, state.SETTINGS.render)
    label = speaker.flat_label(state.CTX, self_agent_id, message, speaker.values_of(message), words)
    return (TextChunk(label),) + tuple(chunks)


#: (имя, делегат, описание, класс) — регистрирует `main.py`.
FUNCTIONS = (
    ('inference_choose_default_provider', inference_choose_default_provider,
     'выбрать провайдера по умолчанию в работающем мире', 'atomic'),
    ('inference_default_provider_status', inference_default_provider_status,
     'текущий выбор и готовность подключения в этом мире', 'async'),
    ('inference_message_editor_rich', inference_message_editor_rich, 'режим редактирования сообщений', 'atomic'),
    ('inference_get_provider_for', inference_get_provider_for,
     'провайдер и модель, которые инференс выберет агенту сейчас (селекция без побочек), со слитой карточкой модели; '
     'не выбирается — provider=None и причина', 'non_atomic'),
    ('inference_get_context_window', inference_get_context_window,
     'окно контекста модели агента в токенах по слитой карточке', 'non_atomic'),
    ('inference_can_serve', inference_can_serve,
     'может ли инференс обслужить агента: (true, None) либо (false, причина) — не агент, disable, провайдер не '
     'выбран, провайдер остывает после 429', 'non_atomic'),
    ('inference_request_generation', inference_request_generation,
     'запустить генерацию агента, как от новой чужой реплики в ленте: true — поставлена (на паузе мира — после '
     'снятия), false — не нужна или уже идёт', 'non_atomic'),
    ('inference_continue_generation', inference_continue_generation,
     'доделать полуответ агента: следующая генерация продолжает его в том же сообщении способом карточки модели, '
     'начав с prefix (если дан); ответ — последний собственный в ленте агента; true — поставлена, false — модель продолжать не умеет, генерация '
     'не нужна или уже идёт', 'non_atomic'),
    ('inference_abort_generation', inference_abort_generation,
     'вежливо прервать идущую генерацию агента: полученное остаётся с пометкой interrupted, повторов нет; true — '
     'генерация была и прервана, false — генерации не было', 'async'),
    ('inference_get_model_prices', inference_get_model_prices,
     'цены модели провайдера за 1 млн токенов: input, output, cached_read, cache_write, currency, date, source '
     '(карточка или запись оператора); модель не задана — модель провайдера по умолчанию; цен нет — None',
     'non_atomic'),
    ('inference_set_newborn_economy', inference_set_newborn_economy,
     'уровень экономии для новорождённых агентов провайдера (надстройка в памяти, None — снять): пишется агенту в '
     'регулировку при рождении, если выше действующего; живых агентов не задевает', 'atomic'),
    ('inference_get_provider_budget_info', inference_get_provider_budget_info,
     'бюджет и квоты провайдера по имени: остатки лимитов, остывание, известные квоты и расписание', 'atomic'),
    ('inference_get_metrics', inference_get_metrics,
     'снимок банка метрик агента по id активности: последняя отправка, счётчики сборки, паспорт последней генерации, '
     'разрезы по провайдеру и модели; агент ещё не генерировал — пустой словарь', 'atomic'),
    ('inference_get_provider_metrics', inference_get_provider_metrics,
     'не-агентные метрики провайдера по имени: остывание после 429, остатки лимитов, счёт обрывов', 'atomic'),
    ('inference_get_child_context_window', inference_get_child_context_window,
     'окно контекста модели, которую получит ребёнок активности с такими регулировками (provider, target_model, '
     'параметры) — селекция по наследуемым регулировкам родословной без активности и без побочек', 'non_atomic'),
    ('inference_get_provider_count', inference_get_provider_count,
     'сколько провайдеров можно назвать агенту: пригодные (включён, у облачного есть токен) и рекламируемые '
     '(advertise) — для анонса в описаниях тулов', 'atomic'),
    ('inference_flat_chunks', inference_flat_chunks,
     'куски сообщения для плоского списка: метка говорящего («ты», user, результат тула, подпись inference.from, id '
     'агента) отдельным текстовым куском впереди, потом куски сообщения; self_agent_id — чьи реплики «ты» (None — без '
     '«ты»); правило — одно с подписью отправителя в запросе', 'non_atomic'),
    ('inference_get_provider_list', inference_get_provider_list,
     'провайдеры, которые можно назвать агенту, кортежем словарей: name, family, placement, default_model, models, '
     'default (умолчание системы) — для анонса в описаниях тулов', 'atomic'),
)
