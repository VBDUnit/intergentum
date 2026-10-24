# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""
Сессии взаимодействия с диском (§8.1).

`with disk.open(serotonin_mult=...) as s:` — пачка операций под ОДНИМ общим
существом. Упорство (§2) копится поперёк операций, поэтому флуд правок в сессии
со временем «топит сам себя» (полноценная экономика — Этап 7; здесь структура).

Ключевые свойства (как договорились):
  - сессия = общее СУЩЕСТВО, а НЕ удержанный лок: каждая операция берёт RW-лок
    диска по-отдельности (fine-grained), иначе сессия сериализовала бы весь диск;
  - множитель серотонина задаётся при открытии сессии;
  - кортизол инициализируется от текущего следа диска (§16);
  - разовый вызов без сессии = авто-сессия из одной операции (LockedFileSystem).

Транзакции (атомарность/откат) НЕ делаем — только общее существо.

Creature — плейсхолдер вегетативного «существа»: на Этапе 7 заменится на Budget
из вегетативной системы. Пока копит `persistence` (упорство) и хранит множитель и
стартовый кортизол — чтобы структура сессии была на месте и тестировалась.
"""

from .vegetative import Budget, disk_limits, live_limits


class Creature:
    """Вегетативное существо сессии на настоящем Budget (лёгкий живой путь §13:
    min-1 за операцию + упорство за гейтом; экспоненты глубины на живом пути нет)."""

    def __init__(self, serotonin_mult: float = 1.0, base_cortisol: int = 0, limits=None):
        self.budget = Budget(limits or disk_limits(serotonin_mult=serotonin_mult))
        self.serotonin_mult = serotonin_mult
        self.base_cortisol = base_cortisol   # базовый уровень стресса от следа диска (§16)

    def tick(self, n: int = 1) -> None:
        """Один структурный шаг живого пути: min-1 + упорство (SerotoninExhausted
        при экстремальном флуде правок в сессии)."""
        self.budget.stress(n)

    @property
    def persistence(self) -> int:
        return self.budget._opcount

    @property
    def ops(self) -> int:
        return self.budget._opcount


class DiskSession:
    """Сессия поверх диска: общее существо + fine-grained замки по операциям.
    Каждая операция идёт через файловый API диска (disk.fs) — тот же протокол
    замков (Фаза A: RW-лок; Фаза B: полоса -> метаданные) и та же обработка
    мёртвого писателя; сессия добавляет только общее существо (бюджет)."""

    def __init__(self, disk, serotonin_mult: float = 1.0, limits=None):
        self._disk = disk
        self._fs = disk.fs
        # лимиты существа: по умолчанию под ёмкость диска (чтение больших файлов в
        # сессии не должно ложно бить в кортизол); кастомные — как передали (тесты).
        if limits is None:
            limits = live_limits(disk._volume_size, serotonin_mult)
        self.creature = Creature(serotonin_mult, base_cortisol=disk.current_footprint(),
                                 limits=limits)
        self._closed = False

    # --- контекст ---

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self._closed = True
        return False

    def _tick(self):
        if self._closed:
            raise RuntimeError("session is closed")
        self.creature.tick()

    # --- чтение (существо тикает) ---

    def read_file(self, path):
        self._tick()
        return self._fs.read_file(path, budget=self.creature.budget)

    def listdir(self, path="/"):
        self._tick()
        return self._fs.listdir(path)

    def exists(self, path):
        self._tick()
        return self._fs.exists(path)

    def isdir(self, path):
        self._tick()
        return self._fs.isdir(path)

    def stat(self, path):
        self._tick()
        return self._fs.stat(path)

    # --- запись (существо тикает) ---

    def write_file(self, path, data):
        self._tick()
        return self._fs.write_file(path, data, budget=self.creature.budget)

    def mkdir(self, path):
        self._tick()
        return self._fs.mkdir(path)

    def makedirs(self, path):
        self._tick()
        return self._fs.makedirs(path)

    def remove(self, path):
        self._tick()
        return self._fs.remove(path)

    def rmdir(self, path):
        self._tick()
        return self._fs.rmdir(path)

    def rename(self, src, dst):
        self._tick()
        return self._fs.rename(src, dst)
