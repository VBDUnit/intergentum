<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->

# Менеджер блоков Intergentum — приёмы и грабли систем управления памятью (проекция на нашу систему)

**Для:** исполнителя ТЗ [`TZ_phase1_06_block_manager.md`](docs_ru/dev/TZ/TZ_phase1/TZ_phase1_06_block_manager.md)
**Что:** исследование известных приёмов и граблей в системах управления памятью (page cache / swap ОС, user-space buffer-кэши PostgreSQL и RocksDB), **проецированное именно на менеджер блоков Intergentum**: что у нас уже есть, чего нет по сравнению с обычной ОС, и какие конкретные решения/ловушки это даёт при реализации.
**База:** [`concept_010_message.md`](docs_ru/canon/concept/kernel/concept_010_message.md) (разделы «Блок байт», «Температура», «Менеджер блоков», «Меры защиты»), [`architecture_010_message.md`](docs_ru/canon/architecture/kernel/architecture_010_message.md), [`concept_006_sync_primitives.md`](docs_ru/canon/concept/kernel/concept_006_sync_primitives.md).

> Метод: каждый внешний факт ниже опирается на страницу, реально прочитанную в этой сессии (цитата в разделе «Источники»). Всё, что не удалось заземлить на источник, помечено как [не подтверждено] или сведено к качественному описанию. Цифры со стороны Intergentum взяты из канона и ТЗ, а не из памяти.

---

## TL;DR

- Менеджер блоков — это **user-space page cache + swap**, но с блоками произвольного размера вместо страниц 4 КБ: грубее, проще, но «горячий» блок живёт в ОЗУ целиком (все-или-ничего), а единственная частичная резидентность — шапка.
- Наш дизайн «счётчики обращений + время последнего доступа + фоновое решение» — это семейство **CLOCK / NFU / Aging**, а не LRU со списком. Не строить глобальную сортированную структуру под каждым чтением: держать per-block атомарные счётчики и пусть фоновый поток делает sweep (как `nextVictimBuffer` в PostgreSQL).
- У нас **нет** явного двухуровневого active/inactive и ring-buffer'а для последовательного скана — это главная дыра против одноразовых потоковых чтений больших файлов, которые у нас штатны (вечно-холодные блок-ссылки на десятки–тысячи ГБ).
- `mmap` для холодных блоков — оптимизация **пути чтения**, а не механизм учёта памяти: ленивые major-fault'ы и то, что `MADV_DONT_NEED` **не гарантирует** вытеснения из page cache ОС. Реальная нагрузка на RAM может превысить то, что «думает» менеджер.
- Смена хранилища через `CompareExchange` при живых читателях — это ровно **ABA-проблема**. Наше спасение (GC: проигравший массив живёт до сборки; non-GC: счётчик текущих чтений) — форма deferred reclamation / refcount-gate. Никогда не CAS по голому указателю «по совпадению адреса».
- Два порога + гистерезис 2%/1 ГБ — это **PFF two-threshold control loop** против трешинга: без полосы гистерезиса блок на границе будет свопиться туда-обратно каждый тик. Не схлопывать в один порог.
- «Ссылка из горячего, копия из холодного» — верно **потому что байты неизменяемы** (принцип COW: шарить до мутации бесплатно). Никогда не ломать неизменяемость in-place.
- Финализатор GC недетерминирован и implementation-specific: для удаления своп-файла / снятия лока Windows использовать `weakref.finalize` (лёгкий, без ссылки на блок) + **явный** путь освобождения; окно удержания лока задокументировать.
- Целостность size+mtime — это **дешёвое обнаружение изменения**, а не гарантия: mtime подделывается `touch`, копируется rsync `-a`/untar (может предшествовать устройству), разрешение зависит от ФС. Слепая зона «тот же размер + тот же mtime» закрывается опциональным кусочным хешем и подпиской на события ОС, а не size+mtime.
- Повторный нагрев холодного блока под множеством читателей — **thundering herd**: коалесцировать запросы в одну in-flight операцию (single-flight), остальные читают из свопа meanwhile.

---

## 0. Рамка проекции: что мы сравниваем

