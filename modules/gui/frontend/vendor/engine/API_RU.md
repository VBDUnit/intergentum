<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# R26 · РУЧКИ ДВИЖКА ГРАФА (справочник API)

> Одно место для всех публичных ручек. Обновлять при каждой новой ручке. Подробности и история решений —
> в файлах, указанных у разделов. Если текст расходится с кодом — прав код.
> Закон ручек: ручка пишет только флаги / входные ленты / свои структуры; исполняет такт; скоупов не открывает.

## 1. Компонент
| Что | Как |
|---|---|
| Создать | `const engine = R26.createEngine({ config: {…переопределения}, capacity, autoRun, startScenario })` |
| Жизнью управляет хозяин | `hostLifecycle: true` — движок не принимает решений о существовании тел: `kill` только сдувает в бусину, бусина сама не тает, нет каскадов смерти комнат и суда комнаты, пин-бессмертие не действует; `kill(комнаты)` — вспышка рамки; растворение — `d.dissolve` |
| Пустой старт | `startScenario: false` — `attach` не строит демо-мир, `clear` в HUD его не возвращает (граф строит хозяин) |
| Встроить / убрать | `engine.attach(hostEl)` · `engine.detach()` — цикл, слушатели, DOM, наблюдатель размера |
| Такт вручную | `autoRun: false` + `engine.step(dtSec)` — один тик мира, мимо дросселя и эффектов |
| Кадр экрана снаружи | `autoRun: false` + `engine.frame(nowMs)` из своего таймера — то же, что собственный цикл: анимации оверлея и эффекты тел каждый кадр, тик мира по дросселю (→ true, если тик был) |
| Спит ли граф | `engine.idleState(nowMs)` → `{ sleeping, minIntervalSec, tickInMs, animBusy, dueInMs }`: `dueInMs` — когда звать `frame` снова (0 — каждый кадр). Ввод будит движок сам — таймер должен просыпаться и на события хоста |
| Конфиг экземпляра | `engine.cfg` — живой, правка действует со следующего такта (умолчания — `engine/config.js`) |
| Приборы | `engine.stats` (= `universe.stats`): relax, stab, stab2, stab3, director, input, content, poolAudit, lastError… |
| Разбудить дроссель | `engine.wakeUpDude()` |
| Продакшен | `cfg.debugHud = false`, `cfg.accessValidator = false`, `cfg.enableAnimations` |
| Тема | `engine.setTheme('dark' \| 'light')` · `engine.getTheme()` → `{ name, palette }` · `engine.dom.toggleTheme()` |
| Палитра тем | `R26.THEMES.dark / .light` — только чтение (`bg`, `text`, `textdim`, `cardWarm`, `cardCold`, …); `engine.onThemeApplied(name, palette)` — после каждого применения темы |
| Шрифты | CSS-переменные на хосте или выше: `--eng-font-ui` (подписи, текст, GUI, тултипы маркеров), `--eng-font-mono` (шапки карточек, подписи комнат, служебное, HUD). Без них — прежние `system-ui` / `ui-monospace`. Только семейства |
| Путь ассетов | `cfg.assetsBase` (`'assets/'`): пути движка вида `'assets/…'` (конфиг, json и пути внутри, аргументы загрузчиков оверлея) берутся от него. Другие пути (`./assets/…`, `/…`, `http…`) — как есть. Резолвер — `R26.assetUrl(cfg, p)` |

## 2. Мир нод — рождение, смерть, связи (Demiurge, `engine.demiurge`)
| Что | Как |
|---|---|
| Комната | `d.spawnRoom({ tone, label, pid, emitter, parentRoom })` → индекс тела комнаты |
| Нода | `d.spawn({ preset: 'agent' \| 'tool' \| 'gui', parentId, roomId, label, kind, activityId })` → индекс |
| Смерть | `d.kill(i)` (нода с детьми — законно: рождается узелок) |
| Мгновенная смерть (загрузка) | `spawn({ instant: true })` + `kill(i)` в той же команде такта → сразу бусина в укладке, без вспышки и схлопывания; комната — мёртвая рамка без вспышки (Д-10) |
| Связь графа | `d.addEdge(a, b, kind)` — kind 0 агент, 1 тул |
| Команды в такт | `d.enqueue({ op: 'exec', run })` — исполняются шагом 2 такта |
| Лимиты размера | `d.resizeLimits = (info) => [minW, minH, maxW, maxH]` |
| Мгновенное рождение | `spawn({ …, instant: true })`, `spawnRoom({ …, instant: true })` — сразу развёрнуто и стоит в укладке, без узелка, вспышки и полёта (загрузка мира) |
| Растворение | `d.dissolve(i, { fadeMs })` — бусина, живая нода (без сдува) или комната. `fadeMs: 0` — за такт, иначе время движка. Живой ребёнок, который сам не растворяется, — отказ: `false`, `stats.dissolveRefused`, предупреждение. Растворять от кончиков (в одной пачке — можно) |
| Снос мира | `engine.clearWorld()` — всё мгновенно (мир, рендер, оверлей, эффекты); из обработчика или команды такта — в конце такта |
| Тело по id активности | `engine.bodyOfActivity(activityId)` → индекс \| −1, O(1); `activityId` — в `spawn` / `spawnRoom` |
| Порядок корневых | `universe.set_root_order(arr)` / `get_root_order()` |
| id ноды | `engine.nodeIdOf(i)` → `"индекс.поколение"`; ссылки оверлея принимают индекс или id |

Узелок (вид ноды при морфе рождения/смерти < `cfg.beadViewUntil`) — рендер сам, ручек нет.

**Оторванные ноды (15.10.2026).**
- `engine.setDetached(ref, true)` — нода перестаёт следовать укладке: место под неё (и поддерево) укладчик резервирует,
  но её цель не пишет; стравливание её не тянет; пин ей не ставится. Двигают её только перенос/ресайз мышью и физика
  ящиков (толкает соседей и толкается сама). Стоит в мире; едет со своей корневой комнатой, когда та двигается целиком
  (стопка, расталкивание корневых, стравливание комнаты, перенос комнаты), и со сдвигом мира. Рамка комнаты её учитывает.
  Дети по умолчанию едут с ней (`cfg.detachChildrenMode: 'follow'`). Только ноды, не комнаты. Смерть снимает отрыв.
- `engine.setDetached(ref, false)` — мягкий возврат: стравливанием к месту укладки (`cfg.detachReturnRate`, 1/с;
  конец — `cfg.detachReturnEpsPx`). `engine.isReturning(ref)` — идёт ли возврат.
- `engine.isDetached(ref)`, `engine.detachedList()`, `debug.describe(i).detached`, прибор `stats.detached`.
- `engine.arrange(visibleOnly, { detached = true })` — с флагом оторванные (все / видимые) встают на место укладки
  и остаются оторванными; `{ detached: false }` — не трогаются.
- Отладочная панель: «упорядочить всё, кроме оторванных», «оторвать / вернуть приоритетную», «вернуть все оторванные».

**Бережный перелёт (Д-30, 15.10.2026).**
- `engine.isOverview()` → bool: все корневые комнаты **целиком** в видимой части (с учётом `setViewInsets`), по факту — что видит
  глаз. Корневых нет — `true`. Для обработчиков, не для каждого кадра.
- `engine.flyTo([i], dur, { keepScale: true })` — центр на ноду, масштаб текущий (финиш идущего перелёта, если он есть). Нода
  другого уровня вложенности — масштаб × (масштаб её уровня ÷ масштаб уровня приоритетной ноды ДО перелёта); приоритетной нет —
  масштаб не меняется. Приоритет, горб отдаления, прерывание жестом — как у обычного; автонаведение ведёт только центр.
  `opts.from` (Д-31) — тело (id или индекс), от уровня которого считать: есть живой — отсчёт от него, иначе от приоритетной.
  Одна нода (не комната), иначе — обычный `flyTo`.
