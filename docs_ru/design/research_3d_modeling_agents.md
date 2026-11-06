<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
<!-- Ресёрч по ТЗ docs_ru/dev/TZ/inbox_roles_06_11/tz_research_3d_modeling_agents_06_11.md; получен 06.11 -->
# Стабильные ID граней, ID-цветовой рендер и diff-отчёты для 3D-агента: prior art, подводные камни и правила скилла

Идея micro3d не нова по частям, но, судя по найденным источникам, её сборка в один цикл никем не описана. Предшественники есть у каждой части: у стабильных имён граней — topological naming в CAD и FreeCAD 1.0/Onshape, у журнала «появилось/исчезло/изменилось» — история Generated/Modified/IsDeleted в OpenCascade, у ID-цветовой заливки — ID-pass и Cryptomatte, у подписей на картинке для VLM — Set-of-Mark. Ни одна найденная LLM-CAD или LLM-Blender система не сводит все четыре в один цикл «действие → отчёт-diff → ID-рендер → имя грани из картинки в следующее действие». Главный риск — не новизна идеи, а надёжность зрения. Измерения показывают, что VLM путают соседние метки, выдумывают несуществующие, плохо различают близкие цвета и сильно зависят от стиля маркеров. Поэтому имя грани должно быть источником истины, текст отчёта — основным каналом, а картинка — только подтверждением.

## TL;DR

- **Prior art есть по частям, целиком — нет.** Ближе всего подходят: LLM4CAD-Editor (символьные имена граней вроде `revolve_1.top_cap` дают в 1,4 раза более надёжное редактирование, чем координатные селекторы CadQuery), Pointer-CAD (LLM выбирает грань/ребро указателем), история OCCT Generated/Modified/IsDeleted, детерминированные ID Onshape и алгоритм Realthunder в FreeCAD 1.0. Цвет как идентификатор встречается только у людей-аннотаторов и в compositing (ID pass, Cryptomatte). Агентам ID-цвет как канал адресации, судя по источникам, никто не давал.
- **Метки помогают сильным моделям и почти бесполезны или вредны слабым.** GPT-4V с SoM даёт 86,4 на RefCOCOg против 25,7 при выводе координат. В веб-агентах SoM-картинка проиграла текстовому списку вариантов (шаговая точность 20,3 против 39,1). При более чем 40 метках точность привязки ID падает до 0,62. 54% ошибок — «галлюцинация метки». Отсюда дизайн: текстовый отчёт первичен, на картинке не больше 20–30 меток, у каждой есть текстовая «легенда» (тип, площадь, нормаль, соседи).
- **Цвет — ненадёжный идентификатор, имя — надёжный.** VLM почти не различают близкие оттенки: изменение яркости на 5% даёт случайный уровень, нужно около 25%. Зелёные и пурпурные тона — слабое место. Текст на картинке перебивает цвет (эффект Струпа). Палитра — 12–16 максимально далёких цветов без градиентов освещения, имена — короткие ASCII-токены без цветовых слов. Цвет используйте для «где это», а имя — для «что это».

## A. Стабильные ID граней + ID-цветовой рендер + diff-отчёты

### A.1. Карта предшественников

| Область | Что делают | Что взять в micro3d |
|---|---|---|
| Set-of-Mark (Microsoft, 2023) | На регионы изображения накладывают номера/маски/рамки, VLM отвечает номерами | Метка = «произносимый» токен; маска + номер + рамка лучше, чем номер + маска |
| GUI/веб-агенты (SeeAct, VisualWebArena, OmniParser, WebVoyager) | ID-рамки на интерактивных элементах | Плотность меток убивает точность; текстовые описания рядом с ID её спасают |
| Topological naming (Capoyleas–Chen–Hoffmann 1996, Kripac 1997) | Имя грани = как она порождена; сопоставление имён после перестроения | Имена по происхождению, а не по порядку обхода\[1\]\[2\] |
| FreeCAD 1.0 (алгоритм Realthunder) | Персистентные «исторические» имена элементов | Даже «фикс TNP» не спасает от всех поломок |
| Onshape | Transient ID vs запросы/детерминированные ID; перевод ID между микроверсиями | Разделять «ID в этой версии» и «устойчивую ссылку»\[3\]\[4\] |
| OpenCascade (BRepBuilderAPI_MakeShape, BRepTools_History) | Для каждого входного подшейпа: Modified / Generated / IsDeleted | Готовая формальная модель lineage для diff-отчёта |
| CadQuery / build123d | Селекторы `>Z`, `\|Z`, `%Plane`; `filter_by/sort_by/group_by`, «объекты последней операции» | Второй, геометрический канал адресации наряду с именем\[5\]\[6\]\[7\] |
| ID pass / Cryptomatte | Пиксель → ID; Cryptomatte хранит ID + долю покрытия | Не полагаться на цвет пикселя на краях\[8\]\[9\] |
| LLM4CAD-Editor, Pointer-CAD, AgentsCAD, CAD-Assistant | Ссылки на геометрию по символьным именам, указателям, ID граней с графом смежности | Подтверждение тезиса «по имени лучше, чем по координатам»\[10\]\[11\]\[12\] |

### A.2. Set-of-Mark и визуальные метки: что измерено

