<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# research_inference_wire_formats_part2.md — ресёрч 2

> Ресёрч 2 из трёх. Тема: мультимодальный вход, структура ленты и паспорта адаптеров LLM API. Срез на 2026-10-19.
> Текст отчёта приведён без изменений. Переоценка в свете вердикта — в `00_ZAPISKA_kommentarij.md`, §3.
> ⚠ Как и ресёрч 1, отчёт писался в посылке «нативный tool-calling не используется»; вывод «D: tools не объявлять» отменён вердиктом.
> ⚠ Сам отчёт предупреждает, что шаг финальной сверки цитат (enrich) у него не выполнился.

> **Статус проверки.** Шаг enrich (замена размытых формулировок на конкретные цитаты) **не выполнен**: все три вызова enrich_draft отклонены из-за лимита длины черновика (≥ 50 222 символа при максимуме 50 000), а лимит ходов кончился. Пометки достоверности ниже — мои собственные, без этой дополнительной проверки.

## Главный вывод

В 2026 году мультимодальное содержимое внутри результата инструмента нативно поддерживают только четыре API:

| API | Где на проводе | Ограничения |
|---|---|---|
| OpenAI Responses | `function_call_output.output` — массив `input_text`/`input_image`/`input_file` | — |
| Anthropic | `tool_result` с блоками text/image/document/search_result | — |
| Gemini 3+ | `functionResponse.parts[].inlineData` | — |
| Bedrock Converse | `toolResult` с image/document/video | image — только Nova и Claude |

Наша лента не использует нативный tool-calling. Поэтому для всех семейств безопасно класть результат инструмента в сообщение `user`: там картинки и документы разрешены везде.

Системные инструкции посреди беседы гибче всего у Anthropic: на Claude 4.8/5.x роль `system` внутри `messages` принимается и не ломает префикс-кеш.

Самые жёсткие и хуже всего задокументированные ограничения — у локальных движков с jinja-шаблонами. Ошибки рендера приходят как 400 или 500 в зависимости от сервера и пути запроса.

## TL;DR

**Мультимодальное в `user` работает везде, а внутри результата инструмента — только у четырёх нативных семейств.**
- OpenAI Chat Completions в `role:"tool"` по-прежнему принимает только строку.
- OpenAI-совместимые шлюзы молча теряют картинки из `function_call_output`.
- Для нашей ленты (результат тула = `user` с текстовым префиксом) это не помеха. Нужно лишь соблюдать лимиты:

| Провайдер | Лимиты |
|---|---|
| Anthropic | 10 МБ на картинку, максимум 8000×8000; если картинок в запросе больше 20 — не более 2000 px по стороне |
| Gemini | 100 МБ инлайн (PDF — 50 МБ); File API — 2 ГБ на файл, хранение 48 ч |
| Bedrock | до 20 картинок по 3,75 МБ и до 5 документов по 4,5 МБ; имя документа только из символов `[A-Za-z0-9 -()[]]`, иначе 400 |

**Системные инструкции посреди беседы:**
- Anthropic принимает `{"role":"system"}` внутри `messages` на Fable 5/5.1, Mythos 5/5.1, Opus 4.8/5/5.5, Sonnet 5.5 и Haiku 5.5 (на Sonnet 5 — нет). Beta-заголовок не нужен, кеш префикса сохраняется.
- Подряд идущие `user`/`assistant` Anthropic склеивает в один ход.
- Prefill (лента кончается ассистентом) на всех Claude 4.6+ даёт 400 «This model does not support assistant message prefill. The conversation must end with a user message.».
- Локальные шаблоны Qwen3.x отвергают system не в начале: llama.cpp — 500 `server_error` (или 400, если в запросе есть tools), vLLM — 400 `BadRequestError`, Ollama — 500 `api_error`.

**Решение для адаптеров:**
1. Мультимодальное класть только в `user`.
2. Служебные напоминания: у Anthropic 4.8+/5.x — ролью `system` в `messages`; у остальных — текстом внутри `user` (как `<system-reminder>`). Не переносить их в голову промпта: в замере на vLLM кеш-хиты упали с ~97% до ~48%.
3. Если лента кончается сообщением ассистента, закрывать её `user`-сообщением. Исключение — движки с явным механизмом продолжения: Mistral `prefix:true`, vLLM `continue_final_message`, llama.cpp `--prefill-assistant`.
4. Поле `name` не отправлять: у Groq это задокументированный 400, у прочих поддержка не подтверждена.