- `screenRectOf(комната)` — по факт-рамке (та же, что у оверлея); раньше — центр тела + размер без смещения рамки.

**Бусины вне укладки** (13.10.2026). Участник укладки = нода ∨ есть ребёнок-участник; комнаты —
всегда. Остальные — **парящие** (`flags & 128`, `debug.describe(i).floating`): коробки нет, укладка, рамка комнаты (цель и факт)
и стабилизация их не видят. Рождение и смерть бусины до разворота перекладок не вызывают; разворот в ноду — одна перекладка;
смерть листа (без детей-участников) — одна перекладка, растворение и освобождение — ни одной. Парящая висит в зазоре справа от
родителя (цепочка «тул вызвал тул» — линией вправо) и парит; анимируется только во фрустуме, мимо дросселя покоя
(`idleState().animBusy` — true, пока парящие в кадре). Конфиг: `floatPeriodSec`, `floatAmp`, `floatGapPx`, `floatColStep`,
`floatChainDX`, `floatChainJitterY`, `floatViewMarginPx`. Прибор — `stats.membership`.
Поводы перекладки — только явные: команда сама по себе лес больше не пачкает; смена порядка корневых (`set_root_order`) — пачкает.
Сиблинги — **снизу вверх**: новый ребёнок встаёт сверху.

**События указателя по телам** (задаёт хозяин; `id` — «i.gen» — **не постоянный id тела**: `kill` во время рождения
увеличивает поколение (отмена разворота), и «i.gen» того же тела меняется; постоянный — `info.activityId` или индекс тела; `info = { i, activityId, bead, rect: {x, y, w, h} экранный, sx, sy }`):
- `engine.onNodeHover(id | null, info)` — смена тела под курсором; одно на ноды и узелки (`info.bead`). Тело уехало из-под
  неподвижного курсора или умерло — приходит `null`. Над кликабельным оверлеем тело не наведено.
- `engine.onNodeClick(id, info)` — клик без увода (≤ 4 px) по ноде или бусине (`info.bead`).
- `engine.onNodeDblClick(id, info)` — двойной клик; вернуть `false` — отменить перелёт камеры по умолчанию.
- `engine.onNodeIconClick(id, info)` — щелчок по значку в шапке ноды (кружок агента / квадрат тула), **после** `onNodeClick`;
  `info += { x, y, event }`. Курсор-палец над значком — движок, только пока обработчик задан. Поле попадания — `cfg.headerIconHitPx` (3).

**Приоритет, экран, вид, размер** (патч 3):
- `engine.setPriority(ref | null)` — та же дверь, что у касания в графе; `engine.onPriorityChanged(id | null, { i, activityId, reason })`,
  reason: 'pointer' | 'resize' | 'wheel' | 'fly' | 'host' | 'death'; одно на смену, после такта.
- `engine.screenRectOf(ref)` → `{ x, y, w, h }` | null (холст хоста); `engine.isOnScreen(ref)` — пересекает экран (геометрия).
  **С 16.10.2026 (П-3) — прямоугольник КАК НАРИСОВАН:** у карточки — как было; у узелка — со сжатием рендера (сторона не больше
  `beadMaxPx` на экране, сила потолка от морфа). То же у попадания мышью (клик, наведение, ПКМ, двойной клик), `isVisible`,
  `inViewBodies`, `onInViewChanged`. Отсев по мелкости (`lodCullPx`, `beadCullPx`) — по полному размеру, как был.
  **С 16.10.2026 (П-3) — прямоугольник КАК НАРИСОВАН:** у карточки — как было; у узелка — со сжатием рендера (сторона не больше
  `beadMaxPx` на экране, сила потолка от морфа). То же у попадания мышью (клик, наведение, ПКМ, двойной клик), `isVisible`,
  `inViewBodies`, `onInViewChanged`. Отсев по мелкости (`lodCullPx`, `beadCullPx`) — по полному размеру, как был.
- `engine.isVisible(ref)` — видно пользователю: в кадре **и** нарисовано рендером (не отсеяно по мелкости, бюджетом, не погашено);
  решение рендера, по последнему нарисованному кадру. Комната при отдалении упрощается, но видна.
- `engine.setNodeLook(ref, { label, kind, tone })`, `engine.setRoomLook(ref, { label, tone, pid })` — null в поле — умолчание.
  Д-39: `progress` — доля заливки шапки 0…1 (вне — прижать; `null` — нет; NaN и не число — ошибка в консоль, нет); `progressColor` — CSS-цвет строкой (`null` — по умолчанию: фон ноды светлее в тёмной теме, темнее в светлой; следует за темой). Заливка под текстом шапки, `transform: scaleX`, без анимации; смена только этих полей карточку не пересобирает. Узелок помнит значение. Нет шапки на ступени (плашка, без рамки, GUI без шапки) — нет заливки.
- `engine.setNodeSize(ref, w, h, { animate })` (логические, лимиты ресайза); `engine.onNodeResized(id, { i, activityId, w, h })` —
  по отпусканию ресайза мышью (перенос без смены размера — не событие).
- Все события хозяину, кроме указателя, — после такта, вне скоупов: в обработчике можно класть команды.

**Ресайз с пропорцией**: `engine.setResizeAspect(ref, true | ratio | false)` — `true` — та, что при хвате; число — своя
(ширина / высота, логические); `false` — свободно. Угол — ведёт ось, изменившаяся сильнее; край — вторая ось подгоняется
от центра. Лимиты min/max — общий диапазон, где обе стороны в пределах; несовместимы с пропорцией — побеждают лимиты.

**Нода без рамки** (кастомные скины): `engine.setNodeFrame(ref, false | true)` (то же — `setNodeLook(ref, { frame: false })`).
Фон, обводка, шапка и тень не рисуются — видно только содержимое, и на ВСЕХ LOD (контрол не снимается на дальнем зуме;
на LOD 3 `onLODChanged` получает −1). Перенос — за любое место, которое не забирает содержимое. Что показывать на
дальнем зуме и как вспыхивать — решает хозяин по событиям:
- `engine.onFramelessLod(id, lod, info)` — только при смене ступени (гистерезис — общий у LOD), при снятии рамки и при
  появлении карточки на экране; `lod` — ступень движка 0…3, `info.contentLod` — нумерация контрола (2 − lod).
- `engine.onFramelessFx(id, gain, info)` — вспышка / подсветка: вместо перекраски фона — усиление `gain` (> 1) при каждом
  изменении (шаг 1/200), `1` — эффект кончился; `info.effects` — имена эффектов ('flash', 'highlight'), `info.theme`.

**Правый щелчок** (Д-25): `engine.onNodeContextMenu(id, info)` — нода или узелок; `info` — как у `onNodeClick` плюс
`event`, `clientX`, `clientY` (поставить меню). `engine.onBackgroundContextMenu(info)` — мимо тел: `{ x, y (мир), sx, sy,
room, roomActivityId, event, clientX, clientY }`. Браузерное меню гасится всегда (кроме HUD). Содержимое ноды решает само:
его обработчик `contextmenu` с `preventDefault()` «взял» событие — движок молчит. Не приходит во время протяжки стрелки и
после перетаскивания правой кнопкой (увод > 4 px). Долгое нажатие на сенсоре — если браузер сам шлёт `contextmenu` (Android).