**Оригинальная статья SoM (arXiv 2310.11441):**
- GPT-4V + SoM: RefCOCOg REC 86,4; Flickr30K R@1 89,2; RefCOCOg RES 75,6 mIoU. При прямом выводе координат GPT-4V дал 25,7.\[13\] «Назови метку» на порядок надёжнее, чем «назови координаты».
- Абляция типа меток (Flickr30K): «номер + маска» 84,4, «номер + маска + рамка» 89,2.\[13\] Избыточное кодирование помогает.
- По Таблице 4 SoM, с GT-масками вместо предсказанных масок MaskDINO RefCOCOg растёт с 75,6 до 90,1 mIoU (авторы: «using ground-truth masks in our SoM improves the RefCOCOg performance by 14.5 mIoU»). У micro3d маски точные по построению — сильная сторона.
- По разделу 2.1 SoM, «only GPT-4V, when equiped with SoM, shows the emergent grounding ability and significantly outperforms the other LMMs»; про LLaVA-1.5 и MiniGPT-v2 авторы пишут: «both models can hardly interpret the marks and ground themselves on those marks». Оговорка: по Таблице 1 SoM эксперименты шли вручную через интерфейс ChatGPT («due to the limited quota and absence of GPT-4V API») на 100 изображениях на задачу (COCO — 567 экземпляров, ADE20K — 488, Flickr30K — 274, RefCOCO — 177) и 71 видео DAVIS.
- Авторы признают, что метки по центрам регионов дают наложения на плотных сценах; для этого введён алгоритм размещения (distance transform, сначала мелкие регионы).\[13\]\[14\] Выбор цифр или букв описан в разделе 2.3 SoM только качественно («given an arithmetic image full of numbers, the numeric marks should be avoided»), а автоматический выбор типа меток оставлен на будущее.

**Хрупкость маркеров (Feng et al., arXiv 2512.17875, «Visually Prompted Benchmarks Are Surprisingly Fragile»):**
- Смена стиля маркера (цвет, форма, размер, шрифт, буквы/цифры, позиция подписи) даёт колебания точности до 21% на тех же парах «картинка–вопрос» и переставляет модели в рейтинге.\[15\] Для Qwen2.5-VL на BLINK relative depth — до 13%.\[16\]
- Сильнее всего влияют размер шрифта и позиция подписи. Влияет даже уровень JPEG-сжатия.\[16\]

**Веб-агенты:**
- SeeAct (arXiv 2401.01614): шаговая успешность с SoM-аннотацией 20,3/13,9/23,7 против 39,1/32,7/42,0 при текстовом списке вариантов. Из 100 ошибок привязки 54% — «визуальная иллюзия»: модель выдумывает метку. Остальные 46% — неверная связь рамки с подписью, часто подпись соседа. Лучшая метка — цифра в левом нижнем углу (27,0% точности элемента против 19,4% у одиночной буквы).\[17\]
- OmniParser (arXiv 2408.00203): точность привязки ID у GPT-4V — 0,913 при <10 рамках, 0,692 при 10–40, 0,620 при >40. С текстовыми описаниями рядом с ID — 1,00 / 0,949 / 0,900.\[18\]
- VisualWebArena (arXiv 2401.13649): SoM поднял GPT-4V лишь с 15,05% до 16,37%; у Gemini-Pro — падение с 6,04% до 5,71%.\[19\]
- WebVoyager (arXiv 2401.13919): метки одного чёрного цвета дали выше успех, чем разноцветные (наблюдение авторов, без чисел).\[20\]

**Вывод для micro3d.** Сценарий «модель читает имя грани с картинки и вставляет в действие» — ровно та операция, где измерены «выдуманная метка» и «метка соседа». Защита: (1) каждое имя в действии валидируется по текущему реестру граней; при промахе возвращается ближайший кандидат с описанием; (2) рядом с картинкой всегда идёт текстовая легенда (имя → тип поверхности, площадь, нормаль, центр, соседи). OmniParser показывает, что именно это вытягивает точность с 0,62 до 0,90 на плотных сценах.\[18\]

### A.3. Цвет как идентификатор

**Измерено:**
- VLM-SubtleBench (arXiv 2603.07888): сильный результат (>70%) в различении цвета появляется при сдвиге яркости около 25%, а при 5% — уровень случайного угадывания. При сдвиге оттенка в OKLAB пурпурный дал у GPT-4o деградацию почти до 0%.\[21\]\[22\]
- «VLM's Eye Examination» (arXiv 2409.14759): у LLaVA и InstructBLIP наибольшая чувствительность к красному, наименьшая — к зелёному.\[23\]
- Работа по линии ColorBench (Greifswald): старые модели (BLIP-2, InstructBLIP, LLaVA-1.5) не распознают циан и мадженту; GPT-4.1 заметно лучше.\[24\]
- ColorBench (arXiv 2504.10514; 1 448 примеров, 32 VLM) фиксирует существенные ограничения в сравнении близких цветов и подсчёте цветов.\[25\]\[26\]
- Эффект Струпа (arXiv 2511.13400): текст в изображении перехватывает ответ о цвете — модель называет написанное слово, а не реальный цвет.\[27\]

**Следствия (инженерный вывод):**
- Палитра — 10–16 категориальных цветов. Если граней больше, уникально только имя, а цвет становится «кластерным» признаком.
- Не использовать близкие пары: оттенки зелёного, «розовый/пурпурный/фиолетовый», «голубой/циан». Не называть грани словами цвета (`red_top` на синей грани — триггер Струпа).
- Диагностический режим — unlit, без сглаживания для ID-буфера, PNG без потерь. Шейдинг превращает ID-цвет в градиент, JPEG и сглаживание дают «ложные» цвета на границах.
- Агенту отдавать цвет словом из фиксированного словаря, hex — только в машинной части отчёта.

### A.4. Стабильные ID при операциях: уроки topological naming

