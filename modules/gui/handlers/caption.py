# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Свой заголовок ноды (решение владельца 29.10): глобальный ключ меты активности `gui.caption_override` — шаблон
текста; пишет кто угодно — это инструкция интерфейсу «покажи эту ноду так».

Шаблон рендерит шаблонизатор ядра — здесь, один раз при появлении или смене значения; готовый текст ложится
полулокальной метой модуля gui `gui.caption` на ту же активность, окно берёт его кадрами, как любую мету. Значение
удалили — `gui.caption` снимается. Подстановка `{{original}}` — название, которое окно показало бы само: оно зависит
от языка окна, поэтому бекенд кладёт вместо него метку `ORIGINAL`, а окно заменяет её своим названием.

Гонки: рендер асинхронный, две быстрые правки могут закончиться в обратном порядке. Готовый текст пишется, только если
шаблон в мете всё ещё тот, по которому рендерили (проверка и запись — без уступки управления между ними); поздний
рендер устаревшего шаблона ничего не пишет — свежий напишет свой."""
from kernel.entities.meta import AREA_GLOBAL, AREA_SEMILOCAL
from kernel.notifications import SEVERITY_WARNING
from kernel.render.errors import TextRenderError

from modules.gui import state

#: Событие «после» двери меты активности.
EVENT = 'after_kernel_change_activity_meta_atomic'
OVERRIDE = 'gui.caption_override'
CAPTION = 'gui.caption'
#: Метка исходного названия в готовом тексте — окно заменяет её своим названием на языке окна.
ORIGINAL = '⟦original⟧'
#: Потолок длины шаблона: заголовок ноды — строка, не документ.
TEMPLATE_MAX = 512


def _touched(payload):
    """Изменился ли шаблон в этой правке меты."""
    return any(change.area == AREA_GLOBAL and str(change.name).casefold() == OVERRIDE for change in payload.changes)


def on_activity_meta_changed(payload):
    """Синхронный обработчик (мета активностей меняется часто — счётчики, метки): шаблон не тронут — выход за одну
    проверку; тронут — задача модуля с рендером (шаблонизатор асинхронный, под замком ему не место)."""
    if not _touched(payload):
        return None
    activity = payload.carrier
    state.CTX.kernel_spawn_task_non_atomic(render_caption_async, activity, name=f'gui.caption:{activity.id.value}')
    return None


def _current(activity):
    found, value = activity.meta.try_get(AREA_GLOBAL, OVERRIDE)
    return value if found else None


async def render_caption_async(activity):
    """Шаблон активности → готовый текст в `gui.caption` (или снять его)."""
    ctx = state.CTX
    template = _current(activity)
    if template is None:
        activity.meta.try_delete(AREA_SEMILOCAL, CAPTION)
        return
    if not isinstance(template, str) or len(template) > TEMPLATE_MAX:
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.caption_template_invalid',
                                 {'activity': activity.id.value, 'reason': f'строка до {TEMPLATE_MAX} символов'})
        activity.meta.try_delete(AREA_SEMILOCAL, CAPTION)
        return
    try:
        text = await ctx.kernel_render_text_async(template, {'original': ORIGINAL})
    except TextRenderError as error:
        # автор шаблона ошибся — ответ мира для интерфейса, не поломка gui: громко, а нода — с прежним названием
        ctx.kernel_notify_atomic(SEVERITY_WARNING, 'gui.caption_template_invalid',
                                 {'activity': activity.id.value, 'reason': str(error)})
        if _current(activity) == template:
            activity.meta.try_delete(AREA_SEMILOCAL, CAPTION)
        return
    text = ' '.join(str(text).split())
    if _current(activity) != template:
        return   # шаблон сменился, пока рендерили: свежий рендер напишет свой текст
    found, old = activity.meta.try_get(AREA_SEMILOCAL, CAPTION)
    if not found or old != text:
        activity.meta.set(AREA_SEMILOCAL, CAPTION, text)