**Конец растворения** (Д-26): `engine.onNodeFreed(id, info)` — тело освобождено (гашение кончилось, индекс свободен), ровно
- `engine.onNodeUnfold = (id, { i, activityId }) => …` (Д-40) — новорождённый узелок начал разворот в ноду. Для озвучки: `audio.play({ sound, kind: 'unfold', place: { body: id } })`. Не приходит при `instant` и при смерти до разворота.
один раз; `info = { i, activityId, bead, reason: 'dissolve' | 'instant' | 'death' }` (`death` — без режима хозяина, после
`kill`). `dissolve(i, { fadeMs: 0 })` — приходит через 2–3 такта, не в том же. `engine.onWorldCleared()` — снос мира одним
событием, `onNodeFreed` по телам не приходит. В `info` событий указателя — `dissolving: true`, если тело уже гаснет; мышь
гаснущее тело ловит до конца гашения.

**Подсказка линии** (Д-23): `ov.addLink({ …, tooltip: 'текст' })` / `ov.set(h, { tooltip: 'текст' | null })` — линия ловит
наведение и без `clickable` (`onOverlayHover` приходит), у курсора — тултип движка (тот же вид, что у режима рисования).
Курсор не меняется, если линия не кликабельна. В режиме рисования — свой тултип режима, подсказка линии не показывается.

**Кто в кадре** (Д-22): `engine.onInViewChanged(entered: [id], left: [id], info { enteredIdx, leftIdx, total })` — набор
«в кадре по геометрии» (ноды и узелки, без комнат, без отсева по мелкости — как `isOnScreen`). Пока камера едет (пан, зум,
перелёт) — копится; в первом такте, где камера стоит, — одно событие с итогом против прошлого. Камера стоит, а тела въехали /
уехали сами (перекладка, рождение, смерть) — в том же такте. Первое событие после назначения — все, кто в кадре.
Без обработчика проход не идёт. По запросу — `engine.inViewBodies()` → [id].

**Подсветка извне**: `engine.setHighlight(ref | null, { gain, fadeMs })` — одна на мир (мышь над строкой дерева), без перелёта.
Эффект тел 'highlight': ровное усиление фона с плавным входом/выходом (`cfg.nodeHighlightGain` 1.6, `nodeHighlightFadeMs` 150).

**Линия к эмиттеру**: `engine.setEmitterLink(ref, 'shown' | 'hidden' | 'hover' | null)` — ребро графа, входящее в ноду.
'hover' — видна, пока курсор над нодой или её эмиттером; `null` — умолчание `cfg.emitterLinkDefault` ('shown').

**Линия к родителю — стёрка (15.10.2026).** Линия к родителю — ребро «родитель → нода».
Комнаты и узелки не отдаются (не отрываются).
- `engine.emitterLinkAt(sx, sy, { tolPx, index })` → id «i.gen» ноды, чья линия под точкой (экранные px холста), иначе −1.
  Только нарисованные в последнем кадре: 'hidden', не показанная 'hover', растворяющаяся — нет. Ближайшая; допуск — `cfg.emitterLinkPickTolPx` (6);
  `index: true` — индекс тела. Дёшево (обход только нарисованных рёбер) — можно звать на каждое движение.
- `engine.setEmitterLinkHot(ref | null)` — горячая линия: одна на мир, отдельный элемент поверх рёбер, толще (`cfg.emitterLinkHotMul` 2.5,
  не тоньше `emitterLinkHotMinPx` 3), цветом текста темы (`emitterLinkHotColor`). Нода умерла / ребро исчезло — снимается сама.
- `engine.setEmitterLinkPick({ tolPx, canPick(id, info) → bool } | false)` — ловлю делает движок (в режиме рисования и без него):
  наведение → горячая, курсор как над кликабельной линией оверлея (в режиме — `cursorOverLink`), `engine.onEmitterLinkHover(id | null, info)`;
  щелчок без увода (≤ 4 px) → `engine.onEmitterLinkClick(id, info)`, щелчок поглощён (ни пана, ни снятия выделения, ни протяжки).
  `canPick` — «можно ли» (нет — линия не ловится). Оверлей поверх линии главнее. `info = { i, activityId, parent, parentId, parentActivityId, sx, sy }`.
  Пример стёрки: `setEmitterLinkPick({ canPick: (id) => backend.canDetach(id) })` + `onEmitterLinkClick = (id) => backend.detach(id)`.

## 3. Камера и укладка (`engine.js`)
| Что | Как |
|---|---|
| Запись траекторий (отладка) | `R26.recorderOf(engine)` → `.start()` / `.stop()` / `.toggle()` / `.isOn()` / `.download()`; `.last` — последняя запись (JSON `r26-rec-1`: objs, frames; в кадре — изменившиеся строки объектов, камера, сессия жеста, ввод, действия). Кнопки HUD «● запись» / «скачать запись», индикатор REC справа вверху. Кап — `cfg.recMaxObjects` (256), `cfg.recMaxFrames` (7200). Выкл — ноль работы (обёртки только на время записи). Файл `engine/recorder.js` подключается после `engine.js` |
| Ориентация укладки | `engine.setLayoutOrientation('h' \| 'v')` · `getLayoutOrientation()` — 'h': дети справа, корневые стопкой вниз; 'v': дети снизу, сиблинги вправо (новый справа), корневые рядом вправо. Сразу «упорядочить всё» и общий план. Одна на движок. `cfg.orientationArrangeDetached` (false) — оторванные встают на место укладки. Отступы рамки в 'v' — `cfg.frameVL/VT/VR/VB`; активные — `R26.framePads(cfg)` |
| Перелёт к нодам / комнатам / всему | `engine.flyTo(ids, durSec)` — `ids` пусто → общий план; одна нода → она приоритетная |
| GUI-нода — особый перелёт | `cfg.cameraGuiFitK` (2): камера в 2 раза дальше обычного; `cfg.cameraStartOnGui` — запуск/clear летит на неё (без приоритета) |
| Перелёт к мировой точке | `engine.flyToPoint(x, y, durSec, scale)` — точка в центр, масштаб по умолчанию текущий |
| Автонаведение | перелёт `flyTo(ids)` к телам (не общий план, не точка) следит за ними: финиш пересчитывается каждый такт и подтягивается за `cfg.cameraFlyTrackSec` (0.15 с), к концу полёта — точно на цель. Тел больше `cfg.cameraFlyTrackMax` (32) — финиш считается один раз |
| Закрытая часть холста | `engine.setViewInsets({ top, right, bottom, left })` (px холста) · `getViewInsets()` — команды камеры и маркеры работают по открытой части. Камера при смене не двигается. Изменение будит такт движка. При `autoRun: false` хозяин запрашивает очередной `frame()` |
| Жест камеры человека (Д-28, Д-29) | `engine.onCameraUser = (info) => …`, `info = { kind: 'wheel' \| 'pan' \| 'pinch' \| 'fly', pointerType, phase: 'start' \| 'move' \| 'end', dx, dy, zoom, gesture }`. `start` — первый сдвиг камеры в жесте; `move` — по ходу, не чаще такта; `end` — отпустили указатель / второй палец ушёл / у колеса и трекпада пауза `cfg.cameraUserGapMs` (300 мс); `fly` — `start` и `end` подряд. `dx, dy` — накопленные с начала жеста экранные px: куда уехала точка из середины холста (тянул вправо на 20 px → `dx = +20`); `zoom` — во сколько раз изменился масштаб; `gesture` — номер, общий у событий одного жеста. Что считать навигацией — решает хозяин по величинам. Не приходит на ручки хозяина (`flyTo`, `flyToPoint`, …), облёт, автонаведение, перенос / ресайз ноды, колесо содержимого, автопан протяжки |
| Отменить перелёт | `engine.cancelFly()` |
| Цель = укладка | `engine.arrange(visibleOnly)` |
| Перемотка времени | `engine.setScrubbing(on)` |
| Приоритетная нода | `universe.set_priority_body(i)` · `get_priority_body()` · `is_priority(i)` (одна на мир) |
| Ближайшие точки двух нод | `engine.nodeClosestPoints(a, b, out4)` (мировые) |