- FreeCAD определяет TNP как смену внутреннего имени формы после операции (pad, cut, union, chamfer, fillet). В FreeCAD 1.0 влит алгоритм Realthunder, но вики предупреждает: он «не предназначен исправить каждую поломку», а датумы и явное размещение эскизов по-прежнему нужны.\[28\] Слияние заняло больше года.\[29\]
- Практики (HN, мнение): имена в схеме FreeCAD становятся всё длиннее, а любые схемы «ломаются в конце концов», потому что идентичность грани зависит от замысла конструктора.\[30\]
- Onshape: сотрудник на форуме — «никогда не работайте с transient ID… используйте конкретные запросы».\[31\] Документация API: Topology ID из одной микроверсии переводится в набор ID текущей — одно старое имя может стать несколькими.\[3\]\[4\]
- OpenCascade: `Modified(S)` — во что превратился подшейп; `Generated(S)` — что из него порождено (грань фаски из ребра); `IsDeleted(S)` — следов нет. `BRepTools_History`: шейп не может быть одновременно удалён и модифицирован; Generated и Modified не пересекаются; история не возвращает шейп, которого нет в результате. После `UnifySameDomain` история слияния компланарных граней вливается в общую.\[32\]\[33\]\[34\]\[35\]
- Исследования: Capoyleas/Chen/Hoffmann (1996) — «generic naming» через фичу и элементы профиля; Kripac (1997) — topological ID system с сопоставлением имён; Mun/Han — сопоставление по истории слияний и расщеплений.\[1\]\[2\]\[36\]

**Как стабильность ломается:**
- **Boolean** расщепляет грань (1 → N), сливает компланарные (N → 1), порождает грани стыка (Generated от инструмента).
- **Fillet/chamfer** порождают грани из рёбер и укорачивают соседние.
- **Изменение параметра выше по истории** меняет число граней, порядковые имена «съезжают» — классический TNP.
- **Mesh-операции** (subdivide, remesh) разрушают понятие «грани» — различайте B-rep-face и полигональную группу.

### A.5. ID-буферы и Cryptomatte

- Классический ID pass хранит один ID на пиксель и не сглаживается; Cryptomatte, по документации Blender, даёт сглаженные маски с учётом motion blur и прозрачности за счёт пар «ID + доля покрытия».\[8\]\[37\]
- Практики на Blender Artists: на сглаженных краях пиксель — смесь двух цветов, маска по цвету даёт кайму.\[38\]
- Unreal Movie Render Queue для Object ID требует отключить multisample-эффекты.\[39\]
- Вывод: «pick по пикселю» — по ID-буферу без сглаживания, а не по цвету картинки; для глаза VLM — отдельный кадр с толстыми контурами граней.

### A.6. LLM-CAD и LLM-Blender: как ссылаются на геометрию

**Измерено:**
- **LLM4CAD-Editor** (arXiv 2606.20607): DSL, где грани и рёбра адресуются символьно (`face(extrude_1:side(...))`), а не координатами. Дообученная Qwen3-32B: 96,3% парсинга на параметрических правках; IoU 0,935 / 0,871 / 0,708 для параметрического, операционного и функционального уровня; надёжность редактирования в 1,4 раза выше, чем у Python/CadQuery. Провалы CadQuery-варианта: вспомогательный bbox для выбора рёбер меньше детали → пустой выбор; `.shell()` без выбора верхней грани.\[12\]
- **Pointer-CAD** (arXiv 2603.04337): LLM выбирает грань или ребро указателем из кандидатов B-rep (GNN по графу смежности).\[10\]
- **AgentsCAD** (arXiv 2607.02448): сырых скаляров (нормаль, площадь, центр) оказалось недостаточно; рабочим стал JSON по граням плюс явный граф `adjacent_to` между ID граней.\[11\]\[40\]
- **CAD-Assistant** (ICCV 2025): по ручному разбору большинство провалов — неверные рассуждения VLLM или неверная интерпретация рендеров, а не неверное использование инструментов.\[41\]

**Практика (мнения и PR):**
- В PR проекта surfcad рёбра адресуются по имени вида `faceA~faceB`, объявленному «стабильной ссылкой», а порядковые `eN` — legacy.\[42\] Это почти дословно схема «грань + соседи».
- Обзор Cadagen (мнение): строковые селекторы CadQuery — самый частый источник поломок («селектор, совпадавший с одной гранью при 40 мм, совпадает с двумя при 60 мм»).\[6\]
- build123d умеет возвращать объекты, изменённые последней операцией, — встроенный аналог «появились/изменились».\[7\]

### A.7. Подводные камни и защита

| Ловушка | Симптом | Защита |
|---|---|---|
| Churn ID после boolean | Ссылка на `F12`, которой больше нет | Ошибка + lineage («F12 → F12.a, F12.b») + кандидаты |
| Якорение на устаревших именах | Имя из картинки 3 шага назад | Проверка по ревизии; старые картинки помечаются «STALE» |
| Перегрузка меток | >40 меток → точность ID около 0,62 | Подписывать только изменённые грани и грани фокуса; легенда текстом |
| Выдуманная метка | 54% ошибок SeeAct | Валидатор имён; подсказка «ближайшие: …» |
| Метка соседа | Подпись читается как соседняя | Подпись внутри грани с выноской; контур цвета грани вокруг подписи |
| Цвет важнее текста | Агент спорит с отчётом из-за цвета | Отчёт — истина; расхождение → повторный рендер, а не правка |
| Несовпадение отчёта и рендера | Рендер не той ревизии | Рендер и отчёт подписаны ревизией сцены и хэшем |
| Семантика в именах | `top` после поворота стала боковой | Нейтральные имена или имена происхождения; направление — отдельным полем |
| Текст закрывает геометрию | Мелкие грани скрыты подписями | Два кадра: чистая заливка и заливка + подписи |
| Скрытые грани | Грань в отчёте, но не видна | Отчёт сообщает видимость в каждом виде; авто-подбор вида |
| Слияние компланарных граней | Две грани стали одной | Lineage «merged: F3+F9 → F3»; правило выживания имени |

