# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Прогон политики конвертации по чанкам диапазона (арх §7.3–§7.4; ТЗ 2.2г §1 п.2–7): каждый чанк → готовая форма
для сборщика запроса — текст, нативное вложение, заглушка (видимая форма исходного чанка) или ничего.

Данные условия — словарь: `chunk` — сам чанк (утверждения `chunk.*` и распознавания контент-модулей работают
по нему как есть), `type` — тип по байтам (дверь распознавания ядра; не распознан или неоднозначен — подсказка чанка),
`provider`, `model` (`name`, `modalities`, `limits`, `accepted_types`), `economy` и `accepts_type` (тип чанка входит в
`model.accepted_types`), `modules` — список загруженных модулей. Правила — по порядку уровней, первое сработавшее
применяется. Результат `convert_*` — новый чанк, он прогоняется заново; терминалы — действия без конвертации и «эффектор
вернул тот же чанк» (как `pass_through`). Если маршрут не найден, эффектор отказал или результат не прошёл
`result_when` (то же окружение с новым чанком), пробуется следующее правило на прежнем чанке.
`final_when` откладывает принятие до готовой формы. Одну такую ветку можно попробовать в пределах оставшихся
переходов. При её отклонении исходный чанк ветки и счётчик переходов восстанавливаются, а проверка идёт дальше
по текущему списку. Условие видит итоговый чанк, его форму (`form`) и вход ветки (`branch_input`).
`result_note` добавляет в текстовую или нативную форму строку из полулокальной меты результата успешного звена.
Заметки отклонённой ветки отбрасываются вместе с её формой.
Потолок принятых переходов — `[multimodal.policy].max_passes`: превышен — ERROR
`inference.policy_pass_cap` с цепочкой правил, генерация не запускается (как у действия `error`).

Сменился формат (итоговый чанк — другого типа, чем исходный) — у текстовой и нативной формы подпись `note`
(`[render].converted_note`, ТЗ 2.2д §3): модель знает, что видит не оригинал. Инференс типов не знает — подпись общая,
по двум типам; у заглушки и выброса подписи нет.

