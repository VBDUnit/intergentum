# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Политика стража (П5 канона loop_guard): объект из файла, ничего не исполняет. Держит включённость и пороги
детекторов, лестницу тактов (такт — список шагов-лечений), окна рецидива и режим «только смотреть».

Проверка — при загрузке, целиком: неизвестный детектор, неизвестное лечение, кривой порог — `PolicyError` с путём до
поля. Пороги детектора проверяет сам детектор (вызываемый `check(params) → params` из реестра вызывающего): либа не
знает, какие у него пороги. Профиль может наследовать другой (`extends`): словари сливаются вглубь, списки (лестница)
заменяются целиком."""
import dataclasses


class PolicyError(ValueError):
    """Политика негодна: путь до поля и что не так."""


@dataclasses.dataclass(frozen=True, slots=True)
class Step:
    """Шаг такта: имя лечения и его параметры (неизменяемые пары)."""
    name: str
    params: tuple = ()

    def get(self, key, default=None):
        return dict(self.params).get(key, default)


@dataclasses.dataclass(frozen=True, slots=True)
class Policy:
    name: str
    description: str
    observe: bool
    detectors: tuple            # пары (имя, параметры-словарь) включённых детекторов
    ladder: tuple               # такты: кортежи шагов
    windows: tuple              # пары (имя окна, число)
    max_drill: str = ''         # потолок силы сверла (имя уровня из `drill_levels` вызывающего)
    chronic_after: int = 0      # сколько инцидентов агента делают его хроником (0 — правила нет)
    chronic: tuple = ()         # шаги правила хроника (П2: база агента, а не такт)
    situational: tuple = ()     # шаги при ситуационной петле (рецидив после сверла на потолке)
    branches: tuple = ()        # пары (имя ветки, такты): своя лестница для своего вида петли (П5)

    def detector(self, name):
        """Параметры включённого детектора или `None` — выключен."""
        return dict(self.detectors).get(name)

    def branch_of(self, name):
        """Ветка, которой политика лечит петлю вида `name`: она сама, если описана, иначе основная (`''`)."""
        return name if name and name in dict(self.branches) else ''

    def ladder_of(self, branch):
        """Такты ветки (`''` или неописанная — основная лестница)."""
        return dict(self.branches).get(branch) or self.ladder

    def window(self, name):
        return dict(self.windows)[name]

    @classmethod
    def from_dict(cls, raw, *, detectors, treatments, windows, drill_levels=(), branches=()):
        """`detectors` — имя → `check(params) → params`; `treatments` — допустимые имена лечений; `windows` — имя окна →
        умолчание; `drill_levels` — имена уровней силы сверла от слабого к сильному (потолок политики — один из них,
        умолчание — самый сильный); `branches` — допустимые имена веток лестницы (виды петель, которые называют
        детекторы вызывающего). Сырые данные — уже слитые с родителем (`merge`)."""
        if not isinstance(raw, dict):
            raise PolicyError('политика: верх файла — словарь')
        meta = _section(raw, 'meta')
        name = meta.get('name')
        if not isinstance(name, str) or not name:
            raise PolicyError('meta.name: имя политики — непустая строка')
        description = meta.get('description', '')
        observe = raw.get('observe', False)
        if not isinstance(observe, bool):
            raise PolicyError('observe: да или нет')
        chosen = []
        for detector, params in _section(raw, 'detectors').items():
            if detector not in detectors:
                raise PolicyError(f'detectors.{detector}: такого детектора нет (есть: {", ".join(sorted(detectors))})')
            params = dict(params or {})
            enabled = params.pop('enabled', True)
            if not isinstance(enabled, bool):
                raise PolicyError(f'detectors.{detector}.enabled: да или нет')
            if not enabled:
                continue
            try:
                chosen.append((detector, detectors[detector](params)))
            except (TypeError, ValueError) as error:
                raise PolicyError(f'detectors.{detector}: {error}') from None
        ladder = raw.get('ladder')
        if not isinstance(ladder, list) or not ladder:
            raise PolicyError('ladder: лестница — непустой список тактов')
        tacts = tuple(_tact(index, tact, treatments) for index, tact in enumerate(ladder))
        windows_raw = _section(raw, 'windows')
        for key in windows_raw:
            if key not in windows:
                raise PolicyError(f'windows.{key}: такого окна нет (есть: {", ".join(sorted(windows))})')
        resolved = []
        for key, default in windows.items():
            value = windows_raw.get(key, default)
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise PolicyError(f'windows.{key}: целое больше нуля')
            resolved.append((key, value))
        max_drill = raw.get('max_drill_level', drill_levels[-1] if drill_levels else '')
        if drill_levels and max_drill not in drill_levels:
            raise PolicyError(f'max_drill_level: один из {", ".join(drill_levels)}; получено {max_drill!r}')
        chronic_raw = _section(raw, 'chronic')
        chronic_after = chronic_raw.get('after_incidents', 0)
        if isinstance(chronic_after, bool) or not isinstance(chronic_after, int) or chronic_after < 0:
            raise PolicyError('chronic.after_incidents: целое не меньше нуля')
        chronic = _tact('chronic', chronic_raw['steps'], treatments) if chronic_raw.get('steps') else ()
        situational = _tact('situational', raw['situational'], treatments) if raw.get('situational') else ()
        described = []
        for branch, ladder_raw in _section(raw, 'branches').items():
            if branch not in branches:
                raise PolicyError(f'branches.{branch}: такой ветки нет (есть: {", ".join(sorted(branches)) or "—"})')
            if not isinstance(ladder_raw, list) or not ladder_raw:
                raise PolicyError(f'branches.{branch}: лестница — непустой список тактов')
            described.append((branch, tuple(_tact(f'branches.{branch}[{index}]', tact, treatments)
                                            for index, tact in enumerate(ladder_raw))))
        return cls(name, str(description), observe, tuple(chosen), tacts, tuple(resolved), max_drill, chronic_after,
                   chronic, situational, tuple(described))


def _section(raw, key):
    value = raw.get(key, {})
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise PolicyError(f'{key}: словарь')
    return value


def _tact(index, tact, treatments):
    where = f'ladder[{index}]' if isinstance(index, int) else index
    if not isinstance(tact, list) or not tact:
        raise PolicyError(f'{where}: такт — непустой список шагов')
    steps = []
    for number, step in enumerate(tact):
        if not isinstance(step, dict) or not isinstance(step.get('do'), str):
            raise PolicyError(f'{where}[{number}]: шаг — словарь с полем do (имя лечения)')
        if step['do'] not in treatments:
            raise PolicyError(f'{where}[{number}].do: лечения «{step["do"]}» нет '
                              f'(есть: {", ".join(sorted(treatments))})')
        params = tuple(sorted((key, value) for key, value in step.items() if key != 'do'))
        steps.append(Step(step['do'], params))
    return tuple(steps)


def merge(base, override):
    """Слить сырые политики: словари — вглубь, прочее (списки, числа) — замена значением наследника."""
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = merge(merged[key], value)
        else:
            merged[key] = value
    return merged
