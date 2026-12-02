# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Пломба (П2 канона): сообщение агенту в высверленное место. Короткая (`FILL_TEXT_S`, ~40–80 токенов) — точная
инструкция из банка: был повтор, он вырезан, сделай следующий шаг или заверши задачу.

Сообщение: без автора, говорящий для инференса — «перехватчик зацикливаний» (`inference.author_override = user` и
`inference.from`, как замечания распознавателя); `no_forward` — пломба не уезжает результатом умершего агента
(`pitfalls.md` §0е); `loop_guard.incident` — номер инцидента (пломбу находят при рецидиве). Сжимается как обычное
сообщение (решение владельца 12.11, живучесть `RE_INJECT`). Ложится последней в такте и будит генерацию сама: инференс
видит чужую реплику. Антидубль — текст, уже применённый в инциденте, не берётся снова."""
from kernel.entities.chunks import TextChunk
from kernel.entities.message import Message
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.notifications import SEVERITY_WARNING
import os

from kernel.acts import names as act_names
from kernel.modules.model import FUNCTION_NON_ATOMIC
from modules.loop_guard import state, texts
from modules.loop_guard.lib import guardkit
from modules.loop_guard.treatments.base import INFERENCE, Treatment

AUTHOR_OVERRIDE_KEY = 'inference.author_override'
AUTHOR_OVERRIDE_USER = 'user'
FROM_KEY = 'inference.from'
NO_FORWARD_KEY = 'no_forward'
INCIDENT_KEY = 'loop_guard.incident'
CATS_FOLDER = os.path.join('banks', 'cats')
WORKSPACE_SEED_CATS_FOLDER = os.path.join('.workspace_seed', 'cats')
#: Картинки банка котиков: расширение → тип.
IMAGE_TYPES = {'png': 'image/png', 'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'webp': 'image/webp', 'gif': 'image/gif'}
PROVIDER_FUNCTION = 'inference_get_provider_for'
#: Знаков балласта длинной пломбы по умолчанию: ~900 токенов (4 знака на токен; с инструкцией и рамкой — около тысячи) — доза спеки (≥ ~1000).
DEFAULT_LONG_CHARS = 3600


def put(cure, text, chunks=None):
    """Пломба — в ленту агента последней (будит генерацию сама); `chunks` — готовые чанки вместо текста."""
    message = Message(tuple(chunks) if chunks is not None else (TextChunk(text),))
    message.meta.set(AREA_GLOBAL, AUTHOR_OVERRIDE_KEY, AUTHOR_OVERRIDE_USER)
    message.meta.set(AREA_GLOBAL, FROM_KEY, texts.first('from'))
    message.meta.set(AREA_GLOBAL, NO_FORWARD_KEY, True)
    message.meta.set(AREA_SEMILOCAL, INCIDENT_KEY, cure.number)
    cure.ctx.kernel_add_message_atomic(cure.agent_id, message)


def instruction(cure):
    index, text = texts.choose('heal_short', cure.used_before + tuple(cure.used))
    cure.used.append(index)
    return text


class FillTextShort(Treatment):
    name = 'fill_text_s'
    badge = 'pill'

    async def apply(self, cure, step):
        put(cure, instruction(cure))


class FillTextLong(Treatment):
    """Длинная пломба (`FILL_TEXT_L`, П2 канона): ~1000–1500 токенов — инструкция и РАЗНОРОДНЫЙ балласт (разнородное
    держит выход лучше монотонного [замер Kaplanski]): вступление «дальше — не относящийся к задаче текст», куски из
    банка `ballast` в случайном порядке, пока не набрано `chars` знаков, и замыкание «вернись к задаче». Объём — чтобы
    разорвать привычку к повтору: короткая инструкция с ней не справилась (это такт после короткой)."""
    name = 'fill_text_l'
    fallback = 'fill_text_s'
    badge = 'pill'

    async def apply(self, cure, step):
        ctx = cure.ctx
        target = int(step.get('chars', DEFAULT_LONG_CHARS))
        pieces = list(texts.variants('ballast'))
        chosen = []
        size = 0
        while pieces and size < target:
            index = min(int(ctx.kernel_random_float_atomic() * len(pieces)), len(pieces) - 1)
            piece = pieces.pop(index)
            chosen.append(piece)
            size += len(piece)
        _index, intro = texts.choose('ballast_intro')
        _index, outro = texts.choose('ballast_outro')
        put(cure, '\n\n'.join([instruction(cure), intro] + chosen + [outro]))


class SuggestPivot(Treatment):
    """Ситуационная петля (П3 канона): рецидив после сверла на потолке силы — причина не в контексте (недостижимая
    цель, неоднозначный тул, битый вход). Сверлить дальше бессмысленно: агенту — предложение сменить подход (другой
    способ, спросить, честно завершить с тем, что есть), оператору — WARNING `loop_guard.situational_loop`."""
    name = 'suggest_pivot'
    badge = 'pill'

    async def apply(self, cure, step):
        cure.ctx.kernel_notify_atomic(SEVERITY_WARNING, 'loop_guard.situational_loop',
                                      f'агент {cure.agent_id.value}: рецидив после сверла на потолке силы — причина не '
                                      f'в контексте (инцидент {cure.number}, детектор {cure.verdict.detector})')
        index, text = texts.choose('pivot', cure.used_before + tuple(cure.used))
        cure.used.append(index)
        put(cure, text)


class FillImage(Treatment):
    """Пломба-картинка (`FILL_IMAGE`, П2 канона; бренд-приём архитектора: «лечу съехавшие модели картинкой с
    котиками»): котик из банка с вариативной обёрткой «произошёл сбой — вот не относящаяся к задаче
    картинка — вернись к задаче». Одна картинка — около дозы длинной пломбы одним объектом. Модель агента картинок не
    видит (инференс: `accepted_types` у `inference_get_provider_for`) или банк пуст — длинная текстовая пломба.
    Антидубль — котик, уже показанный в инциденте, не берётся снова, пока есть другие."""
    name = 'fill_image'
    needs = (INFERENCE,)
    fallback = 'fill_text_l'
    badge = 'cat'

    def missing(self, cure):
        absent = super().missing(cure)
        if absent:
            return absent
        cats = state.CATS_WITH_WORKSPACE_SEED if state.SETTINGS.cats.use_workspace_seed else state.CATS
        if not cats:
            return 'картинок в банке котиков'
        ctx = cure.ctx
        functions = {info.name: info.function_class for info in ctx.kernel_get_module_public_functions_atomic(INFERENCE)}
        if functions.get(PROVIDER_FUNCTION) != FUNCTION_NON_ATOMIC:
            return 'сведений о модели у модуля инференса'
        picked = ctx.kernel_call_module_function_non_atomic(INFERENCE, PROVIDER_FUNCTION, cure.agent_id)
        accepted = set(picked.get('accepted_types') or ()) if isinstance(picked, dict) else set()
        cure.cat_choices = tuple(cat for cat in cats if cat[1] in accepted)
        if not cure.cat_choices:
            return 'зрения у модели агента'
        return ''

    async def apply(self, cure, step):
        ctx = cure.ctx
        used_paths = set(cure.used_before).union(cure.used)
        used = tuple(index for index, (path, _kind) in enumerate(cure.cat_choices) if f'cat:{path}' in used_paths)
        _index, (path, kind) = guardkit.pick(cure.cat_choices, used, ctx.kernel_random_float_atomic())
        cure.used.append(f'cat:{path}')
        image = await ctx.kernel_create_binary_chunk_from_file_async(path, type_hint=kind,
                                                                     extension=path.rsplit('.', 1)[-1].lower())
        _index, intro = texts.choose('cat_intro')
        _index, outro = texts.choose('cat_outro')
        put(cure, None, (TextChunk(intro), image, TextChunk(outro)))


def cats(ctx, folder):
    """Основной и дополненный банки. При совпадении имён берём картинку из основного."""
    list_dir = ctx.kernel_get_act_atomic(act_names.FS_DIR_LIST_ACT_NAME)
    primary = _cat_files(list_dir, os.path.join(folder, CATS_FOLDER))
    seed = _cat_files(list_dir, os.path.join(folder, WORKSPACE_SEED_CATS_FOLDER))
    return tuple(sorted(primary.values())), tuple(sorted((seed | primary).values()))


def _cat_files(list_dir, folder):
    try:
        entries = list_dir.run(folder).value
    except FileNotFoundError:
        return {}                                    # источник картинок может отсутствовать
    found = {}
    for entry in sorted(entries, key=lambda item: item.name):
        _stem, extension = os.path.splitext(entry.name)
        kind = IMAGE_TYPES.get(extension[1:].lower())
        if entry.is_file and kind is not None:
            found.setdefault(entry.name.casefold(), (os.path.join(folder, entry.name), kind))
    return found
