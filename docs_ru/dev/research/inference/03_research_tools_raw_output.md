<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# research_inference_part3_tools_raw_output.md — ресёрч 3

> Ресёрч 3 из трёх. Срез на 2026-10-19. Задан уже после вердикта «лента и мир провайдеров» и отвечает на его §10.
> Тема: тулы объявлены модели, а сервер не разбирает вывод — поведение локальных движков и облачных API.
> Текст отчёта приведён без изменений. Комментарий — в `00_ZAPISKA_kommentarij.md`, §4.
> ⚠ Инструмент выдачи пометил отчёт как усечённый (`truncated`). Основной текст выглядит полным; возможно, усечён хвост списка источников.

Если коротко:
- из локальных движков документированный серверный флаг есть только у llama.cpp: `--skip-chat-parsing` оставляет рендер `tools` в Jinja-шаблоне и при этом возвращает весь вывод модели, включая вызовы и рассуждения, в `content`;
- у vLLM тот же результат даёт запрос с `tool_choice: "none"`: по документации тулы по умолчанию всё равно попадают в промпт, а парсер при `none` не работает;
- у Ollama и LM Studio штатного способа нет, и оба сервера подтверждённо теряют вывод при кривом вызове.

Все даты проверки ниже: 2026-10-19.

## TL;DR

**Локальные движки:**