Условные обозначения достоверности:
- **[Д]** — проверено по докам;
- **[И]** — из исходников или справки SDK;
- **[Iss]** — по сообщениям в issue;
- **[Р]** — реконструкция по докам;
- **[В]** — вторичный источник;
- **[—]** — не нашёл.

Все факты проверены 2026-10-19.

---

## ЧАСТЬ 1. Мультимодальный ВХОД

### 1.1 OpenAI Chat Completions и Responses

| Что | Где на проводе | Источник | Достоверность |
|---|---|---|---|
| Картинка (Responses) | `{"type":"input_image","image_url":"data:…;base64,…" \| "https://…","file_id","detail":"low\|high\|original\|auto"}` | developers.openai.com/api/docs/guides/images-vision; API reference responses/create | [Д] |
| Файл (Responses) | `{"type":"input_file","file_id"\|"file_data"\|"file_url","filename","detail"}` | responses/create (ResponseInputFile) | [Д]/[Р] |
| Результат тула (Responses) | `{"type":"function_call_output","call_id","output": string \| [input_text\|input_image\|input_file]}` | responses/create: «An array of content outputs (text, image, file) for the function tool call» | [Д] |
| Результат тула (Chat) | `role:"tool"` принимает только строку; картинки выносят в следующий `user` | earendil-works/pi #9518: «role: tool is string-only, so it lifts images into a following user message» | [Iss] |
| Совместимые шлюзы | массив в `function_call_output` сводится к строке, картинки **молча теряются** | pi #9518 | [Iss] |
| Новое поле | `prompt_cache_breakpoint` в `ResponseInputText` (семантика — [—]) | API reference input-items | [Д] |

**Детализация и токены картинок** (источник — images-vision, [Д]):
- `gpt-5.5`: `low` — изображение вписывается в 512×512; `original` — до 10 000 патчей и до 6000 px по стороне.
- На `gpt-5.5` **`auto` работает как `original`**, поэтому `detail:"high"` нужно задавать явно.
- Отдельный лимит отказа — 30 000 патчей: сверх него изображение не уменьшается, а отвергается.
- Патч 32×32; токены = ceil(патчи × множитель). Пример из доков: 4096×512 → 2048 патчей → 2458 токенов.
- У тайловых моделей `gpt-5*`: 70 токенов базы + 140 за тайл.
- `gpt-5.1/4.1/4o` поддерживают только low/high/auto.
- Множители: mini 1,62, nano 2,46 [В].
- В usage видно `cached_tokens` [Д]; поля `image_tokens`/`audio_tokens` — [—].

### 1.2 Anthropic Messages

| Что | Где на проводе | Источник | Достоверность |
|---|---|---|---|
| Картинка | `{"type":"image","source":{"type":"base64","media_type","data"} \| {"type":"url","url"} \| {"type":"file","file_id"}}` | platform.claude.com/docs/en/build-with-claude/vision | [Д] |
| Ограничение облаков | «On Amazon Bedrock and Google Cloud, only base64-encoded sources are currently available.» | там же | [Д] |
| Документ | `{"type":"document","source",…,"title","context","citations","cache_control"}` | API reference messages/create | [Д] |
| Результат тула | `tool_result.content`: строка или массив `text`/`image`/`document`/`search_result` | handle-tool-calls | [Д] |
| Форматы | jpeg, png, gif, webp; у анимации берётся первый кадр | Vision | [Д] |
| Порядок и подписи | порядок блоков сохраняется; рекомендовано ставить «images come before text»; несколько картинок подписывать текстом «Image 1:», «Image 2:» | Vision | [Д] |
| Строгий режим | `"oversized_image":"error"` — отказ вместо даунскейла | Vision | [Д] |

**Лимиты** [Д]:
- 100 картинок на запрос для моделей с окном 200k, 600 — для остальных.
- Максимальный размер — 8000×8000 px.
- Если в запросе больше 20 картинок (считаются и прошлые ходы, и `tool_result`), включается строгий лимит. Нарушение даёт `invalid_request_error` с упоминанием «many-image requests». Безопасная граница — 2000 px по стороне.
- 10 МБ на картинку через API, 5 МБ на Bedrock/Google Cloud.
- 32 МБ на весь запрос.

