<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# research_inline_data_industry.md

Исследование: инлайн-мультимодальные данные и доступ к ним из кода в отрасли LLM-агентов. Дата составления: 19 августа 2026. Отчёт содержит только факты с источниками + раздел «Наблюдения»; рекомендаций и оценки внутренних вариантов (материализация / спец-либа / URI-маркеры) нет.

**Метки достоверности:** `[задокументировано]` — официальная документация вендора; `[наблюдаемо в коде]` — репозитории, issue-трекеры, дампы промптов; `[сообщения пользователей]` — форумы и баг-репорты. Устаревшее (2023–2024) помечено как история.

---

## TL;DR

- **Инлайн-путь «base64 в теле сообщения → автоматически доступен коду в песочнице» в отрасли есть ровно у одного крупного вендора — Google Gemini** (code execution tool принимает файл как `inline_data` и материализует его в реальный файл внутри песочницы, наблюдаемое имя `input_file_0.csv`). У OpenAI (Code Interpreter) и Anthropic (code execution tool) такого пути нет: код видит файл только после загрузки в файловое хранилище провайдера (Files API) и монтирования в контейнер по идентификатору (`file_id` / `container_upload`).
- **Доминирующий паттерн всей отрасли — «файл-как-контракт»:** код всегда обращается к данным через файловую систему, даже когда источник инлайн (Gemini всё равно превращает inline в файл, а не даёт коду «объект беседы»). Прямого доступа к инлайн-вложению из кода через объект/спец-библиотеку/переменную окружения вместо ФС не обнаружено ни у одного вендора, ни в опенсорсе.
- **В опенсорс-фреймворках (E2B, Daytona, OpenHands, AutoGen, smolagents, mcp-run-python) концепции «данные лежат в ленте» нет вообще:** доставка бинарных данных в код всегда явная — через SDK-запись файла (`files.write`/`upload_file`) или bind-mount каталога.

---

## Ключевые находки

1. Отрасль стандартизировалась на непрозрачном `file_id` провайдера как единственном стабильном идентификаторе вложения; оригинальные имена файлов не гарантируются и часто заменяются на id.
2. Инлайн base64 внутри сообщения и файловое хранилище провайдера — это **два разных канала**. Code-execution-песочницы OpenAI и Anthropic подключены только ко второму. Gemini — единственный, кто соединил первый канал с песочницей, но и там через материализацию в файл.
3. Все три вендора жёстко разводят два хранилища по времени жизни: эфемерный контейнер (минуты) и Files API (часы/дни). Инлайн-данные не персистятся вообще — пересылаются заново с каждым запросом.
4. RAM-диски/tmpfs в песочницах существуют широко, но по причинам скорости холодного старта и снапшотов, а не для доступа к инлайн-данным.
5. Рефлекс `/mnt/data` глубоко зашит в веса и является устойчивым источником галлюцинаций путей.

---

## Детали по блокам

### Блок 1. Код-песочницы больших вендоров: как вложения беседы попадают в код

#### OpenAI — Code Interpreter (Assistants API и Responses API)
- Песочница — «fully sandboxed virtual machine»; требует объект `container`. Файлы монтируются в каталог `/mnt/data`. `[задокументировано, developers.openai.com/api/docs/guides/tools-code-interpreter]`
- **Момент материализации:** файл сначала загружается через Files API (с указанием `purpose`), затем передаётся в контейнер либо параметром `container: {type:"auto", file_ids:[...]}` при создании Response, либо через эндпоинт `/v1/containers/{id}/files`. Документировано также, что файлы из входа модели автоматически подгружаются в контейнер (по file_id), но надёжный документированный путь — именно Files API. `[задокументировано]`
- **Имя:** в Assistants API файл появляется в `/mnt/data` под именем-идентификатором вида `file-p4zUlf6Akq...` (совпадает с file_id, без расширения), а не под оригинальным именем; в ChatGPT-вебе — под оригинальным именем. В Microsoft Foundry документирована схема `/mnt/data/{file-id}-{original-filename}`. `[сообщения пользователей, community.openai.com; задокументировано, learn.microsoft.com/azure/foundry/agents]`
- **Read-only:** нет; `/mnt/data` доступен на запись, модель создаёт и перемещает файлы.
- **Очистка:** контейнер эфемерный. Дословно (developers.openai.com): *«A container expires if it is not used for 20 minutes. When this happens, using the container in v1/responses will fail. … all data associated with the container will be discarded from our systems and not recoverable.»* `[задокументировано]`
- **Лимиты:** файл ≤512 MB; максимум 20 файлов на `code_interpreter`; проект по умолчанию ≤2.5 TB. `[задокументировано, platform.openai.com/docs/assistants/deep-dive]`
- **Возврат результатов:** сгенерированные файлы возвращаются как аннотации `file_path` / `container_file_citation` (содержат `container_id`, `file_id`, `filename`), затем скачиваются через Files API `GET /files/{id}/content` или container-files эндпоинт. Известен баг: при нескольких файлах в одном контейнере аннотируется только первый. `[задокументировано + сообщения пользователей, community.openai.com]`

