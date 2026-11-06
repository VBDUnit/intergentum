# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Дерево файлов в кадрах снимков — модель, журнал и кадры (письмо сессии gui 27.10, решение архитектора 27.10: иерархия
файлов — часть мира и едет в кадрах I и P; содержимое файлов — никогда).

**Что в модели.** Записи рабочей папки и публичных (глобальных видимых) дисков: устойчивый целый id (переименование и
перенос его не меняют), родитель, вид (`d` папка · `f` файл · `l` ссылка · `w` корень «рабочая папка» · `v` корень
«публичный диск»), имя, размер, время создания и изменения (мкс эпохи; создание неизвестно — 0), флаги (1 скрытый ·
2 только чтение · 4 имя обрезано). У папки — дети по имени и число детей, не взятых в модель (потолок
`[snapshot_tree].max_entries`). Кормят модель обработчики наблюдателей ФС ядра и обходы `fs.tree.*` (`tree_scan.py`).

**Журнал.** Каждая правка модели — операция журнала со сквозным номером: `+` запись появилась, `~` изменилась, `>`
переехала или переименована, `-` удалена (с перечнем id поддерева), `u` у папки сменилось число невзятых детей. Нет ни
одного контекста захвата — журнал не пишется.

**Кадры — на контекст захвата.** У каждого контекста своя цепочка I/P, поэтому и свой учёт: какие записи ему отданы
(с ценой каждой), сколько бюджета занято, какие счётчики «ещё N» ему названы, до какой операции журнала он дошёл.
I — обход в ширину с корнями вперемешку (на каждом уровне — по одной записи от каждого корня по кругу: толстый диск не
съедает бюджет рабочей папки) до бюджета `[snapshot_tree].budget_bytes`; корни — всегда. P — операции журнала после
номера прошлого кадра, переведённые на учёт контекста: что включено — остаётся, пока существует; новое — если есть
место, иначе только счётчик своей папки; состав пересчитывается только на I. Операции, нужные контексту, уже срезаны
(журнал подрезан по самому отстающему с потолком `[snapshot_tree].journal_limit`) или цепочка контекста не сходится с
учётом — P с операцией `reset` и телом I. Контекст, который давно не снимали (`[snapshot_tree].context_idle_sec`),
забывается.

**Цена записи** — оценка сверху её размера в сериализации 078: `ENTRY_COST` на числа и обвязку кортежа плюс байты
имени (замер: обвязка кортежа с самыми длинными числами — 65 байт).