**Токены** [Д]: `⌈w/28⌉ × ⌈h/28⌉`. Старая формула (w·h)/750 устарела.
- Claude 4.7 и новее: до 2576 px и до 4784 токенов.
- Остальные модели: до 1568 px и до 1568 токенов.
- Пример: 1000×1000 → 1296 токенов.

### 1.3 Gemini (generateContent — legacy) и Interactions API

**Статус** [Д]:
- Interactions API вышел в GA в июне 2026; generateContent помечен как «legacy», но «remains fully supported» (источники: blog.google; ai.google.dev interactions-overview).
- В Interactions пока нет Batch и explicit caching; неявный кеш работает через `previous_interaction_id`.
- Wire-формат Interactions — [—].

| Что | Где на проводе | Источник | Достоверность |
|---|---|---|---|
| Инлайн | `parts[].inlineData{mimeType,data,displayName}` | ai.google.dev/api/generate-content | [Д] |
| Ссылка | `fileData{mimeType,fileUri}`: File API, GCS, внешний HTTPS или подписанный URL | file-input-methods | [Д] |
| Результат тула (Gemini 3+) | `functionResponse{name,response,parts:[{inlineData{mimeType,displayName,data}}]}`; ссылка на часть — `{"$ref":"<displayName>"}` | docs function-calling | [Д] |
| Vertex | в результате тула допустимы `inlineData` **или** `fileData` (картинки, PDF) | docs.cloud.google.com function-calling | [Д] |

**Лимиты** [Д]:
- Инлайн — 100 МБ (PDF — 50 МБ).
- File API — 2 ГБ на файл, 20 ГБ на проект, хранение 48 ч.
- GCS-регистрация действует до 30 дней.
- Внешний URL — до 100 МБ.

**Токены:** пример из usage — картинка = 258 токенов [Iss]. Разбивка приходит в `promptTokensDetails[].modality`. Таблицы `media_resolution` для Gemini 3 — [—].

### 1.4 AWS Bedrock Converse

| Что | Значение | Источник | Достоверность |
|---|---|---|---|
| ContentBlock | text, image, document, video, audio, toolUse, toolResult, guardContent, cachePoint, reasoningContent, citationsContent, searchResult, toolAddition, toolRemoval | AWS CLI 2.38.1; Ruby SDK types.rb | [И] |
| Документ | format: pdf/csv/doc/docx/xls/xlsx/html/txt/md; поля `name`, `context`, `citations`; источник — bytes или s3Location | API_runtime_DocumentBlock | [Д] |
| Результат тула | json, text, image, document, video, searchResult; image — «only supported by Amazon Nova and Anthropic Claude 3 and 4 models» | API_runtime_ToolResultContentBlock | [Д] |
| Лимиты | 20 картинок (≤ 3,75 МБ, ≤ 8000 px); 5 документов (≤ 4,5 МБ); при документе обязателен text; «You can only include images and documents if the role is user» | boto3 converse | [Д] |
| Ошибка имени | 400 ValidationException: «The document file name can only contain alphanumeric characters, whitespace characters, hyphens, parentheses, and square brackets. The name can't contain more than one consecutive whitespace character.»; длина 1–200 | vercel/ai #20365 | [Iss] |

AWS предупреждает, что имя документа модель видит и оно «vulnerable to prompt injections» [Д].

### 1.5 Mistral, Cohere, Vertex OpenAI-слой

- **Mistral:** `{"type":"image_url","image_url":"https://…" | "data:…"}` — значение передаётся строкой (docs.mistral.ai vision) [Д]. Есть чанки DocumentURLChunk и AudioChunk [В].
- **Cohere v2 и Vertex OpenAI-слой** — [—].

### 1.6 Локальные движки

