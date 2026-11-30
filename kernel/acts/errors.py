# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ошибки менеджера актов — диагностируемые, с именем акта и причиной (арх 041; навык `acts-manager` §3–§4)."""
from kernel.events.errors import vetoes_text


class ActRegistrationError(ValueError):
    """Гейт регистрации, удаления или затенения отверг запрос (имя акта и причина — в тексте)."""


class ActNotRegisteredError(LookupError):
    """Акта с таким именем нет для вызывающего: не зарегистрирован, удалён или невидим (чужой приватный)."""


class ActNotAllowedError(PermissionError):
    """Акт не входит в действующий скоуп разрешённых актов (флаг внешнего взаимодействия тула; арх 044 §3)."""


class ActProtocolError(TypeError):
    """Нарушение протокола акта: граница типов и размеров, второй вызов тела, тело не вернуло значение."""


class ActVetoedError(RuntimeError):
    """Акт отвергнут вето синхронного обработчика события «перед» или «после» — причины в `vetoes`."""

    def __init__(self, act, phase, vetoes):
        self.act = act
        self.phase = phase
        self.vetoes = tuple(vetoes)
        reasons = vetoes_text(self.vetoes)
        super().__init__(f'акт «{act}» отвергнут вето ({phase}): {reasons}')


class TalonError(KeyError):
    """Талон карантина не принят: неизвестен, погашен или предъявлен не тем, кому выдан."""

    def __str__(self):
        return self.args[0] if self.args else ''


class ActBlockedError(PermissionError):
    """Акт заблокирован (ТЗ блокировки актов §3): у акта есть хоть один держатель блокировки — новый вызов отказывает
    на шаге 1б конвейера, до кадра, границы, событий и тела. Текст держателей не называет; кому надо — дверь
    `kernel_get_act_blockers_atomic`."""


class ActRefusedError(Exception):
    """Намеренный отказ тела встроенного акта ядра: аргумент или состояние не по форме (вердикт (б) к вопросу 1 отчёта
    1.16). Отказ — честный ответ вызывающему, не поломка ядра: воронка ошибок его не докладывает. Тела ядра бросают
    наследников с прежним типом — вызывающий, ловивший `ValueError` или `TypeError`, работает как раньше."""


class ActRefusedValueError(ActRefusedError, ValueError):
    """Отказ тела акта ядра: значение не по форме."""


class ProcessTreeUnavailableError(ActRefusedValueError):
    """Талон процесса действителен, но у процесса нет группы, которую можно завершить."""


class ActRefusedPermissionError(ActRefusedError, PermissionError):
    """Отказ политики акта с объяснением причины для вызывающих, обрабатывающих ошибки доступа."""


class ActRefusedTypeError(ActRefusedError, TypeError):
    """Отказ тела акта ядра: тип не тот."""


class ActRefusedRuntimeError(ActRefusedError, RuntimeError):
    """Отказ тела акта ядра: состояние среды не позволяет (нет байтов среды, чужая платформа)."""