**Потоки.** Правят модель задачи модуля в цикле событий, читают — функции состояния под замком ядра в любом потоке.
Всё состояние модели — за одним замком слоя `sync/` (`Lock`, короткие секции без актов и без функций ядра внутри):
порядок захвата «замок ядра → замок модели», обратного не бывает. Словари внутри — обычные, потому что любой доступ к
ним идёт под этим замком (критическая секция, а не разделяемая коллекция)."""
from sync.base import holders_alive_sanity
from sync.locks import Lock

DIR, FILE, LINK, WORKDIR, VOLUME = 'd', 'f', 'l', 'w', 'v'
CONTAINERS = frozenset((DIR, WORKDIR, VOLUME))
ROOTS = frozenset((WORKDIR, VOLUME))
FLAG_HIDDEN, FLAG_READONLY, FLAG_CUT, FLAG_SEALED = 1, 2, 4, 8
#: Длина показываемого имени: длиннее — `NAME_LIMIT - 1` знаков и многоточие, флаг `FLAG_CUT`.
NAME_LIMIT = 512
ELLIPSIS = '…'
#: Оценка сверху цены записи в 078 без имени (числа до 2**62, кортеж из восьми полей).
ENTRY_COST = 72
#: Корни в кадре — раньше всех; порядок корней: рабочая папка, потом диски по имени.
ROOT_PARENT = 0

ADDED, CHANGED, MOVED, REMOVED, UNSTORED, LOOK = '+', '~', '>', '-', 'u', 'look'
RESET, MORE = 'reset', 'n'


class _Node:
    __slots__ = ('id', 'parent', 'kind', 'name', 'size', 'created', 'modified', 'flags', 'children', 'unstored',
                 'rec', 'price', 'ordered', 'look', 'icon')

    def __init__(self, node_id, parent, kind, name, size, created, modified, flags):
        self.id = node_id
        self.parent = parent
        self.kind = kind
        self.name = name
        self.size = size
        self.created = created
        self.modified = modified
        self.flags = flags
        self.children = {} if kind in CONTAINERS else None
        self.unstored = 0
        self.ordered = None                  # кеш детей в порядке обхода: сброс при смене состава или имён
        self.look = None                     # значок папки из описания: (байты, тип) либо None
        self.icon = None                     # имя файла значка в папке (описание и значок в дереве не показываются)
        self.touch()

    def touch(self):
        """Запись кадра и её цена — заранее, при правке модели (задача модуля), а не при сборе кадра под замком
        ядра."""
        name, cut = display_name(self)
        self.rec = (self.id, self.parent, self.kind, name, self.size, self.created, self.modified, self.flags | cut)
        self.price = ENTRY_COST + len(name.encode('utf-8')) + (len(self.look[0]) if self.look else 0)


class _View:
    """Учёт одного контекста захвата: отданные записи `id → цена`, занято, названные счётчики, номер журнала."""
    __slots__ = ('included', 'used', 'more', 'seq', 'sent', 'seen')

    def __init__(self, seq, seen):
        self.included = {}
        self.used = 0
        self.more = {}
        self.seq = seq                       # до какой операции журнала учёт доведён
        self.sent = seq                      # номер журнала в последнем отданном контексту теле
        self.seen = seen


def display_name(node):
    """Показываемое имя и флаг обрезки: у корня рабочей папки — абсолютный путь целиком."""
    if node.kind != WORKDIR and len(node.name) > NAME_LIMIT:
        return node.name[:NAME_LIMIT - 1] + ELLIPSIS, FLAG_CUT
    return node.name, 0


def record(node):
    return node.rec


def cost(node):
    return node.price


def _order(node):
    """Порядок детей в обходе: папки раньше файлов, дальше по имени без регистра."""
    return (node.kind not in CONTAINERS, node.name.casefold(), node.name)


class TreeModel:
    def __init__(self, budget, max_entries, journal_limit, idle, fold_case=False):
        self._lock = Lock('files.tree')
        #: Файловая система без различения регистра (Windows, macOS по умолчанию; письмо gui 06.11): дети папки
        #: сопоставляются по `casefold`, а в записи хранится настоящее имя — с диска, как его отдал листинг.
        self._fold = fold_case
        self._budget = budget
        self._max_entries = max_entries
        self._journal_limit = journal_limit
        self._idle = idle
        self._nodes = {}
        self._roots = []
        self._next_id = 1
        self._journal = []
        self._floor = 0                      # номер операции перед первой в журнале
        self._seq = 0                        # номер последней операции
        self._views = {}
        self._cut = False                    # последнее объявленное состояние «дерево обрезано»
        self._composed = None                # последний сбор I: (номер журнала, тело, учёт, счётчики)

    def _held(self):
        return self._lock.held(holders_alive_sanity(self._lock))

    # --- правка модели (задачи модуля) ---

    def _log(self, op):
        self._seq += 1
        if self._views:
            self._journal.append(op)
        else:
            self._floor = self._seq

    def _key(self, name):
        """Ключ ребёнка в папке: имя как есть, а без различения регистра — `casefold`."""
        return name.casefold() if self._fold else name

    def _new(self, parent, kind, name, size, created, modified, flags):
        node = _Node(self._next_id, parent, kind, name, size, created, modified, flags)
        self._next_id += 1
        self._nodes[node.id] = node
        return node

    def add_root(self, kind, name, size):
        """Новый корень (рабочая папка или публичный диск) → id."""
        with self._held():
            node = self._new(ROOT_PARENT, kind, name, size, 0, 0, 0)
            self._roots.append(node.id)
            self._roots.sort(key=lambda root: (self._nodes[root].kind != WORKDIR, self._nodes[root].name.casefold()))
            self._log((ADDED, node.id))
            return node.id

    def remove_root(self, root_id):
        with self._held():
            if root_id in self._nodes:
                self._roots.remove(root_id)
                self._drop(root_id)

    def _drop(self, node_id):
        node = self._nodes[node_id]
        gone = []
        stack = [node]
        while stack:
            current = stack.pop()
            gone.append(current.id)
            if current.children:
                stack.extend(self._nodes[child] for child in current.children.values())
        for each in gone:
            del self._nodes[each]
        parent = self._nodes.get(node.parent)
        if parent is not None:
            parent.children.pop(self._key(node.name), None)
            parent.ordered = None
        self._log((REMOVED, node_id, node.parent, tuple(gone)))

    def child(self, parent_id, name):
        """id ребёнка папки по имени; нет папки или ребёнка — `None`."""
        with self._held():
            parent = self._nodes.get(parent_id)
            if parent is None or not parent.children:
                return None
            return parent.children.get(self._key(name))

    def resolve(self, root_id, parts):
        """id записи по пути от корня (кортеж имён); нет — `None`."""
        with self._held():
            node = self._nodes.get(root_id)
            for part in parts:
                if node is None or not node.children:
                    return None
                node = self._nodes.get(node.children.get(self._key(part)))
            return None if node is None else node.id

    def lineage(self, node_id):
        """Запись → `(id корня, имена от корня, вид)`; нет такой — `None`. Имена — полные, не обрезанные для кадра."""
        with self._held():
            node = self._nodes.get(node_id)
            if node is None:
                return None
            kind, names = node.kind, []
            while node.parent != ROOT_PARENT:
                names.append(node.name)
                node = self._nodes.get(node.parent)
                if node is None:
                    return None
            return node.id, tuple(reversed(names)), kind

    def kind_of(self, node_id):
        with self._held():
            node = self._nodes.get(node_id)
            return None if node is None else node.kind

    def mark(self, node_id, sealed, look, icon):
        """Описание папки (письмо сессии gui 30.10): «запечатана» — флаг `FLAG_SEALED`, значок — `(байты, тип)` или
        `None`, имя файла значка. Только у обычной папки; не менялось — журнал не пишется."""
        with self._held():
            node = self._nodes.get(node_id)
            if node is None or node.kind != DIR:
                return
            node.icon = icon
            flags = node.flags | FLAG_SEALED if sealed else node.flags & ~FLAG_SEALED
            changed_flags = flags != node.flags
            changed_look = look != node.look
            if not changed_flags and not changed_look:
                return
            node.flags, node.look = flags, look
            node.touch()
            if changed_flags:
                self._log((CHANGED, node.id))
            if changed_look:
                self._log((LOOK, node.id))

    def inside_sealed(self, root_id, parts):
        """Путь (имена от корня) лежит внутри запечатанной папки — события оттуда дереву не нужны."""
        with self._held():
            node = self._nodes.get(root_id)
            for part in parts[:-1]:
                if node is None or not node.children:
                    return False
                node = self._nodes.get(node.children.get(self._key(part)))
                if node is not None and node.flags & FLAG_SEALED:
                    return True
            return False

    def icon_of(self, node_id):
        with self._held():
            node = self._nodes.get(node_id)
            return None if node is None else node.icon

    def put(self, parent_id, name, kind, size, created, modified, flags):
        """Ребёнок папки появился или изменился → его id (`None` — папки нет либо модель полна: тогда ребёнок
        засчитан в невзятые). Смена вида (файл ↔ папка) — удаление и новая запись."""
        with self._held():
            return self._put(parent_id, name, kind, size, created, modified, flags)

    def _put(self, parent_id, name, kind, size, created, modified, flags):
        parent = self._nodes.get(parent_id)
        if parent is None or parent.children is None:
            return None
        existing = parent.children.get(self._key(name))
        if existing is not None:
            node = self._nodes[existing]
            if node.kind == kind:
                created = node.created if not created else created
                flags |= node.flags & FLAG_SEALED       # «запечатана» ставит описание папки (`mark`), не обход
                if node.name != name:                   # без различения регистра: переименование только регистра
                    node.name = name
                    node.touch()
                    parent.ordered = None
                    self._log((MOVED, node.id, parent_id))
                if (node.size, node.created, node.modified, node.flags) != (size, created, modified, flags):
                    node.size, node.created, node.modified, node.flags = size, created, modified, flags
                    node.touch()
                    self._log((CHANGED, node.id))
                return node.id
            self._drop(existing)
        if len(self._nodes) >= self._max_entries:
            parent.unstored += 1
            self._log((UNSTORED, parent_id))
            return None
        node = self._new(parent_id, kind, name, size, created, modified, flags)
        parent.children[self._key(name)] = node.id
        parent.ordered = None
        self._log((ADDED, node.id))
        return node.id

    def remove(self, parent_id, name):
        """Ребёнок папки исчез (папка — целиком) → был ли он в модели."""
        with self._held():
            parent = self._nodes.get(parent_id)
            existing = None if parent is None or not parent.children else parent.children.get(self._key(name))
            if existing is None:
                return False
            self._drop(existing)
            return True

    def move(self, node_id, new_parent_id, new_name):
        """Запись переехала и/или переименована (поддерево едет само); занятое имя на месте прибытия — заменяется.
        → удалось ли (нет записи или папки прибытия — `False`)."""
        with self._held():
            node = self._nodes.get(node_id)
            target = self._nodes.get(new_parent_id)
            if node is None or target is None or target.children is None or node.kind in ROOTS:
                return False
            ancestor = target
            while ancestor is not None:                 # папку в саму себя не переносят
                if ancestor.id == node_id:
                    return False
                ancestor = self._nodes.get(ancestor.parent)
            occupant = target.children.get(self._key(new_name))
            if occupant is not None and occupant != node_id:
                self._drop(occupant)
            old_parent = node.parent
            self._nodes[old_parent].children.pop(self._key(node.name), None)
            self._nodes[old_parent].ordered = None
            node.parent, node.name = new_parent_id, new_name
            node.touch()
            target.children[self._key(new_name)] = node_id
            target.ordered = None
            self._log((MOVED, node_id, old_parent))
            return True

    def sync_children(self, parent_id, listing):
        """Состав папки по свежему обходу: `listing` — `{имя: (вид, размер, создан, изменён, флаги)}` всех её детей;
        чего нет — удаляется, что есть — добавляется или обновляется → `{имя: id}` взятых папок (для обхода вглубь).
        Модель полна — новые дети засчитываются в невзятые."""
        with self._held():
            parent = self._nodes.get(parent_id)
            if parent is None or parent.children is None:
                return {}
            present = {self._key(name) for name in listing}
            for key in [key for key in parent.children if key not in present]:
                self._drop(parent.children[key])
            folders = {}
            missed = 0
            for name, (kind, size, created, modified, flags) in listing.items():
                if self._key(name) not in parent.children and len(self._nodes) >= self._max_entries:
                    missed += 1
                    continue
                node_id = self._put(parent_id, name, kind, size, created, modified, flags)
                if node_id is not None and kind in CONTAINERS:
                    folders[name] = node_id
            if parent.unstored != missed:
                parent.unstored = missed
                self._log((UNSTORED, parent_id))
            return folders

    # --- кадры (функции состояния под замком ядра) ---

    def _forget_idle(self, now):
        for context_id in [key for key, view in self._views.items() if now - view.seen > self._idle]:
            del self._views[context_id]

    def _trim(self):
        """Журнал — по самому отстающему живому контексту, не длиннее потолка (отставшие получат `reset`)."""
        floor = min((view.seq for view in self._views.values()), default=self._seq)
        floor = max(floor, self._seq - self._journal_limit, self._floor)
        if floor > self._floor:
            del self._journal[:floor - self._floor]
            self._floor = floor

    def _more(self, view, node):
        if node.children is None:
            return 0
        included = view.included
        return sum(1 for child in node.children.values() if child not in included) + node.unstored

    def _compose(self, view):
        """Обход в ширину с корнями вперемешку до бюджета → тело I; учёт контекста — заново. Без правок модели с
        прошлого сбора — тот же сбор (копия учёта): у нескольких контекстов и у I по интервалу в тихой ФС он один."""
        cached = self._composed
        if cached is not None and cached[0] == self._seq:
            _seq, body, included, more = cached
            view.included = dict(included)
            view.more = dict(more)
            view.used = body['used']
            return dict(body)
        nodes = self._nodes
        budget = self._budget
        included = view.included
        entries = []
        folders = []
        used = 0
        for root_id in self._roots:                     # корни — всегда, даже сверх бюджета
            node = nodes[root_id]
            entries.append(record(node))
            included[root_id] = cost(node)
            used += included[root_id]
            folders.append(node)
        level = [[nodes[root_id]] for root_id in self._roots]
        full = False
        while level and not full:
            lanes = []
            for lane in level:
                children = []
                for node in lane:
                    if node.children:
                        if node.ordered is None:
                            node.ordered = sorted((nodes[child] for child in node.children.values()), key=_order)
                        children.extend(node.ordered)
                if children:
                    lanes.append(children)
            following = [[] for _ in lanes]
            if len(lanes) == 1:
                order = ((0, node) for node in lanes[0])
            else:
                order = ((number, lane[index]) for index in range(max((len(lane) for lane in lanes), default=0))
                         for number, lane in enumerate(lanes) if index < len(lane))
            for number, node in order:
                price = node.price
                if used + price > budget:
                    full = True
                    break
                entries.append(node.rec)
                included[node.id] = price
                used += price
                if node.children is not None:
                    following[number].append(node)
                    folders.append(node)
            level = [lane for lane in following if lane]
        view.used = used
        more = []
        for node in folders:
            count = self._more(view, node)
            if count:
                view.more[node.id] = count
                more.append((node.id, count))
        looks = [[node_id, nodes[node_id].look[0], nodes[node_id].look[1]] for node_id in included
                 if nodes[node_id].look is not None]
        body = {'budget': budget, 'used': used, 'cut': bool(more), 'seq': self._seq, 'entries': entries,
                'more': more, 'looks': looks}
        self._composed = (self._seq, body, dict(included), dict(view.more))
        return dict(body)

    def i_state(self, context_id, now):
        """Тело I для контекста; учёт контекста начинается заново → `(тело, смена «обрезано»: None | True | False)`."""
        with self._held():
            self._forget_idle(now)
            view = _View(self._seq, now)
            self._views[context_id] = view
            body = self._compose(view)
            self._trim()
            return body, self._announce(body['cut'])

    def p_state(self, context_id, sent_seq, now):
        """Тело P для контекста (`None` — не менялось). `sent_seq` — номер журнала из последнего отданного этому
        контексту кадра (`None` — не найден): разошёлся с учётом — `reset` с телом I."""
        with self._held():
            self._forget_idle(now)
            view = self._views.get(context_id)
            if view is None or sent_seq != view.sent or view.seq < self._floor:
                view = _View(self._seq, now)
                self._views[context_id] = view
                body = self._compose(view)
                self._trim()
                return {'used': body['used'], 'cut': body['cut'], 'seq': self._seq,
                        'ops': [(RESET, body)]}, self._announce(body['cut'])
            view.seen = now
            if view.seq == self._seq:
                return None, None
            ops = self._derive(view)
            view.seq = self._seq
            self._trim()
            if not ops:
                return None, None
            view.sent = self._seq
            cut = any(view.more.values())
            return {'used': view.used, 'cut': cut, 'seq': self._seq, 'ops': ops}, self._announce(cut)

    def _announce(self, cut):
        if cut == self._cut:
            return None
        self._cut = cut
        return cut

    def _derive(self, view):
        nodes = self._nodes
        included = view.included
        out = []
        touched = set()
        for op in self._journal[view.seq - self._floor:]:
            kind = op[0]
            if kind == ADDED:
                node = nodes.get(op[1])
                if node is None or node.id in included:
                    continue
                if node.kind in ROOTS:
                    self._include(view, node, out)
                elif node.parent in included:
                    touched.add(node.parent)
                    if view.used + cost(node) <= self._budget:
                        self._include(view, node, out)
                        touched.add(node.id)
            elif kind == CHANGED:
                node = nodes.get(op[1])
                if node is not None and node.id in included:
                    out.append((CHANGED, node.id, node.size, node.modified, node.flags | display_name(node)[1]))
            elif kind == MOVED:
                node = nodes.get(op[1])
                touched.add(op[2])
                if node is None:
                    continue
                touched.add(node.parent)
                was, lands = node.id in included, node.parent in included
                if was and lands:
                    price = cost(node)
                    view.used += price - included[node.id]
                    included[node.id] = price
                    name, cut = display_name(node)
                    out.append((MOVED, node.id, node.parent, name, node.flags | cut))
                elif was:
                    out.append((REMOVED, node.id))
                    self._exclude(view, self._subtree(node))
                elif lands and view.used + cost(node) <= self._budget:
                    self._include(view, node, out)
                    touched.add(node.id)
            elif kind == REMOVED:
                touched.add(op[2])
                if op[1] in included:
                    out.append((REMOVED, op[1]))
                self._exclude(view, op[3])
            elif kind == UNSTORED:
                touched.add(op[1])
            elif kind == LOOK:
                node = nodes.get(op[1])
                if node is not None and node.id in included:
                    price = cost(node)
                    view.used += price - included[node.id]
                    included[node.id] = price
                    out.append(_look_op(node))
        for folder in touched:
            node = nodes.get(folder)
            if node is None or folder not in included:
                view.more.pop(folder, None)
                continue
            count = self._more(view, node)
            if count != view.more.get(folder, 0):
                out.append((MORE, folder, count))
                if count:
                    view.more[folder] = count
                else:
                    view.more.pop(folder, None)
        return out

    def _include(self, view, node, out):
        price = cost(node)
        view.included[node.id] = price
        view.used += price
        out.append((ADDED, record(node)))
        if node.look is not None:
            out.append(_look_op(node))

    def _exclude(self, view, ids):
        for node_id in ids:
            price = view.included.pop(node_id, None)
            if price is not None:
                view.used -= price
            view.more.pop(node_id, None)

    def _subtree(self, node):
        found = []
        stack = [node]
        while stack:
            current = stack.pop()
            found.append(current.id)
            if current.children:
                stack.extend(self._nodes[child] for child in current.children.values())
        return found

    def forget_views(self):
        """Забыть учёт всех контекстов (загрузка снимка): их следующий P — `reset`."""
        with self._held():
            self._views.clear()
            self._journal.clear()
            self._floor = self._seq

    def debug_snapshot(self):
        with self._held():
            return {'entries': len(self._nodes), 'roots': len(self._roots), 'journal': len(self._journal),
                    'seq': self._seq, 'contexts': len(self._views)}


def _look_op(node):
    """Операция P «значок папки»: поставить `(look, id, байты, тип)` или снять `(look, id, None, None)`."""
    return (LOOK, node.id) + (tuple(node.look) if node.look is not None else (None, None))


def sent_seq(prev_i, prev_p_list):
    """Номер журнала из последнего кадра контекста, где было дерево (`None` — дерева в цепочке нет)."""
    for part in reversed((prev_i,) + tuple(prev_p_list)):
        if isinstance(part, dict) and part.get('tree') is not None:
            return part['tree']['seq']
    return None


def combine(disks, tree):
    """Состояние модуля для кадра: словарь дисков (`vdisk_snapshots`) и ключ `tree`; нечего отдать — `None`."""
    result = dict(disks) if disks else {}
    if tree is not None:
        result['tree'] = tree
    return result or None