## 4. Содержимое нод
```js
engine.setContentProvider({ acquire(nodeInfo) → control, release(control) });   // null — снять всё
control = { el, onShow(nodeId, { w, h, lod, getScale, emit }), onHide(nodeId), onLODChanged(lod), canScroll(e) };
engine.onNodeEvent = (nodeId, type, payload) => {};     // события от контролов (emit)
engine.wheelPolicy = (ctx) => 'content' | 'camera';     // ctx = { nodeId, lod, control, event }
```
`nodeInfo.kind` — 'agent' | 'tool' | 'gui' | 'room' ('gui' — с 10.10.2026: своё содержимое, например приветственная плашка).
LOD на границе — нумерация либы: 2 полный, 1 сжатый, 0 силуэт; ступень 3 движка → onHide.
Смена LOD у показанных контролов (`onLODChanged`) — по очереди: `contentLodPerFrame` (1) за кадр, видимые, центр экрана
первым; рамка карточки меняет свой LOD сразу, содержимое догоняет.
**Кромка: ресайз или содержимое** (Д-27). Точка в зоне ресайза ноды — сначала спрашивается, не взяло ли её содержимое:
```js
control.claimsPoint(info) → true | false
engine.edgePolicy = (ctx) => 'resize' | 'content';   // главнее claimsPoint; ctx = info + { nodeId, i, activityId, control }
// info = { clientX, clientY, sx, sy, edge: 'e'|'w'|'n'|'s'|'ne'|'nw'|'se'|'sw', pointerType, phase: 'hover'|'down' }
```
Взято: при наведении — курсор не ресайз, слот не глушится (содержимое ставит свой курсор); при нажатии — ни ресайза,
ни переноса, ни пана, без захвата и без `preventDefault`, до отпускания движок в этот указатель не вмешивается; нода
становится приоритетной. Ответ не кешируется. Нет ни `edgePolicy`, ни `claimsPoint` — ресайз, как было. Мышь, тач, перо.

Конфиг: `contentMountBudgetMs` (4), `contentLiveCap` (40), `relayoutOnContentClick`, `wheelCoverMarginPx`, `wheelCameraLatchMs`.

## 5. Слой оверлея (`engine.overlay`)
Общее для всех экземпляров: хэндл (устаревший — тихий no-op), `ov.remove(h, { fadeMs })`, `ov.fade(h, to, ms)`,
`ov.set(h, { opacity, clickable, priorityOpacity, data, … })`, `ov.isLive(h)`, `ov.getData(h)`, `ov.clear()`.
События: `engine.onOverlayClick(h, info)`, `engine.onOverlayHover(h | -1, info)`, `engine.onOverlayOrphan(h)` (тело умерло;
без обработчика — удаляется).

**Над приоритетной нодой** (все типы): экземпляр, пересекающий её на экране, гаснет до `cfg.overlayPriorityOp` (0.4; на
экземпляре — `priorityOpacity`; 1 — выкл.) за `cfg.overlayPriorityFadeMs` (1000). На кликабельность не влияет.

### 5.1 3D-пунктир (тип 'dash', `overlay-dash.js`)
```js
ov.loadDashStyle(name, 'assets/overlay/line-d/line-d-atlas.json', { blurM, shadow, glow, heightK, … })
h = ov.addLink({ from, to, asset: name, arrow: 'none'|'start'|'end'|'both', clickable, opacity, minLenPx, data })
ov.glow(h, { dir: 'forward'|'back', ms, peak, width, sigmaPer, tail })      // волна, складываются
```
Конфиг: `overlayDashOpacity`, `overlayOverNodeOp`, `overlayBudget` (2000), `overlayGlowCap` (300); ручки HUD — `ov.setDashParam(key, x)`.

### 5.2 Спрайты и объекты (тип 'sprite')
```js
ov.defineAsset(name, { lods: [{ size, src, cols, rows }], frames, fps, loop, curve, hull, pivot, … })
ov.loadSliced(name, url, { parallax, … })                  // составная линия из нарезки
h = ov.addLink({ from, to, asset, thickPx | thickWorld, … }) // линия-спрайт
h = ov.addSprite({ node | at: [x, y], anchor: [u, v], offsetPx, size: [w, h], sizeUnit, worldK, asset, clickable, data })
h = ov.pulse({ from, to, asset, durMs });  ov.play(h, { fps, loop })
```
Для спрайта с привязкой к ноде `sizeUnit: 'nodeWidth'` задаёт обе стороны `size` в долях её текущей экранной ширины.
Режим сам учитывает ресайз, зум и вложенность. `worldK` применяется в обычном режиме. `anchor` принимает доли вне
прямоугольника: например, `[0.5, -0.025]` — над верхним центром, с зазором в 2,5% высоты ноды.

### 5.3 Маркер — указатель на цель (тип 'marker', `overlay-marker.js`)
```js
ov.defineMarkerStyle(name, { frames: [src | { src: строка | { w, b }, text, color }], interval: 0.5, size: [w, h],
                             pivot: [u, v], textAt: [u, v], font, textGap: 6, hitPx: 4 })
h = ov.addMarker({ target: id | индекс | { at: [x, y] } | 'scene', point: [0.5, 0.5], asset,
                   angle: 0 /* град */, aim: 1 /* 1 на цель, 0 не крутить, −1 от цели */,
                   padding: 24, padding2: 8, showInView: false, clickable: true, tooltip: 'off'|'on'|'hover',
                   text, color, zoomFar: 0.6, fade: true, fadeMs: 250, separate: true,
                   when: null | 'allRootsOff', yieldHalf: false, size, opacity, priorityOpacity, data })
ov.setMarker(h, { …те же поля… })
```
- Картинка: «на цель» — вправо (+x); `pivot` — остриё (встаёт в позицию, центр поворота); `textAt` — торец, от которого идёт тултип.
- Клик: тело → `flyTo([i])`, точка → `flyToPoint`, сцена → общий план; затем `onOverlayClick`.
- Показ, направление, расстояние и разводка маркеров используют открытый прямоугольник холста (`setViewInsets`).
- Анимация кадров и гашение — без движка (`overlay.animTick()` каждый кадр экрана).
- Авто-маркер «где всё»: `cfg.overlayAutoMarker` (вкл), `overlayAutoMarkerStyle`, `overlayAutoMarkerSrc`, `markerAutoInterval`;
  разводка у края — `cfg.markerGapPx`.
- Спрайты стенда: `assets/overlay/marker/` — `arrow_w/b.png` (заглушка), `ask_w/b.svg` (вопрос), `warn_w/b.svg` (внимание).

## 6. Тени нод (`dom-backend.js`, раздел «ТЕНИ НОД»)
| Ручка | Что |
|---|---|
| `cfg.nodeShadow` | вкл/выкл (по умолчанию вкл) |
| `cfg.nodeShadowOpDark` / `nodeShadowOpLight` | множитель к пику спрайта темы (0.5 / 0.6) |
| `cfg.nodeShadowSet` | `{ dark: 'assets/shadow/shadow_dark.json', light: … }` — описание атласа `{ src, size, rects }` |
- Только LOD 0, плавно у порога LOD; появляется в кадр подмены узелка карточкой; тень приоритетной — над соседями.
- Набор спрайтов любой: соотношение сторон и ядро вычисляются по альфе. Атласы: тёмный — пик 100 %, светлый — 40 %,
  дизеринг по шагам экрана своего фона, палитровый PNG, 600 px по длинной стороне.

