# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дверь хоста либы `micro3d` без ядра (арх §3.2): её ставят в процессах, где ядра нет, — воркер пула эффекторов
(`effectors/common.prepare`) и воркер песочницы TyphonHeavy (подключатель `.facades/threed.py`). Файлы — только дверью
шрифтов (`fontgate.MicroimgDoor`: контракт двери micro3d тот же, что у microimg) с тем же фильтром прямо в ОС
(`fontgate.os_gate`, код внешней среды либы); сверх файлов — настройка и платформа. Записи (`write_file`) и часов
(`monotonic`) у двери нет: `save` и `render_progressive(seconds=)` модуль не зовёт (арх §3.1), без метода либа
отказывает. Процесс системы ставит свою дверь над актами (`host.door`) с той же частью без файлов (`BaseHost`).
Файл без импортов: его берут и процесс системы, и воркеры (подключатель фасада грузит его по пути файла), а либы
(`core.host` либы и `fontgate`) приходят аргументами — в воркере песочницы они загружены под своими именами."""

#: Настройки либы, которые она спрашивает у двери: системные шрифты включены (что видно — решает дверь шрифтов).
LIBRARY_SETTINGS = {'MICRO3D_SYSTEM_FONTS': '1'}
#: Семейство системы → имя платформы контракта двери либы.
#: Ключи — семейства `fontgate` (`WINDOWS`, `DARWIN`, `LINUX`).
LIBRARY_PLATFORMS = {'windows': 'win', 'darwin': 'darwin', 'linux': 'linux'}


class BaseHost:
    """Часть двери либы без файлов (контракт `micro3d.core.host`): настройка и платформа."""

    def __init__(self, system):
        self._platform = LIBRARY_PLATFORMS.get(system, 'linux')

    def setting(self, name):
        return LIBRARY_SETTINGS.get(name)

    def platform(self):
        return self._platform

    def gpu_allowed(self):
        """Видеокарту либе НЕ открывать (поставка 12.11, слой «GPU ОС»): либа ходит к ней своим процессом
        (`gpu/process.py`, `subprocess`) — из воркера пула и из песочницы; пока архитектор не решил, как это ложится на
        «процессы — только актами», рендерер видеокарты сам уходит на сканлайн (`GpuFallbackWarning`)."""
        # CANON-QUESTION: процесс GPU либы micro3d (subprocess из воркера пула / песочницы) — разрешить ли и как.
        return False


def install(host_module, fontgate):
    """Поставить дверь шрифтов процесса без ядра в либу (`host_module` — её `core.host`, `fontgate` — либа двери
    шрифтов), если файлы у неё ещё не идут через дверь шрифтов (дверь процесса системы второй раз не
    оборачивается)."""
    if getattr(host_module.get_host(), 'font_gate', False):
        return
    gate = fontgate.os_gate()
    host_module.set_host(fontgate.MicroimgDoor(gate, BaseHost(None if gate is None else gate.system)))
