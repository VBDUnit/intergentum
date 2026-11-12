# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Детекторы (П1 канона): реестр имя → экземпляр. Новый детектор — класс в своём файле и строка здесь; политика
включает его по имени, лечения о нём не знают."""
from modules.loop_guard.detectors.literal import LiteralDetector
from modules.loop_guard.detectors.messages import MessagesDetector
from modules.loop_guard.detectors.suffix import SuffixDetector
from modules.loop_guard.detectors.tools import ToolsDetector

REGISTRY = {detector.name: detector for detector in (LiteralDetector(), SuffixDetector(), MessagesDetector(),
                                                     ToolsDetector())}


def checks():
    """Имя → проверка параметров политики (для `guardkit.Policy.from_dict`)."""
    return {name: detector.check for name, detector in REGISTRY.items()}