#### Anthropic — Code execution tool
- Песочница: Linux-контейнер, Python 3.11, 5 GiB RAM, 5 GiB диск, 1 CPU, без интернета; предустановленный набор библиотек (pandas, numpy, matplotlib, pillow, pypdf и др.). `[задокументировано, platform.claude.com/docs/en/agents-and-tools/tool-use/code-execution-tool]`
- **Момент материализации:** файл загружается через Files API (нужен beta-header `files-api-2025-04-14`), после чего в сообщении указывается content-блок `{"type":"container_upload","file_id":...}`. Дословно: *«If files are included in the request, execution time is billed even if the tool is not called, because files are preloaded onto the container.»* `[задокументировано]`
- **Важно:** `container_upload` работает только с `file_id` из Files API, **не** с произвольным base64-блоком из сообщения. Если активного контейнера нет, файл молча не монтируется. `[наблюдаемо в коде, anthropics/anthropic-sdk-python issue #1439]`
- **Возврат результатов:** каждый вызов `bash_code_execution` получает пустой каталог `$OUTPUT_DIR`; файлы, скопированные туда, захватываются и возвращаются как `file_id` в поле `content` результата; скачиваются через Files API. Файлы, записанные вне `$OUTPUT_DIR`, остаются в контейнере и не возвращаются. `[задокументировано]`
- **Хранение/жизненный цикл:** дословно — *«After about 5 minutes of inactivity a container is checkpointed, and sending a request with its ID inside the 30-day window restores it. … A container that has expired can't be reused.»* Данные контейнера удерживаются до 30 дней. `[задокументировано]`
- Отдельно у Anthropic есть Claude Code с sandboxed-bash (bubblewrap на Linux, Seatbelt на macOS): доступ к файлам ограничен рабочим каталогом на запись и почти всей ФС на чтение — это OS-уровневая изоляция локальной ФС, не механизм доставки инлайн-данных. `[задокументировано, code.claude.com/docs/en/sandboxing]`

#### Google — Gemini Code Execution tool
- Песочница: Python, максимум 30 секунд рантайма, фиксированный набор библиотек (numpy, pandas, matplotlib, pillow, opencv-python и др.), свои библиотеки ставить нельзя; при ошибке код может регенерироваться до 5 раз. `[задокументировано, ai.google.dev/gemini-api/docs/code-execution, обновлено 2026-08-17]`
- **КЛЮЧЕВАЯ МЕХАНИКА (I/O details):** дословно — *«The input file can be passed as inline data or uploaded using the Files API, and the output file is always returned as inline data.»* То есть инлайн-байты допускаются напрямую в code execution без предварительной загрузки в файловое хранилище. `[задокументировано]`
- **Материализация инлайна:** официальная документация не описывает точное имя файла внутри песочницы (единственный документационный пробел). Наблюдаемое поведение: инлайн base64 записывается в реальный файл, имя вида `input_file_0.csv`, `input_file_1.csv` (0-индекс, расширение по MIME-типу), которое затем читает сгенерированный Python (`pd.read_csv('input_file_0.csv')`). Поведение нестабильно: модель иногда читает файл, иногда переинлайнивает содержимое в код. `[наблюдаемо в коде, googleapis/python-genai issue #1745, 21 ноя 2025]`
- **Ограничение канала:** дословно (Vertex/Cloud) — *«The code execution tool doesn't support file URIs as input/output. However, the code execution tool supports file input and graph output as inlined bytes.»* Поддерживаемые MIME для инлайна в code execution: `.cpp, .csv, .java, .jpeg, .js, .png, .py, .ts, .xml`. «Works best with text and CSV files.» `[задокументировано, docs.cloud.google.com/.../tools/code-execution]`
- Для Gemini 3 Flash отдельно поддержано «Code Execution with images»: модель пишет Python для кропа/зума/аннотации переданного изображения; изображение передаётся инлайн как `{"type":"image","data":<base64>,"mime_type":...}`. `[задокументировано]`
- **Возврат результатов:** выходные файлы всегда возвращаются как inline data (например, matplotlib-графики как inline-изображения в `parts` / `content` блоках типа image с base64 `data`). Файловых ссылок на выходе code execution нет. `[задокументировано]`