## 6а. Эффекты тел (`engine/node-fx.js`)
На тело (нода-карточка, узелок, комната) — ноль или несколько эффектов разом. Тип знает, к какому ВИДУ тела применим
(`views`); что кому вызывать — забота вызывающего. Тело умерло — эффекты снимаются сами.
```js
h = engine.addNodeEffect(ref, type, opts)      // ref — индекс или id «i.gen»; → хэндл | −1
engine.removeNodeEffect(h, now)                // доигрывает; now = true — сразу
engine.flashNode(ref, { gain: 3, decayMs: 1000, pauseMs: 300, count: 3, pow: 2.5, visibleOnly: true })
engine.stopFlash(ref, now)                     // все вспышки тела
engine.nodeFx.has(ref, type) · isLive(h) · clear() · stats
R26.NodeFx.defineType(name, { views, opts(cfg, o), start(fx), step(fx, ctx) → false = конец })   // новый тип
```
- **Вспышка ('flash')**: мгновенно до `gain`, спад `(1 − t)^pow` за `decayMs`, пауза `pauseMs`. `count` > 0 — столько
  вспышек; 0 — пока тело не станет приоритетным; −1 — пока не снимут. Снятие — текущий спад доигрывает.
- `visibleOnly` — часы идут только пока тело на экране и не скрыто; вспышка засчитана, когда спад досмотрен.
- Светлота в OKLCH (относительный цвет CSS от базового фона): тёмная — `L·gain` с потолком `cfg.nodeFlashLCap` (0.75),
  светлая — темнота × (1 + (gain − 1)·`nodeFlashLightK`), 2. Узелок — наоборот: тёмная тема — затемнение L / gain, светлая — осветление (темнота / gain). Несколько эффектов — канал `bgGain`, сложение max.
- Тень карточки (тёмная тема) — × (1 − фаза вспышки): на пике тени нет, на спаде проявляется. Канал `shadowOp`, сложение min.
- Тик — свой, частотой экрана, движок не будится. Без эффектов — ноль работы.
- Конфиг умолчаний: `nodeFlashGain`, `nodeFlashDecayMs`, `nodeFlashPauseMs`, `nodeFlashCount`, `nodeFlashPow`, `nodeFlashLCap`.
- GUI-нода (скин) — вспышка прямоугольником поверх крышки: белый (тёмная) / чёрный (светлая), прозрачность (gain − 1)·0.3, ≤ 0.6.
- Комната: мелкая — вспыхивает рамка-заливка, крупная — заливка-оверлей. Узелок тёмной темы светлее потолка — вспышка его не меняет.

## 6б. GUI-нода — скевоморфный скин (`dom-backend.js`, «GUI-НОДА»)
| Ручка | Что |
|---|---|
| `cfg.guiSkin` | вкл (LOD 0/1; дальше — обычная плашка) |
| `cfg.guiSkinK` | логических px на пиксель исходника (0.67 — как в R26 Design) |
| `cfg.guiParallaxRangePx` | экранное расстояние от центра, на котором параллакс бруска максимален (460) |
- Брусок `assets/gui/gui_back.png` (node.png, обрезан по бруску) и крышка `assets/gui/gui_cap.png` (node_cap.png) — оба 9-срезом
  внахлёст (9 кусков: кромки и центр заходят под соседей на 1.5 px, углы поверх — без стыков; растяжение процентами — ресайз без записей).
  Брусок смещается к центру экрана по положению ноды. Своей тени движка нет. Брусок обрезан без тёмной обводки рендера.
- Текст контрола — чёрный в любой теме (`--eng-text` на карточке): фон GUI от темы не зависит.

**ВРЕМЕННО `TMP_GUI_BARE`** (автор 10.10.2026, GUI-нода пошагово): фон — один слой 9-срезом, спрайт по теме (`gui_bronze.png` /
`gui_bronze_light.png`, `cfg.guiStackSrc = { dark, light }`), углы прямые (тул). Параллакс убран (`guiStackLayers` = 1; >1 — вернуть
стопку). Вспышка — прямоугольник поверх. Без тени. Размер по умолчанию 805×397.

## 6в. Временные эксперименты комнат
`TMP_ROOM_CAP_PLAIN` — подпись комнаты без подложки. Сетка по вложенности: корневая — прямая, вложенная — 45°, чередуются.

## 7. Стабилизация и стравливание (ручки конфига)
| Ручка | Что |
|---|---|
| `relaxPanRate` / `relaxZoomRate` | ставка стравливания при пане / зуме, 1/с (0.06 / 0.11) — HUD «стр·пан», «стр·зум» |
| `relaxMaxSpeedPx` | потолок скорости цели, мировые px/с (200) — HUD «стр·потол» |
| `relaxSmallRate` | полная ставка: мелкие в кадре, полоса за краем, незапиненные в кадре (1.0) |
| `directorLargePx`, `directorFrustumPx`, `directorFrustumSmoothPx` | пороги автопинов (160 / 100 / 150) |
| `priorityRelaxDivisor` | во сколько раз медленнее стравливается приоритетная (10) |
| `pinPriorityWeight` | добавка к весу пина приоритетной в фазе 1 (1000) |
| `stabEnabled`, `stab2Enabled`, `stab3Enabled`, `relaxEnabled` | выключатели фаз |

## 8. Временные эксперименты дизайна (`dom-backend.js`)
`TMP_DESIGN` (заливки нод одной светлоты, тёплый агент / холодный тул; сетки тише; нейтральный текст),
`TMP_NO_NODE_BORDER` (без обводки и линии под шапкой), фон тёмной темы `#141414` — помечены «ВРЕМЕННО».

## 9. Отладка (Д-15) — только консоль и тесты, рабочий путь не трогает
| Ручка | Что |
|---|---|
| `engine.debug.describe(i)` | описание тела (снимок): `{ i, gen, id, activityId, what: 'node'\|'bead'\|'room', preset, label, alive, dying, dissolving, dissolveByHost, room, parent, inEdges, outEdges, rect, visible, priority, opacity, morph }`; свободное — `null` |
| `engine.debug.find(fn)` | описания тел, где `fn(описание)` истинно; без `fn` — все живые |
| `engine.debug.check()` | нарушения `[{ i, activityId, problem }]`: ребро к свободному телу, родитель/комната свободны, живое тело без меты, карта активности → свободное / чужое тело, освобождено без `dissolve` в режиме хозяина (журнал последних 64; счётчик `stats.потеряно`) |
| `engine.debug.show(ref)` | подсветить (`setHighlight`) и долететь, приоритет не трогает |

## 10. Режим рисования стрелок (`draw-links.js`)
```js
engine.startDrawLinks({
  style: { asset: 'link', arrow: 'end', opacity: 1, clickable: true, heightMul: 1 },   // asset — штриховой стиль, загруженный loadDashStyle
  from: { agents: true, tools: true, beads: false, gui: false },          // кто может быть источником
  to:   { agents: true, tools: true, beads: false, gui: false },          // кто может быть целью
  allow: [ref…], deny: [ref…],                                            // поверх правил; deny главнее allow
  disabledOpacity: 0.35, disabledShadowK: 0.3, fadeMs: 200, snapPx: 8, minHitPx: 14, ringPx: 3, autoPanEdgePx: 96, autoPanMaxPx: 1440, tooltip, tooltipMaxPx: 280, tooltipGapPx: 18
});                                  // повторный вызов — параметры последнего
engine.stopDrawLinks();              // посреди протяжки — отмена без событий
engine.isDrawingLinks();
engine.onLinkDrawn = (fromId, toId, info) => ({ keepMode: true, keepLink: true });   // info = { from, to, h, existing: [h…], links: [{ h, from, to, arrow, asset }], event }
engine.onLinkDrawCancelled = (info) => {};   // { fromId, x, y, sx, sy, over (запрещённая под курсором | null), room | null, event }
// тултип у курсора во время протяжки: opts.tooltip (+ tooltipMaxPx, tooltipGapPx) или engine.setDrawTooltip(text | null)
// тултип, пока режим включён, а протяжки нет (Д-17): opts.idleTooltip или engine.setDrawIdleTooltip(text | null)
engine.onLinkDrawSnapEnter = (fromId, toId, info) => info.setTooltip('Агент X сможет писать агенту Y');   // курсор над допустимой целью
engine.onLinkDrawSnapLeave = (fromId, toId, info) => info.setTooltip(общийТекст);                       // ушёл с цели (и перед onLinkDrawn)
```
- Комнаты — никогда; петля X → X — нельзя. Запрещённые (ни источник, ни цель; во время протяжки — не цель) бледнеют, тень слабее.
- Курсор — перекрестье; содержимое нод мышь не получает; перенос и ресайз нод выключены. Мимо источника — пан.
- Обводка источника и прилипшей цели — экранные `ringPx`, цвет — фон ноды ярче (тёмная тема) / темнее (светлая).
- **Протяжка началась** (Д-19): `engine.onLinkDrawStart(fromId, info)`, `info = { from, h, setTooltip, tooltip, event }` — сразу
  после начала протяжки, ПОСЛЕ умолчания `opts.tooltip`: `info.setTooltip` задаёт текст с источником.