Менеджер блоков Intergentum управляет байтовыми блоками с температурой HOT/COLD, резидентной шапкой (копия первых N байт, по умолчанию 4 КБ — [`concept_010_message.md:200`](docs_ru/canon/concept/kernel/concept_010_message.md#L200)), тремя категориями одним классом (вечно-горячие / меняющие температуру / вечно-холодные), своп-файлом и фоновым потоком вытеснения. По словам канона, «менеджер блоков похож на систему управления памятью в ОС» ([`concept_010_message.md:188`](docs_ru/canon/concept/kernel/concept_010_message.md#L188)).

Ключевое отличие от ОС, вокруг которого строится вся проекция: **гранулярность**. ОС оперирует страницами фиксированного размера (4 КБ) и может держать в ОЗУ отдельные страницы файла; Intergentum оперирует блоками произвольного размера, и «горячий» блок — это весь массив целиком. Единственный механизм частичной резидентности у нас — шапка ([`concept_010_message.md:84`](docs_ru/canon/concept/kernel/concept_010_message.md#L84)). Это делает систему проще (меньше объектов, нет page table), но переносит на софт то, что ОС получает от железа почти бесплатно.

---

## 1. Выбор алгоритма замены: статистика + фоновый поток ≈ CLOCK / NFU / Aging

**Внешний приём.** Классические алгоритмы замены страниц делятся на «маркирующие» (marking) и «консервативные»; LRU теоретически близок к оптимуму, но **дорог в реализации**: связный список требует перестановки элементов при каждом обращении ([1]). Дешёвые варианты — FIFO/Second-chance/**CLOCK** (круговой список + «стрелка», проверка reference-бита: если 0 — вытеснить, если 1 — сбросить и сдвинуть стрелку) и **NRU/NFU/Aging** (счётчики частоты/старения, выбор страницы с минимальным счётчиком) ([1]).

PostgreSQL реализует именно **clock-sweep**: дескрипторы образуют круговой список, `nextVictimBuffer` (беззнаковое 32-битное целое) вращается по часовой; кандидат вытесняется, если он unpinned и его `usage_count == 0`, иначе `usage_count` уменьшается на 1 и стрелка идёт дальше ([4]). `usage_count` ограничен 4 битами (максимум 15) — «remains unchanged once it reaches 15» ([4]). Автор прямо называет clock-sweep «a variant of NFU with low overhead; it selects less frequently used pages efficiently» ([4]).

RocksDB, чтобы не упереться в contention на одном LRU-списке, **шардирует** кэш: до 64 шардов, каждый со своим LRU-списком и hash-table, синхронизация — per-shard mutex; «the LRU list makes every cache read a likely write to the cache metadata» ([8]).

**Проекция на Intergentum.** Канон предписывает: блок хранит «счетчики частоты обращений... время последнего доступа... для того, чтобы ядро понимало, кого охлаждать» ([`concept_010_message.md:48`](docs_ru/canon/concept/kernel/concept_010_message.md#L48)), а менеджер «считать статистику обращений... и на основе этого **в фоне** принимать решение стоит ли какие-либо блоки охлаждать или разогревать» ([`concept_010_message.md:190`](docs_ru/canon/concept/kernel/concept_010_message.md#L190)). Это по форме — NFU/Aging/CLOCK, а **не** LRU со списком.

- **У нас есть:** per-block атомарные счётчики + timestamp + RW-lock блока (уровень выше замков коллекций — [`TZ_phase1_06_block_manager.md:35`](docs_ru/dev/TZ/TZ_phase1/TZ_phase1_06_block_manager.md#L35)). Это уже снимает главную грабли LRU-списка: нет глобальной структуры, которую надо мутировать под каждым чтением.
- **Чего нет / не делать:** не строить глобальный отсортированный список «по частоте/времени» и не переупорядочивать его на каждом обращении — это и есть дорогая реализация LRU ([1]). Пусть фоновый поток один раз за тик (по умолчанию 1 минута — [`concept_010_message.md:203`](docs_ru/canon/concept/kernel/concept_010_message.md#L203)) пройдёт по кандидатам и выберет жертву, как `nextVictimBuffer` ([4]).
- **Грабли:** блоки у нас **разноразмерны** (в отличие от страниц). «Самый часто читаемый» блок может быть на порядки больше другого — чистая частота обращений без учёта размера даст кривые решения. При выборе жертвы и при нагреве учитывать размер блока, а не только счётчик (канон уже требует для нагрева: «текущая нагрузка + размер часто читаемого блока не превышает этот порог» — [`concept_010_message.md:204`](docs_ru/canon/concept/kernel/concept_010_message.md#L204)).
- **Масштабирование:** если число блоков велико, per-block RW-lock на каждом чтении может стать contention-узлом. RocksDB показывает приём — шардировать учёт по хэшу идентификатора блока, чтобы параллельные чтения не бились в один замок ([8]). Это опционально для фазы 1, но стоит держать в голове при стрессе «тысяча потоков» (гейт ТЗ).

---

## 2. Защита от одноразовых потоковых чтений: admission и двухуровневость

**Внешний приём.** Linux делит страницы page cache на **active** и **inactive** LRU-сеты: «to protect working-set pages from being evicted by one-off streaming reads (such as large sequential file copies)» ([6]); при первом доступе страница идёт в inactive, при повторных — поднимается в active, а вытеснение начинается с inactive ([1]). PostgreSQL для **последовательного скана** большой таблицы не использует общий пул, а выделяет маленький временный **ring buffer** (256 КБ): «If a backend process reads a large table without a ring buffer, the operation may evict all pages in the buffer pool... The ring buffer prevents this by providing a dedicated temporary area for large tables» ([4]); 256 КБ выбрано так, чтобы «fit in L2 cache» ([4]).

**Проекция на Intergentum.** У нас потоковые чтения больших объёмов — **штатная** ситуация: вечно-холодные блок-ссылки на реальные файлы «единицы-десятки-сотни-тысячи гигабайт» ([`concept_010_message.md:108`](docs_ru/canon/concept/kernel/concept_010_message.md#L108)), а также чтение целых больших чанков.

- **У нас есть (частично):** резидентная шапка — мелкие чтения первых байт никогда не трогают тело и не провоцируют разогрев ([`concept_010_message.md:88`](docs_ru/canon/concept/kernel/concept_010_message.md#L88)). Это защищает «узнавание формата / метаданные в начале» от потоковой нагрузки.
- **Чего нет (главная дыра):** явного двухуровневого active/inactive и ring-buffer'а для bulk-чтения. Последовательное чтение большого меняющего-температуру блока целиком затащит его в ОЗУ и может вытеснить чужой горячий working set — ровно та ситуация, против которой PostgreSQL вводит ring ([4]) и Linux — inactive list ([1][6]).
- **Грабли / решение:** (а) не считать одноразовый bulk-read «частым чтением» для решения о нагреве — иначе потоковый проход по файлу ошибочно греет его; (б) рассмотреть детекцию последовательного скана и/или отдельный буфер для bulk-чтения, чтобы он не загрязнял общий учёт. Это **проектное решение**, а не жёсткое требование канона — помечено как open question (§ «Конфликты»).

---

## 3. mmap для холодных / вечно-холодных блоков — и его грабли

**Внешний приём.** `mmap` файла читается **лениво**: маппинг создаёт VMA, но не читает файл; каждое обращение к ещё не загруженной странице вызывает page fault — minor (страница уже в page cache, диска нет) или major (нужен disk I/O) ([5]). `MADV_DONT_NEED` **не гарантирует** вытеснения: «If the Linux kernel has no memory pressure issues, why should it drop pages from Page Cache?... It informs the kernel that it can remove these pages from the corresponding page table» — без давления ядро может оставить страницы в кеше ([5]).

Канон прямо предлагает задействовать mmap для холодных и вечно-холодных блоков: «для больших объёмов можно использовать технологию **mmap** - т.е. проецировать байты диска в ОЗУ» ([`concept_010_message.md:199`](docs_ru/canon/concept/kernel/concept_010_message.md#L199)) и «можно в большей степени задействовать механизмы `mmap` для работы с холодными и вечно холодными блоками» ([`concept_010_message.md:218`](docs_ru/canon/concept/kernel/concept_010_message.md#L218)).

**Проекция на Intergentum.**
- **У нас есть:** асинхронный путь чтения из файла/свопа — ленивые major-fault'ы mmap ложатся в него естественно (чтение и так не синхронное).
- **Грабли 1 — контракт sync-read.** Нельзя предполагать, что mmap-область резидентна: первое чтение диапазона = major fault = disk I/O на потоке читателя. Для горячих блоков sync-read обязан быть мгновенным из ОЗУ ([`concept_010_message.md:193`](docs_ru/canon/concept/kernel/concept_010_message.md#L193)); для холодных — только async из файла ([`concept_010_message.md:192`](docs_ru/canon/concept/kernel/concept_010_message.md#L192)). mmap не должен ломать это разделение.
- **Грабли 2 — учёт памяти.** Вся модель Intergentum «холодный = вне ОЗУ», но mmap-проекция держит страницы в **page cache ОС** до тех пор, пока ядро само не решит иначе ([5]). То есть реальное потребление RAM может превысить то, что менеджер считает «выгруженным». `MADV_DONT_NEED` при охлаждении — лишь совет, а не гарантия освобождения ([5]). **Вывод:** mmap — оптимизация пути чтения, а **не** механизм учёта нагрузки; целевые пороги и гистерезис (§5) должны опираться на размер блоков, а не на «мы же выгрузили в mmap».
- **Грабли 3 — двойное кэширование.** Если один файл читается и через обычный I/O (своп), и через маппинг (блок-ссылка), ОС может держать его страницы в кешах дважды. Точный масштаб зависит от ядра/версии [не подтверждено количественно] — проверить на целевых ОС, а не предполагать.
- **Целостность.** Вокруг mmap-чтения всё равно обязателен отпечаток size+mtime до и после ([`concept_010_message.md:94`](docs_ru/canon/concept/kernel/concept_010_message.md#L94), [`concept_010_message.md:297`](docs_ru/canon/concept/kernel/concept_010_message.md#L297)) — маппинг не отменяет риск изменения файла под ногами.

---

## 4. Конкурентная смена хранилища: ABA, CAS и refcount-gate

**Внешний приём.** **ABA-проблема**: «a location is read twice, has the same value for both reads... another thread can execute between the two reads and change the value, do other work, then change the value back», обманывая CAS в том, что ничего не менялось ([2]). Классический случай — lock-free структура: элемент удалён, память освобождена и заново выделена по тому же адресу; указатель на новый элемент равен старому ([2]). Обходные пути: **tag/stamp-биты** к значению (следующий CAS провалится даже при совпадении адреса), **hazard pointers**, или **deferred reclamation** через RCU — «waiting for an RCU grace period before freeing any removed data elements» ([2]).

COW в ОС делит страницы, помечая их read-only и ведя **счётчик ссылок**; запись перехватывается ядром, которое выделяет новую страницу и декрементирует счётчик ([3]); Qt использует «atomic compare-and-swap operations to increment or decrement the internal reference counter» для безопасного шаринга между потоками без mutex'ов ([3]).

**Проекция на Intergentum.** Охлаждение/нагрев меняют хранилище блока через `InterlockedCompareExchange` (полный массив ↔ шапка), **пока идут чтения**, и «ни одного лока на время смены» ([`concept_010_message.md:209`](docs_ru/canon/concept/kernel/concept_010_message.md#L209), [`TZ_phase1_06_block_manager.md:37`](docs_ru/dev/TZ/TZ_phase1/TZ_phase1_06_block_manager.md#L37)). Это ровно ABA-сценарий ([2]): читатель зафиксировал старый указатель на массив, фоновый поток поменял хранилище (и GC мог освободить/заново выделить), и CAS по голому указателю может «удачно» сработать против **другого** объекта.

- **У нас есть (правильное спасение):** канон разделяет языки. В GC-языках после замены массива на шапку «делать ничего не надо - даже если параллельно происходит чтение, оно успешно завершится» — проигравший массив живёт до сборки ([`concept_010_message.md:209`](docs_ru/canon/concept/kernel/concept_010_message.md#L209)). Это и есть **deferred reclamation** из [2]: освобождение отложено, пока не завершатся все in-flight операции. В non-GC — «вести индивидуальный счетчик текущих чтений блока, и удалить его только когда счетчик будет равен нулю» ([`concept_010_message.md:209`](docs_ru/canon/concept/kernel/concept_010_message.md#L209)) = **refcount-gate**, тот же принцип, что pin/refcount в PostgreSQL («Pin the buffer descriptor... by increasing its refcount», вытеснение только unpinned — [4]) и COW-счётчик ссылок ([3]).
- **Грабли:** (а) не CAS по голому указателю «по совпадению адреса» — либо ставить stamp/версию на хранилище, либо гарантировать время жизни проигравшего объекта через GC/refcount; (б) **не** брать RW-lock блока на всё время смены температуры — это аттрактор ТЗ («Лок на время смены температуры "так безопаснее" → Ошибка 2 навыка» — [`TZ_phase1_06_block_manager.md:66`](docs_ru/dev/TZ/TZ_phase1/TZ_phase1_06_block_manager.md#L66)): читать исходник, переключить атомарно, проигравший — выбросить.
- **Проверка:** contract-тест «чтение, начатое до охлаждения, завершается успешно; проигравший нагрев выбрасывается; ни одного лока на время смены (замер: чтения не ждут)» ([`TZ_phase1_06_block_manager.md:44`](docs_ru/dev/TZ/TZ_phase1/TZ_phase1_06_block_manager.md#L44)) и стресс «1000 потоков читают блок, пока фон меняет температуру — ни одного порванного чтения» ([`TZ_phase1_06_block_manager.md:53`](docs_ru/dev/TZ/TZ_phase1/TZ_phase1_06_block_manager.md#L53)) — это и есть приёмка ABA-безопасности.

---

## 5. Трешинг и гистерезис: почему два порога + 2%/1 ГБ — правильно

**Внешний приём.** **Трешинг** — состояние, когда система «spends significantly more time servicing page faults and swapping pages in and out of storage than it does executing actual application instructions» ([6]). Модель working set (Peter J. Denning, 1968) задаёт минимальный набор страниц для прогресса без трешинга; если суммарный спрос превышает доступные фреймы — система коллапсирует ([6]). Практический контур управления — **Page-Fault Frequency** с двумя порогами: «High Fault Rate (Rate > Upper Threshold U): ... allocates additional physical frames» и «Low Fault Rate (Rate < Lower Threshold L): ... reclaims unused frames» ([6]) — полоса между U и L и есть гистерезис, не дающий дёргать аллокацию на каждом измерении.

**Проекция на Intergentum.** У нас три уровня порогов:
- **триггер включения фонового свопа:** 30% ОЗУ или 32 ГБ в абсолюте — «Если суммарный размер блоков превышает **хотя бы один из порогов** запускается фоновый поток» ([`concept_010_message.md:202`](docs_ru/canon/concept/kernel/concept_010_message.md#L202));
- **целевая нагрузка:** 50% и 32 ГБ, «Рельный целевой порог = min(озу × проценты; абсолютный порог)» ([`concept_010_message.md:204`](docs_ru/canon/concept/kernel/concept_010_message.md#L204));
- **гистерезис:** «два параметра % от реальной ОЗУ и абсолют, берется минимум. Значения по умолчанию - 2% и 1 Гб» ([`concept_010_message.md:205`](docs_ru/canon/concept/kernel/concept_010_message.md#L205)).

Это напрямую ложится на PFF two-threshold loop ([6]): верхний порог = «начать охлаждать», нижний (цель − гистерезис) = «разрешить нагрев». **Полоса гистерезиса — именно то, что предотвращает трешинг**: без неё блок, балансирующий на границе порога, будет свопиться туда-обратно каждый тик фоновой проверки (1 минута), сжигая I/O и деградируя систему.

- **У нас есть:** двойной триггер «хотя бы один порог» + целевой min(%) + гистерезис min(%) — правильная форма anti-thrashing контура ([6]). Нагрев только при частом чтении **и** если нагрузка+размер ≤ цели, начиная с самого читаемого ([`concept_010_message.md:204`](docs_ru/canon/concept/kernel/concept_010_message.md#L204)) — аналог «allocate frames to the starved process» в PFF.
- **Грабли:** не схлопывать три порога в один; не греть блок, если это поднимет нагрузку выше цели (иначе мгновенный обратный своп = трешинг). Soak-тест ТЗ «у целевого порога без дребезга» ([`TZ_phase1_06_block_manager.md:31`](docs_ru/dev/TZ/TZ_phase1/TZ_phase1_06_block_manager.md#L31)) и contract «ниже цели − гистерезис — не дёргает; сначала самый читаемый греется» ([`TZ_phase1_06_block_manager.md:50`](docs_ru/dev/TZ/TZ_phase1/TZ_phase1_06_block_manager.md#L50)) — это и есть критерий anti-thrashing.
- **Отличие от ОС:** у ОС под давлением есть OOM killer / PSI, которые убивают процессы ([6]); у Intergentum **нет** «убить» — система деградирует (async-чтение из свопа) вместо падения. Это безопаснее для долгоживущей агентной системы, но перекладывает всю нагрузку по не-перерасходу RAM на дисциплину порогов и гистерезиса: менеджер обязан никогда не давать RAM улететь в бесконечность.

---

## 6. Immutable + shared refs: почему «ссылка из горячего, копия из холодного» — верно

**Внешний приём.** COW — «the same data is shared between programs until one tries to modify it... If no changes are made, no private copy is created, saving resources» ([3]). В ОС это реализуется read-only страницами + счётчиком ссылок; мутация перехватывается и копируется ([3]).

**Проекция на Intergentum.** Блоки **неизменяемы**; несколько чанков могут ссылаться на один блок — «Это нормально, и это часто происходит» ([`concept_010_message.md:46`](docs_ru/canon/concept/kernel/concept_010_message.md#L46), [`concept_010_message.md:245`](docs_ru/canon/concept/kernel/concept_010_message.md#L245)).

- **У нас есть (и это правильно):** «Если блок горячий, то при чтении возвращается **ссылка** на байты блока - они неизменяемые... Если блок холодный - возвращается **копия байт**» ([`concept_010_message.md:199`](docs_ru/canon/concept/kernel/concept_010_message.md#L199)). Возврат ссылки из горячего безопасен **именно потому, что байты неизменяемы** — это и есть COW-принцип «шарить до мутации бесплатно» ([3]): копировать не нужно, менять никто не будет. Холодный возвращает копию, потому что нельзя выдать стабильный указатель в mmap/своп-область, которую ОС может вытеснить (§3).
- **Грабли:** неизменяемость — несущая инварианта. Любая in-place правка байтов (даже «оптимизация») ломает возврат ссылок и шаринг между чанками. Даже ленивые кеши токенов при блоке безопасны только потому, что «полностью восстановимы пересчётом из неизменяемых байт» ([`concept_010_message.md:50`](docs_ru/canon/concept/kernel/concept_010_message.md#L50)) — тот же принцип [3].
- **Счётчик ссылок** на блок ведёт язык/куча, «в самой агентной системе не нужно работать над этим» ([`concept_010_message.md:245`](docs_ru/canon/concept/kernel/concept_010_message.md#L245)) — как в COW/Qt, где refcount атомарный и прозрачный ([3]). Не дублировать его вручную.

---

## 7. Финализатор GC: недетерминизм удаления своп-файла / снятия лока

**Внешний приём.** Обработка `__del__` «is notoriously implementation specific, since it depends on internal details of the interpreter's garbage collector» ([9]); до Python 3.4 объект с `__del__` в цикле ссылок вообще не собирался — PEP 442 «obsoletes the current guideline that 'objects with a __del__ method should not be part of a reference cycle'» ([10]). Рекомендуемый путь — `weakref.finalize`: «a finalizer will always survive until the reference object is collected», вызывается при сборке и при выходе, но «It is important to ensure that func, args and kwargs do not own any references to obj... since otherwise obj will never be garbage collected» ([9]).

**Проекция на Intergentum.** Канон прямо предупреждает: вечно-холодный блок-ссылка держит лок реального файла (Windows), и «этот файл будет недоступен для записи **произвольное время, пока сборщик мусора не удалит** холодный блок-ссылку из памяти. Следует это задокументировать» ([`concept_010_message.md:207`](docs_ru/canon/concept/kernel/concept_010_message.md#L207)). Финализатор блока — «только лок файла и своп-файл... ничего тяжёлого (замер времени)» ([`TZ_phase1_06_block_manager.md:35`](docs_ru/dev/TZ/TZ_phase1/TZ_phase1_06_block_manager.md#L35), [`TZ_phase1_06_block_manager.md:52`](docs_ru/dev/TZ/TZ_phase1/TZ_phase1_06_block_manager.md#L52)).

- **Грабли:** (а) не полагаться на `__del__` для освобождения ресурсов — время вызова недетерминировано и зависит от реализации ([9]); (б) финализатор через `weakref.finalize` **не должен** держать ссылку на блок (иначе блок никогда не соберётся, лок/своп-файл удержатся вечно — [9]); (в) финализатор лёгкий: только снять лок + удалить своп-файл.
- **Решение:** использовать `weakref.finalize` для удаления своп-файла и снятия лока Windows ([9]), **плюс** явный путь освобождения через акты (`block.unlink/delete`) — чтобы не зависеть от тайминга GC вообще. Окно удержания лока задокументировать, как требует [`concept_010_message.md:207`](docs_ru/canon/concept/kernel/concept_010_message.md#L207).

---

## 8. Целостность файла без полного хеша: size+mtime и его слепые зоны

**Внешний приём.** rsync по умолчанию решает, менять ли файл, «only compares the file size and modification time (mtime)» ([7]). mtime ненадёжен: `touch` подделывает mtime **без изменения содержимого** — «It's just that easy to forge a file's mtime» ([7]); rsync `-a`/untar копируют метаданные «exactly, including the mtime... its mtime may predate your device» ([7]); git поэтому «keeps its own internal file modification timestamp records and notably does not update mtime values» ([7]). Вывод автора: «Don't use mtime for anything important. Its meaning is debatable, and it's a convenient fiction at best» ([7]).

**Проекция на Intergentum.** Для блоков, чьи байты лежат в реальном файле (блок-ссылка **и** своп), канон требует «запечатлевать таймстамп времени изменения файла и точный размер... а при каждом чтении снова узнавать размер файла и таймстамп и сверять» ([`concept_010_message.md:121`](docs_ru/canon/concept/kernel/concept_010_message.md#L121)), «перед и после каждого чтения данных из такого своп файла следует сверять его размер и таймстамп изменения. И если обнаружено изменение - блоку ставится флаг ошибка» ([`concept_010_message.md:94`](docs_ru/canon/concept/kernel/concept_010_message.md#L94)). Хеш — опционально, **выключен по умолчанию**, кусочный (по 16 МБ) с потолком размера ([`concept_010_message.md:304`](docs_ru/canon/concept/kernel/concept_010_message.md#L304), [`concept_010_message.md:306`](docs_ru/canon/concept/kernel/concept_010_message.md#L306)).

- **Слепые зоны size+mtime** ([7]): (а) подмена `touch` — тот же размер, тот же mtime, другое содержимое → не обнаружено; (б) mtime может предшествовать устройству (копия метаданных); (в) разрешение метки зависит от ФС и может быть грубым — два изменения в пределах одного интервала неразличимы [качественно].
- **Что это значит для нас:** двойная проверка до/после чтения ловит **изменение во время** чтения (файл поменялся между двумя сверками) — это её реальная ценность. Она **не** ловит уже существующую подмену «тот же размер + тот же mtime». Канон честно признаёт: «Это не гарантирует обнаружение изменений на 100%, но для подавляющего большинства случаев этого хватит» ([`concept_010_message.md:121`](docs_ru/canon/concept/kernel/concept_010_message.md#L121)).
- **Компенсация (defense-in-depth):** лок файла от записи на Windows ([`concept_010_message.md:117`](docs_ru/canon/concept/kernel/concept_010_message.md#L117)); подписка ядра на события изменения файлов ОС при пуске для всех вечно-холодных блок-ссылок ([`concept_010_message.md:122`](docs_ru/canon/concept/kernel/concept_010_message.md#L122)); опциональный кусочный хеш с потолком ([`concept_010_message.md:306`](docs_ru/canon/concept/kernel/concept_010_message.md#L306)).
- **Грабли:** не продавать size+mtime как «целостность» — это дешёвое обнаружение изменения. Не считать хеш файла целиком (аттрактор ТЗ: «Хеш файла целиком → отпечаток + кусочный с потолком» — [`TZ_phase1_06_block_manager.md:68`](docs_ru/dev/TZ/TZ_phase1/TZ_phase1_06_block_manager.md#L68)); для вечно-холодных на сотни ГБ полная хеш-таблица «может стать серьёзным испытанием», поэтому нужен потолок ([`concept_010_message.md:306`](docs_ru/canon/concept/kernel/concept_010_message.md#L306)).

---

## 9. Thundering herd при повторном нагреве: single-flight

**Внешний приём.** **Thundering herd / cache stampede**: «a large number of concurrent requests all miss the cache at the same instant... every request tries to regenerate the same value independently, when only one regeneration was ever necessary» ([11]). Решение — request coalescing / **single-flight**: «The lock converts a thundering herd into a queue of one worker, many waiters»; таблица: «N concurrent misses → 1 DB query + (N-1) cache reads» против «N concurrent misses → N DB queries» ([11]).

**Проекция на Intergentum.** Когда холодный блок повторно нагревают, множество читателей может одновременно запросить нагрев → N избыточных копий файл→ОЗУ. Канон уже содержит зерно single-flight: менеджер должен «Принять запрос на изменение температуры блока (подогрев/охлаждение) и **отдать корутину если операция запущена**» ([`concept_010_message.md:179`](docs_ru/canon/concept/kernel/concept_010_message.md#L179)) — то есть коалесцировать конкурентные запросы в одну in-flight операцию и выдать её корутину остальным.

- **У нас есть:** асинхронное чтение во время нагрева «читают из того же своп файла» ([`concept_010_message.md:211`](docs_ru/canon/concept/kernel/concept_010_message.md#L211)) — это поведение «losers keep working» из [11]: проигравшие не бьют в диск, а читают из свопа meanwhile.
- **Грабли / решение:** сделать нагрев **идемпотентным/коалесцированным** per-block: одна копия, много ожидающих ([11]); не запускать N параллельных копий одного диапазона. Отмена async-чтения — штатный механизм ([`concept_010_message.md:186`](docs_ru/canon/concept/kernel/concept_010_message.md#L186)), что покрывает «bounded fallback» из [11] (ожидающий не висит вечно).

---

## Сквозной анализ: ОС-фича → есть/нет у Intergentum

| Механизм ОС | У Intergentum | Комментарий |
|---|---|---|
| Замена страниц (CLOCK/NFU/Aging) | **Есть** (статистика + фоновый поток) | Не LRU-списком; per-block счётчики, sweep фоном (§1) [1][4] |
| Hardware reference/dirty bits | **Нет** — софт-счётчики на каждом чтении | Дороже, но блоков на порядки меньше страниц — допустимо [1] |
| Двухуровневый active/inactive | **Нет** | Дыра против потоковых чтений (§2) [1][6] |
| Ring buffer для seq-scan | **Нет** (есть только шапка) | Рассмотреть детекцию bulk-read (§2) [4] |
| mmap ленивое чтение | **Есть** (async-путь) | Не ломать sync/async контракт; major fault на читателе (§3) [5] |
| Гарантированное вытеснение (MADV_DONT_NEED) | **Нет гарантии** | mmap ≠ учёт памяти; RAM может превысить расчёт (§3) [5] |
| ABA-безопасная смена указателя | **Есть** (GC deferred reclamation / refcount-gate) | Не CAS по голому указателю; без лока на время смены (§4) [2][3] |
| Anti-thrashing контур (PFF, гистерезис) | **Есть** (два порога + 2%/1 ГБ) | Не схлопывать в один порог (§5) [6] |
| COW / shared immutable refs | **Есть** (неизменяемые байты, ссылка из горячего) | Несущий инвариант; не ломать in-place (§6) [3] |
| Детерминированный финализатор | **Нет** (GC недетерминирован) | `weakref.finalize` + явное освобождение; задокументировать лок (§7) [9][10] |
| Целостность без полного хеша | **Есть** (size+mtime до/после + опц. кусочный хеш) | Это обнаружение изменения, не гарантия; слепые зоны mtime (§8) [7] |
| Single-flight при re-warm | **Частично есть** (корутина запущенной операции) | Коалесцировать нагрев per-block (§9) [11] |
| OOM killer / PSI (убийство под давлением) | **Нет** — деградация вместо падения | Безопаснее, но вся нагрузка по RAM на порогах/гистерезисе (§5) [6] |

---

## Конфликты и открытые вопросы

- **Взаимосвязь 30% (триггер потока) vs 50% (цель) vs гистерезис.** Канон задаёт три уровня, но не явно фиксирует, на каком именно пороге начинается охлаждение против возобновления нагрева. Естественное чтение: фоновый поток просыпается при 30%, агрессивные решения целятся в 50%, а нагрев разрешён ниже «цель − гистерезис». **Рекомендация:** исполнителю явно определить пороги start-cool / resume-warm и покрыть их soak-тестом без дребезга ([`TZ_phase1_06_block_manager.md:31`](docs_ru/dev/TZ/TZ_phase1/TZ_phase1_06_block_manager.md#L31), [`concept_010_message.md:204`](docs_ru/canon/concept/kernel/concept_010_message.md#L204)).
- **Двухуровневость / ring для bulk-read (§2).** Ни один источник не предписывает её для блочно-гранулярного кэша; ring PostgreSQL специфичен для пула страниц 8 КБ. Это проектное решение, а не жёсткое требование — решить осознанно, зафиксировав в отчёте исполнителя.
- **Масштаб двойного кэширования (своп + маппинг одного файла).** Качественный риск; точное влияние на RAM зависит от ядра/версии [не подтверждено количественно] — измерить на целевых ОС, не предполагать (§3).
- **Реакция на ошибочный блок.** Канон описывает исключение при обращении к содержимому ([`concept_010_message.md:52`](docs_ru/canon/concept/kernel/concept_010_message.md#L52)); ТЗ вводит конфигурируемую реакцию `warn` (чтение + предупреждение) / `raise` (исключение у обоих чтений — [`TZ_phase1_06_block_manager.md:45`](docs_ru/dev/TZ/TZ_phase1/TZ_phase1_06_block_manager.md#L45)). Какой режим по умолчанию — зафиксировать в contract-тестах.

---

## Методология

- **Режим:** deep (исследование с проекцией на конкретную систему).
- **Под-вопросы:** 10 (алгоритмы замены; admission/двухуровневость; mmap и его грабли; ABA/CAS/refcount при смене хранилища; трешинг и гистерезис; immutable+shared refs/COW; GC-финализаторы; целостность size+mtime; user-space buffer caches PostgreSQL/RocksDB; thundering herd/single-flight).
- **Поиск:** ~7 DDG-запросов в этой сессии (часть под-вопросов закрыта прямыми каноническими URL без поиска).
- **fetch_url:** 13 успешных / 13 попыток в этой сессии — 2 локальных дока Intergentum + 11 внешних. Все вернули `ok=true` с полным текстом; это и есть проверка здоровья ссылок (сильнее, чем зонд на 1000 символов).
- **Wikipedia baseline:** использован (Page_replacement_algorithms — первый fetch), дал каркас по алгоритмам замены + active/inactive Linux.
- **Источники, которые не удалось прочитать и исключены из финала:** `foldermanifest.com/blog/rsync-checksum-vs-manifest-verification` (таймаут) и `bugzilla.kernel.org/show_bug.cgi?id=203665` (anti-bot Proof-of-Work вместо контента). Покрытие надёжности mtime взято с `jaysherby.com`; пункт о грубом разрешении метки оставлен качественным.
- **Уверенность:** высокая — по маппингу алгоритмов замены, ABA/конкурентной смене, трешинг/гистерезис, GC-финализаторам, слепым зонам целостности; средняя — по деталям учёта RAM при mmap (зависит от версии ядра) и масштабу двойного кэширования.
- **Ограничения:** техники page-pool (PostgreSQL/RocksDB) гранулярны страницами 8 КБ; проекция на блоки произвольного размера — аналогия, а не drop-in. Первичных источников Linux-kernel по active/inactive internals прочитано только через Wikipedia + обобщающие статьи.

---

## Источники

[1] Page replacement algorithms — https://en.wikipedia.org/wiki/Page_replacement_algorithms
[2] ABA problem — https://en.wikipedia.org/wiki/ABA_problem
[3] Copy-on-write — https://en.wikipedia.org/wiki/Copy-on-write
[4] 8.4 Buffer management mechanisms (PostgreSQL) — Hironobu Suzuki @ InterDB — https://www.interdb.jp/pg/pgsql08/04.html
[5] More about mmap() file access — Viacheslav Biriukov — https://biriukov.dev/docs/page-cache/5-more-about-mmap-file-access/
[6] Thrashing, Working-Set Model & Page-Fault Frequency — cosmiclearn — https://www.cosmiclearn.com/opsys/vm_thrashing.php
[7] Don't Rely On mtime For Anything Important — Jay's blog (jaysherby) — https://jaysherby.com/dont-rely-on-mtime-for-anything-important/
[8] Block Cache — RocksDB wiki — https://github.com/facebook/rocksdb/wiki/Block-Cache
[9] weakref — Weak references — Python 3.14 documentation — https://docs.python.org/3/library/weakref.html
[10] PEP 442 – Safe object finalization — https://peps.python.org/pep-0442/
[11] The Thundering Herd Problem (Cache Stampede) — and How to Tame It — dev.to — https://dev.to/kamal_namdeo/the-thundering-herd-problem-cache-stampede-and-how-to-tame-it-5hb9

**Локальные документы Intergentum (цитируются по строкам в тексте):** [`concept_010_message.md`](docs_ru/canon/concept/kernel/concept_010_message.md), [`architecture_010_message.md`](docs_ru/canon/architecture/kernel/architecture_010_message.md), [`TZ_phase1_06_block_manager.md`](docs_ru/dev/TZ/TZ_phase1/TZ_phase1_06_block_manager.md); контекст: [`concept_000_overview.md`](docs_ru/canon/concept/kernel/concept_000_overview.md), [`concept_006_sync_primitives.md`](docs_ru/canon/concept/kernel/concept_006_sync_primitives.md).
