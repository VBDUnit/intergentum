# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Детекторы (П1 канона): реестр имя → экземпляр. Новый детектор — класс в своём файле и строка здесь; политика
включает его по имени, лечения о нём не знают."""
from modules.loop_guard.detectors.base import BRANCH_THINK
from modules.loop_guard.detectors.diversity import DiversityDetector
from modules.loop_guard.detectors.fuzzy import FuzzyDetector
from modules.loop_guard.detectors.literal import LiteralDetector
from modules.loop_guard.detectors.messages import MessagesDetector
from modules.loop_guard.detectors.suffix import SuffixDetector
from modules.loop_guard.detectors.think import ThinkDetector
from modules.loop_guard.detectors.tools import ToolsDetector

REGISTRY = {detector.name: detector for detector in (LiteralDetector(), SuffixDetector(), DiversityDetector(),
                                                     ThinkDetector(), MessagesDetector(), ToolsDetector(),
                                                     FuzzyDetector())}
#: Ветки лестницы, которые называют детекторы (политика может описать им свои лестницы).
BRANCHES = frozenset((BRANCH_THINK,))


def checks():
    """Имя → проверка параметров политики (для `guardkit.Policy.from_dict`)."""
    return {name: detector.check for name, detector in REGISTRY.items()}