### A.8. Оценка дизайна micro3d

Сильные стороны, подтверждённые источниками: адресация по имени (LLM4CAD-Editor, SoM 86,4 против 25,7); точные маски (+14,5 mIoU в SoM); граф соседей (AgentsCAD, surfcad); diff-отчёт как lineage (OCCT history).

Слабое место — ставка на то, что агент «чаще всего смотрит в диагностический режим». Зрение — самый ненадёжный канал: CAD-Assistant ошибается в интерпретации рендеров, а в BlenderGym согласие VLM-верификатора с человеком 0,66 против 0,79 у людей между собой.\[41\]\[43\] Нормой должен быть перенос имени из текстового отчёта, а картинка — способом понять, какое из имён отчёта нужно.

## 1. Представление геометрии для LLM

**Измерено:**
- **CAD-Recode** (Qwen2-1.5B, 1 млн процедурных CadQuery-программ): на реальных сканах CC3D доля невалидных 0,3% с тестовым семплированием. По данным cadrille, без семплирования IoU около 60% и около 10% невалидных; с 10 кандидатами и выбором по IoU — 74% и <0,5%.\[44\]\[45\]\[46\] **«Сгенерировать несколько, исполнить, выбрать по метрике» — дешёвый и мощный приём.**
- **Text-to-CadQuery** (arXiv 2505.06507): исправление по ошибке исполнения поднимает исполнимость с 53% до 85%; GPT-4o даёт более 90% исполнимого кода.\[47\]
- **CADPrompt / CADCodeVerify** (ICLR 2025; 200 задач): компилируемость GPT-4 96,5%, Gemini 85%, CodeLlama 73,5%; визуальная обратная связь снижает point-cloud distance на 7,30% и повышает успех на 5%.\[48\]\[49\]
- **Text2CAD-Bench** (arXiv 2605.18430; 600 задач): с ростом сложности Chamfer Distance растёт в 1,3–2,1 раза, доля невалидных — примерно с 15% до 70–90%; лучший IoU у GPT-5.2 — 0,59; Claude-4.5-Sonnet деградирует мягче всех.\[50\]\[51\]
- **MUSE** (сборки): GPT-5.5 около 54,7, Claude Opus 4.7 около 43, GPT-4o 2–7.\[52\]
- **OpenSCAD**: в сравнении AIDL для 2D GPT-4o на OpenSCAD дал 79% хотя бы одного валидного результата.\[53\]

**Где модели ошибаются:** выбор граней/рёбер (пустые или множественные селекторы), shell/fillet без правильного выбора, знак направления выдавливания, плоскость эскиза, порядок операций, мировые и локальные координаты после `workplane()` на грани. Сильные модели почти всегда пишут исполнимый код, основная ошибка — геометрическая.

**Рекомендация:** фронтир — код (CadQuery/m3d) с именованной адресацией граней; малые — декларативный JSON-план «примитивы + булевы + трансформы». Сырые координаты меша LLM не давать, кроме вершин 2D-профиля.

## 2. CAD против полигонов; эскизы; булевы операции

- **История фич** надёжнее для механических деталей: каждый шаг проверяется числом, фаски и скругления — операции ядра. Полигоны — для органики и декора (LL3M, BlenderGym), но там проблема исполнимости: открытые VLM в BlenderGym не выдали исполнимый скрипт в более чем 75% задач процедурной геометрии.\[43\]
- **Эскиз:** замкнутый контур (проверка «один face из эскиза» — так в гайде Druckworks исправлялся сбой), явная плоскость, профиль от начала координат.\[54\]
- **Отказы булевых:** компланарные грани (cutter заподлицо), касание по ребру/точке, несквозной инструмент с плёнкой, незамкнутые или вывернутые входы. Документация Manifold: за счёт символической пертурбации «касающиеся кубы сливаются, разности равной высоты дают сквозные отверстия». Разработчик Blender о BMesh Boolean: писался в предположении замкнутых многообразных мешей без перекрывающихся компланарных граней.\[55\]\[56\]\[57\]
- **Приёмы (практика):** инструмент длиннее на ε (около 1e-3 от размера) с обеих сторон; не совмещать грани точно; проверять многообразность входов до операции, после — объём и число оболочек.

## 3. Примитивы как старт

Измерений «ближайший примитив + вырезы» против «с нуля» не найдено. Косвенно за примитивы говорят CAD-Recode (обучение на программах с высокоуровневыми box/cylinder)\[58\] и вывод SoM/LLM4CAD о том, что дискретный выбор надёжнее непрерывных координат. Таблица — инженерная рекомендация.

| Класс детали | Стартовый примитив | Операции (по порядку) |
|---|---|---|
| Пластина, фланец, плоский кронштейн | box (L×W×T) | отверстия (cut cylinder насквозь +ε) → вырезы → фаски/скругления |
| Вал, ось, втулка | cylinder | ступени → отверстие по оси → фаски → канавки (revolve-профиль) |
| Тело вращения сложного профиля | revolve 2D-профиля | замкнутый профиль → revolve 360° → отверстия → фаски |
| Корпус/коробка | box | shell (открытая грань по имени) → бобышки → отверстия → скругления |
| Уголок, L/U-профиль | extrude 2D-профиля | профиль → extrude → отверстия → скругления внутренних углов |
| Шестерня, звёздочка | cylinder (диск) | зубья (polar pattern) → ступица → отверстие + шпонка |
| Тройник, арматура | cylinder ×N | union → cut внутренних цилиндров (+ε) → проверка shells=1 |
| Рукоять (органика) | sweep/loft или capsule | профили → loft → скругления; для меша — subdivision с лимитом |
| Стол, стеллаж (сборка) | box на деталь | детали отдельно → расстановка → check взаимопроникновения → без union |
| Крышка с защёлкой | box/extrude | shell → защёлки → зазоры (проверка расстояний, не визуально) |