- **Без рисования** — `from: false` (или `'none'`): ни одна нода не источник, все ноды бледнеют вместе с тенью, линии
  оверлея — как есть. Свой курсор — `cursor` (CSS-значение, по умолчанию `'crosshair'`). Так собирается, например, режим
- `cursorOverLink` — курсор над кликабельным оверлеем (линия, маркер) в режиме рисования; не задан — `cursor` (Д-21). Без режима — «палец», как раньше.
  «стёрка»: `startDrawLinks({ from: false, cursor: 'url(eraser.png) 4 28, auto', idleTooltip: 'Щёлкните связь, чтобы удалить' })`
  + `onOverlayClick(h)` → `ov.remove(h)`; клик по линии в режиме ловится как обычно.
- **Тултип ожидания** (Д-17) — тот же вид и правила; виден, пока режим включён, протяжки нет и курсор над холстом.
  Началась протяжка — её текст; кончилась (нарисовано / отменено), режим остался — снова текст ожидания.
- **Клавиши**: движок слушает только пробел (пан) и «t» (тема), и только когда фокус не в поле ввода; Enter и Esc не
  трогает. Esc для выхода из режима и закрытия своих полей — у хозяина.
- **Тултип** — экранный, постоянного размера, сторона от курсора к середине экрана (гистерезис), перенос по `tooltipMaxPx`;
  тёмная тема — тёмно-серая подложка и белый текст, светлая — подложка цвета фона и чёрный текст. Что писать — решает хозяин.
  Пример: общий текст «агент X сможет писать тому, на кого укажете»; в `onLinkDrawSnapEnter` — «агент X сможет писать агенту Y»,
  в `onLinkDrawSnapLeave` — вернуть общий. Пара enter/leave закрывается всегда (leave приходит и перед `onLinkDrawn`).
- Высота арки 3D-линии: стиль задаёт базовую (`loadDashStyle(name, url, { heightK })`), линия — коэффициент к ней
  `heightMul` (по умолчанию 1; 0 — плоская): `addLink({ …, heightMul })`, `ov.set(h, { heightMul })`, в режиме рисования —
  `style.heightMul`. В `info.links` у каждой линии есть `heightMul` — «одна высота» = один стиль и один коэффициент.
- Пробел или средняя кнопка мыши, зажатая поверх левой, — пан во время протяжки; автопан у края (скорость растёт к краю); колесо — зум; второй указатель: тап по маркеру
  или линии — клик, движение — камера.
- `keepLink: true` — линия остаётся обычной линией оверлея (хэндл `info.h`), дальше — хозяину.
- **ОБЯЗАННОСТЬ ХОЗЯИНА — уже имеющиеся линии между X и Y.** `info.links` — все линии между этими двумя нодами в обе стороны
  (`{ h, from, to, arrow, asset }`), `info.existing` — только X → Y. Движок ничего не сливает сам; хозяин обязан обработать
  все случаи и **не допускать больше одной линии одного типа (стиля) и одной высоты между двумя нодами** — иначе дуги
  совпадут и лягут друг на друга. Например:
  - есть X → Y (`arrow: 'end'`), нарисовали X → Y — новую не оставлять (`keepLink: false`);
  - есть Y → X, нарисовали X → Y — новую не оставлять, а старой сделать стрелки в обе стороны: `ov.set(old.h, { arrow: 'both' })`;
  - есть двусторонняя — новую не оставлять;
  - нужна вторая линия другого смысла между теми же нодами — другим стилем или другим `heightMul`.
  Ручки: `ov.linksBetween(a, b)`, `ov.set(h, { arrow })`, `ov.remove(h)`.
- **Отмена по Esc и выход из режима по клавише — дело хозяина** (`stopDrawLinks`), движок клавиш режима не слушает.
- Не сделано (решение автора): замедление «факт → цель» и стравливания во время протяжки.
- Оверлей: `addLink({ to: { at: [x, y] } })` — конец-точка в мире; `ov.setLinkTo(h, ref | { at })` — перецепить.

### Поле «зачем эта связь?» — пример хозяина
Движок поля не рисует — только ручки. Показывать ли поле, его текст и что делать по клавишам — решает хозяин:
- `onLinkDrawn` вернул `keepLink: true` → открыть своё поле (DOM вне хоста движка), каждый кадр ставить в
  `ov.screenPointOf(info.h, 0.5)` (null — дуга не нарисована: поле спрятать);
- текст по умолчанию — свой, выделен (`input.select()`), можно сразу печатать поверх;
- Enter → `ov.set(h, { data: { зачем } })`; Esc → отменить связь: `ov.remove(h, { fadeMs })` (движок Esc не слушает — перехват
  целиком у хозяина; гасите `stopPropagation`, чтобы свой «Esc — выход из режима» не сработал тем же нажатием);
- `ov.isLive(h)` стал false (линию удалили) — поле закрыть.

**Вопросы хозяину «от кого» / «к кому от этого»** (Д-24): `startDrawLinks({ …, ask: true, askTimeoutMs: 3000 })`.
```js
engine.onLinkDrawAskSources = (q) => backend.sources().then((list) => q.answer(list));        // list: [ref…] | 'any' | []
engine.onLinkDrawAskTargets = (fromId, q) => backend.targets(fromId).then((list) => q.answer(list));
q.alive        // ещё нужен ли ответ (false — не ходить к бекенду); q.answer(...) → true, если принят
engine.cancelLinkDraw()   // отменить протяжку, режим остаётся (Esc посреди протяжки); без протяжки — false
```
- «От кого» спрашивается: при включении режима, после «нарисовано» (режим остался), после любой отмены. «К кому» —
  в начале каждой протяжки. Выход из режима — без вопроса.
- Пока «от кого» не пришёл: протяжку не начать, курсор `progress`, все ноды бледные. Пока «к кому» не пришёл: линия
  тянется, но не прилипает, цели бледные.
- Отпустили до ответа «к кому» — конец линии стоит в точке отпускания (в мире: камеру можно двигать), ждём до
  `askTimeoutMs`; ответ пришёл — решение по ноде под этой точкой: `onLinkDrawn` или `onLinkDrawCancelled`.
- `onLinkDrawCancelled` теперь с `info.reason`: `'empty'` (мимо нод) · `'not_allowed'` · `'timeout'` · `'host'` (`cancelLinkDraw`).
- Идемпотентность: у каждого вопроса свой номер; новый вопрос того же вида, отмена, выход, новая протяжка — прежний мёртв,
  его `answer` молча → false. Принят только первый ответ. Исключение в обработчике — вопрос без ответа, режим живёт.