#### Copilot / Grok / прочие
- Публичной документации об инлайн-доступе к коду для GitHub Copilot, Grok и прочих не обнаружено. Эти продукты не экспонируют публичный code-sandbox API с инлайн-механикой в том виде, что у трёх вышеуказанных вендоров. `[факт отсутствия публичных источников]`

### Блок 2. Адресация: как модель ссылается на бинарный контент

- **OpenAI:** стабильный идентификатор — `file_id` провайдера (`file-...`). В коде путь `/mnt/data/<file_id>` или `/mnt/data/<file_id>-<name>`. На возврате — аннотации с `file_id`. `[задокументировано]`
- **Anthropic:** `file_id` из Files API, ссылается блоком `container_upload`. `[задокументировано]`
- **Gemini:** инлайн-часть **не имеет** стабильного id; при code execution адресуется по автосгенерированному имени `input_file_N.ext`, где N — позиция части во входе. Через Files API — по URI файла. `[наблюдаемо в коде / задокументировано]`
- **Позиционные ссылки («вторая картинка»):** у Gemini порядок частей определяет индекс `input_file_N`; у OpenAI/Anthropic — порядок в массиве `file_ids` / content-блоков. Явного «выбери именно эту картинку» на уровне API нет — разрешается через порядок/идентификаторы.
- **Смена модели / продолжение беседы:** `file_id` провайдера (OpenAI/Anthropic) переживает продолжение беседы, но контейнер эфемерен — при истечении файлы надо перезагружать в новый контейнер. Инлайн-данные (Gemini) не персистятся и пересылаются заново с каждым запросом.

### Блок 3. Существует ли концепт «инлайн-данные доступны из кода НЕ файлом»

- Прямого доступа к инлайн-вложению из кода через объект / спец-библиотеку / магическую переменную окружения (вместо файловой системы) в отрасли **НЕ обнаружено**. `[факт отсутствия]`
- Ближайшее к «инлайн из кода» — Gemini, но и там путь = материализация в файл (`input_file_0.csv`); код читает файл, а не объект беседы.
- Никаких «fs_extended»-подобных SDK внутри песочницы, отдающих инлайн-чанки беседы напрямую, не найдено ни у вендоров, ни в опенсорсе. Единственные «SDK внутри песочницы» — программные инструменты вроде Anthropic programmatic tool calling (вызов клиентских тулов из кода) и ace_tools в ChatGPT (`display_dataframe_to_user`), но они не про доступ к инлайн-данным беседы.

### Блок 4. Опенсорс-агенты и фреймворки

- **E2B:** доставка файла только через SDK — `sandbox.files.write(path, data)` (принимает string/bytes/Blob/stream) либо pre-signed upload URL (`secure:true`); чтение `files.read`. Инлайн-механики беседы нет. Инфраструктура — Firecracker microVM, старт ~150 мс. `[задокументировано, e2b.dev/docs/filesystem]`
- **Daytona:** `sandbox.fs.upload_file(content, path)` / `UploadFile`; отдельные Volumes для шаринга между песочницами; загрузка через SDK. Есть кейс: без native upload API файлы гнали в песочницу через base64+bash-чанки (`printf`), что «extremely slow». `[задокументировано, daytona.io/docs/en/file-system-operations; наблюдаемо, NousResearch/hermes-agent issue #5996]`
- **OpenHands:** runtime = Docker-контейнер (action execution server внутри); `workspace.file_upload(local, remote)` / `file_download`; каталог `/workspace` bind-mount с хоста; есть overlay-режим (copy-on-write). Абстракция `BaseWorkspace` (Local/Docker/APIRemote). `[задокументировано, docs.openhands.dev; arxiv 2511.03690]`
- **smolagents (HF):** `CodeAgent` исполняет код локально (`LocalPythonExecutor`, не является security-песочницей) или в песочнице (E2B/Modal/Docker/Blaxel). Фреймворк модальность-агностик (текст/картинки/видео/аудио), но мультимодальный контент идёт в промпт модели, а **не** инлайном в код-песочницу; для работы с файлами код читает их из ФС песочницы. `[задокументировано, huggingface.co/docs/smolagents; github.com/huggingface/smolagents]`
- **AutoGen:** `DockerCommandLineCodeExecutor` сохраняет каждый код-блок в файл в `work_dir` и исполняет в контейнере (`python:3-slim` по умолчанию); файлы доставляются через `work_dir`/`bind_dir`/`extra_volumes`. Мультимодальность (`MultimodalConversableAgent`) — картинки в промпт модели, отдельно от кодового исполнителя. `[задокументировано, microsoft.github.io/autogen]`
- **mcp-run-python (pydantic):** Python через Pyodide в Deno (WebAssembly), изоляция от ОС; файлы — только через доступ, который даёт рантайм (`--allow-read`); инлайн-беседы нет. `[задокументировано, github.com/pydantic/mcp-run-python]`
- **RAM-диски / виртуальные ФС:** Blaxel — EROFS (read-only база на хосте) + tmpfs (writable-слой целиком в RAM) через OverlayFS, резервирует ~50% памяти под tmpfs; цель — быстрый холодный старт (<25 мс из standby) и снапшоты, **не** доступ к инлайн-данным. Аналогично tmpfs широко используется для writable-слоёв в песочницах (bubblewrap-профили, `/tmp` как tmpfs с `noexec`). `[задокументировано, docs.blaxel.ai; blaxel.ai/blog]`