## 4. Визуальная обратная связь

**Измерено:**
- CADCodeVerify: точность ответов VLM на собственные вопросы проверки — 64,6% на первом уточнении и 68,2% на втором, то есть каждый третий визуальный вердикт неверен.\[49\] По вторичной сводке, без референсных изображений point-cloud distance ухудшается с 0,126 до 0,153.\[59\]
- CADTests (arXiv 2605.07807) сравнивает ReAct, ReAct + четырёхвидовой рендер и CADCodeVerify; тесты по B-rep (bbox, объёмы, площади, топология) как обратная связь дают бейзлайны, превосходящие существующие методы.\[60\] **Числа сильнее картинок.**
- BlenderGym: на вход два вида; лучшие закрытые модели не улавливают тонкие различия; согласие верификатора с человеком у Claude 3.5 Sonnet 0,66 против 0,79 между людьми; Qwen систематически выбирает второго кандидата.\[43\]
- BlenderAlchemy: однопроходная правка «на глаз» даёт много провалов; рабочая схема — несколько гипотез и турнир попарных сравнений (d=4, b=8).\[61\]\[62\] **Попарное сравнение надёжнее абсолютной оценки.**\[63\]

**Сколько видов:** в измеренных системах — 2–4 (BlenderGym 2, CADTests 4, LLM4CAD-Editor 8 изометрий с выбором по SSIM).\[12\]\[43\] Практический оптимум — составной кадр 2×2 (изо + три орто) или изо + целевой вид.

**Что VLM видит (вывод):** грубую форму и крупные элементы — да; мелкие отверстия, зазоры в несколько пикселей, вывернутые нормали, взаимопроникновение и точные размеры — плохо. Это задача численных проверок. Без зрения: текстовый отчёт, ASCII-проекции/срезы, сравнение «ожидаемое/фактическое».

## 5. Численные проверки

| Дефект | Как увидеть (рендер/вид) | Как проверить численно |
|---|---|---|
| Неверные габариты | Орто-виды с размерной сеткой | bbox vs спецификация (допуск) |
| Перепутана ось / поворот | Изо + орто с осевым триадом | Главная ось bbox; нормаль ключевой грани |
| Отверстие не сквозное | Сечение по оси; вид на просвет | Луч через центр не пересекает тело; циклы на входной и выходной гранях |
| Отверстие не там | Орто сверху с ID-заливкой | Центр цилиндрической грани vs координаты |
| Мелкое отверстие пропало | ID-рендер крупным планом | Цилиндрическая грань нужного радиуса в отчёте |
| Висящие детали | Изо с тенью на пол | Число компонент; расстояние до основы |
| Взаимопроникновение | X-ray/wireframe | Объём пересечения пар деталей > 0 |
| Открытый меш | Wireframe с граничными рёбрами | Каждое ребро ровно у 2 граней |
| Вывернутые нормали | Односторонний рендер, backface ярким | Знак объёма; нормали наружу |
| Компланарные грани (z-fighting) | Мерцающая заливка | Пары граней в одной плоскости с пересечением контуров |
| Лишняя оболочка | Не видно | shells/solids count = ожидаемое |
| Тонкая стенка | Сечение | Минимальная толщина |
| Расхождение с референсом | Наложение силуэтов | IoU / Chamfer vs референс |
| Битые фаски | Крупный план ID-рендера | Generated-грани от нужных рёбер; радиус |

**Встраивание в цикл.** Как в CADTests: до моделирования спецификация превращается в утверждения («bbox = 100×60×5 ±0,1; 4 сквозных отверстия Ø6; 1 тело»), `check` исполняет их после каждого шага,\[60\] а `done` недоступен, пока все утверждения не зелёные (обход — только явным отказом с причиной).

## 6. Цикл исправлений

**Измерено:** CADCodeVerify — польза уже от 1–2 уточнений; Text-to-CadQuery — исправление по ошибке исполнения 53% → 85%; cadrille/CAD-Recode — 10 кандидатов вместо одного дают IoU 60% → 74%; BlenderGym — при большом бюджете выгоднее отдавать большую долю верификации.\[43\]\[46\]\[47\]\[49\]

**Типовые петли:** повтор одной правки; «снести и построить заново» на каждом шаге; потеря версии; правка не той строки — BlenderGym называет нерелевантные правки отдельным типом провала, особенно в скриптах длиннее 80 строк.\[43\]

**Техники:** версии сцены и откат; одна фича за шаг; лимит итераций (5–8 на фичу, 20–30 на задачу); детектор повтора по хэшу диффа; сначала грубая форма; при застревании — N параллельных вариантов и попарный выбор.

## 7. Чтение задачи

Text2CAD-Bench: на простых задачах «геометрические» формулировки дают меньшую ошибку, на сложных разница сокращается.\[50\] CADTests оформляет требования как исполнимые тесты — это и есть формализация спецификации.\[60\]

Обязательно до моделирования: единицы (мм по умолчанию); ориентация («вверх» = +Z); габариты; элементы с координатами от базы; допуски и что критично; что можно додумать. Без пунктов 1–3 — спросить или записать допущение в отчёт.

## 8. Малые и средние модели

**Измерено:** CAD-Recode — 1,5B после дообучения генерирует почти всегда валидный CadQuery в узком домене.\[64\] BlenderGym — открытые 7–8B VLM (Qwen2-VL-7B, InternVL2-8B, Phi-3.5-vision) не выдают исполнимый код в более чем 75% задач процедурной геометрии; связка с Llama3.1-8B как редактором помогает исполнимости, но не всегда качеству.\[43\] SoM — про LLaVA-1.5 и MiniGPT-v2 авторы пишут, что «both models can hardly interpret the marks and ground themselves on those marks». LLM4CAD-Editor — дообученная Qwen3-32B даёт 96,3% парсинга на символьном DSL.\[12\]