- Список — ключи с поколением: родившиеся после ответа и переродившиеся слоты — нельзя до следующего вопроса;
  `'any'` — по родам `from` / `to` и `allow`. `deny` действует всегда.

**Автопан у края (с 19.10.2026, Д-34).** Край — край ВИДИМОЙ части холста (`setViewInsets`), а не всего холста. Курсор
над закрытым полем — автопан стоит; за пределами холста — полная скорость. Общий помощник с перетаскиванием (§10¼).

## 10⅙. Звук (Д-40) и покачивание (Д-41)
Файл `engine/audio.js` (после node-fx.js). Выключен и ленив: до `enable(true)` нет AudioContext, устройство не открывается,
звуки не декодируются (`load` только запоминает источник), таймера нет. Стенды — `audio_check.html` (автомат), `audio_live.html` (на слух).
```js
engine.audio.enable(on) · enable() → bool     // звать из жеста человека (автоплей)
engine.audio.load(key, arrayBuffer | url)     // → Promise(key) — исполнится, когда звук декодирован (декод — после enable(true))
engine.audio.unload(key)
engine.audio.play({ sound, channel, volumeDb, kind, loop, pitch: { jitter }, place }) → channel | null
  // place: { body: ref, dx, dy } (смещение — мировые единицы) | { world: { x, y } } | { pan: −1…1 }
engine.audio.set(channel, { volumeDb?, place?, loop? }) · stop(channel, { fadeMs: 80 }) · onEnded(fn(channel))
engine.audio.setMasterVolume(db) · setKindVolume(kind, db) · stats
engine.bodiesInScreenRect(x, y, w, h) → [id]  // ноды и комнаты по нарисованному; отсечка по рамкам комнат; аллоцирует
engine.swayNode(ref, { angleDeg, periodMs, count, pauseMs, ease: 'cubic' | 'sine', visibleOnly }) → хэндл | −1
engine.stopSway(ref, now)
```
- **Громкость** (дБ): звук + вид + общая + близость + край. Близость — закон обратного расстояния по экранному размеру тела:
  `20·lg(размер / audioRefPx)`, потолок 0 дБ (ближе опорного не громче); точка мира — `audioRefWorld × зум`. За краем видимой
  части (с `setViewInsets`) — `−20·lg(1 + audioEdgeK·d)`, d — в долях диагонали, и плавное окно в тишину к краю звукового
  фрустума (`audioFrustumScreens` экранов). Ниже `audioMinDb` (−60) — неслышим. Баланс — от середины видимой части, ×`audioPanWidth`.
- **Голоса.** Пересчёт `audioUpdateHz` (10) раз в секунду по своему таймеру (только пока есть голоса) и досрочно при прыжке камеры.
  Зацикленный неслышим — пауза (узлов нет), снова слышен — продолжает с того же места. Одиночный неслышимый на старте — `null`;
  зацикленный — стартует на паузе. Тело освобождено (растворение) — голос затухает, `onEnded`. Смерть активности тела не конец:
  голос идёт за узелком.
- **Лимиты.** `audioVoicesMax` (256) — переполнение крадёт самый тихий (на паузе — первыми); один звук — не больше `audioMaxPerSound`
  (8) одновременно; один звук у одного тела — не чаще `audioRetriggerMs` (40 мс).
- **Канал** — непрозрачный ключ (строка или целое; 64-битные — строкой); `0`/не задан — свой. `play` в занятый канал — замена.
- Вкладка скрыта (`audioMuteHidden`) — контекст на паузе. Лимитер на общей шине (`audioLimiter`).
- **Покачивание** — эффект `'sway'` (`R26.NodeFx`): поворот карточки вокруг центра (и её тени), только пока качается; концы
  рёбер, линии оверлея и зона клика не поворачиваются. `count`: > 0 — столько качков; 0 — пока нода не станет приоритетной;
  −1 — пока не снимут. Снятие — доигрывает текущий качок до нуля; `now` — сразу. Со вспышкой — одновременно. Узелок и комната
  не качаются (у узелка эффект ждёт, пока он станет карточкой).

## 10⅛. Камера: чтение и перелёт по кривой
```js
engine.zoomBy(factor)                 // Д-38: зум к центру видимой части (factor > 1 — ближе); как колесо — жест человека
                                      //   (onCameraUser, kind 'keys'), прерывает перелёт; плавность — у хозяина
engine.getCamera()                    // → { cx, cy, k } — центр ВИДИМОЙ части в мире (с setViewInsets) и масштаб; то же, что
                                      //   принимают flyToPoint / flyPath
engine.flyPath(keys, durSec, opts)    // keys — [{ x, y, k }] (центр видимой части в мире, масштаб), от 2 точек → true | false
                                      //   opts.easeSec — разгон и торможение на концах (0.6); opts.onDone() — доехал
ov.lineGeom(h)                        // → { points: [{ x, y, z }], len, styleName } | null — мир уровня 0; z — высота дуги
ov.scaleForBlur(h, b)                 // → масштаб камеры, при котором на вершине дуги доля размытия = b (0…1) | null
```
- **flyPath.** Кривая — центростремительный Катмулл–Ром через точки по (x, y) и ln k, без петель на неравных отрезках.
  Скорость постоянна по ЭКРАННОЙ длине: пан в px экрана плюс зум в px диагонали видимой части. Разгон и торможение — трапеция
  скорости на концах. Без «горба» отдаления. Камера не в первой точке — путь начинается от неё, без скачка. Отступы видимой
  части учтены; ввод человека прерывает (onDone не зовётся); любой новый перелёт заменяет. durSec ≤ 0 — сразу в конец.
- **lineGeom / scaleForBlur** — по ПОСЛЕДНЕМУ НАРИСОВАННОМУ кадру линии: не было в кадре — `null`. Геометрия в мире от зума
  и пана не зависит — взять один раз при выборе сцены, дальше можно отъезжать. Только 3D-пунктир (стили `loadDashStyle`).
  Формула размытия — стиля: ζ = z·k/camD (зажат fsCap), m = 1/(1 − ζ), b = (m − 1)/blurM. Масштаб зажат zoomMin…zoomMax.
  Аллоцируют — звать при выборе сцены, не в каждом кадре.

## 10¼. Цели перетаскивания (`drag-targets.js`)
Перетаскивание ведёт хозяин (копия элемента в его слое, указатель захвачен им). Движок даёт:
```js
engine.nodeAt(x, y)                         // → id ноды ('i.gen') | null. x, y — px хоста. Только НАРИСОВАННЫЕ карточки (ноды, тулы, GUI);
                                            //   узелки и комнаты — нет; зона — как нарисовано. Дёшево: обход нарисованного (на 10k ≈ 4 мкс)
engine.setDropTargets({ allow: [ref…] })    // не из allow — бледнеют (вид протяжки: drawDimOpacity / drawDimShadowK / drawFadeMs); повторный
                                            //   вызов — заменить список без мигания; null — снять плавно
engine.addDropTargets([ref…])               // дописать к списку (въехали в кадр новые); → сколько добавлено
engine.dragPointer(x, y)                    // точка курсора на каждое движение; первая открывает сессию
engine.dragPointer(null)                    // конец сессии
```
- **Ноды, родившиеся во время**, и переродившиеся слоты — не в списке, бледные, пока хозяин не дошлёт.
- **Узелки** бледнеют (целью не бывают); **комнаты** — нет. Включена и протяжка связи — множители перемножаются.
- **Сессия `dragPointer`:** автопан у края видимой части (как у протяжки), **пан** пробелом или средней кнопкой, **зум** колесом и
  пинчем — движок ловит их сам через `window` в фазе захвата, хозяину пересылать ничего не надо. Колесо над панелью хозяина
  (вне хоста) движок не трогает. Сессия закрывается сама на уходе фокуса с окна и на `detach`.