| Движок | Формат и доставка | Discovery | Источник | Достоверность |
|---|---|---|---|---|
| llama.cpp | `image_url` (URL или data-URI), `input_audio`, `input_video`; включается через `--mmproj`/`-hf` (`--no-mmproj` отключает); есть роуты `/v1/responses` и `/v1/messages`; параметры `--image-min/max-tokens`, `--video-fps` 4.0; контекст `-c` (0 = из модели), слоты `-np` (−1 = авто) | `/props` → `modalities` | tools/server/README.md (master, 2026-10) | [И] |
| vLLM | `image_url`, `audio_url`, `video_url`, `input_audio`, `uuid`; `file://` работает только с `--allowed-local-media-path`; `--limit-mm-per-prompt image=16,video=2` | — | docs.vllm.ai multimodal_inputs; utils.py v0.10.2 | [Д]/[И] |
| vLLM: ошибки | «Cannot load local files without `--allowed-local-media-path`.» | — | utils.py | [И] |
| Ollama | `messages[].images:[base64]`, только base64; Anthropic-совместимый слой: «URL images not supported» | `/api/show` → `capabilities:["completion","thinking","vision"]`, `thinking.values` | docs.ollama.com | [Д] |
| Прочие (LM Studio, SGLang, TGI, TRT-LLM, MLC, LMDeploy, koboldcpp, TabbyAPI, ooba, Jan, mlx_lm, LocalAI, llamafile) | — | — | — | [—] |

### 1.7 Сводная матрица Части 1

| Семейство | Форматы | Роли | В результате тула | Подпись имени | Лимиты | Токены | Upload |
|---|---|---|---|---|---|---|---|
| OpenAI Responses | input_image/input_file | user | **да** | `filename` | 30 000 патчей → отказ | патчи 32×32 | Files/file_id (лимиты [—]) |
| OpenAI Chat | image_url, input_audio, file | user | **нет** | `filename` | — | — | Files |
| Anthropic | image, document | user | **да** | `title`/`context` | 10 МБ, 8000 px, 32 МБ | ⌈w/28⌉·⌈h/28⌉ | Files API beta `files-api-2025-04-14` |
| Gemini | inlineData/fileData | user | **да** (3+) | `displayName`/`$ref` | 100 МБ / 2 ГБ | 258/картинку (пример) | File API 48 ч |
| Bedrock | image/document/video/audio | **только user** | **да** (image — Nova/Claude) | `name` (regex) | 20 × 3,75 МБ; 5 × 4,5 МБ | по модели | S3 |
| llama.cpp | image_url/input_audio/input_video | user | [—] | нет | min/max-tokens | mmproj | нет |
| vLLM | image/audio/video_url | user | [—] | `uuid` | limit-mm | по модели | локальный путь |
| Ollama | images[] base64 | user | [—] | нет | [—] | [—] | нет |

---

## ЧАСТЬ 2. Структура ленты

### A. Системные инструкции не в начале

| Движок | Поведение и ответ | Источник | Достоверность |
|---|---|---|---|
| Anthropic 4.8/5.x (кроме Sonnet 5) | **Принимает** `{"role":"system"}` в `messages` после user-хода; первым такое сообщение быть не может. Без beta-заголовка; кеш не инвалидируется; поздние инструкции главнее ранних. Дополнительно: `clear_at` (beta `mid-conversation-system-clear-at-2026-08-21`) и `tool_addition`/`tool_removal` (beta `inline-tools-2026-09-15`) | platform.claude.com mid-conversation-system-messages | [Д] |
| Anthropic, старые модели | 400 «messages: Unexpected role "system". The Messages API accepts a top-level `system` parameter…» | langchainrb #603 (2024) | [Iss] |
| DeepSeek, Anthropic-совместимый слой | 400 «messages[1].role: unknown variant `system`, expected `user` or `assistant`» | awesome-deepseek-integration #639 | [Iss] |
| llama.cpp `--jinja` (Qwen3.x) | 500 `{"error":{"code":500,"message":"…Jinja Exception: System message must be at the beginning.","type":"server_error"}}`; при наличии tools — 400 «Unable to generate parser for this template…», `invalid_request_error` | llama.cpp #27367 (9731ad3f, 2026-08-18); SillyTavern #5276 | [Iss] |
| vLLM | 400 `{"error":{"message":"System message must be at the beginning.","type":"BadRequestError","code":400}}` | OpenHands #5710 | [Iss] |
| Ollama (рендерер qwen3.8) | 500 `{"error":{"message":"system message must be at the beginning","type":"api_error"}}` | ollama #17754, #17768 (0.32.12) | [Iss] |
| Qwen3.6 и Qwen3.8 | 3.6: поздний system «Silently ignored»; 3.8: «Raises an exception» | HF unsloth Qwen3.8 #42 | [Iss] |
| LM Studio | «Error rendering prompt with jinja template: …»; HTTP-код — [—] | lmstudio-bug-tracker #1586 | [Iss] |
| SGLang (Anthropic-фронтенд) | поднимает mid-conversation system в начало промпта, из-за чего кеш ломается | sglang #28883 | [Iss] |

