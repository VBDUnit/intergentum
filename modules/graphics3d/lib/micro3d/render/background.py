# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""render.background — окружение и фон в рендере (АРХ_РЕНДЕР_МАТЕРИАЛЫ.md §22.6).

Разрешение параметров рендера: явный `ambient=` — сахар `Environment(ambient)` (как раньше), иначе
`scene.environment`, иначе лайтбокс по умолчанию (`default_environment`); `background=` — константа RGBA (прежний путь: `clear` элемента
`color`, бит-в-бит) или поле. Программа промахов (`MissProgram`) — скомпилированные поля фона и
видимого окружения; шаг сэмплов тайла вычисляет их на точке-промахе (`hit.Miss`) тем же графом, что
материалы. Нет поля фона и окружение невидимо — программы нет, промахи несут `clear`, как прежде.
"""
from ..core.colorspace import SRGB8_TO_LINEAR
from ..materials.environment import Background, Environment
from ..core.errors import MalformedError
from ..materials.envchain import prefilter_chain, transport_chain
from ..materials.lightbox import DefaultLightboxTexture
from ..materials.graph import CompiledField

#: фон разметки граней для агента (решение Дмитрия, АРХ §22.6): однотонный нейтральный серый
#: sRGB 0x50, непрозрачный — ни светлые, ни тёмные грани не теряют контур, фон не спорит с цветом
#: грани и номером. Значение кадра — линейное (в PNG станет ровно 0x50). Прочие режимы —
#: прозрачный фон (честная альфа 0): кадры ложатся в GUI поверх интерфейса.
MARKUP_BACKGROUND = (SRGB8_TO_LINEAR[0x50],) * 3 + (1.0,)


_DEFAULT_ENV = []


def default_environment():
    """Окружение сцены без своего (ТЗ_ОКРУЖЕНИЕ E6): студийный лайтбокс, в фоне не виден; средняя —
    `materials.lightbox.MEAN` (АРХ_ОКРУЖЕНИЕ §9). Один объект на процесс — растр, цепочка и выборка по
    важности строятся раз (ключи кэшей — по нему)."""
    if not _DEFAULT_ENV:
        _DEFAULT_ENV.append(Environment(DefaultLightboxTexture(), visible=False))
    return _DEFAULT_ENV[0]


def resolve(scene, ambient, background):
    """→ (Environment, Background | None)."""
    if ambient is not None:
        env = Environment.of(ambient)
    else:
        env = getattr(scene, "environment", None) or default_environment()
    return env, Background.of(background)


def reflection_chain(env, pkg, reflect, lighting, h):
    """Цепочка направленного окружения для растра — отражение (ТЗ_ОКРУЖЕНИЕ E3) и рассеянное по нормали
    (АРХ_ОКРУЖЕНИЕ §9, уровень r = 1.0) — или None: отражать нечего или не
    нужно: флаг рендерера выключен, свет прохода стандартный (разметка), окружение — константа
    (отражение константы = средняя: прежний путь бит-в-бит), средняя нулевая (явный `SkyLight`
    сам светит и бликует), поле без текстуры (цепочки нет — освещение средней)."""
    if not reflect or lighting == "default" or env is None or env.node is None:
        return None
    if not any(pkg.env):
        return None
    try:
        return transport_chain(prefilter_chain(env, h), h=h).oriented(pkg.axes)   # мип ≤ 1024; небо — в осях сцены
    except MalformedError:
        return None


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