Кеш форм учитывает чанк, состав модулей, провайдера с семейством, модель с модальностями, MIME, пределы и экономию: хранит
итоговый чанк, байты нативного вложения читаются при каждой сборке (менеджер блоков вправе охладить тело). В снимок не
входит."""
import dataclasses
import re

from kernel.activities.errors import ActivityNotFoundError
from kernel.entities.chunks import ATTACHMENT_ID_MARKER, BinaryChunk, TextChunk
from kernel.entities.message import ChunkStub
from kernel.entities.meta import AREA_SEMILOCAL
from kernel.entities.predicates import ID_STARTS_WITH, MessagePredicate, SearchOptions
from kernel.multimodal import MultimodalError
from kernel.notifications import SEVERITY_ERROR, SEVERITY_WARNING
from modules.inference import state
from modules.inference.conversion import levels, rules
from modules.inference.providers.families import base as families

PASS_CAP = 'inference.policy_pass_cap'
CHUNK_ERROR = 'inference.policy_chunk_error'
ACTION_FAILED = 'inference.policy_action_failed'
FORM_TEXT = 'text'
FORM_NATIVE = 'native'
FORM_STUB = 'stub'
FORM_DROP = 'drop'
OCTET_STREAM = 'application/octet-stream'
#: Подстановка `{{путь}}` в параметрах действия (статичный шаблон кода).
_SUBSTITUTION = re.compile(r'\{\{\s*([A-Za-z_][\w.]*)\s*\}\}')
#: Свойства чанка, видимые подстановкой `{{chunk.*}}`.
CHUNK_FIELDS = ('type_hint', 'size', 'visible_name', 'extension')
#: Подпись звена выражает краткий результат и не превращается в самостоятельный документ.
RESULT_NOTE_LIMIT = 600


@dataclasses.dataclass(frozen=True)
class Form:
    """Готовая форма чанка для сборщика: вид, текст (у текста и заглушки), подсказка типа и байты (у нативного), имя —
    видимая форма исходного чанка."""
    kind: str
    text: str = ''
    media_type: str = ''
    data: bytes = b''
    name: str = ''
    note: str = ''
    converted: bool = False


class PolicyChunkError(Exception):
    """Чанк получил `error` — правилом или потолком проходов: генерация по этому диапазону не запускается."""

    def __init__(self, chunk, chain, reason):
        super().__init__(f'чанк {chunk.visible_name}: {reason} (правила: {", ".join(chain) or "—"})')
        self.chain = tuple(chain)


def is_text(chunk):
    return isinstance(chunk, TextChunk)


async def content_type_async(ctx, chunk):
    """Тип чанка для политики: у бинарного — по байтам, не распознан или неоднозначен — подсказка."""
    hint = (chunk.type_hint or '').casefold()
    if is_text(chunk):
        return hint or rules.TEXT_PLAIN
    detection = await ctx.kernel_detect_content_type_or_ambiguity_async(chunk, chunk.extension)
    return detection.content_type or hint or OCTET_STREAM


async def typed_async(ctx, chunk, content_type):
    """Чанк, чья подсказка совпадает с типом по байтам: эффекторы принимают вход по подсказке. Иначе — копия с верной
    подсказкой на том же блоке (байты не читаются и не копируются)."""
    if is_text(chunk) or (chunk.type_hint or '').casefold() == content_type:
        return chunk
    return ctx.kernel_copy_chunk_atomic(chunk, type_hint=content_type)


def _resolve(path, data):
    parts = path.split('.')
    value = data
    for index, part in enumerate(parts):
        if index == 1 and parts[0] == 'chunk':
            return getattr(value, part, None) if part in CHUNK_FIELDS else None
        value = value.get(part) if isinstance(value, dict) else None
        if value is None:
            return None
    return value


def _substitute(value, data):
    if isinstance(value, dict):
        return {key: _substitute(item, data) for key, item in value.items()}
    if isinstance(value, list):
        return [_substitute(item, data) for item in value]
    if not isinstance(value, str) or '{{' not in value:
        return value
    whole = _SUBSTITUTION.fullmatch(value.strip())
    if whole:
        return _resolve(whole.group(1), data)
    return _SUBSTITUTION.sub(lambda found: str(_resolve(found.group(1), data)), value)


def parameters_of(rule, data):
    """Подставить параметры и взять указанные правилом ключи. Пропущенные поля получает схема эффектора.

    Отсутствующий раздел даёт пустую таблицу. Значение другого типа делает правило неисполнимым."""
    if rule.parameters is None:
        return {}
    value = _substitute(rule.parameters, data)
    if value is None:
        return {}
    if not isinstance(value, dict):
        return None
    if rule.parameter_keys:
        return {key: value[key] for key in rule.parameter_keys if key in value}
    return value


def _failed(ctx, rule, reason):
    if state.POLITICS_WARNED.try_add((rule.label, reason), True):
        ctx.kernel_notify_atomic(SEVERITY_WARNING, ACTION_FAILED, {
            'text': f'правило {rule.label} не исполнено: {reason}; прогон идёт к следующему правилу', 'rule': rule.label})


def _route(ctx, content_type, targets):
    """Самая дешёвая цепочка из `content_type` в один из `targets` (цена маршрутизатора: 1000 × lossy + Σ cost; при
    равенстве — порядок целей) либо `None`."""
    best = None
    for target in targets:
        try:
            chain = ctx.kernel_find_route_non_atomic(content_type, target)
        except MultimodalError:
            continue                                     # в эту цель маршрута нет
        if best is None or chain.cost < best.cost:
            best = chain
    return best


def _targets(rule, data):
    return (rule.target,) if rule.target else data['model']['accepted_types']


async def _convert_async(ctx, rule, chunk, content_type, data, *, failed=None):
    """`(вход, результат)` конвертации или `None` — не вышло (правило не сработало). Вход — чанк с подсказкой по
    байтам: эффектор, вернувший его, вернул «тот же чанк». `convert_auto` без цели — в ближайший тип, который модель
    ест; тип уже съедобен — «тот же чанк»."""
    parameters = {}
    try:
        if rule.kind == rules.CONVERT_DIRECT:
            if ctx.kernel_get_effector_atomic(rule.effector) is None:
                _failed(ctx, rule, f'эффектора «{rule.effector}» нет')
                return None
            overrides = parameters_of(rule, data)
            if overrides is None:
                _failed(ctx, rule, 'параметры после подстановки — не таблица')
                return None
            if overrides:
                parameters[rule.effector] = overrides
            chain = ctx.kernel_build_chain_atomic([rule.effector])
        else:
            targets = _targets(rule, data)
            if content_type in targets:
                return chunk, chunk
            chain = _route(ctx, content_type, targets)
            if chain is None:
                return None
    except MultimodalError:
        return None
    attempt = (chunk.id, chain.names, parameters)
    if failed is not None and attempt in failed:
        return None
    try:
        given = await typed_async(ctx, chunk, content_type)
        return given, await chain.run_async(given, parameters)
    except MultimodalError:
        if failed is not None:
            failed.append(attempt)
        return None                                      # цепочка отказала: тело ядро уже доложило на своей границе


async def _final_async(ctx, chunk, content_type, original, family):
    """Терминал «отдать как есть»: текст — текстом; бинарный — нативно, если семейство умеет этот тип, иначе
    заглушкой."""
    if is_text(chunk):
        return Form(FORM_TEXT, text=chunk.text)
    if family.delivers(content_type):
        return Form(FORM_NATIVE, media_type=content_type, name=original.visible_name)
    return Form(FORM_STUB, text=original.visible_name, name=original.visible_name)


async def _as_text_async(chunk):
    if is_text(chunk):
        return Form(FORM_TEXT, text=chunk.text)
    try:
        return Form(FORM_TEXT, text=bytes(await chunk.read_all_async()).decode('utf-8'))
    except UnicodeDecodeError:
        return None


async def _chunk_data_async(ctx, base, chunk):
    content_type = await content_type_async(ctx, chunk)
    return dict(base, chunk=chunk, type=content_type, accepts_type=content_type in base['model']['accepted_types'])


@dataclasses.dataclass(frozen=True)
class _Outcome:
    form: Form
    chunk: object
    operator_stop: bool = False


def _add_notes(outcome, notes):
    if not notes or outcome.form.kind not in (FORM_TEXT, FORM_NATIVE):
        return outcome
    note = '\n'.join(filter(None, (*notes, outcome.form.note)))
    return dataclasses.replace(outcome, form=dataclasses.replace(outcome.form, note=note))


def _result_note(chunk, name):
    """Отбор по области и владельцу: одноимённая мета другого происхождения не считается результатом звена."""
    if not name:
        return ''
    owner = name.partition('.')[0]
    return next((value.strip()[:RESULT_NOTE_LIMIT] for key, value in chunk.meta.pairs()
                 if key.area == AREA_SEMILOCAL and key.owner == owner and key.name == name
                 and isinstance(value, str)), '')


@dataclasses.dataclass
class _PolicyRun:
    ctx: object
    original: object
    policy: tuple
    base: dict
    family: object
    limit: int
    tried: bool = False

    async def _accepted_async(self, rule, outcome, input_chunk):
        if outcome.operator_stop:
            return True
        if outcome.form.kind not in (FORM_TEXT, FORM_NATIVE):
            return False
        data = await _chunk_data_async(self.ctx, self.base, outcome.chunk)
        data.update(form=outcome.form.kind, branch_input=input_chunk)
        return await self.ctx.kernel_check_assertion_tree_async(rule.final_tree, data) is True

    def _abort(self, code, reason, chain):
        self.ctx.kernel_notify_atomic(SEVERITY_ERROR, code, {
            'text': f'чанк {self.original.visible_name}: {reason}, генерация не запущена',
            'chunk': self.original.visible_name, 'rules': list(chain)})
        raise PolicyChunkError(self.original, chain, reason)

    async def walk_async(self, data, chain, *, trial=False):
        name = self.original.visible_name
        failed = [] if trial else None
        notes = []
        while True:
            chunk, content_type = data['chunk'], data['type']
            for rule in self.policy:
                if rule.text_only and not is_text(chunk):
                    continue
                if rule.tree is not None and await self.ctx.kernel_check_assertion_tree_async(
                        rule.tree, data) is not True:
                    continue
                if rule.kind == rules.PASS_THROUGH:
                    form = await _final_async(self.ctx, chunk, content_type, self.original, self.family)
                    return _add_notes(_Outcome(form, chunk), notes)
                if rule.kind == rules.PASS_THROUGH_AS_TEXT:
                    form = await _as_text_async(chunk)
                    if form is not None:
                        return _add_notes(_Outcome(form, chunk), notes)
                    continue
                if rule.kind == rules.STUB:
                    return _Outcome(Form(FORM_STUB, text=name, name=name), chunk, rule.operator)
                if rule.kind == rules.DROP:
                    return _Outcome(Form(FORM_DROP, name=name), chunk, rule.operator)
                if rule.kind == rules.ERROR:
                    self._abort(CHUNK_ERROR, f'правило {rule.label} дало error', chain + [rule.label])

                speculative = rule.final_tree is not None
                # На границе пробной ветки допустим терминал либо штатный convert_auto без смены чанка.
                if (trial or speculative) and len(chain) >= self.limit:
                    if rule.kind != rules.CONVERT_AUTO or content_type not in _targets(rule, data):
                        continue
                if speculative:
                    if self.tried:
                        continue
                    self.tried = True
                converted = await _convert_async(self.ctx, rule, chunk, content_type, data, failed=failed)
                if converted is None:
                    continue
                given, result = converted
                same = result.id == given.id
                candidate = data if result is chunk else await _chunk_data_async(self.ctx, self.base, result)
                if rule.result_tree is not None and await self.ctx.kernel_check_assertion_tree_async(
                        rule.result_tree, candidate) is not True:
                    continue
                note = _result_note(result, rule.result_note)
                if same:
                    form = await _final_async(self.ctx, given, content_type, self.original, self.family)
                    outcome = _Outcome(form, given)
                    if not speculative or await self._accepted_async(rule, outcome, chunk):
                        return _add_notes(outcome, [*notes, note] if note else notes)
                    continue

                if speculative:
                    outcome = await self.walk_async(candidate, chain + [rule.label], trial=True)
                    if await self._accepted_async(rule, outcome, chunk):
                        return _add_notes(outcome, [*notes, note] if note else notes)
                    continue
                if note:
                    notes.append(note)
                chain.append(rule.label)
                if len(chain) > self.limit:
                    self._abort(PASS_CAP, f'рекурсивный прогон политики превысил max_passes = {self.limit}', chain)
                data = candidate
                break
            else:
                return _Outcome(Form(FORM_STUB, text=name, name=name), chunk)


async def _run_async(ctx, original, policy, base, family):
    """Прогон одного чанка → `(форма, итоговый чанк)`."""
    data = await _chunk_data_async(ctx, base, original)
    run = _PolicyRun(ctx, original, policy, base, family, state.SETTINGS.multimodal.policy.max_passes)
    outcome = await run.walk_async(data, [])
    return outcome.form, outcome.chunk

def _limits_key(value):
    """Хешируемый снимок значений для кеша, с сохранением их типов."""
    if isinstance(value, dict):
        return (dict, tuple((key, _limits_key(child)) for key, child in sorted(value.items())))
    if isinstance(value, (list, tuple)):
        return (type(value), tuple(_limits_key(child) for child in value))
    return (type(value), value)


async def prepare_async(ctx, messages, provider, info, economy, *, activity_id=None):
    """Формы чанков диапазона `messages` → словарь «id чанка → `Form`» (у нативных — с байтами). `error` у чанка —
    `PolicyChunkError` (оповещение уже сделано)."""
    modules = levels.composition(ctx)
    policy = await levels.effective_async(ctx, provider.name, modules)
    family = families.family_of(provider.family)
    accepted_types = family.accepted_types(info.modalities)
    model = {'name': info.name, 'modalities': list(info.modalities), 'limits': dict(info.limits),
             'accepted_types': list(accepted_types)}
    base = {'provider': provider.name, 'model': model, 'economy': economy, 'modules': list(modules)}
    destination = (provider.name, provider.family, info.name, info.base_name, info.modalities, accepted_types,
                   _limits_key(model['limits']), economy)
    capacity = state.SETTINGS.multimodal.policy.cache_entries
    out = {}
    for message in messages:
        source_notes = set()
        for chunk in message.chunks:
            key = str(chunk.id)
            if key in out:
                continue
            cache_key = (key, modules, destination)
            found, entry = state.POLITICS_FORMS.try_get(cache_key)
            if found:
                form, final = entry
            else:
                form, final = await _run_async(ctx, chunk, policy, base, family)
                form = await _noted_async(ctx, form, chunk, final)
                _remember(cache_key, (form, final), capacity)
            if form.kind == FORM_NATIVE:
                form = dataclasses.replace(form, data=bytes(await final.read_all_async()))
            if form.kind != FORM_DROP:
                meta = chunk.meta.pairs()
                source = _saved_source_note(ctx, activity_id, meta) if activity_id is not None else ''
                caption = _compress_meta(meta, 'compress.attachment_caption')
                notes = [form.note]
                if isinstance(caption, str):
                    notes.append(caption)
                if source and source not in source_notes:
                    source_notes.add(source)
                    notes.append(source)
                if len(notes) > 1:
                    form = dataclasses.replace(form, note='\n'.join(filter(None, notes)))
            out[key] = form
    return out


async def _noted_async(ctx, form, original, final):
    """Форма с подписью о конвертации, если цепочка правил сменила формат чанка."""
    if form.kind not in (FORM_TEXT, FORM_NATIVE) or final.id == original.id:
        return form
    source = await content_type_async(ctx, original)
    target = form.media_type if form.kind == FORM_NATIVE else await content_type_async(ctx, final)
    if source == target:
        return form
    label = state.SETTINGS.render.converted_note.format(source=source, target=target)
    return dataclasses.replace(form, converted=True, note='\n'.join(filter(None, (label, form.note))))


def _compress_meta(pairs, name):
    return next((value for key, value in pairs if key.area == AREA_SEMILOCAL and key.owner == 'compress'
                 and key.name == name), None)


def attachment_label(chunk):
    """Copyable reference to the binary object placed in the conversation."""
    if isinstance(chunk, ChunkStub):
        return f'{ATTACHMENT_ID_MARKER}{chunk.id.value}.{chunk.extension}'
    return ATTACHMENT_ID_MARKER + chunk.attachment_reference


def _saved_source_note(ctx, activity_id, pairs):
    """Check that the preserved original can be addressed and belongs to the recorded source message."""
    ref = _compress_meta(pairs, 'compress.original_attachment')
    if ref is None:
        return ''
    unavailable = '[Saved source attachment unavailable.]'
    if not isinstance(ref, dict) or not all(isinstance(ref.get(key), str) and ref[key]
                                            for key in ('source', 'chunk', 'name')):
        return unavailable
    # In existing snapshots the extension is part of the stored visible name.
    _, separator, extension = ref['name'].rpartition('.')
    if not separator or not extension:
        return unavailable
    reference = f'{ref["chunk"]}.{extension}'
    try:
        resolved = ctx.kernel_resolve_binary_chunk_atomic(activity_id, reference)
        original = resolved.chunk
        if original is None or original.id.value != ref['chunk']:
            return unavailable
        predicate = MessagePredicate(chunk_id_condition=ID_STARTS_WITH, chunk_id_value=ref['chunk'])
        matches = ctx.kernel_collect_messages_ascending_atomic(activity_id, predicate, SearchOptions(snapshot=True))
    except ActivityNotFoundError:
        return unavailable
    for _, message in matches:
        info = _compress_meta(message.meta, 'compress.old_chunks.info')
        source = info.get('source', message.id.value) if isinstance(info, dict) else message.id.value
        if source != ref['source']:
            continue
        if any(isinstance(c, BinaryChunk) and c.id == original.id and c.extension == original.extension
               and c.body_token == original.body_token for c in message.chunks):
            return '[Saved source attachment]\n' + attachment_label(original)
    return unavailable


def _remember(key, value, capacity):
    """Ограниченный кеш: старые записи вытесняются первыми (очередь ключей)."""
    if capacity <= 0:
        return
    if state.POLITICS_FORMS.try_add(key, value):
        state.POLITICS_ORDER.enqueue(key)
    while state.POLITICS_FORMS.size() > capacity:
        ok, oldest = state.POLITICS_ORDER.try_dequeue()
        if not ok:
            break
        state.POLITICS_FORMS.try_remove(oldest)