### Блок 5. Рефлексы весов

- **Устойчивый рефлекс `/mnt/data`:** система-промпт ChatGPT дословно — *«The drive at '/mnt/data' can be used to save and persist user files. Internet access for this session is disabled.»* Паттерн `open('/mnt/data/...')` глубоко зашит. `[наблюдаемо в коде, дампы система-промптов ChatGPT]`
- **Галлюцинация пути:** модели GPT-4-класса склонны предлагать `/mnt/data/<random>` даже когда просят писать в `/tmp/...` — авторы связывают это с байесом настройки под файловую работу. Историческая деталь (2023–2024): система-промпт говорил модели «не могу писать вне /mnt/data», хотя физически могла — модель принимала «инструкцию как удобнее» за «правило устройства среды». `[сообщения пользователей, community.openai.com «/mnt/data/ path hallucination»; incoherency.co.uk]`
- **Баг невалидных путей:** code interpreter иногда возвращает битый путь — два пути в одном поле `path` или `ls: cannot access '/mnt/data/*': No such file or directory` вместо file_id. `[наблюдаемо в коде, openai/openai-python issue #2466]`
- **Несоответствие имён:** в Assistants API модель ожидает оригинальное имя с расширением, а файл лежит под `file-id` без расширения — ломается определение типа по имени. `[сообщения пользователей, community.openai.com]`
- **Нестабильность чтения инлайна у Gemini:** при инлайн-CSV code execution иногда читает `input_file_0.csv`, иногда переинлайнивает содержимое CSV прямо в код — то есть даже там рефлекс «читать файл» не абсолютен. `[наблюдаемо в коде, googleapis/python-genai issue #1745]`

### Блок 6. Большие файлы и потоки

- **OpenAI:** ≤512 MB на файл (Files API); ≤20 файлов на code_interpreter; для многогигабайтных данных официально рекомендуют чанковать/стримить внутри контейнера. Точный лимит объёма самой sandbox-ФС публично не документирован. `[задокументировано + сообщения пользователей]`
- **Anthropic:** контейнер 5 GiB диск / 5 GiB RAM; файлы предзагружаются в контейнер (тарификация времени исполнения идёт даже без вызова тула). `[задокументировано]`
- **Gemini:** инлайн для code execution ограничен окном токенов модели (историческая заметка AI Studio для Flash 2.0: ~1M токенов ≈ 2 MB текста — превышение даёт ошибку). Общий инлайн-лимит запроса поднят с 12 января 2026: дословно (blog.google) — *«we are increasing the maximum payload size for inline data from 20MB to 100MB (base64 encoded, with varying limits based on data types)»*; ai.google.dev — *«For smaller files (under 100MB, or 50MB for PDFs), you can pass the data directly in the request payload.»* Files API — до 2 GB на файл (хранилище проекта до 20 GB), *«File API uploads are temporary and expire after 48 hours.»* `[задокументировано, обновлено 2026-08-17]`
- **Общий паттерн:** стриминг гигабайтных **инлайн**-данных не поддерживается нигде; путь для больших файлов — Files API / URI / облачное хранилище (у Gemini — регистрация GCS-объектов и HTTPS/signed URL с 12 января 2026), не инлайн. `[задокументировано]`

---

## Сводная таблица: продукт × механика доставки × адресация × момент материализации × возврат результатов