- **`nodeAt` возвращает `null`**, а не −1 — решение автора 19.10.2026: так же, как остальные ручки с id.

## 10½. Точка на линии (Д-18)
`ov.screenPointOf(h, t)` → `{ x, y }` в px холста | `null`. `t` ∈ [0, 1]: 0 — начало (from), 1 — конец (to), 0.5 — вершина дуги.
Та точка, что нарисована в последнем кадре (с высотой и параллаксом). `null` — линия не нарисована (за экраном, прозрачна,
удалена) или тип её не умеет (сейчас умеет 3D-пунктир). Звать раз в кадр — после `engine.frame`.

## 11. Наконечники линий (Д-16, `overlay-dash.js`)
```js
ov.loadHead('clock', 'assets/overlay/head/clock.json', { upright: true });   // или ov.defineHead(name, json, opts)
h = ov.addLink({ from, to, asset: 'wait', head: { start: 'clock', end: 'arrow' } });   // имя | null на каждый конец
ov.set(h, { head: { end: null } });   // поменять один конец; ov.set(h, { arrow: 'both' }) — по-старому
```
- 'arrow' — стрелка штрихового стиля (секция arrow его атласа); своё — `defineHead`, один наконечник подходит к любому стилю.
  Без `head` работает прежнее `arrow: 'none' | 'start' | 'end' | 'both'`.
- Формат — как секция arrow атласа стиля: `{ frame: { size: [w, h], core: { p0, p1, thick } }, atlas: [{ lod, cell, size, cols, src: { w, b } }] }`.
  core p0 → p1 — от острия (у конца линии) к хвосту; `thick` — толщина линии в px кадра (масштаб = толщина линии у конца / thick).
  Тона: `w` — светлый (тёмная тема), `b` — тёмный (светлая). Уровни — квадраты 64 / 128 и т.п.
- `opts.upright` — стоит прямо (часы), центр — на середине core; `opts.flow` — направляет штрихи (по умолчанию: по линии — да,
  прямо — нет); `opts.glow` — свечение волной (по умолчанию: по линии — да, прямо — нет).
- Можно ссылаться до объявления — конец без наконечника, пока не объявлен. `linksBetween` отдаёт `head: { start, end }`.
- Сплошная линия — штатно: штриховой стиль с `dashGap: 1e9` (dashGap = штрих / зазор). Ручки HUD «штрих/зазор» пишут во все
  штриховые стили — это только HUD стенда (`setDashParam`); на рабочем пути без HUD не влияют. Свой ритм — свой стиль с
  другим `pxPerDash` (и `perMin`/`perMax` той же пропорции).


## Связи для укладки (Д-42 v4) — вторая фаза укладки
```js
engine.setLinks([[refA, refB, вес], …])   // весь набор, заменяет прежний; ref — activityId | индекс | «i.gen»; → число связей
engine.getLinks()                          // → [[idA, idB, вес], …]
engine.setLinkLayoutEnabled(on)            // вкл/выкл (выкл — укладка снова деревом, бит в бит)
engine.setLinkLengthMultiplier(value)      // положительный множитель d*; изменился — true и запрос перекладки
```
- **Где работает.** Внутри такта целей, сразу после дерева острова (фаза 1). Дальше в том же такте — стабилизации, рамки,
  стопка, как всегда. Стабилизация, стравливание, пины, физика ящиков не менялись.
- **Что делает.** Учитываются только связи внутри одной комнаты. Такт 1 — связанные сиблинги встают подряд. Такт 2 —
  решатель по напряжению (stress majorization): концы связей и их предки до общего предка тянутся к расстоянию d*,
  поддеревья едут с ними, остальные стоят на местах дерева. Непересечение внутри модели и финальное разведение — нод друг
  на друге нет. Дети не ближе к родителю по оси роста, чем в дереве. Хуже дерева по напряжению — пишется дерево.
- **Тёплый старт.** Повторная перекладка начинается с прошлого результата острова — граф не прыгает при каждой правке.
- **Без связей** в комнате — дерево бит в бит. `wLink: 0` — дерево (с порядком сиблингов по связям) бит в бит.
- **Связи — тем же вызовом, что рождение.** `setLinks` можно звать сразу после команды рождения, до такта: ключи по
  activityId переводятся в тела каждый такт укладки, после команд. Тогда граф сразу встанет на свои места. Позже — встанет
  деревом и через такт переедет.
- **Вес** связи λ (по умолчанию 0.5). α = min(1, wLink·Σλ) — насколько тело «граф», а не «дерево».
- Связи движок не рисует — это хозяин (оверлей).

| ключ | значение | смысл |
|---|---|---|
| `linkLenMode` | `'dir'` | d* по направлению пары (`'diag'` — по диагоналям) |
| `linkLenMul` | 1.0 | множитель d* |
| `wTree` / `wLink` | 1.0 / 3.0 | вес членов дерева / связей; `wLink` — ручка «дерево ↔ граф» |
| `wU` / `wOv` | 0.3 / 3 | вес «не ближе» / непересечения |
| `unlinkedMul` | 1.3 | несвязанные не ближе k·d* |
| `linkColliderMargin` | 0.25 | зазор несвязанной пары |
| `linkHops` / `linkHubCap` | 3 / 16 | глубина путей по связям / предел хаба |
| `linkSepFinal` / `linkSepPadPx` | true / 10 | финальное разведение и его зазор |
| `linkWarmStart` / `mu0` | true / 1.0 | тёплый старт и тающий якорь к прошлому |
| `solverMaxIt` | 300 | лимит итераций; упёрся — результат принимается как есть |
| `solverStopPx` / `solverCalmIters` | 0.05 / 20 | остановка: сдвиг меньше порога столько итераций подряд |
| `solverOmega` | 0.7 | затухание шага |
| `solverMinItCold` / `solverMinItWarm` | 20 / 60 | минимум итераций |
| `solverTimeoutMs` | 100 | предохранитель |

Пороги в px умножаются на мировой масштаб острова — во вложенных комнатах всё мельче одинаково.
Журнал — `u.stats.linkForce`: островов, итераций, мс (макс), активных, пар, стрессДерево → стрессИтог, финалНаложений,
безВыигрыша, таймаутов. Стенды: `links_v4_check.html` (автомат, 210 проверок), `links_live.html` (живой).

## Связь вдоль родословной (Д-43)
```js
engine.setLineageHeads(on)   // вкл: связь предок ↔ потомок одной комнаты (между ними только узелки) — наконечники на линии
                             // родословной вместо 3D-дуги; выкл (по умолчанию) — как было
// cfg.наконечник — два штриха; вид — `engine.setLineageHeadStyle({ angleDeg, lenPx, thick, linkOpacity })` / `getLineageHeadStyle()`: полный угол острия (56°), длина штриха в экранных px (20), толщина × ребра (1), непрозрачность рёбер на пути связи 0…1 или null — как у остальных рёбер (1). Ключи конфига: lineageHeadDeg (половина угла), lineageHeadLenPx, lineageHeadThick, lineageLinkOpacity; lineageHeadMul — размер блика импульса (3) — размер наконечника × экранной толщины ребра; cfg.lineageGlow (true) — ov.glow(h) такой связи бежит
// бликом по линии родословной (false — у таких связей импульса нет)
```
Наконечник — у получателя, остриём в него (по arrow/head связи). Через живую ноду, братья, межкомнатные — дуга.
Попадание, наведение, клик — как у дуги, по рёбрам пути. ⚠ С 10.11.2026 `addLink({ to })`, `setLinkTo`, `addMarker({ target })`
принимают id-строку «i.gen» как ноду (раньше строка ошибочно считалась точкой мира).