**Вывод:**
- **7–14B без зрения:** JSON-план или короткий скрипт одной маски (m3d), примитивы + булевы + трансформы, текстовые проверки; без bpy и нод.
- **27B dense / MoE около 125B/6B активных:** код m3d/CadQuery на одну фичу за шаг; грани — только по именам из текстового отчёта; зрение — для бинарных вопросов.
- **Фронтир:** весь цикл, включая ID-рендеры и попарный выбор.

## 9. Рендер и материалы

BlenderGym: освещение — слабое место, даже сильные VLM не воспроизводят цвет света.\[43\] Типичные ошибки (практика): масштаб сцены, камера внутри объекта или мимо него, пересвет/чёрный кадр, отсутствие пола и теней. Правило: сначала дешёвый тестовый рендер (Eevee/Workbench, низкое разрешение, кадрирование по bbox) и проверка гистограммы (доля пикселей в 0 и 255), потом финальный.

## 10. Безопасность и ресурсы

- BlenderMCP предупреждает, что `execute_blender_code` исполняет произвольный Python, и советует сохраняться; таймауты лечатся разбиением на меньшие шаги; скриншот вьюпорта по умолчанию ограничен 800 px.\[65\]\[66\]
- В issue #314 репозитория ahujasid/blender-mcp («Requests hang indefinitely on Windows: server accepts the connection on :9876 but never returns a response») описано: каждый вызов инструмента висит, пока MCP-клиент не сдастся (около 4 минут); автор просит «a server-side timeout, so a stuck handler surfaces as an error rather than a silent hang».
- Документация Blender MCP Secure: таймаут не доказывает отмену операции, а старый скриншот нельзя принимать за свежий.\[67\]

Рекомендуемые лимиты (практика): отдельный процесс с wall-clock 30–60 с на шаг и лимитом памяти; кап граней (около 200k на тело для булевых, 2M на сцену); subdivision не выше 3; булевы только между проверенными многообразными телами.

## Что это значит для скилла

### Общие правила

1. Перед первым действием — формализовать спецификацию в числах и утверждениях проверки.
2. Одна фича за действие; после действия читать отчёт-diff, а не рендерить.
3. Имена граней для следующего действия брать из текстового отчёта; с картинки — только для выбора среди имён отчёта.
4. Любое имя в действии валидируется; ошибка возвращает lineage и ближайших кандидатов.
5. Отчёт и картинка расходятся — перерендерить текущую ревизию, а не «чинить» модель.
6. Рендер — после каждых 2–3 фич или при сомнении; всегда перед `done`.
7. Виды: составной 2×2 (изо + три орто) в ID-режиме; сечение — для отверстий и стенок; wireframe/X-ray — для пересечений.
8. Вопросы к картинке — бинарные («есть ли сквозное отверстие на F7?»), не «что не так?».
9. `done` запрещён, пока не пройдены `check` и все утверждения спецификации.
10. Булевы: инструмент длиннее на ε, без точной компланарности; после — объём, число тел, watertight.
11. Эскиз: явная плоскость, замкнутый контур, «ровно один face».
12. Одинаковый дифф правки дважды подряд — стоп и смена стратегии.
13. 5–8 итераций на фичу; при превышении — откат к последней зелёной версии и 2–3 альтернативы с попарным выбором.
14. Не перестраивать сцену с нуля без явной причины.
15. Тяжёлые операции — только с проверкой бюджета (грани, subdivision, время).
16. Картинки старой ревизии считать недействительными.

### Малые модели (7–14B, без зрения)

1. Только JSON-план «примитив/булева/трансформ» или один m3d-скрипт до 30 строк.
2. Никаких bpy-нод, материалов и света.
3. Обратная связь — только текст: отчёт, bbox, render_ascii/срезы, `check`.
4. Имена граней — копированием из последнего отчёта.
5. Жёсткий шаблон шага: «план → одно действие → отчёт → сверка с утверждениями».
6. В контексте — только последний отчёт и сводка утверждений.

### Средний класс (27B dense, MoE около 125B/6B активных)

1. Код m3d/CadQuery по одной фиче, с assert внутри скрипта (bbox, число граней).
2. Адресация — по имени и, вторым каналом, селектором с проверкой числа совпадений.
3. Зрение (если есть) — для бинарных подтверждений и попарного сравнения.
4. При застревании — 3 параллельных варианта и выбор по числовой метрике.

### Дизайн face-ID / цвета / diff-отчёта

- **Палитра:** 12–16 категориальных цветов, разнесённых по оттенку и светлоте; без близких зелёных и пары пурпурный/розовый; unlit, без сглаживания для ID-буфера, PNG. При числе граней больше палитры соседние грани всегда разного цвета (раскраска графа смежности).
- **Имена:** короткие ASCII-токены без цвета и направления (`F12` или по происхождению `cut3.wall`); направление и тип — отдельными полями.
- **Подписи:** не больше 20–30 на кадр — изменённые за шаг грани и грани фокуса; цифра/токен в контрастной плашке, выноски для мелких граней; отдельный кадр без подписей.
- **Легенда:** под каждой картинкой — таблица «имя → цвет-слово, тип, площадь, нормаль, центр, соседи, видимость в этом виде».
- **Стабильность:** Modified 1→1 сохраняет имя; split 1→N даёт `F12.a/F12.b` (или `from: F12`); merge N→1 сохраняет имя старшей или большей грани, остальные — `merged_into`; Generated — новые имена с `from:`; Deleted — явный список. Инварианты — по `BRepTools_History`.\[34\]
- **Ревизии:** отчёт и рендер помечены ревизией; действие может указывать ожидаемую ревизию.
- **Когда ID «поплыли»:** если за шаг изменилось больше 30% имён, отчёт прямо говорит «массовая перенумерация», выдаёт карту old→new по геометрии (центр, нормаль, площадь), и агент обязан перечитать отчёт перед следующей ссылкой на грань.

