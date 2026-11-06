# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.background — окружение и фон в рендере (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §22.6).

Разрешение параметров рендера: явный `ambient=` — сахар `Environment(ambient)` (как раньше), иначе
`scene.environment`, иначе 0.08; `background=` — константа RGBA (прежний путь: `clear` элемента
`color`, бит-в-бит) или поле. Программа промахов (`MissProgram`) — скомпилированные поля фона и
видимого окружения; шаг сэмплов тайла вычисляет их на точке-промахе (`hit.Miss`) тем же графом, что
материалы. Нет поля фона и окружение невидимо — программы нет, промахи несут `clear`, как прежде.
"""
from ..core.colorspace import SRGB8_TO_LINEAR
from ..materials.environment import Background, Environment
from ..materials.graph import CompiledField

#: прежняя яркость окружения по умолчанию
DEFAULT_AMBIENT = 0.08

#: фон разметки граней для агента (решение Дмитрия, АРХ §22.6): однотонный нейтральный серый
#: sRGB 0x50, непрозрачный — ни светлые, ни тёмные грани не теряют контур, фон не спорит с цветом
#: грани и номером. Значение кадра — линейное (в PNG станет ровно 0x50). Прочие режимы —
#: прозрачный фон (честная альфа 0): кадры ложатся в GUI поверх интерфейса.
MARKUP_BACKGROUND = (SRGB8_TO_LINEAR[0x50],) * 3 + (1.0,)


def resolve(scene, ambient, background):
    """→ (Environment, Background | None)."""
    if ambient is not None:
        env = Environment.of(ambient)
    else:
        env = getattr(scene, "environment", None) or Environment(DEFAULT_AMBIENT)
    return env, Background.of(background)


def clear_of(bg):
    """`clear` элемента `color`: константа фона или прозрачный ноль (поле пишется на промахах)."""
    if bg is not None and bg.node is None:
        return bg.constant
    return (0.0, 0.0, 0.0, 0.0)


def environment_mean(ambient):
    """Яркость окружения для освещения растра (RGB): число (прежний `ambient`) или Environment."""
    if isinstance(ambient, Environment):
        return ambient.mean
    a = float(ambient)
    return (a, a, a)


class MissProgram:
    """Поля промаха одного рендера: фон (display RGBA) и видимое окружение (scene RGB). Picklable —
    уходит воркерам в пакете; существо — процесса, вычисляющего тайл (`bind`)."""
    __slots__ = ("background", "environment", "explicit_bg")

    def __init__(self, bg_node, env_node, h, explicit_bg=False):
        self.background = CompiledField(bg_node, h) if bg_node is not None else None
        self.environment = CompiledField(env_node, h) if env_node is not None else None
        #: фон задан явно (константой или полем) — видимое окружение в `color` его не перекрывает
        self.explicit_bg = explicit_bg

    @classmethod
    def of(cls, env, bg, h):
        """None — промахам писать нечего (фон-константа и невидимое окружение)."""
        bg_node = bg.node if bg is not None else None
        env_node = env.radiance_node() if env.visible else None
        if bg_node is None and env_node is None:
            return None
        return cls(bg_node, env_node, h, explicit_bg=bg is not None)

    def bind(self, h):
        for f in (self.background, self.environment):
            if f is not None:
                f.bind(h)
