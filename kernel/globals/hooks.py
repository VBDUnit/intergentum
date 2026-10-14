# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Крючки менеджера для тел актов `global.var.*` — журнал изменений и происшествий (кладётся в карантин ядра).

Тела событий не рождают (арх 041 §7) и ядра не видят: запись в журнал (`note_change`) они делают под воротами
хранилища, в той же критической секции, что и само изменение, — порядок журнала равен порядку изменений по построению
(ТЗ 1.15ж, пакет 1.9: snap-04; очереди неблокирующие, замков не берут — иерархия ворот-листьев цела); сток будят
(`wake`) уже после отпуска ворот. Сток — задача менеджера: событие `global_var_changed_non_atomic` и зеркалирование (каталог событий,
строка 12: «тело задачи после акта»). Журнал — неблокирующая очередь слоя; будильник — побудка таймера стока
(потокобезопасна: `AsyncPeriodicTimer.poke` доставляет сигнал в поток цикла сам).

Заявки корню на толстые куски (ТЗ 1.14 §2.8; записка `design_process_rooms.md` §6) — тоже здесь: у ребёнка тело акта
отдаёт заявку отправителю волны (`send_fat_request`; поставил менеджер, когда стартовали каналы), у корня приём волны
кладёт её во входящие (`offer_fat_request`), фон корня забирает свои (`take_fat_requests`). Крючки знают, какие
хранилища в этом процессе свои (`adopt_stores`): заявка чужому хранилищу во входящие не попадает.
"""
import contextvars
import dataclasses

from kernel.globals.values import is_store_local_name
from sync.collections_concurrent import ConcurrentQueue

#: Изменение, которое сейчас пишется, не зеркалировать: оно применено из волны зеркалирования (анти-эхо по построению —
#: тело акта и применение идут в одном потоке) или это факт самого процесса (число ядер), а не состояние дерева.
SKIP_MIRROR = contextvars.ContextVar('globals_skip_mirror', default=False)


@dataclasses.dataclass(frozen=True, slots=True)
class GlobalRead:
    act: str
    names: tuple
    initiator: str


@dataclasses.dataclass(frozen=True, slots=True)
class GlobalChange:
    name: str
    value: object
    deleted: bool
    initiator: str
    previous: object = None
    has_previous: bool = False
    #: Не зеркалировать (применено из волны или факт процесса) — в событие идёт, в рассылку нет.
    mirrored: bool = False
    #: Поколение зеркала пары хранилищ после изменения (ТЗ 1.15ж, пакет 6.6); `None` — волной не едет.
    generation: int | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class FatRequest:
    """Заявка корню на толстый кусок: кто просит (pid + жетон старта), сколько байт нагрузки и ответчик запроса
    (`None` — заявка самого корня: он ждёт ответ на доске сам)."""

    pid: int
    token: int
    size: int
    responder: object = None


class GlobalsHooks:
    """Журнал изменений и происшествий + будильник стока; `want_previous` — нужна ли старая величина в событии."""

    __slots__ = ('_changes', '_reads', '_incidents', '_wake', 'want_previous', 'want_reads', '_sender', '_fat',
                 'snapshot_hooks')

    def __init__(self, wake, want_previous=False, want_reads=False):
        self._changes = ConcurrentQueue('globals.changes')
        self._reads = ConcurrentQueue('globals.reads')
        self._incidents = ConcurrentQueue('globals.incidents')
        self._wake = wake
        self.want_previous = want_previous
        self.want_reads = want_reads
        self._sender = None
        #: Крючок журнала снимков (1.15б): изменение глобальной уходит в журнал прямо из тела акта — не через сток
        #: (сток — задача цикла, а кадр могут снять и без цикла); ставит подсистема снимков.
        self.snapshot_hooks = None
        #: Идентичность своего хранилища → входящие заявки корню. Словарь заменяется целиком (одна запись ссылки) при
        #: подключении хранилищ и дальше только читается: фон корня берёт входящие под воротами хранилища, а они в
        #: иерархии замков листья — замок коллекции под ними нельзя; очереди — неблокирующие.
        self._fat = {}

    def note_read(self, act, names, initiator):
        self._reads.enqueue(GlobalRead(act, tuple(names), initiator))
        self._wake()

    def drain_reads(self):
        return self._reads.drain()

    @staticmethod
    def mirrors(name):
        """Уйдёт ли изменение имени волной зеркала: не применено из волны, не факт процесса, не значение хранилища.
        Тело акта спрашивает ДО изменения — по ответу хранилище растит поколение зеркала (ТЗ 1.15ж, пакет 6.6)."""
        return not SKIP_MIRROR.get() and not is_store_local_name(name)

    def note_change(self, name, value, deleted, initiator, previous=None, has_previous=False, *, generation=None):
        """Запись об изменении — под воротами хранилища (замков не берёт, не ждёт); побудка стока — `wake()` снаружи."""
        self._changes.enqueue(GlobalChange(name, value, deleted, initiator, previous, has_previous,
                                           SKIP_MIRROR.get(), generation))
        hooks = self.snapshot_hooks
        if hooks is not None:
            hooks.note_global_change(name, value, deleted, has_previous, previous)

    def wake(self):
        """Разбудить сток (после отпуска ворот)."""
        self._wake()

    def note_incident(self, code, text):
        self._incidents.enqueue((code, text))
        self._wake()

    def drain_changes(self):
        return self._changes.drain()

    def drain_incidents(self):
        return self._incidents.drain()

    def pending(self):
        return self._changes.size() + self._reads.size() + self._incidents.size()

    # --- заявки корню ---

    def adopt_stores(self, identities):
        """Хранилища этого процесса (корень создал или ребёнок подключил): идентичности `(имя, pid корня, жетон)`."""
        inboxes = dict(self._fat)
        for identity in identities:
            inboxes.setdefault(tuple(identity), ConcurrentQueue(f'globals.fat_inbox.{identity[0]}'))
        self._fat = inboxes

    def owns_store(self, identity):
        return tuple(identity) in self._fat

    def set_request_sender(self, sender):
        """Отправитель заявок запросом корню (ТЗ 1.15е §2.11): `sender(store, pid, token, need) → bool` — ответил ли
        корень к дедлайну; ставит менеджер глобальных, когда стартовали каналы (они стартуют позже него). Без него
        ребёнку заявку доставить некому."""
        self._sender = sender

    def send_fat_request(self, store, pid, token, need):
        """Ребёнок: заявка корню на толстый кусок — запросом из тела акта поточной тропой ящика (без замка ядра и
        без цикла событий); вернуть, ответил ли корень к дедлайну (ответ — на доске в сегменте)."""
        sender = self._sender
        if sender is None:
            from kernel.globals.errors import GlobalStoreStateError
            raise GlobalStoreStateError(f'хранилище «{store[0]}»: заявку корню на толстый кусок доставить некому — '
                                        f'у процесса нет канала к родителю (ядро подключено к сегменту по имени без '
                                        f'точки входа)')
        return sender(store, pid, token, need)

    def offer_fat_request(self, store, request):
        """Корень: заявка (с ответчиком или без) во входящие своего хранилища; чужому хранилищу — `False` (не
        обслуживается). Фон корня, не нашедший места на доске, кладёт заявку сюда же — до следующего прохода."""
        inbox = self._fat.get(tuple(store))
        if inbox is None:
            return False
        inbox.enqueue(request)
        return True

    def take_fat_requests(self, store):
        """Корень: забрать поступившие заявки своего хранилища (фон корня, под замком пула)."""
        inbox = self._fat.get(tuple(store))
        return inbox.drain() if inbox is not None else ()