## Оговорки

- Многие цифры получены на веб-агентах и естественных изображениях, а не на CAD-рендерах; перенос — экстраполяция. Плоские заливки, вероятно, проще для VLM, но прямых измерений нет.
- Измерений «рендер после каждого шага против рендера в конце» и «примитив против с нуля» не найдено; эти рекомендации инженерные.
- Часть источников — препринты 2026 года без рецензирования; SoM-эксперименты, по Таблице 1 SoM, выполнены вручную через интерфейс ChatGPT на 100 изображениях на задачу (и 71 видео DAVIS).
- Данных о MoE около 125B/6B и Qwen 3.x 27B на CAD-задачах нет; рекомендации экстраполированы с 32B (LLM4CAD-Editor) и 7–8B (BlenderGym).

## Источники

1. [(PDF) Identification of topological entities and naming mapping for parametric CAD model exchange](https://www.researchgate.net/publication/228623355_Identification_of_topological_entities_and_naming_mapping_for_parametric_CAD_model_exchange)
2. [Mechanisms of Persistent Identification of Topological Entities in CAD Systems: A Review - ScienceDirect](https://www.sciencedirect.com/science/article/pii/S1110016818300814)
3. [Check the entity type of an Id using featurescript — Onshape](https://forum.onshape.com/discussion/24359/check-the-entity-type-of-an-id-using-featurescript)
4. [Architecture |](https://onshape-public.github.io/docs/api-intro/architecture/)
5. [Selectors Reference — CadQuery Documentation](https://cadquery.readthedocs.io/en/latest/selectors.html)
6. [build123d vs CadQuery: Choosing a Python CAD Library · CADAGEN](https://cadagen.com/en/blog/build123d-vs-cadquery)
7. [Introduction — build123d 0.11.1 documentation](https://build123d.readthedocs.io/en/v0.11.1/introduction.html)
8. [Octane Cryptomatte Cinema 4D Render Farm: Matte SOP](https://irendering.net/octane-cryptomatte-cinema-4d-render-farm/)
9. [Cryptomatte](https://www.sidefx.com/docs/houdini/render/cryptomatte.html)
10. [Pointer-CAD: Unifying B-Rep and Command Sequences via Pointer-based Edges & Faces Selection](https://arxiv.org/html/2603.04337)
11. [AgentsCAD: Automated Design for Manufacturing of FDM Parts via Multi-Agent LLM Reasoning and Geometric Feature Recognition](https://arxiv.org/html/2607.02448)
12. [LLM4CAD-Editor: An Intent-Aware Large Language Model Framework for Multi-Level Computer-Aided Design Editing](https://arxiv.org/pdf/2606.20607)
13. <https://arxiv.org/pdf/2310.11441>
14. [Set-of-Mark Prompting Unleashes Extraordinary Visual Grounding in GPT-4V](https://www.alphaxiv.org/abs/2310.11441)
15. [Mark-Based Visual Prompting](https://www.emergentmind.com/topics/mark-based-visual-prompting)
16. [Visually Prompted Benchmarks Are Surprisingly Fragile](https://arxiv.org/html/2512.17875)
17. <https://arxiv.org/pdf/2401.01614>
18. <https://arxiv.org/pdf/2408.00203v1>
19. <https://arxiv.org/pdf/2401.13649v2>
20. <https://arxiv.org/pdf/2401.13919>
21. [VLM-SubtleBench: How Far Are VLMs from Human-Level Subtle Comparative Reasoning?](https://arxiv.org/html/2603.07888)
22. [VLM-SubtleBench: How Far Are VLMs from Human-Level Subtle Comparative Reasoning?](https://arxiv.org/pdf/2603.07888)
23. [VLM's Eye Examination: Instruct and Inspect Visual Competency of Vision Language Models](https://arxiv.org/pdf/2409.14759)
24. [Color Perception in Vision-Language Models: From](https://stubber.math-inf.uni-greifswald.de/~ebner/resources/uniG/ISPR2025-nuseir.pdf)
25. [ColorBench: Can VLMs See and Understand the Colorful World? A Comprehensive Benchmark for Color Perception, Reasoning, and Robustness](https://vladbogo.substack.com/p/colorbench-can-vlms-see-and-understand)
26. [COLORBENCH: Can VLMs See and Understand the](https://arxiv.org/pdf/2504.10514)
27. [What Color Is the Text? A Benchmark for Hallucination Induced by Image-Embedded Prompt](https://arxiv.org/html/2511.13400)
28. [FreeCAD-documentation/wiki/Topological\_naming\_problem.md at main · FreeCAD/FreeCAD-documentation · GitHub](https://github.com/FreeCAD/FreeCAD-documentation/blob/main/wiki/Topological_naming_problem.md)
29. [FreeCAD's topological naming problem is (officially) history](https://www.ondsel.com/blog/toponaming-problem-is-history/)
30. [Topological Naming Problem](https://news.ycombinator.com/item?id=47097446)
31. [PLEASE explain "externally disambiguated" / "transient" / "robust" / "tracked" / "unstable" ID's etc — Onshape](https://forum.onshape.com/discussion/28627/please-explain-externally-disambiguated-transient-robust-tracked-unstable-id-039-s-etc)
32. [Open CASCADE Technology Reference Manual: BRepBuilderAPI\_MakeShape Class Reference](https://dev.opencascade.org/doc/refman/html/class_b_rep_builder_a_p_i___make_shape.html)
33. [Open CASCADE Technology Reference Manual: BRepAlgoAPI\_BuilderAlgo Class Reference](https://dev.opencascade.org/doc/refman/html/class_b_rep_algo_a_p_i___builder_algo.html)
34. [Open CASCADE Technology Reference Manual: BRepTools\_History Class Reference](https://dev.opencascade.org/doc/refman/html/class_b_rep_tools___history.html)
35. [Open CASCADE Technology: Modeling Algorithms](https://dev.opencascade.org/doc/overview/html/occt_user_guides__modeling_algos.html)
36. [(PDF) Name matching method using topology merging and splitting history for exchange of feature-based CAD models](https://www.academia.edu/47134783/Name_matching_method_using_topology_merging_and_splitting_history_for_exchange_of_feature_based_CAD_models)
37. [Cryptomatte Node — Blender Manual](https://docs.blender.org/manual/en/2.92/compositing/types/matte/cryptomatte.html)
38. [Cryptomatte rough edges? - Compositing and Post Processing - Blender Artists Community](https://blenderartists.org/t/cryptomatte-rough-edges/1484495)
39. [Cinematic Render Passes in Unreal Engine](https://dev.epicgames.com/documentation/en-us/unreal-engine/cinematic-render-passes-in-unreal-engine)
40. [AgentsCAD: Automated Design for Manufacturing of FDM Parts via Multi-Agent LLM Reasoning and Geometric Feature Recognition](https://arxiv.org/pdf/2607.02448)
41. [CAD-Assistant: Tool-Augmented VLLMs as Generic CAD Task Solvers](https://www.alphaxiv.org/abs/2412.13810)
42. [feat(agent): list\_feature\_edges by name with list\_faces keys; edge names as pick keys (MVP 3 edge slice 3/3) by artur0x0 · Pull Request #751 · artur0x0/surfcad · GitHub](https://github.com/artur0x0/surfcad/pull/751)
43. [BlenderGym: Benchmarking Foundational Model Systems for Graphics Editing](https://arxiv.org/pdf/2504.01786)
44. [CAD-Recode: Reverse Engineering CAD Code from Point Clouds](https://www.alphaxiv.org/abs/2412.14042)
45. [Published as a conference paper at ICLR 2026](https://arxiv.org/pdf/2505.22914)
46. [cadrille: Multimodal CAD Reconstruction with Reinforcement Learning](https://arxiv.org/html/2505.22914v3)
47. [Text-to-CadQuery: A New Paradigm for CAD Generation ...](https://arxiv.org/pdf/2505.06507)
48. [ICLR Poster Generating CAD Code with Vision-Language Models for 3D Designs](https://iclr.cc/virtual/2025/poster/30576)
49. [Published as a conference paper at ICLR 2025](https://proceedings.iclr.cc/paper_files/paper/2025/file/81a934cd364e18ea6fdeaf57a93c17d4-Paper-Conference.pdf)
50. [Text2CAD-Bench: A Benchmark for LLM-based Text-to-Parametric CAD Generation](https://arxiv.org/pdf/2605.18430)
51. [Text2CAD-Bench: A Benchmark for LLM-based Text-to-Parametric CAD Generation](https://arxiv.org/html/2605.18430v1)
52. [MUSE: Benchmarking Manufacturable, Functional, and Assemblable Text-to-CAD Generation](https://arxiv.org/pdf/2605.28579)
53. [A Solver-Aided Hierarchical Language for LLM-Driven CAD Design](https://arxiv.org/pdf/2502.09819)
54. [OpenSCAD, CadQuery or build123d for AI CAD · Druckworks](https://druckworks.eu/guides/openscad-or-build123d-with-ai)
55. [sculpt: mesh booleans, decided exactly by jondgoodwin · Pull Request #298 · jondgoodwin/cone · GitHub](https://github.com/jondgoodwin/cone/pull/298)
56. [Carve was the only boolean mode that worked for sculpting and it got removed in 2.8. WTF? - User Feedback - Developer Forum](https://devtalk.blender.org/t/carve-was-the-only-boolean-mode-that-worked-for-sculpting-and-it-got-removed-in-2-8-wtf/5576)
57. [Manifold Library](https://github.com/elalish/manifold/wiki/Manifold-Library)
58. [CAD-Recode: Reverse Engineering CAD Code from Point Clouds](https://cad-recode.github.io/)
59. [Generating CAD Code with Vision-Language Models for 3D Designs](https://www.alphaxiv.org/abs/2410.05340)
60. [Text-to-CAD Evaluation with CADTests](https://arxiv.org/html/2605.07807v1)
61. [BlenderAlchemy: Editing 3D Graphics with Vision-Language Models](https://arxiv.org/html/2404.17672v1)
62. [BlenderAlchemy: Editing 3D Graphics with Vision-Language Models](https://arxiv.org/pdf/2404.17672)
63. [BlenderAlchemy: Editing 3D Graphics with Vision-Language Models — Lacuna](https://lacuna.tiptreesystems.com/work/blenderalchemy-editing-3d-graphics-with-vision-language-models/wrk_022fa340224372fa3b7eb59f705f1df7)
64. [CAD-Recode: Reverse Engineering CAD Code from Point Clouds \[Quick Review\]](https://liner.com/review/cadrecode-reverse-engineering-cad-code-from-point-clouds)
65. [BlenderMCP MCP Server](https://mcpservers.org/servers/ahujasid/blender-mcp)
66. [Blender MCP Server — Install & Setup — MCP.Directory](https://mcp.directory/servers/blender)
67. [Blender MCP Secure - Documentation - Superhive (formerly Blender Market)](https://superhivemarket.com/products/blender-mcp-secure/docs)