| Продукт | Механика доставки в код | Адресация | Момент материализации | Возврат результатов |
|---|---|---|---|---|
| **OpenAI Code Interpreter** | Files API → container (`file_ids`) или автоподгрузка входных файлов | `file_id`; путь `/mnt/data/<id>` (или `<id>-<name>`) | при создании Response / контейнера | аннотации `file_path`/`container_file_citation`, скачивание через Files API |
| **Anthropic Code execution** | Files API → блок `container_upload` (только `file_id`) | `file_id` | предзагрузка в контейнер при наличии `container_upload` | `file_id` в результате, скачивание через Files API |
| **Gemini Code execution** | **inline data (base64) ИЛИ Files API** | `input_file_N.ext` (инлайн) / URI (Files API) | инлайн материализуется в реальный файл в песочнице | **всегда inline data** (base64 в parts/content), в т.ч. графики |
| **E2B** | SDK `files.write` / pre-signed URL | путь в песочнице | явный вызов SDK | `files.read` / download |
| **Daytona** | SDK `fs.upload_file` / Volumes | путь | явный вызов SDK | `fs.download_file` |
| **OpenHands** | `workspace.file_upload` / bind-mount `/workspace` | путь в `/workspace` | старт сессии / по вызову | чтение из workspace, download |
| **AutoGen** | `work_dir` / `bind_dir` / `extra_volumes` | путь в work_dir | сохранение код-блока/файла в work_dir | чтение из work_dir |
| **smolagents** | ФС песочницы (E2B/Modal/Docker/Blaxel) | путь | по коду агента | чтение из ФС / вывод kernel |
| **mcp-run-python** | доступ рантайма Deno (`--allow-read`) | путь | — | stdout/stderr/return value |

---

## Наблюдения (паттерны отрасли, без рекомендаций)

1. **«Файл-как-контракт».** Код всегда обращается к данным через файловую систему, даже когда исходный источник инлайн. Gemini — единственный, кто принимает инлайн в code execution, но и он материализует байты в файл (`input_file_0.csv`), а не отдаёт коду «объект беседы».

2. **`file_id` как де-факто стандарт адресации.** У OpenAI и Anthropic единственный стабильный идентификатор вложения — непрозрачный `file_id` провайдера, а не имя файла и не позиция. Оригинальные имена не гарантируются и регулярно заменяются на id, что порождает баги определения типа по расширению.

3. **Инлайн-путь к коду — исключение, а не норма.** Только Gemini соединил канал «base64 в сообщении» с песочницей исполнения; OpenAI и Anthropic жёстко требуют предварительной загрузки в Files API. Прямой инлайн-путь у OpenAI/Anthropic отсутствует — это подтверждено документацией (code execution работает через `container`/`container_upload` + `file_id`).

4. **Два разведённых хранилища по времени жизни.** Везде разделены короткоживущий эфемерный контейнер (OpenAI — 20 мин простоя; Anthropic — чекпойнт через ~5 мин, TTL до 30 дней) и файловое хранилище (Anthropic Files — до 30 дней; Gemini Files — 48 часов). Инлайн-данные не персистятся вообще и пересылаются заново с каждым запросом.

5. **RAM-диски/tmpfs есть, но по другой причине.** tmpfs/OverlayFS/EROFS в песочницах (Blaxel и др.) применяются ради скорости холодного старта, снапшотов и изоляции writable-слоя — не для доступа к инлайн-данным беседы.

6. **Рефлекс `/mnt/data` — устойчивый источник галлюцинаций.** Паттерн зашит в веса настолько глубоко, что модели предлагают `/mnt/data/<random>` вне экосистемы OpenAI и в неподходящих контекстах; отрасль борется с этим системными промптами и даже logit_bias.

7. **В опенсорсе инлайн-концепции нет вовсе.** Во всех рассмотренных фреймворках (E2B, Daytona, OpenHands, AutoGen, smolagents, mcp-run-python) доставка бинарных данных в код всегда явная: SDK-запись файла или монтирование каталога. Идея «данные лежат прямо в ленте и доступны коду» как отдельная фича в опенсорсе не встречается.

8. **Выход результатов расходится в двух парадигмах:** OpenAI/Anthropic возвращают файлы как ссылки (`file_id`/аннотации) для последующего скачивания; Gemini возвращает результаты code execution только инлайном (base64 в ответе), что делает его входной и выходной каналы симметрично инлайновыми.

---

*Ограничения исследования: точное имя/путь материализации инлайна в песочнице Gemini официально не документировано — паттерн `input_file_N.ext` установлен по issue-трекеру (наблюдаемое поведение, не гарантия API). По Copilot/Grok публичных источников об инлайн-механике не найдено — зафиксировано как отсутствие данных, а не как отсутствие фичи. Часть числовых лимитов Gemini относится к разным API-поверхностям (AI Studio / Gemini API / Vertex) и может отличаться между ними.*