**Практика напоминаний:**
- Claude Code (v2.1.154+) каждый ход шлёт `role:"system"` с `<system-reminder>` [Iss].
- Замер в vllm #53393 (11 запросов): если склеивать напоминание в голову промпта, hit-rate ~48%; если переписывать его на месте в роль `user` — ~97% [Iss].
- Риск: хвостовой system на Opus 5.5 давал «fabricated harness text» (oh-my-pi #15881) [Iss].

### B. Лента кончается ассистентом

| Движок | Поведение | Источник | Достоверность |
|---|---|---|---|
| Anthropic ≤ 4.5 | prefill; без хвостового пробела; несовместимо с thinking | messages/create | [Д] |
| Anthropic 4.6+ и Mythos Preview | 400 «This model does not support assistant message prefill. The conversation must end with a user message.» | docs api/errors; honcho #1336 | [Д]+[Iss] |
| Mistral | `{"role":"assistant","content":"…","prefix":true}` | docs.mistral.ai | [Д] |
| vLLM | `add_generation_prompt:false` + `continue_final_message:true`; если оба true — «Cannot set both `continue_final_message` and `add_generation_prompt` to True.» | docs vLLM; protocol v0.16.0 | [Д]/[И] |
| llama.cpp | **автопрефилл по умолчанию** (`--no-prefill-assistant` отключает); при thinking — 400 «Assistant response prefill is incompatible with enable_thinking.»; работает только при строковом `content` | README; #21889; #14353 | [И]/[Iss] |
| DeepSeek, OpenAI, Gemini, Ollama и др. | — | — | [—] |

### C. Чередование ролей

| Движок | Поведение | Источник | Достоверность |
|---|---|---|---|
| Anthropic | **склеивает**: «Consecutive user or assistant turns in your request will be combined into a single turn.» | messages/create | [Д] |
| Bedrock Converse (Kimi, GLM, MiniMax) | принимает два user подряд (замер 2026-10-09) | bedrock-bridge #13 | [Iss] |
| llama.cpp | 500 «Conversation roles must alternate user/assistant/user/assistant/...» (400 при авто-парсере) | #21373; Marinara #7457 | [Iss] |
| vLLM | 400 «Conversation roles must alternate…» | discussion #2112 | [Iss] |
| OpenAI, Gemini, Cohere, Mistral | — | — | [—] |

### D–H. Прочее

- **D.** У Anthropic хеш кеша считается в порядке tools → system → messages, поэтому смена `tools` инвалидирует весь кеш [Д]. Наш вывод: `tools` не объявлять вообще. `tool_choice:none` у других провайдеров — [—].
- **E.** Если тул вернул картинку, её переносят в `user` следом (pi #9518) [Iss]. У Anthropic текст после `tool_result` в том же сообщении допустим [Д].
- **F.** Groq: `messages[].name` даёт 400 (console.groq.com/docs/openai) [Д]. Groq отвергает **любое** неизвестное поле по шаблону «property 'X' is unsupported» (gptel #774, chatbox #2081) [Iss]. Данных о том, работает ли `name` лучше текстового префикса, нет [—].
- **G.** Отмена генерации — [—].
- **H.** Anthropic может присылать блоки `server_tool_use`, `web_search_tool_result`, `web_fetch_tool_result`, `code_execution_tool_result` и др. [Д]. С beta `mcp-client-2026-09-15` ответ начинается с `mcp_tool_listing`, поэтому `content[0]` может быть не текстом [Д]. Остальное — [—].

### Сводный паспорт адаптера

| Движок | system посреди | хвост-ассистент | подряд роли | name |
|---|---|---|---|---|
| Anthropic 4.8/5.x | **принимает** | **400** | **склеивает** | не нашёл |
| Anthropic ≤ 4.5 | 400 (исторически) | prefill | склеивает | не нашёл |
| DeepSeek (Anthropic-слой) | **400** | не нашёл | не нашёл | не нашёл |
| Mistral | не нашёл | prefix:true | не нашёл | не нашёл |
| Groq | не нашёл | не нашёл | не нашёл | **400** |
| Bedrock Converse | принимает (Claude 4.8+) | не нашёл | принимает (не-Claude) | не нашёл |
| llama.cpp | **500**/400 | автопрефилл | 500/400 | не нашёл |
| vLLM | **400** | только флагом | 400 | не нашёл |
| Ollama | **500** | не нашёл | не нашёл | не нашёл |
| OpenAI, Gemini | не нашёл | не нашёл | не нашёл | не нашёл |

Колонки «tool без вызова», «пустой content», «tools объявлены, но запрещены» и «отмена» — не нашёл для всех. Исключение: у Anthropic `tool_choice` принимается, но смена `tools` ломает кеш.

---

## ЧАСТЬ 3. Перепроверка (компактно)

**Причины финала Gemini** [И] (Go-клиент generativelanguagepb v1.2.0):
- основные: STOP, MAX_TOKENS, SAFETY, RECITATION, LANGUAGE, OTHER;
- блокировки: BLOCKLIST, PROHIBITED_CONTENT, SPII;
- вызовы инструментов: MALFORMED_FUNCTION_CALL, UNEXPECTED_TOOL_CALL, TOO_MANY_TOOL_CALLS;
- картинки: IMAGE_SAFETY, IMAGE_PROHIBITED_CONTENT, IMAGE_OTHER, NO_IMAGE, IMAGE_RECITATION;
- служебное: FINISH_REASON_UNSPECIFIED.

**Стрим Gemini `alt=sse`** (захват simonw/llm-gemini #97) [Iss]:
- `usageMetadata` приходит в каждом кадре и **кумулятивен** (39 → 44);
- `thoughtsTokenCount` считается отдельно;
- `finishReason` есть только в последнем кадре.

**Ollama** [Д]: `done_reason:"stop"`; поле `message.thinking` идёт отдельно от content.

**Кеш префикса:**
- **OpenAI** [Д]:
  - работает от 1024 токенов, шаг 128;
  - маршрутизация по хешу первых ~256 токенов плюс `prompt_cache_key`;
  - около 15 RPM на один префикс;
  - `prompt_cache_retention` `in_memory`/`24h`: для gpt-5.5+ только `24h`; для не-ZDR по умолчанию `24h`;
  - с GPT-5.6 вместо него `prompt_cache_options.ttl` (`"30m"`);
  - попадание видно в `cached_tokens`.
- **Azure** [Д]: должны совпасть первые 1024 токена; retention до 24 ч.
- **Anthropic** [Д]:
  - `cache_control` с `ttl` `5m`/`1h`;
  - top-level `cache_control` ставит автоматическую метку;
  - `max_tokens:0` прогревает кеш;
  - `diagnostics.previous_message_id` возвращает `cache_miss_reason`.
- **llama.cpp** [И]: `--cache-ram` 8192 МиБ, `-ctxcp` 32.
- **Остальные** — [—].

**Устаревание:**
- `claude-mythos-preview` — EOL 2026-06-30 [Д].
- `claude-sonnet-4-5` — EOL 2026-11-30 [Д].
- generateContent помечен как legacy [Д].
- `prompt_cache_retention` для GPT-5.6+ заменён [Д].
- В llama.cpp `--mlock`/`--mmap` объявлены deprecated в пользу `--load-mode` [И].

## Рекомендации

1. Мультимодальное класть только в `user` и перед каждым вложением ставить текстовый заголовок.
2. Имя документа для Bedrock приводить к `[A-Za-z0-9 \-()\[\]]`, длина 1–200, без двойных пробелов.
3. В OpenAI задавать `detail` явно.
4. Напоминания у Anthropic 4.8/5.x — роль `system` в `messages`; у остальных — текст в ближайшем `user`. Голову промпта не трогать.
5. Хвост-ассистента закрывать `user`. Продолжение — только явным флагом. Для llama.cpp запускать с `--no-prefill-assistant`.
6. Подряд идущие `user` склеивать в адаптере.
7. Ошибки рендера jinja («Jinja Exception», «must be at the beginning», «roles must alternate») считать клиентскими и не ретраить.
8. Для Groq отправлять только поля из белого списка.

## Caveats

- Бюджет поиска ушёл на мультимодальный вход и структуру ленты. Поэтому не перепроверены:
  - отмена генерации, rate-limit, count_tokens, `/models`;
  - Cohere, xAI, Together, Fireworks, OpenRouter, Perplexity, Cerebras, SambaNova, HF;
  - большинство локальных серверов.
- Факты с пометкой [Iss] — наблюдения на конкретных версиях, а не контракт.
- Код 400 у vLLM для `continue_final_message` выведен из валидатора, а не наблюдался.
- Шаг enrich не выполнен (см. примечание в начале).

## Чего не удалось найти

- Ответ облаков на картинку, отправленную текстовой модели; картинки в истории `assistant`.
- `media_resolution` Gemini 3; токены на страницу PDF и на аудио/видео.
- Лимиты OpenAI Files и Anthropic Files.
- Поддержка `name` у OpenAI; данные о качестве при многоголосии.
- Отмена генерации и биллинг при обрыве.
- Число токенов служебного tool-use промпта; `tool_choice:none` у других провайдеров.
- HTTP-код LM Studio; поведение остальных локальных движков.
- Wire-формат Gemini Interactions.

## Источники

platform.openai.com responses input-items; platform.claude.com handle-tool-calls; ai.google.dev function-calling; API_runtime_ToolResultContentBlock; platform.claude.com working-with-messages; llama.cpp #27367; opencode-agent-memory #15; earendil-works/pi #9518; platform.claude.com vision; ai.google.dev file-input-methods; boto3 bedrock-runtime converse; vercel/ai #20365; platform.claude.com mid-conversation-system-messages; platform.claude.com api/messages/create; anthropic-sdk-typescript #565; plastic-labs/honcho #1336; platform.claude.com api/errors; SillyTavern #5276; OpenHands software-agent-sdk #5710; ollama #17754; vllm #53393; docs.mistral.ai chat-completion; NVIDIA NIM mistral-small-4 api; docs.vllm.ai v0.8.3 openai_compatible_server; manpages.debian.org llama-server; console.groq.com/docs/openai; developers.openai.com responses create; developers.openai.com images-vision; roboflow image-token-cost; jamesmcroft/openai-image-token-calculator; journal.qualiteg.com; ai.google.dev interactions-overview; blog.google interactions-api GA; ai.google.dev/api/generate-content; docs.cloud.google.com function-calling; discuss.ai.google.dev finishReason OTHER; AWS CLI bedrock-runtime converse; Ruby SDK ContentBlock; API_runtime_DocumentBlock; docs.mistral.ai vision; withone.ai mistral; llama.cpp tools/server/README.md; docs.vllm.ai engine_args v0.8.3; docs.vllm.ai multimodal_inputs; docs.vllm.ai v0.10.2 multimodal utils; docs.ollama.com anthropic-compatibility; docs.ollama.com vision; docs.ollama.com show-model-details; langchainrb #603; awesome-deepseek-integration #639; ollama #17768; HF unsloth Qwen3.8-27B-GGUF #42; lmstudio-bug-tracker #1586; sglang #28883; QwenLM/Qwen #2244; oh-my-pi #15881; docs.anthropic.com prefill-claudes-response; docs.vllm.ai v0.16.0 protocol; llama.cpp #21889, #14353; bedrock-bridge #13; llama.cpp #21373; Marinara-Engine #7457; vllm discussions #2112; chatbox #2095; gptel #774; chatbox #2081; generativelanguagepb Go reference; simonw/llm-gemini #97; docs.ollama.com api/generate; docs.ollama.com thinking; OpenAI cookbook prompt_caching_201; therouter.ai 24h cache; developers.openai.com prompt-caching; prompthub caching blog; learn.microsoft.com azure prompt-caching; ai.google.dev gemini-api docs.