| Движок | Поведение |
|---|---|
| llama.cpp | `--skip-chat-parsing` («model will output everything in the content section, including any reasoning and/or tool calls»). При включённом парсере кривой вызов даёт HTTP 500 `Failed to parse input at pos N`, иногда — событием `data: {"error":...}` посреди SSE-стрима |
| vLLM | тулы рендерятся при `tool_choice:"none"` по умолчанию: `--exclude-tools-when-tool-choice-none` по умолчанию `False` |
| SGLang | без `--tool-call-parser` (по умолчанию `None`) сырая разметка остаётся в `content` |
| Ollama | кривой вызов молча превращается в пустой `content` без `tool_calls` (issue #17274) |
| LM Studio | по документации неразобранное уходит в `content`, но в логах встречается «this tool call will be omitted from the response» |

**Облака:**
- `tool_choice: none` с сохранением видимости тулов есть у OpenAI, Anthropic (служебный промпт всё равно добавляется: 286 токенов для Opus 5.5/Sonnet 5.5 при `auto`/`none`) и Gemini (`NONE` «without removing your tool definitions»).
- У Bedrock Converse значения `none` нет: `Unknown parameter in toolConfig.toolChoice: "none", must be one of: auto, any, tool`. Для Claude на Bedrock обходной путь — `additionalModelRequestFields: {"tool_choice":{"type":"none"}}`.

**Главная мина для текстовой истории — DeepSeek в thinking-режиме.**
- Если в запросе есть `tools`, `reasoning_content` нужно возвращать во всех прошлых репликах ассистента, «even for turns where the model did not perform a tool call», иначе HTTP 400 `The reasoning_content in the thinking mode must be passed back to the API.` Наша схема с вызовами текстом в `content` под это правило попадает.
- У Kimi правило мягче (зависит от модели и связано с репликами с `tool_calls`).
- Валидаторов, отвергающих текстовое описание вызова в `assistant.content`, у облаков не нашёл. Нашёл только у локального LM Studio (по сообщению в issue).

## Условные обозначения

- **[доки]** — проверено по документации.
- **[код]** — из исходников (репозиторий, путь, версия или коммит, если известны).
- **[issue]** — по сообщениям в issue или PR (ссылка указана).
- **[вторично]** — источник не первичный (блог или агрегатор). Требует перепроверки.
- **[не нашёл]** — данных нет.
- «**Ошибка**» — сервер отвечает HTTP-ошибкой с известным текстом. «**Молча**» — сервер возвращает 200 и теряет или переписывает данные без сигнала.

---

## Раздел 1. llama.cpp server (`llama-server`)

| Что | Поведение | Пример на проводе | Источник | Дата | Достоверность |
|---|---|---|---|---|---|
| `--jinja` | По умолчанию **включён**: «whether to use jinja template engine for chat (default: enabled)» | — | `tools/server/README.md`, llama.cpp-0.7.0 (Fossies, 15 Oct 2026) | 2026-10-19 | [доки] |
| Когда включается разбор вызовов | Генератор auto-парсера строит разбор тулов только при условии `if (has_tools && inputs.tool_choice != COMMON_CHAT_TOOL_CHOICE_NONE && jinja_caps.supports_tool_calls)`. Без `tools` в запросе или при `tool_choice:"none"` парсер тулов не строится. Грамматика ленивая: `data.grammar_lazy = !has_response_format && inputs.tool_choice == COMMON_CHAT_TOOL_CHOICE_AUTO` | — | `common/chat-auto-parser-generator.cpp` (зеркало на HF: datasets/echodict/llama.cpp, коммит не указан) | 2026-10-19 | [код], зеркало |
| Отключение всего разбора | `--skip-chat-parsing`: «force a pure content parser, even if a Jinja template is specified; model will output everything in the content section, including any reasoning and/or tool calls (default: disabled)». Флаг серверный, не параметр запроса | `llama-server --jinja --skip-chat-parsing ...` | README 0.7.0 | 2026-10-19 | [доки] |
| Рендерятся ли `tools` в шаблон при `--skip-chat-parsing` и при `tool_choice:"none"` | По тексту флага шаблон остаётся Jinja, отключается только парсер. Прямого подтверждения, что `tools` уходят в шаблон при `none`, в доках нет. Проверять через `POST /apply-template` | `POST /apply-template {"messages":[...]}` возвращает `{"prompt": "..."}` | README 0.7.0 | 2026-10-19 | [не нашёл] (нужен тест) |
| `parse_tool_calls` (параметр запроса) | В старых редакциях README: «parse_tool_calls: Whether to parse the generated tool call.» В README 0.7.0 (15 Oct 2026) в списке опций `/v1/chat/completions` его **нет**: там `chat_template_kwargs`, `reasoning_effort`, `reasoning_format`, `reasoning_control`, `parallel_tool_calls` | `{"parse_tool_calls": false}` | зеркала README: cnb.cool/aigc/llama.cpp, github alexwhz-sjtu/llama.cpp; README 0.7.0 | 2026-10-19 | конфликт источников, текущий статус не подтверждён |
| `parallel_tool_calls` | «Whether to enable parallel/multiple tool calls (only supported on some models, verification is based on jinja template)» | — | README 0.7.0 | 2026-10-19 | [доки] |
| `reasoning_format` (запрос и флаг) | Запрос: «If set to `none`, it will output the raw generated text». Флаг `--reasoning-format`: `none` оставляет мысли в `message.content`, `deepseek` кладёт их в `message.reasoning_content`, `deepseek-legacy` оставляет `<think>` в content **и** заполняет `reasoning_content`; по умолчанию `auto` | `{"reasoning_format":"none"}` | README 0.7.0 | 2026-10-19 | [доки] |
| Прочие флаги рассуждений | `--reasoning [on|off|auto]`, `--reasoning-budget N`, `--reasoning-preserve` (по умолчанию включён: «preserve reasoning trace in the full history»), `chat_template_kwargs` (например `{"enable_thinking": false}`) | — | README 0.7.0 | 2026-10-19 | [доки] |
| Кривой вызов при включённом парсере | **Ошибка**, HTTP 500: `{"error":{"code":500,"message":"Failed to parse input at pos 395: <|tool_call_start|>[web_search_exa(...)]<|tool_call_end|>","type":"server_error"}}` (LFM2.5). Так же падают тулы без параметров (`"Failed to parse input at pos 182: \n"`, build 8559) и текст перед `<tool_call>` у Qwen3.5 (build 8240, 8576) | см. слева | issues #23838, #21098, #20260, #21158, #20650, #20860 | 2026-10-19 | [issue] |
| Ошибка посреди стрима | **Ошибка внутри SSE**: после HTTP 200 приходит `data: {"error":{"code":500,"message":"Failed to parse input at pos 274: ","type":"server_error"}}`. OpenAI SDK превращает это в `APIError` | `srv operator(): http: streamed chunk: data: {"error":...}` | issue #20260; QwenPaw #3560 | 2026-10-19 | [issue] |
| `delta.tool_calls` против `delta.content` | Разбор и стриминг идут по PEG-формату (`peg-native`). Вызов уходит в `tool_calls`, только если парсер его принял. Точный протокол дельт в README не описан | — | issue #20260 (лог «Parsing PEG input with format peg-native») | 2026-10-19 | [issue] |
| Ограничение генерации | При `tools` и `tool_choice:auto` строится ленивая GBNF-грамматика: имя функции ограничено объявленными тулами, грамматика включается после триггер-токена | — | issue ollama #17274 (сравнение с `common/chat.cpp`, `build_grammar`, `grammar_lazy`) | 2026-10-19 | [issue] |

**Вывод по llama.cpp.**
- Чтобы объявить тулы и получить сырой вывод, нужен `--skip-chat-parsing`.
- Без флага сервер на кривом вызове падает с 500, в том числе посреди стрима. Для лояльного распознавателя это худший вариант.
- Дополнительный риск: даже с `--skip-chat-parsing` ленивая грамматика может «выправить» вызов при генерации. Отключает ли флаг и грамматику, не нашёл.

## Раздел 2. vLLM

| Что | Поведение | Пример | Источник | Дата | Достоверность |
|---|---|---|---|---|---|
| Включение парсера | Для `auto` нужны `--enable-auto-tool-choice` («**mandatory**») и `--tool-call-parser <name>`; плагины подключаются через `--tool-parser-plugin` | `vllm serve M --enable-auto-tool-choice --tool-call-parser hermes` | docs.vllm.ai/en/stable/features/tool_calling (страница от October 8, 2026) | 2026-10-19 | [доки] |
| Тулы в промпте при `tool_choice:"none"` | «When tools are specified in the request, vLLM includes tool definitions in the prompt by default, regardless of the `tool_choice` setting. To exclude tool definitions when `tool_choice='none'`, use the `--exclude-tools-when-tool-choice-none` option.» Сам режим `none`: «the model will not generate any tool calls and will respond with regular text content only» | `{"tools":[...],"tool_choice":"none"}` | та же страница; CLI `vllm serve`: «Default: False» | 2026-10-19 | [доки] |
| История флага | PR #17177 перестал выкидывать тулы при `none` (до этого их удаляли). Затем в v0.10.0 флаг `--expand-tools-even-if-tool-choice-none` заменён на `--exclude-tools-when-tool-choice-none` (#20544) | — | github vllm PR #17177 | 2026-10-19 | [issue] |
| `tools` без флагов авто-выбора | **Ошибка**, HTTP 400, точный текст из репозитория vLLM (issue #9986): `Error code: 400 - {'object': 'error', 'message': '"auto" tool choice requires --enable-auto-tool-choice and --tool-call-parser to be set', 'type': 'BadRequestError', 'param': None, 'code': 400}`. Та же строка приводится в документации NVIDIA NIM LLM 2.0.2 | — | vllm-project/vllm issue #9986; NVIDIA NIM LLM 2.0.2 docs | 2026-10-19 | [issue] |
| Ограничения генерации (`strict`) | `--tool-strict-level auto|function|parameter`. При `auto` (по умолчанию) и `tool_choice:"auto"` structural tags включаются, только если у какого-то тула `strict: true`. «Otherwise, vLLM extracts tool calls from raw text, so arguments may occasionally be malformed». При `none` structural tags «Disabled». `VLLM_ENFORCE_STRICT_TOOL_CALLING=false` отключает structural tags совсем | — | docs tool_calling | 2026-10-19 | [доки] |
| Парсер `hf` (по `response_template`) | В стриме: «a call that does not parse is dropped». Запросы со strict, required/named и `parallel_tool_calls=false` отвергаются | — | docs tool_calling | 2026-10-19 | [доки] |
| `hermes` на кривом вызове | Если `</tool_call>` встречается внутри строкового аргумента, `json.loads` падает, вызов «silently dropped (the raw text comes back as content instead)». То есть текст возвращается в content | — | issue #45167 | 2026-10-19 | [issue] |
| `hermes` в стриме | Сообщения, что стрим отдаёт сырой `<tool_call>` в `content` вместо `tool_calls` | — | issue #31871 | 2026-10-19 | [issue] |
| `mistral` (pre-v11) | Невалидный JSON возвращается как content. Валидный JSON неожиданной формы: «the parser raises and the whole request fails»; в стриме «no tool call and no content at all» (**молча**) | — | issue #59222 | 2026-10-19 | [issue] |
| `qwen3_coder` + `--reasoning-parser qwen3` | При `enable_thinking=true` вызов остаётся XML-текстом в `content`, `tool_calls` пуст | — | issue #42021 (vLLM 0.18.0) | 2026-10-19 | [issue] |
| `olmo3` (pythonic) | Нестрим: `</function_calls>` внутри аргумента, и весь вывод возвращается как content | — | issue #61632 | 2026-10-19 | [issue] |
| Рассуждения сырым текстом | Отдельный `--reasoning-parser` нужно просто не включать, тогда `<think>` остаётся в content. Флаг, возвращающий рассуждения сырыми при включённом парсере, не нашёл | — | docs (флаги парсеров) | 2026-10-19 | [доки] + [не нашёл] |

**Вывод по vLLM.**
- Самый прямой путь: не задавать `--enable-auto-tool-choice`/`--tool-call-parser` и `--reasoning-parser`; слать `tools` с `tool_choice:"none"`; не включать `--exclude-tools-when-tool-choice-none`.
- Тогда тулы попадут в промпт, парсер не тронет вывод, structural tags при `none` выключены.
- Оговорка: если шаблон модели сам реагирует на `tool_choice`, рендер может отличаться. Проверять на конкретном шаблоне.

## Раздел 3. Ollama (`/api/chat` и `/v1`)

| Что | Поведение | Пример | Источник | Дата | Достоверность |
|---|---|---|---|---|---|
| Разбор при `tools` | При `tools` Ollama разбирает вывод и вырезает вызовы из `content`. Раньше удалялось всё содержимое, включая текст перед вызовом (issue #7014, `server/routes.go`) | — | issue #7014 | 2026-10-19 | [issue] |
| Кривой вызов (неизвестное имя, битый JSON) | **Молча**: 200, `content: ""`, `tool_calls` нет, `finish_reason:"stop"`, при этом `completion_tokens: 40`. Воспроизведено на 0.32.1 и 0.34.0, на `/api/chat` и `/v1/chat/completions`. Причина: `tools/tools.go:394`, `Content()` возвращает `""` для строковых тегов (`<tool_call>`), если не разобран ни один вызов. Фикс в PR #17284 (возврат буфера как content), на момент проверки не смёржен | `{"choices":[{"message":{"role":"assistant","content":""},"finish_reason":"stop"}],"usage":{"completion_tokens":40}}` | issue #17274 | 2026-10-19 | [issue] + [код] (main@53fed26) |
| Тот же промпт без ключа `tools` | Схема вставлена в system: сервер отдаёт полный блок `<tool_call>{...}</tool_call>` в `content` | — | issue #17274 (комментарий devYRPauli) | 2026-10-19 | [issue] |
| Режим шаблона | `OLLAMA_GO_TEMPLATE=0`: модели без PARSER используют встроенный Jinja-шаблон, и генерация ограничивается (constrained). По словам участника, у моделей, добавленных после 0.30.0, Go-шаблона нет | `OLLAMA_GO_TEMPLATE=0 ollama serve` | issue #17274 (rick-github) | 2026-10-19 | [issue] |
| Прочие потери | Разрыв открывающего тега между чанками возвращает разметку как content без ошибки (#18681). У Gemma4 при `think:false` + system JSON утекает в content (#15539). У qwen3coder ошибка парсера отдаётся клиенту как ответ (#18563). У Olmo3 вывод уходит в content или теряется в зависимости от состояния (#18676) | — | issues #18681, #15539, #18563, #18676 | 2026-10-19 | [issue] |
| `raw` | Есть только у `/api/generate`: «if true no formatting will be applied to the prompt». В `ChatRequest` поля `Raw` нет (оно есть в `GenerateRequest`). С `raw` не возвращается `context` | `POST /api/generate {"raw":true,"prompt":"<готовый промпт>"}` | docs/api.md; pkg.go.dev api | 2026-10-19 | [доки] |
| `think` | `true`, `false`, `null` или строка уровня из `/api/show`. Ответ кладёт мысли в `message.thinking` отдельно от `content` | `{"think":true}` | docs.ollama.com/capabilities/thinking | 2026-10-19 | [доки] |
| Отключить парсер при `tools` | Параметра запроса не нашёл | — | — | 2026-10-19 | [не нашёл] |

**Вывод по Ollama.**
- «Тулы в шаблоне + сырой вывод» штатно недостижимы.
- `raw: true` у `/api/generate` даёт сырой вывод, но шаблон с тулами тогда рендерит клиент.
- Кривой вызов на `/api/chat` и `/v1` молча обнуляется.

## Раздел 4. LM Studio

| Что | Поведение | Источник | Дата | Достоверность |
|---|---|---|---|---|
| Когда разбирает | «If the model was given access to tools, LM Studio will attempt to parse the tool calls into the response.choices.message.tool_calls field». Модели без нативной поддержки получают «default tool use support» | lmstudio.ai/docs/developer/openai-compat/tools | 2026-10-19 | [доки] |
| Кривой вызов по докам | «If LM Studio cannot parse any **correctly formatted** tool calls, it will simply return the response to the standard response.choices[0].message.content field.» | то же | 2026-10-19 | [доки] |
| Кривой вызов на практике | **Молча**: `Failed to generate a tool call (this tool call will be omitted from the response): Failed to parse tool call: Unexpected end of content.` → `Model generated tool calls: []` (gpt-oss-20b, 0.3.23) | issue lmstudio-bug-tracker #942 | 2026-10-19 | [issue] |
| Разбор внутри `<think>` | Парсер ищет `<function=...>`, `<tool_call>` внутри рассуждений и даёт ложные срабатывания | issue #1592 | 2026-10-19 | [issue] |
| История с `<tool_call>` в `assistant.content` | По сообщению пользователя, сервер «will throw an exception if you return a tool call response with the original json tags in the content» | issue #825 (комментарий) | 2026-10-19 | [issue], одно сообщение |
| Объявить тулы без разбора | Не нашёл | — | 2026-10-19 | [не нашёл] |

## Раздел 5. SGLang

| Что | Поведение | Источник | Дата | Достоверность |
|---|---|---|---|---|
| Парсер | `--reasoning-parser` и `--tool-call-parser` «both default to None, not "auto"» (`arg_groups/fields/serving.py:199` и `:218`) | PR #40497 | 2026-10-19 | [issue]/[код] |
| Без парсера | Сырая разметка `<tool_call>...<arg_key>...` возвращается текстом сообщения, `finish_reason:"stop"`. Мысли тоже остаются в `content` (`"reasoning_content": null`) | PR #40497 (пример GLM-5.3) | 2026-10-19 | [issue] |
| Без парсера, `required`/named | Вызов возвращается как content: `_tool_call_parsing_active` равен False без `tool_call_parser` | issue #44474 (коммит f7ad4345) | 2026-10-19 | [issue] |
| `tool_choice:"none"` | Поддерживается («Model cannot call tools»). Рендерятся ли тулы при `none`, не нашёл | docs tool_parser / mintlify-зеркало | 2026-10-19 | [доки] + [не нашёл] |
| Кривой вызов с парсером | Не нашёл | — | 2026-10-19 | [не нашёл] |

**Вывод.** SGLang по умолчанию ведёт себя ровно так, как нужно: тулы из запроса идут в шаблон, разбора нет, пока не задан `--tool-call-parser`.

## Раздел 6. Прочие движки (кратко)

| Движок | Что нашёл | Источник | Достоверность |
|---|---|---|---|
| mlx_lm.server | До PR #1957 неразобранный вызов **молча исчезал**: `{"finish_reason":"tool_calls","message":{"content":null}}`. После фикса сырой текст уходит в content с `finish_reason:"stop"` | ml-explore/mlx-lm PR #1957 | [issue] |
| LocalAI | gRPC-бэкенд llama.cpp передаёт `tools` и `tool_choice` (строку или объект) в llama.cpp-сервер, то есть наследует его поведение | `backend/cpp/llama-cpp/grpc-server.cpp` (зеркало на HF Space) | [код], зеркало |
| TGI, TensorRT-LLM (trtllm-serve), LMDeploy, MLC LLM, koboldcpp, TabbyAPI, Jan | Не нашёл в рамках бюджета | — | [не нашёл] |

---

## Раздел 7. Облака: `tool_choice: none` и видимость тулов

| API | `none` есть? | Видит ли модель тулы при `none` | Ошибки и нюансы | Источник | Достоверность |
|---|---|---|---|---|---|
| Anthropic Messages | `{"type":"none"}` | Да: служебный tool-use промпт считается и для `none` (например, 286 токенов у Opus 5.5). «If no tools are provided, then a tool choice of none uses 0 additional system prompt tokens» | `any`/`tool` у Opus 5.5, Sonnet 5.5, Fable 5.1, Mythos 5.1 дают 400 `tool_choice: type "tool" and "any" are not supported for this model.`; при manual extended thinking допустимы только `auto`/`none` | platform.claude.com tool-use overview, define-tools; Bedrock userguide | [доки] |
| OpenAI Chat/Responses | `"none"` | По документации кеширования тулы и их порядок входят в префикс независимо от `tool_choice`. Прямой фразы «модель видит тулы при none» не нашёл | Есть `allowed_tools` (`{"mode":"auto","tools":[...]}`): ограничивает вызываемые тулы без изменения массива | OpenAI Cookbook «Prompt Caching 201» | [доки] |
| Gemini | `functionCallingConfig.mode: NONE` | «Use this to temporarily disable function calling without removing your tool definitions» | Есть ещё `VALIDATED` и `ANY` (+`allowedFunctionNames`) | ai.google.dev function-calling; Vertex/Agent Platform | [доки] |
| Bedrock Converse | **Нет** | — | **Ошибка** валидации SDK: `Unknown parameter in toolConfig.toolChoice: "none", must be one of: auto, any, tool`. Для Claude: `additionalModelRequestFields: {"tool_choice":{"type":"none"}}`. Если одновременно задан `toolConfig.toolChoice` — 400 «conflicts with toolConfig.toolChoice.auto». Если убрать `toolConfig`, а в истории есть нативные блоки: `The toolConfig field must be defined when using toolUse and toolResult content blocks`. У Llama-моделей: `This model doesn't support the toolConfig.toolChoice.any field.` При thinking: `Thinking may not be enabled when tool_choice forces tool use.` | boto3 #4687; pydantic-ai PR #10395; pydantic-ai #2802; langchain-aws #925 | [issue] |
| Kimi (Moonshot) | `auto`/`none` | Не нашёл | При `thinking: enabled` «tool_choice can only be set to "auto" or "none"... Any other value will result in an error» | platform.kimi.ai K2.6 quickstart | [доки] |
| DeepSeek | Не проверял | — | — | — | [не нашёл] |
| Mistral, Cohere v2, Groq, xAI, OpenRouter | Не проверял в этом проходе | — | — | — | [не нашёл] |

## Раздел 8. Правила, которые включаются наличием `tools`

| Провайдер | Правило | Точный текст ошибки | Источник | Достоверность |
|---|---|---|---|---|
| **DeepSeek (thinking)** | «If the request **carries the tools parameter**: the reasoning_content of all previous turns should be passed back... for requests carrying the tools parameter, the reasoning_content must be fully passed back to the API in all subsequent requests — even for turns where the model did not perform a tool call. If your code does not correctly pass back reasoning_content, the API will return a 400 error.» Без `tools` reasoning_content «will be ignored» | OpenAI-эндпоинт: `The \`reasoning_content\` in the thinking mode must be passed back to the API.` (`invalid_request_error`). Anthropic-эндпоинт: `The \`content[].thinking\` in the thinking mode must be passed back to the API.` | api-docs.deepseek.com/guides/thinking_mode; issues claude-code-router #1378, CLIProxyAPI #4890 | [доки] + [issue] |
| DeepSeek: обходы и конфликт | Oaklight/llm-rosetta #948 прогнал матрицу на deepseek-flash: история как есть дала 400, а `reasoning_content: ""` во **всех** репликах ассистента — 200. Проверенные случаи: «ends on tool result», «ends on tool result, no tools parameter», «ends on an assistant answer, tools present». Цитата: «Filling only the tool-call message, or only the trailing turn, still returns 400.» Сторонняя страница seek-chat.com («DeepSeek Thinking Mode: Live Tests», тест от July 27, 2026) 400 не воспроизвела, но там же сказано «Follow that contract even if a dated compatibility test succeeded after omitting it», а результаты «limited by nondeterministic output, one client location, small samples». Действует ли правило при `tool_choice:"none"`, не нашёл | — | Oaklight/llm-rosetta #948; seek-chat.com | [issue]/[вторично], конфликт |
| Kimi K2.6 | Doc: оставлять `reasoning_content` рекомендуется; «omitting it does not cause an error». При этом пользователи K2.5/K2.6 получают 400 `thinking is enabled but reasoning_content is missing in assistant tool call message at index N`. Ошибка говорит о репликах ассистента **с tool_calls**, поэтому текстовая история её, вероятно, не задевает (это вывод, не проверено) | см. слева | platform.kimi.ai; LiteLLM #21672, #26156, #23765 | [доки] vs [issue], конфликт |
| Kimi K2.7-code / K3 | K2.7-code: Preserved Thinking всегда включён, «you must pass back the historical reasoning_content». K3: передавать полный ассистентский ответ «as-is», «required in multi-turn conversations and tool-call loops» | — | platform.kimi.ai models-overview, use-thinking-models | [доки] |
| Anthropic | Смена `tool_choice` инвалидирует кеш сообщений | — | platform.claude.com implement-tool-use | [доки] |
| Qwen DashScope, GLM/Zhipu, MiniMax, xAI, Mistral magistral, OpenAI Responses reasoning items | Не нашёл | — | — | [не нашёл] |

## Раздел 9. Принимают ли облака `assistant` с текстовым вызовом при объявленных `tools`

| Что | Находка | Источник | Достоверность |
|---|---|---|---|
| Валидаторы, отвергающие текстовый вызов в `assistant.content` | У OpenAI, Anthropic, Gemini, Bedrock не нашёл. Bedrock ругается только на **нативные** блоки `toolUse`/`toolResult` без `toolConfig`; к текстовой истории это не относится | pydantic-ai PR #10395 | [не нашёл] / [issue] |
| DeepSeek thinking | Текстовая история при `tools` формально подпадает под требование `reasoning_content` во **всех** прошлых репликах ассистента (см. раздел 8) | api-docs.deepseek.com | [доки] |
| LM Studio (локально) | Сообщение, что `<tool_call>`-теги в content истории вызывают исключение | issue #825 | [issue] |
| Поведение модели при смешении форматов | Прямых замеров не нашёл. Косвенно: GLM 5.2 и Kimi K3 через провайдера Synthetic иногда пишут вызов сырым синтаксисом (OpenHands SDK #4540) | OpenHands SDK #4540 | [issue] |

## Раздел 10. Цена объявления тулов

**Anthropic** [доки] (platform.claude.com, tool-use overview). Размер служебного tool-use системного промпта для `auto`/`none` (без учёта самих определений):

| Модель | auto, none |
|---|---|
| Claude Opus 5.5 | 286 |
| Claude Sonnet 5.5 | 286 |
| Claude Opus 5 | 286 |
| Claude Opus 4.8 | 290 |
| Claude Opus 4.7 | 675 |
| Claude Opus 4.6 | 497 |
| Claude Opus 4.5 | 496 |
| Claude Opus 4.1 / Opus 4 | 313 |
| Claude Sonnet 5 | 354 |
| Claude Sonnet 4.6 | 497 |
| Claude Sonnet 4.5 | 496 |
| Claude Sonnet 4 | 313 |
| Claude Haiku 4.5 | 496 |
| Claude Haiku 3.5 | 264 |

Значения для `any`/`tool` в полученных выдержках не отображены: [не нашёл].

**Префикс-кеш:**
- **OpenAI** [доки]:
  - «Tool definitions, tool ordering, and structured output schemas contribute to the prompt prefix». Тулы «get injected before developer instructions which means that changing them would invalidate the cache».
  - По Cookbook «Prompt Caching 201», кеш «works automatically for prompts containing 1024 tokens or more, with cache hits occurring in increments of 128 tokens».
  - `allowed_tools` позволяет «restrict the tools the model can call on a request without changing the tools array and busting the cache».
  - Независимый эксперимент (17 вызовов) [вторично]: добавление, удаление, переупорядочивание или переформулировка одного тула каждый раз обнуляли кеш.
- **Anthropic** [доки/issue]: порядок рендера tools → system → messages, кеш по точному совпадению префикса. Смена `tool_choice` инвалидирует блоки сообщений.
- **Gemini, Bedrock**: способ подсчёта токенов объявлений и влияние смены `tools` на кеш не нашёл.
- **Локальные движки**: у llama.cpp `cache_prompt` (по умолчанию `true`) переиспользует общий префикс. Тулы рендерятся шаблоном в начало промпта, поэтому их смена ломает префикс. Это вывод из механики, а не документированный факт.

## Раздел 11. JSON Schema и имена тулов

| API | Имя тула | Схема | Точные ошибки | Источник | Достоверность |
|---|---|---|---|---|---|
| OpenAI | `^[a-zA-Z0-9_-]{1,64}$` | Strict: корень обязательно `object` и не `anyOf`; все поля в `required`; `additionalProperties:false`; до 5000 свойств, 10 уровней вложенности, 120,000 символов, 1000 enum; рекурсия через `$ref` поддерживается | `'Emily Brown' does not match '^[a-zA-Z0-9_-]{1,64}$'` (старый формат); `Invalid 'tools[2].function.name': string does not match pattern. Expected a string that matches the pattern '^[a-zA-Z0-9_-]+$'`; Responses: `` `name` must be at most 64 characters, got 68 `` | developers.openai.com structured-outputs; NeMo-Agent-Toolkit #1129; my-claude-code PR #121; community.openai.com | [доки] + [issue] |
| Anthropic | `^[a-zA-Z0-9_-]{1,128}$` (platform.claude.com «Define tools»: «name: The name of the tool. Must match the regex ^[a-zA-Z0-9_-]{1,128}$.»). До этого было 64: diff в doc-мониторе chenboyuan.com от 2026-09-09 (файл agents-and-tools/tool-use/implement-tool-use.md) показывает замену `{1,64}` на `{1,128}` | Ключи свойств: `^[a-zA-Z0-9_.-]{1,64}$`. Strict требует `additionalProperties:false`, не поддерживает `minimum`/`maximum`/`minLength`/`pattern`; опубликованы лимиты: 20 strict-тулов, 24 optional, 16 union-параметров | `tools.X.custom.name: String should match pattern '^[a-zA-Z0-9_-]{1,128}$'`; `tools.0.custom.input_schema.properties: Property keys should match pattern '^[a-zA-Z0-9_.-]{1,64}'` | platform.claude.com define-tools; diff-монитор chenboyuan.com; CLIProxyAPI #5000; composio #2330; developersdigest | [доки] + [issue] + [вторично] |
| Gemini | Начинается с буквы или `_`, допустимы `a-zA-Z0-9_.:-`, длина до 128 | Подмножество OpenAPI. Vertex/Agent Platform: «type, nullable, required, format, description, properties, items, enum, anyOf, $ref, and $defs. Remaining attributes are not supported». Firebase: не поддерживаются `default`, `optional`, `maximum`, `oneOf` | `Invalid function name. Must start with a letter or an underscore. Must be a-z, A-Z, 0-9, or contain underscores (_), dots (.), colons (:), or dashes (-), with a maximum length of 128.` (`INVALID_ARGUMENT`) | ai-dial-quickapps-backend #535; docs.cloud.google.com; firebase.google.com | [issue] + [доки] (между страницами Google расходятся списки атрибутов) |
| Bedrock, Mistral, Cohere, DeepSeek, Groq, xAI | Не нашёл | — | — | — | [не нашёл] |

## Раздел 12. Тулы в `tools` против текста в system

| Что | Данные | Источник | Достоверность |
|---|---|---|---|
| OpenHands PR #4711 | Конвертер переводит function-calling-запрос в текстовый для моделей без FC. По их оценке «Llama 3.1 70B & Gemini-002-pro barely worked in function calling mode, but works much better with non-function calling». Список FC-моделей ведётся в `llm.py` | github OpenHands PR #4711 (Nov 2024) | [issue] |
| OpenHands SDK | `NonNativeToolCallingMixin`: тулы превращаются в текстовые инструкции, вызовы разбираются regex'ом. Пути: `openhands-sdk/openhands/sdk/llm/mixins/non_native_fc.py`, `.../mixins/fn_call_converter.py` | arXiv 2511.03690; OpenHands #11378 | [доки]/[код] |
| Замер на BFCL | У Llama-3.1-8B-Instruct и Llama-3.2-3B-Instruct prompt-режим дал более высокую точность, чем нативный FC. У GPT-5 nano prompt-режим лучше на простых задачах, нативный FC — на multi-turn | arXiv 2605.07731 | [доки] (препринт) |
| Cline, Roo Code, Aider, Continue, Goose toolshim: пути к файлам | Не нашёл в рамках бюджета | — | [не нашёл] |

## Раздел 13. Маркеры вызовов и рассуждений в open-weight моделях

Источники: в основном отрендеренный исходник парсеров на docs.vllm.ai, HF-карточки и шаблоны. Часть закрывающих тегов восстановлена по регуляркам парсеров, потому что страницы docs вырезают HTML-подобные теги.

| Семейство | Вызов (начало … конец) | Внутри | Рассуждения | Источник | Достоверность |
|---|---|---|---|---|---|
| Qwen3 / Qwen3-Coder (XML) | `<tool_call>` `<function=NAME>` `<parameter=KEY>`V`</parameter>` `</function>` `</tool_call>` | XML-подобный формат, значения приводятся к типам по схеме | `<think>`…`</think>`; `<tool_call>` неявно закрывает рассуждения; переключается через `enable_thinking` | vLLM `vllm/parser/qwen3.py`, `vllm/tool_parsers/qwen3coder_tool_parser.py`, `qwen3xml_tool_parser.py`; HF `Qwen3-Coder-480B-A35B-Instruct/qwen3coder_tool_parser.py` | [код] |
| Qwen2.5 / Hermes 2 Pro / Hermes 3 | `<tool_call>` … `</tool_call>` | JSON `{"name","arguments"}` | QwQ: `<think>` | `vllm/tool_parsers/hermes_tool_parser.py` | [код] |
| Llama 3.1/3.3 (JSON) | `<|python_tag|>` без закрывающего тега, конец по `<|eom_id|>`/`<|eot_id|>` | JSON `{"name","parameters"}` (vLLM принимает и голый `{`) | — | `vllm/tool_parsers/llama_tool_parser.py` | [код] |
| Llama 3.2 / 4 (pythonic) | `[f(a=1), g(...)]`; у Llama 4 иногда в `<|python_start|>`…`<|python_end|>` | список вызовов Python | — | `pythonic_tool_parser.py`, `llama4_pythonic_tool_parser.py`; в токенизаторе Llama 4 нет `<|python_tag|>` (vLLM #46863) | [код]/[issue] |
| Mistral pre-v11 | `[TOOL_CALLS]` + JSON-массив, без конца | JSON | — | `vllm/tool_parsers/mistral_tool_parser.py` | [код] |
| Mistral v11+ / Devstral / Magistral / Ministral 3 | `[TOOL_CALLS]NAME[ARGS]{json}` на каждый вызов, без терминатора; бывает и `[TOOL_CALLS]NAME{json}` | имя + JSON | `[THINK]`…`[/THINK]` (special-токены в v13+, текст в v11) | `vllm/parser/mistral.py`, `vllm/reasoning/mistral_reasoning_parser.py`; HF Magistral-Small-2509 | [код]/[доки] |
| Gemma 4 | `<|tool_call>call:NAME{key:<|"|>str<|"|>,num:42}<tool_call|>` (теги асимметричны) | свой не-JSON формат | `<|channel>thought` … `<channel|>` | `vllm/tool_parsers/gemma4_tool_parser.py`, `vllm/parser/gemma4.py`; варианты в PR #53444, #54778 | [код] |
| FunctionGemma (270M) | `<start_function_call>call:NAME{k:<escape>v<escape>}<end_function_call>` | key:value | — | `functiongemma_tool_parser.py`; docs vLLM | [код]/[доки] |
| Gemma 3 | Нативных токенов нет (обычно pythonic или ```` ```tool_code ````) | — | — | — | [не нашёл] |
| gpt-oss (harmony) | `<|start|>assistant<|channel|>commentary to=functions.NAME <|constrain|>json<|message|>{json}<|call|>`; `to=` может стоять до `<|channel|>` | JSON | `<|channel|>analysis<|message|>…<|end|>`; ответ: `<|channel|>final<|message|>…<|return|>` | OpenAI cookbook `articles/openai-harmony.md`; github.com/openai/harmony | [доки] |
| GLM-4.5 / 4.6 | `<tool_call>NAME\n<arg_key>K</arg_key>\n<arg_value>V</arg_value>…</tool_call>` (после имени перевод строки) | XML key/value | `<think>`…`</think>` | `vllm/tool_parsers/glm4_moe_tool_parser.py` | [код] |
| GLM-4.7 / 5.x | `<tool_call>NAME<arg_key>K</arg_key><arg_value>V</arg_value></tool_call>` | то же, без обязательного `\n` | `<think>` | `vllm/parser/glm47_moe.py`, `glm47_moe_tool_parser.py`; SGLang `glm47_moe_detector.py` | [код] |
| DeepSeek V3 / R1-0528 | `<｜tool▁calls▁begin｜><｜tool▁call▁begin｜>function<｜tool▁sep｜>NAME\n```json\n{args}\n```<｜tool▁call▁end｜><｜tool▁calls▁end｜>` | JSON в fence | R1: `<think>` | `deepseekv3_tool_parser.py`; SGLang `deepseekv3_detector.py` | [код] |
| DeepSeek V3.1 / V3.2-Exp | `<｜tool▁calls▁begin｜><｜tool▁call▁begin｜>NAME<｜tool▁sep｜>{args}<｜tool▁call▁end｜><｜tool▁calls▁end｜>` | JSON без fence | `<think>` | `deepseekv31_tool_parser.py`; vLLM #48020 | [код]/[issue] (порядок NAME/sep не сверен дословно) |
| Kimi K2 / K2-Thinking / K2.5 | `<|tool_calls_section_begin|><|tool_call_begin|>functions.NAME:IDX<|tool_call_argument_begin|>{json}<|tool_call_end|>…<|tool_calls_section_end|>` (встречается и `<|tool_call_section_begin|>`) | JSON; ID вида `functions.name:idx` со сквозным счётчиком | `<think>`…`</think>` | `kimi_k2_tool_parser.py`, `kimi_k2_reasoning_parser.py`; HF `Kimi-K2-Thinking/docs/tool_call_guidance.md` | [код]/[доки] |
| MiniMax M2 / M2.1 / M2.5 / M2.7 | `<minimax:tool_call><invoke name="NAME"><parameter name="K">V</parameter></invoke></minimax:tool_call>` | XML, типизация по схеме | `<think>`…`</think>` (парсер `minimax_m2_append_think` оставляет его в content) | `vllm/parser/minimax_m2.py`; SGLang `function_call/minimax_m2.py`; HF `MiniMax-M2/docs/tool_calling_guide.md` | [код]/[доки] |
| Granite 3.0 / 3.1+ | `<|tool_call|>` (3.0) или строка `<tool_call>` (3.1+) + JSON-массив | JSON | — | `granite_tool_parser.py` | [код] |
| Phi-4-mini | `functools[` … `]` | JSON-массив | — | `phi4mini_tool_parser.py`; конфликт: в vLLM #14682 шаблон с `<|tool_calls|>`…`<|/tool_calls|>` | [код] + конфликт |
| Command A / R7B | `<|START_ACTION|>[{"tool_name":…,"parameters":{…}}]<|END_ACTION|>` | JSON-список | `<|START_THINKING|>`…`<|END_THINKING|>`; ответ: `<|START_RESPONSE|>`…`<|END_RESPONSE|>` | Ollama `command-a/template`, `command-r7b` GGUF; HF `command-a-plus-05-2026-fp8` | [доки] (поле `tool_call_id` не подтверждено) |

---

## Сводная таблица: локальные движки

| Движок | Парсер включается чем | `tools` рендерятся при `tool_choice:none` | Как получить сырой вывод с объявленными тулами | Кривой вызов | Рассуждения сырым текстом |
|---|---|---|---|---|---|
| llama.cpp | `--jinja` (по умолчанию вкл.) + `tools` в запросе + `tool_choice != none` | не подтверждено (проверять `/apply-template`) | `--skip-chat-parsing` (серверный флаг) или `tool_choice:"none"` (парсер тулов не строится) | **Ошибка**: HTTP 500 `Failed to parse input at pos N`, в стриме — событием `data: {"error":...}` | `reasoning_format:"none"` (запрос) / `--reasoning-format none` |
| vLLM | `--enable-auto-tool-choice --tool-call-parser X` | **да**, по умолчанию (флаг исключения выключен) | не задавать парсер-флаги, слать `tool_choice:"none"` | зависит от парсера: hermes возвращает текст в content; mistral pre-v11 валит запрос или **молча** теряет в стриме; `hf` в стриме роняет вызов | не задавать `--reasoning-parser` |
| SGLang | `--tool-call-parser X` (по умолчанию `None`) | не нашёл | просто не задавать `--tool-call-parser` | с парсером не нашёл | не задавать `--reasoning-parser` (по умолчанию `None`) |
| Ollama | любой `tools` в запросе | не нашёл | штатно никак; `/api/generate` + `raw:true` с самостоятельно отрендеренным шаблоном | **Молча**: `content:""`, без `tool_calls`, `stop` (#17274) | `think` + поле `message.thinking` (отдельное поле, не сырьё) |
| LM Studio | любой `tools` в запросе | не нашёл | не нашёл | по докам уходит в content; на практике бывает «will be omitted» (**молча**) | не нашёл |

## Сводная таблица: облака

| API | `tool_choice:none` / видит ли тулы | Правила, включаемые `tools` | Assistant с текстом вызова | Токены объявления | Имя / схема |
|---|---|---|---|---|---|
| OpenAI | есть; тулы остаются в префиксе | не нашёл | ошибок не нашёл | считаются в префиксе; кеш от 1024 токенов, шаг попаданий 128 токенов | `^[a-zA-Z0-9_-]{1,64}$`; strict: корень `object`, 5000 свойств / 10 уровней / 120,000 символов / 1000 enum |
| Anthropic | есть; видит (служебный промпт) | смена `tool_choice` бьёт кеш сообщений | ошибок не нашёл | 286 (Opus/Sonnet 5.5), 497 (Sonnet 4.6), 675 (Opus 4.7) и т.д. | `^[a-zA-Z0-9_-]{1,128}$`; ключи `^[a-zA-Z0-9_.-]{1,64}$` |
| Gemini | `NONE`, тулы сохраняются | не нашёл | не нашёл | не нашёл | первая буква или `_`, `a-zA-Z0-9_.:-`, ≤128; OpenAPI-подмножество (`anyOf`, `$ref`, `$defs` есть в Vertex) |
| Bedrock Converse | **нет** (ошибка валидации); для Claude — через `additionalModelRequestFields` | `toolUse`/`toolResult` без `toolConfig` дают ошибку | текстовую историю не задевает | не нашёл | не нашёл |
| DeepSeek | не проверял | **`reasoning_content` во всех прошлых репликах ассистента при thinking + `tools`**, иначе 400 | под правило попадает | не нашёл | не нашёл |
| Kimi | `auto`/`none` при thinking | K2.7-code/K3: возвращать `reasoning_content`; K2.5/2.6: 400 для реплик с tool_calls (issue) | вероятно, проходит (вывод) | не нашёл | не нашёл |
| Mistral, Cohere v2, Groq, xAI, OpenRouter, DashScope, Zhipu, MiniMax | не нашёл | не нашёл | не нашёл | не нашёл | не нашёл |

## Чего не удалось найти

- Рендерятся ли `tools` в шаблон при `tool_choice:"none"` у llama.cpp, SGLang, Ollama, LM Studio.
- Текущий статус параметра запроса `parse_tool_calls` в llama.cpp: он есть в старых редакциях README и отсутствует в README 0.7.0.
- Отключает ли `--skip-chat-parsing` ленивую грамматику тулов в llama.cpp.
- Действует ли правило DeepSeek про `reasoning_content` при `tool_choice:"none"`. Расхождение между документацией и сторонним тестом от July 27, 2026 не разрешено.
- `tool_choice:none` и правила истории у Mistral, Cohere v2, Groq, xAI, OpenRouter, DashScope, Zhipu, MiniMax; reasoning items OpenAI Responses.
- Токены служебного промпта Anthropic для `any`/`tool` у моделей 4.x–5.x; учёт токенов объявлений у OpenAI и Gemini; влияние `tools` на кеш у Gemini и Bedrock.
- Ограничения схем и имён у Bedrock, Mistral, Cohere, DeepSeek, Groq, xAI.
- Пути к файлам текстовых объявлений тулов у Cline, Roo Code, Aider, Continue, Goose toolshim.
- Поведение TGI, TensorRT-LLM, LMDeploy, MLC LLM, koboldcpp, TabbyAPI, Jan.
- Маркеры Gemma 3 (нативных нет), рассуждения Granite 3.2 и поле `tool_call_id` у Command A.

## Источники

fossies.org llama.cpp tools/server/README.md; docs.vllm.ai stable/latest/v0.7.0 tool_calling; lmstudio-bug-tracker #942, #825, #1592; ollama #17274, #7014, #18676, #15539, #18681, #18563; llama.cpp #23838, #20260, #21158, #21098; docs.vllm.ai cli/serve; sglang PR #40497, issue #44474; lmstudio.ai openai-compat/tools; platform.claude.com tool-use overview, define-tools, implement-tool-use; ai.google.dev function-calling; boto3 #4687; pydantic-ai PR #10395, #2802; langchain-aws #925; api-docs.deepseek.com thinking_mode; community.n8n.io (DeepSeek 400); LiteLLM #21672, #26156, #23765; platform.kimi.ai K2.6 quickstart, models-overview, use-thinking-models; HF echodict/llama.cpp chat-auto-parser-generator.cpp; cnb.cool/aigc/llama.cpp README; alexwhz-sjtu/llama.cpp README; QwenPaw #3560; vllm PR #17177; vllm #45167, #31871, #59222, #42021, #61632; github.com/ollama/ollama docs/api.md; pkg.go.dev ollama api; docs.ollama.com thinking; sglang mintlify tool-calling; mlx-lm PR #1957; HF Zyan11 LocalAI grpc-server.cpp; docs.aws.amazon.com bedrock claude tool-use; CLIProxyAPI #4890, #5000; claude-code-router #1378; OpenHands SDK #4540; effloow.com tool-list-change cache proof; copse-dev/agent-pane #1286; portkey error-library 10049; ai-dial-quickapps-backend #535; developers.openai.com structured-outputs; developersdigest structured outputs 2026; community.openai.com 709823; NeMo-Agent-Toolkit #1129; my-claude-code PR #121; composio #2330; hidekazu-konishi tool-use schema validator; OpenHands PR #4711, #11378; arXiv 2511.03690; arXiv 2605.07731; docs.vllm.ai parser qwen3, kimi_k2_reasoning_parser, llama_tool_parser, llama4_pythonic_tool_parser, mistral_tool_parser, parser/mistral, gemma4_tool_parser, parser/gemma4, functiongemma_tool_parser, glm4_moe_tool_parser, parser/glm47_moe, deepseekv3_tool_parser; vllm #7912, #46863; vllm PR #53444, #54778, #49249; vllm-mlx mistral_tool_parser; HF Magistral-Small-2509; openai-cookbook openai-harmony.md; imoz.jp harmony; gist Luodian. (Список источников в выдаче мог быть усечён.)
