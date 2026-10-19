<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# research_inference_wire_formats.md — ресёрч 1

> Ресёрч 1 из трёх. Тема: форматы протоколов LLM-инференса, результаты инструментов без нативного вызова, потоки, reasoning, ограничения поставщиков.
> Задание — `TZ_phase2_02a_inference_research.md`; срез на 2026-10-19.
> Текст отчёта приведён без изменений. Переоценка в свете вердикта «лента и мир провайдеров» — в `00_ZAPISKA_kommentarij.md`, §3.
> ⚠ Отчёт писался в исходной посылке «нативный tool-calling не используется вовсе»; вердикт эту посылку отменил.

Главный ответ на §2.3: ни один крупный нативный протокол не принимает результат инструмента в «родной» роли или блоке без предшествующего нативного вызова. Это касается OpenAI Chat, OpenAI Responses, Anthropic Messages, Bedrock Converse и Gemini 3+.

Синтетический вызов задним числом технически принимается, но у каждого поставщика с обязательными условиями:
- объявить `tools`/`toolConfig`;
- у Mistral — id ровно из 9 символов `[a-zA-Z0-9]`;
- у Gemini 3 — заглушка `thoughtSignature`.

Поэтому самый переносимый вариант — отдавать результат сообщением роли `user` с текстовым префиксом. Так же поступают агентные системы с текстовыми вызовами (Cline/Roo Code, OpenHands, Continue). Так же «уплощают» историю библиотеки при отсутствии инструментов (langchain-aws, Roo Code для Bedrock).

Дата проверки всех фактов ниже, если не указано иное: **2026-10-19**. Пометки достоверности:
- **[доки]** — проверено по официальной документации;
- **[исходники]** — из исходников клиента (путь указан);
- **[issue]** — по сообщениям в issue/PR (ссылка указана);
- **[реконструкция по докам]** — пример собран по документации, живой запрос не делался;
- **[общие знания, не перепроверено]** — известно из предыдущих версий документации, в этой сессии первоисточник открыть не удалось;
- **[не нашёл]**.

## TL;DR

**Результат инструмента без нативного вызова отвергается ошибкой 400 везде, где есть строгая валидация.** Единственный повсеместно принимаемый вариант — `user` с текстовым префиксом.

| Семейство | Текст ошибки |
|---|---|
| OpenAI Chat | `messages with role 'tool' must be a response to a preceeding message with 'tool_calls'` |
| OpenAI Responses | `No tool call found for function call output with call_id …` |
| Anthropic | `unexpected tool_use_id found in tool_result blocks … Each tool_result block must have a corresponding tool_use block in the previous message` |
| Bedrock Converse | `The toolConfig field must be defined when using toolUse and toolResult content blocks` |
| Gemini 3 | `Function call … is missing a thought_signature` |

**Синтетика задним числом возможна, но хрупка.** Требует:
- объявленных `tools`;
- валидного формата id: у Mistral ровно 9 символов a-zA-Z0-9, иначе 400 с `code":"3280"`;
- у Gemini 3 — заглушку `skip_thought_signature_validator`, которую Google сам называет «strongly discouraged»; Vertex принимает только этот вариант;
- у DeepSeek в режиме thinking — ещё и `reasoning_content` во всех ходах ассистента при наличии `tools`. Документация DeepSeek, Thinking Mode: «for requests carrying the tools parameter, the reasoning_content must be fully passed back to the API in all subsequent requests — even for turns where the model did not perform a tool call».

**Продолжение оборванного ответа через префикс ассистента у Anthropic больше не универсально.** Начиная с Claude 4.6 (Opus 4.6 — 2026-02-05, Sonnet 4.6 — 2026-02-17), Mythos Preview, Fable 5 / Mythos 5 последний ход ассистента даёт 400: `This model does not support assistant message prefill. The conversation must end with a user message.` У старших моделей и у локальных серверов (llama.cpp и др.) префикс работает.

## Key Findings

1. **Модель данных.** Для модуля с текстовыми вызовами правильно: «результат инструмента = сообщение `user` с префиксом». Нативные `tool`/`tool_result` — только как опциональная оптимизация с отдельной валидацией по поставщику. Это следует из ошибок §2.3 и из практики: так делают Cline/Roo Code (в пользовательском ходе), OpenHands (конвертер `fn_call_converter.py`), Continue («System Message Tools»).
2. **Prefill у Anthropic 4.6+.** Его удаление ломает сценарий «продолжи оборванный ответ». Для этих моделей продолжение нужно делать через `user`-сообщение с инструкцией и вставкой уже полученного текста, а не через последний ход ассистента. Ассистентские сообщения *в середине* истории не затронуты (по докам «adding assistant messages elsewhere in the conversation is not affected»), так что текстовые вызовы в истории допустимы.
3. **Что сохранять в истории между ходами:**
   - `thoughtSignature` у Gemini 3/4 — обязательно на `functionCall`; на текстовых частях — рекомендовано;
   - `reasoning_content` у DeepSeek в режиме thinking с `tools` — обязательно во всех ходах;
   - блоки `thinking` с `signature` / `redacted_thinking` у Anthropic.

   Поскольку нативные вызовы мы не используем, жёсткие требования Gemini/Anthropic к подписям у нас почти не срабатывают. Требование DeepSeek срабатывает, только если мы передаём `tools`.
4. **Признаки устаревания:**
   - Gemini `generateContent` помечен на ai.google.dev как «Legacy», новый — Interactions API;
   - Azure OpenAI получил путь `/openai/v1/` без обязательного `api-version`; deployment-имя передаётся в поле `model`.

## Details

### §2.1 Поток ответа

#### OpenAI Chat Completions (эталон для `OPENAI_CHAT`)

| Что | Где на проводе | Пример | Источник | Достоверность / дата |
|---|---|---|---|---|
| Транспорт | SSE, строки `data: {json}\n\n`, конец — `data: [DONE]` | см. ниже | developers.openai.com, «Create chat completion» | [доки] 2026-10-19 |
| Дельта текста | `choices[0].delta.content` | `{"delta":{"content":"Hello"}}` | там же | [доки] |
| Причина финала | `choices[0].finish_reason`: `stop`, `length`, `tool_calls`, `content_filter`, `function_call` (устар.) | `"finish_reason":"stop"` | там же | [доки] для `stop`; полный перечень — [общие знания, не перепроверено] |
| Usage | Только при `stream_options: {"include_usage": true}`: дополнительный чанк перед `[DONE]`, `choices: []`; в остальных чанках `"usage": null` | см. ниже | developers.openai.com; help.openai.com/articles/10478918 | [доки] |
| Обрыв потока | «If the stream is interrupted, you may not receive the final usage chunk» | — | там же | [доки] |
| Reasoning | В Chat Completions текст рассуждений моделей OpenAI не отдаётся; есть `usage.completion_tokens_details.reasoning_tokens` | — | — | [общие знания, не перепроверено] |

Пример потока — реконструкция по докам. Заголовки ответа — [общие знания, не перепроверено]: `content-type: text/event-stream; charset=utf-8`, `x-request-id`, `openai-processing-ms`, `x-ratelimit-*`.

```
HTTP/1.1 200 OK
content-type: text/event-stream; charset=utf-8

data: {"id":"chatcmpl-123","object":"chat.completion.chunk","created":1694268190,"model":"gpt-6-astra","system_fingerprint":"fp_44709d6fcb","choices":[{"index":0,"delta":{"role":"assistant","content":""},"logprobs":null,"finish_reason":null}],"usage":null}

data: {"id":"chatcmpl-123","object":"chat.completion.chunk","created":1694268190,"model":"gpt-6-astra","system_fingerprint":"fp_44709d6fcb","choices":[{"index":0,"delta":{"content":"Hello"},"logprobs":null,"finish_reason":null}],"usage":null}

data: {"id":"chatcmpl-123","object":"chat.completion.chunk","created":1694268190,"model":"gpt-6-astra","system_fingerprint":"fp_44709d6fcb","choices":[{"index":0,"delta":{},"logprobs":null,"finish_reason":"stop"}],"usage":null}

data: {"id":"chatcmpl-123","object":"chat.completion.chunk","created":1694268190,"model":"gpt-6-astra","system_fingerprint":"fp_44709d6fcb","choices":[],"usage":{"prompt_tokens":13,"completion_tokens":7,"total_tokens":20}}

data: [DONE]

```

Строки-комментарии SSE (`: …`) справочник OpenAI использует как пропуск («: Intermediate chat completion chunks omitted.»). Парсер обязан пропускать строки, начинающиеся с `:` [доки].

Однократный ответ (`stream:false`) — объект `chat.completion` с `choices[].message.content` и `usage` [общие знания, не перепроверено].

#### OpenAI Responses

| Что | Где | Достоверность |
|---|---|---|
| Транспорт | SSE с `event: <type>` + `data:`; события `response.created`, `response.output_text.delta` (поле `delta`), `response.completed` (в нём `response.usage`), `response.failed`, `error` | [общие знания, не перепроверено] |
| Reasoning | Элементы `type:"reasoning"` в `output`; для stateless — `include:["reasoning.encrypted_content"]` | [общие знания, не перепроверено] |
| Финал | `response.status`: `completed` / `incomplete` (`incomplete_details.reason`: `max_output_tokens` / `content_filter`) | [общие знания, не перепроверено] |
| Ошибка без вызова | 400, `{"error":{"message":"No tool call found for function call output with call_id call_….","type":"invalid_request_error","param":"input","code":null}}` | [issue] TMS Support 2026-02-12; mastra #10937; Microsoft Q&A 5756407 |

#### Anthropic Messages

| Что | Где на проводе | Источник | Достоверность |
|---|---|---|---|
| Транспорт | SSE: `event: <type>\ndata: {json}\n\n`; конец — `message_stop` | docs.anthropic.com/en/api/streaming | [доки] |
| Порядок | `message_start` → (`content_block_start` → `content_block_delta`* → `content_block_stop`)* → `message_delta` → `message_stop` | там же | [доки] |
| Дельта текста | `content_block_delta.delta` типа `text_delta` → `.text` | там же | [доки] |
| Thinking | блок `thinking`, дельты `thinking_delta`, затем `signature_delta` | там же | [доки] для наличия «Streaming request with thinking»; имена дельт — [общие знания, не перепроверено] |
| Причина финала | `message_delta.delta.stop_reason`: `end_turn`, `max_tokens`, `stop_sequence`, `tool_use`, `pause_turn`, `refusal`, `model_context_window_exceeded` | Claude Platform Docs, «Stop reasons and fallback»: ровно 7 значений, в т. ч. «pause_turn — A server-tool loop reached its iteration limit», «refusal — Claude declined to respond», «model_context_window_exceeded — The response filled the model's context window» | [доки] |
| Usage | `message_start.message.usage` (input) и `message_delta.usage`; «The token counts shown in the usage field of the message_delta event are cumulative» | там же | [доки] |
| Keep-alive | `event: ping` / `data: {"type": "ping"}` — «can appear anywhere» | там же | [доки] |
| Ошибки в потоке | `event: error` / `data: {"type":"error","error":{"type":"overloaded_error",…}}` | — | [общие знания, не перепроверено] |
| Версия | заголовок `anthropic-version: 2023-06-01`, ключ `x-api-key` | — | [общие знания, не перепроверено] |

Пример — по документации Anthropic, модель как в доке. Строки `content_block_start`/`stop`, data-строка `message_stop` и первая дельта — реконструкция по докам; остальное — дословно.

```
event: message_start
data: {"type": "message_start", "message": {"id": "msg_1nZdL29xx5MUA1yADyHTEsnR8uuvGzszyY", "type": "message", "role": "assistant", "content": [], "model": "claude-opus-5-5", "stop_reason": null, "stop_sequence": null, "usage": {"input_tokens": 25, "output_tokens": 1}}}

event: content_block_start
data: {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}

event: ping
data: {"type": "ping"}

event: content_block_delta
data: {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hello"}}

event: content_block_delta
data: {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "!"}}

event: content_block_stop
data: {"type": "content_block_stop", "index": 0}

event: message_delta
data: {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence":null}, "usage": {"output_tokens": 15}}

event: message_stop
data: {"type": "message_stop"}
```

#### Google Gemini (`generateContent` / `streamGenerateContent`)

| Что | Где | Достоверность |
|---|---|---|
| Статус API | на ai.google.dev раздел помечен «Gemini Generate Content API (Legacy)»; параллельно — «Interactions API» и «Interactions breaking changes (May 2026)» | [доки] 2026-10-19 |
| Транспорт | `POST /v1beta/models/{model}:streamGenerateContent?alt=sse` → SSE `data: {GenerateContentResponse}`; без `alt=sse` — JSON-массив, приходящий частями | [общие знания, не перепроверено] |
| Дельта | `candidates[0].content.parts[].text`; мысли — части с `"thought": true` (при `thinkingConfig.includeThoughts`) | [общие знания, не перепроверено]; наличие `thought: true` подтверждено форумом discuss.ai.google.dev |
| Подписи | `thoughtSignature` в частях; у Gemini 3/4 «you must pass back thought signatures during function calling, otherwise you will get a validation error (4xx status code)» | [доки] thought-signatures |
| Финал | `candidates[0].finishReason`: `STOP`, `MAX_TOKENS`, `SAFETY`, `RECITATION`, … | [общие знания, не перепроверено] |
| Usage | `usageMetadata` (`promptTokenCount`, `candidatesTokenCount`, `thoughtsTokenCount`, `cachedContentTokenCount`), обычно в каждом чанке, кумулятивно | `thoughtsTokenCount` подтверждён форумом; остальное — [общие знания, не перепроверено] |
| Конец | закрытие соединения; маркера `[DONE]` нет | [общие знания, не перепроверено] |
| OpenAI-совместимый слой | `tool_calls[].extra_content.google.thought_signature`; `id` вида `function-call-5873527561210830497`; `usage` присутствует в чанке | [issue] discuss.ai.google.dev «OpenAI API compatibility broken due to thought_signature» |

#### AWS Bedrock (`ConverseStream`, `InvokeModelWithResponseStream`)

| Что | Где | Источник | Достоверность |
|---|---|---|---|
| Транспорт | бинарный `application/vnd.amazon.eventstream` | Smithy «Amazon Event Stream Specification» | [доки] |
| Кадр | 4 Б total length (big-endian, включая себя и хвостовой CRC) + 4 Б headers length + 4 Б prelude CRC32 (по первым 8 байтам) + заголовки + payload + 4 Б message CRC32 (по всему, кроме себя); накладные расходы 16 Б; CRC32 = «GZIP CRC32» | AWS Transcribe «Event stream encoding»; Smithy | [доки] |
| Заголовок | 1 Б длина имени, имя UTF-8, 1 Б тип (7 = string: далее 2 Б длина + байты); прочие типы: 5 long, 6 bytes, 8 timestamp, 9 uuid; заголовки ≤ 131072 Б | Smithy | [доки] |
| События Converse | `messageStart` → (`contentBlockStart`) → `contentBlockDelta` (`delta.text`, `delta.reasoningContent`, `delta.toolUse.input`) → `contentBlockStop` → `messageStop` (`stopReason`) → `metadata` (`usage`, `metrics`) | API_runtime_ConverseStreamOutput; AWS Nova guide | [доки] |
| stopReason | `end_turn`, `tool_use`, `max_tokens`, `stop_sequence`, `guardrail_intervened`, `content_filtered`, `malformed_model_output`, `malformed_tool_use`, `model_context_window_exceeded` | AWS Bedrock API Reference, MessageStopEvent (Valid Values) | [доки] |
| Ошибки посреди потока | события-исключения: `internalServerException` (500), `modelStreamErrorException` (424), `serviceUnavailableException`, `throttlingException`, `validationException` | API_runtime_ConverseStreamOutput | [доки] |
| Важный нюанс | usage приходит **после** `messageStop`, так что обрыв между ними = неполный поток | PR hexuria/open-ai-gateway #130 | [issue] |

Разбор реального кадра — тестовый вектор из README emblica/aws-event-stream-parser-rs. В нём заголовок `content-type` без двоеточия; Bedrock использует `:event-type`, `:content-type`, `:message-type`.

```
00 00 00 3d   total length = 61
00 00 00 20   headers length = 32
07 fd 83 96   prelude CRC32
0c            длина имени = 12
63 6f 6e 74 65 6e 74 2d 74 79 70 65   "content-type"
07            тип = string
00 10         длина значения = 16
61 70 70 6c 69 63 61 74 69 6f 6e 2f 6a 73 6f 6e   "application/json"
7b 27 66 6f 6f 27 3a 27 62 61 72 27 7d   payload "{'foo':'bar'}" (13 Б = 61-32-16)
8d 9c 08 b1   message CRC32
```

Кадр Bedrock ConverseStream (реконструкция по докам):
- заголовки: `:event-type`=`contentBlockDelta`, `:content-type`=`application/json`, `:message-type`=`event`;
- payload: `{"contentBlockIndex":0,"delta":{"text":"Hello"}}`.

`InvokeModelWithResponseStream`: события `chunk` с `bytes` = base64 нативного JSON модели [общие знания, не перепроверено].

#### Cohere Chat v2, Mistral Chat, Ollama native

- **Cohere v2** `POST /v2/chat`, SSE — [общие знания, не перепроверено]:
  - события `message-start`, `content-delta` (`delta.message.content.text`), `message-end`;
  - в `message-end` — `delta.finish_reason` (`COMPLETE`, `MAX_TOKENS`, `STOP_SEQUENCE`, `TOOL_CALL`, `ERROR`) и `delta.usage`.
- **Mistral** `POST /v1/chat/completions` — диалект OpenAI Chat (SSE, `data: [DONE]`) — [общие знания, не перепроверено]. Ошибки — объект `{"object":"error","message":…,"type":…,"param":null,"code":"3280"}` [issue: mistral-vibe #1075, zed #53034].
- **Ollama `/api/chat`** — [общие знания, не перепроверено]:
  - NDJSON, дельта в `message.content`, рассуждения в `message.thinking`;
  - финальная строка `"done":true` с `done_reason` (`stop`, `length`, `load`), `prompt_eval_count`, `eval_count`.

#### OpenAI-совместимые облачные диалекты

| Поставщик | Базовый путь / аутентификация | Отличия от эталона | Достоверность |
|---|---|---|---|
| Azure OpenAI (v1) | `https://<resource>.openai.azure.com/openai/v1/`; заголовок `api-key` или Bearer (Entra ID, scope `https://cognitiveservices.azure.com/.default`) | `api-version` не обязателен; имя deployment — в `model`; Responses API по `/openai/v1/responses` | [доки] learn.microsoft.com «v1 API»; [issue] CrestApps #247 |
| Azure OpenAI (старый) | `/openai/deployments/{deployment}/chat/completions?api-version=YYYY-MM-DD[-preview]` | `prompt_filter_results` в первом чанке с пустым `choices`, `content_filter_results` в чанках | путь — [доки]; фильтры — [общие знания, не перепроверено] |
| Google Vertex (OpenAI-слой) | `…/v1/projects/{p}/locations/{l}/endpoints/openapi/chat/completions`, Bearer OAuth | `thought_signature` в `extra_content.google`; заглушка подписи — только `skip_thought_signature_validator` | [issue] pydantic-ai #3881; путь — [общие знания] |
| DeepSeek | `https://api.deepseek.com`, Bearer | `reasoning_content` в `delta`/`message`; в thinking-режиме с `tools` его нужно возвращать во всех ходах, иначе 400 | [доки] api-docs.deepseek.com/guides/thinking_mode |
| OpenRouter | `https://openrouter.ai/api/v1`, Bearer; опц. `HTTP-Referer`, `X-Title` | объект `reasoning` в запросе, `delta.reasoning`; SSE-комментарии `: OPENROUTER PROCESSING` | [общие знания, не перепроверено]; не переписывает id инструментов, поэтому ошибка Mistral проходит насквозь ([issue] openclaw #57672) |
| xAI, Groq, Together, Fireworks, Perplexity, Cerebras, SambaNova | `api.x.ai/v1`, `api.groq.com/openai/v1`, `api.together.xyz/v1`, `api.fireworks.ai/inference/v1`, `api.perplexity.ai`, `api.cerebras.ai/v1`, `api.sambanova.ai/v1`; Bearer | Groq — `x_groq.usage` в последнем чанке; Perplexity — `citations`/`search_results` | [общие знания, не перепроверено]; детальная сверка — [не нашёл] |

#### Локальные серверы (диалект OpenAI)

| Сервер | Чем отличается / как распознать | Достоверность |
|---|---|---|
| llama.cpp `llama-server` | `/health` → 200 `{"status":"ok"}` или 503 `{"error":{"code":503,"message":"Loading model","type":"unavailable_error"}}`; есть `/v1/health`; `/props` (`total_slots`, `default_generation_settings.n_ctx` = `n_ctx / n_slots`); `/slots`; `/models`; router-режим с `?autoload` | [доки-вторичные] simplified.guide; тесты `tools/server/tests/unit/test_basic.py` (зеркало на HF) — [исходники] |
| vLLM | `/v1/models` с `max_model_len`, `owned_by:"vllm"`; при `--tokenizer-mode mistral` переписывает id инструментов, оставляя последние 9 символов, и падает на коротких (`call_1`) | `max_model_len` — [общие знания]; id — [issue] vllm #59212 |
| Ollama `/v1` | OpenAI-слой поверх Ollama; `owned_by:"library"` в `/v1/models` | [общие знания, не перепроверено] |
| LM Studio | `/api/v0/models` (`max_context_length`, `loaded_context_length`, `state`, `type`) | [общие знания, не перепроверено] |
| oMLX/MLX-серверы | генерируют id `call_<8hex>`, у моделей Mistral/tekken это даёт 500 | [issue] jundot/omlx #1995 |
| SGLang, TGI, koboldcpp, TabbyAPI, text-generation-webui, Jan, `mlx_lm.server`, LocalAI, llamafile | — | [не нашёл] в этой сессии |

#### Сводная таблица «семейство / диалект × свойство»

| Семейство/диалект | Транспорт | Дельта | Reasoning | Финал | Usage | Префикс ассистента | Картинки | Несколько system |
|---|---|---|---|---|---|---|---|---|
| OpenAI Chat | SSE + `[DONE]` | `delta.content` | нет (только счётчик) | `finish_reason` | флаг `include_usage`, чанк с `choices:[]` | нет [общие знания; HN: OpenAI отключил prefill в 2023] | `image_url` (URL/data-URI) | принимает [общие знания] |
| OpenAI Responses | SSE `event:` | `response.output_text.delta` | `reasoning` items | `status`/`incomplete_details` | в `response.completed` | нет | `input_image` | `instructions` + `developer` |
| Anthropic | SSE `event:` + `ping` | `text_delta` | `thinking_delta` + `signature` | `stop_reason` | `message_start` + кумулятивно в `message_delta` | до 4.5 — да; 4.6+/Mythos/Fable 5 — 400 | base64/URL/file | только поле `system` |
| Gemini | SSE (`alt=sse`) | `parts[].text` | `thought:true` | `finishReason` | `usageMetadata` | последний `model`-ход [не нашёл подтверждения] | `inline_data`/`file_data` | один `systemInstruction` |
| Bedrock Converse | eventstream | `contentBlockDelta.delta.text` | `reasoningContent` | `messageStop.stopReason` | `metadata` после `messageStop` | по модели | `image.source.bytes` | список `system` |
| DeepSeek | SSE + `[DONE]` | `delta.content` | `delta.reasoning_content` | `finish_reason` | [общие знания] | Beta «prefix» [общие знания] | — | — |
| Ollama native | NDJSON | `message.content` | `message.thinking` | `done_reason` | финальная строка | да (последний assistant) [общие знания] | `images:[base64]` | — |
| llama.cpp | SSE + `[DONE]` | `delta.content` | `delta.reasoning_content` [общие знания] | `finish_reason` | `timings`/`usage` | да (prefill, HN-обсуждение) | при mmproj | шаблон-зависимо |

### §2.2 Запрос — минимальный и полный

| Вопрос | Факт | Достоверность |
|---|---|---|
| Anthropic prefill | «Prefilling assistant messages (last-assistant-turn prefills) is not supported on Opus 4.6. Requests with prefilled assistant messages return a 400 error.»; гайд: «Starting with Claude 4.6 models and Claude Mythos Preview … return a 400 error … Earlier models continue to support prefills, and adding assistant messages elsewhere in the conversation is not affected.» | [доки] platform.claude.com «What's new in Claude 4.6», «Prompting best practices» |
| Anthropic 2026-06-09 | «On Claude Fable 5 and Claude Mythos 5, adaptive thinking is the only thinking mode: thinking: {"type": "disabled"} is not supported, and manual extended thinking budgets and assistant prefill are not supported (both return a 400 error).» | [доки] release notes |
| Текст ошибки prefill | `This model does not support assistant message prefill. The conversation must end with a user message.` (Bedrock, Vertex, OpenRouter, прямой API); встречается и вариант `Prefilling assistant messages is no longer supported` | [issue] strands-agents #1694, opencode #29760, oh-my-openagent #1528, crewAI #4798, livekit #4907 |
| Два assistant подряд у Anthropic 4.6 | трактуются как prefill, если оказываются в конце | [issue] crewAI #4798 |
| Порядок content у tool_result | «the tool_result blocks must come FIRST in the content array. Any text must come AFTER all tool results» | [доки] «Handle tool calls» |
| Anthropic deprecations | `thinking: {type:"enabled", budget_tokens}` — deprecated на Opus 4.6 (рекомендовано `adaptive`); бета-заголовок `interleaved-thinking-2025-05-14` и `output_format` → `output_config.format` | [доки] «What's new in Claude 4.6» |
| OpenAI `max_tokens` vs `max_completion_tokens`, отказ `temperature` у reasoning-моделей; Anthropic temperature+top_p одновременно | — | [общие знания, не перепроверено]; точные коды/тексты — [не нашёл] |
| Несколько/непервых system, пустые сообщения, чередование ролей по каждому поставщику | — | [не нашёл] систематической сверки в этой сессии |

### §2.3 Результат инструмента без нативного вызова — ГЛАВНОЕ

#### п.1. Роль `tool` / `tool_result` / `functionResponse` без вызова

| Семейство | Ответ поставщика | Достоверность |
|---|---|---|
| OpenAI Chat | 400 `{"error":{"message":"Invalid parameter: messages with role 'tool' must be a response to a preceeding message with 'tool_calls'.","type":"invalid_request_error","param":"messages.[1].role","code":null}}`. Опечатка «preceeding» — в оригинале. Обратная ошибка: «An assistant message with 'tool_calls' must be followed by tool messages responding to each 'tool_call_id'. The following tool_call_ids did not have response messages: …» | [issue] llama_index #13715, openai-agents-python #873, OpenAI Community 577207 |
| OpenAI Responses / Azure Responses | 400 `No tool call found for function call output with call_id call_….`, `param:"input"` | [issue] TMS, mastra #10937, Microsoft Q&A |
| Anthropic | 400 `invalid_request_error`: `messages.4.content.1: unexpected \`tool_use_id\` found in \`tool_result\` blocks: toolu_…. Each \`tool_result\` block must have a corresponding \`tool_use\` block in the previous message.` | [issue] langgraph #5582, claude-code #13039 |
| Bedrock Converse | `ValidationException: The toolConfig field must be defined when using toolUse and toolResult content blocks.` (даже если вызов есть, но нет `toolConfig`); отключить инструменты через `toolChoice` нельзя | [issue] dify #7328, pydantic-ai #1966; repost.aws |
| Gemini 3+ | `functionCall` без подписи в текущем ходе → 400 `Function call is missing a thought_signature in functionCall parts. This is required for tools to work correctly …`; `functionResponse` без вызова — [не нашёл] точного текста | [доки] + [issue] форум Google |
| Mistral | id не по формату → 400 `{"object":"error","message":"Tool call id was call_0fypS1hVX but must be a-z, A-Z, 0-9, with a length of 9.","type":"invalid_function_call","param":null,"code":"3280"}` | [issue] gptel #1203, zed #53034 |
| Cohere, Ollama, локальные | [не нашёл] | — |

#### п.2. Синтетика задним числом

| Семейство | Принимается? | Условия | Достоверность |
|---|---|---|---|
| OpenAI Chat | Да | пара `assistant.tool_calls` → `tool` с тем же `tool_call_id` идёт подряд; формат id не валидируется (обычно `call_…`) | [issue] — правило порядка; формат id — [общие знания] |
| OpenAI Responses | Да | в `input` есть `function_call` с тем же `call_id` | [issue] OpenAI Community 1142327 |
| Anthropic | Да | соседство `tool_use` → `tool_result`; нужно объявить `tools` | [доки] «Handle tool calls»; требование `tools` — [общие знания, не перепроверено] |
| Bedrock | Да | только с `toolConfig` | [issue] выше |
| Gemini 3/4 | Да, с заглушкой подписи | В документации: «you can set the following dummy signatures of either "context_engineering_is_the_way_to_go" or "skip_thought_signature_validator"», при этом «injecting custom function call blocks into the request is strongly discouraged». Vertex принимает только `skip_thought_signature_validator`. LiteLLM кладёт base64 этой строки. Третьи лица сообщают, что новый гайд Thinking (обновлён 2026-09-25) заглушку больше не упоминает | [доки] legacy-страница thought-signatures; [issue] pydantic-ai #3881, aakshintala/fiber #342 |
| Mistral | Да | id ровно 9 символов `[a-zA-Z0-9]` | [issue] |
| DeepSeek thinking | Да | при `tools` нужен `reasoning_content` во всех ходах ассистента: «If your code does not correctly pass back reasoning_content, the API will return a 400 error.» (api-docs.deepseek.com/guides/thinking_mode) | [доки] |

Кеш префикса [реконструкция по докам]:
- синтетика, вставленная задним числом в уже отправленное сообщение, меняет байты префикса и инвалидирует кеш от этого места;
- при добавлении только в конец кеш не страдает.

PR retsu-AI/qq #242 отмечает: «Requests with tools keep their native blocks, so the cached prefix is unchanged».

#### п.3. Что делают агентные системы

| Система | Роль и обёртка | Источник | Достоверность |
|---|---|---|---|
| Cline | Результат в **user**-ходе, заголовок вида `[write_to_file for 'app.js'] Result:`. Системный промпт: «You can use one tool per message, and will receive the result of that tool use in the user's response». Ошибки: `formatResponse.toolError` → «The tool execution failed with the following error:», `toolDenied` → «The user denied this operation.» | `src/core/prompts/responses.ts`, `pushToolResult` в `src/core/task/ToolExecutor.ts` / `src/core/task/tools/utils/ToolResultUtils.ts` (ранее `src/core/Cline.ts`) | трасса промпта (Medium @yetsmarch) и сниппеты; точная строка `${toolDescription()} Result:` — [не перепроверено в файле] |
| Roo Code | Тот же user-ход. PR #10155: при отключённых нативных инструментах Bedrock `tool_result` конвертируется в XML-текст. PR #10743: подстановка заглушки подписи для Gemini на все вызовы | GitHub RooCodeInc/Roo-Code PR #10155, #10743 | [issue/PR] |
| OpenHands | Конвертер нативных вызовов в текстовые для моделей без function calling: `openhands/llm/fn_call_converter.py` (PR #4711), сейчас `openhands-sdk/openhands/sdk/llm/mixins/fn_call_converter.py`. `tool`-сообщения → `user` с префиксом `EXECUTION RESULT of [{tool_name}]:` | PR #4711; issues #5090, #11378 | путь — [issue]; префикс — [не перепроверено в файле] |
| Continue | «System Message Tools»: вызовы в блоке ```` ```tool\nTOOL_NAME: ````; файлы `core/tools/systemMessageTools/*`; способ возврата вывода — [не нашёл] | GitHub continuedev/continue | [issue] |
| Goose | `crates/goose/src/providers/toolshim.rs`; включается `GOOSE_TOOLSHIM`; модель-интерпретатор `GOOSE_TOOLSHIM_OLLAMA_MODEL` (по умолч. mistral-nemo) извлекает вызовы из текста; обёртка результата — [не нашёл] | GitHub block/goose | [исходники-листинг] |
| Aider | Инструментов нет; ошибки правок/линтера отдаются новым user-сообщением (`reflected_message` в `aider/coders/base_coder.py`) | — | [общие знания, не перепроверено] |
| langchain-aws / redpanda ai-sdk-go | Без `toolConfig` уплощают: `[Called {name} with parameters: {json}]` и `[Tool output: {content}]` | redpanda-data/ai-sdk-go PR #212 (порт langchain-aws PR #595) | [issue/PR] |

#### п.4. Данные о качестве

- OpenHands PR #4711: «Llama 3.1 70B & Gemini-002-pro barely worked in function calling mode, but works much better with non-function calling». Единственный найденный замер в пользу текстового режима для части моделей [issue].
- Google называет синтетические `functionCall` «strongly discouraged». При `skip_thought_signature_validator` «Gemini lost reasoning context between steps» (PR MiXaiLL76/auto_ai_router #268) [доки + issue].
- Систематических сравнений «user с префиксом» против «синтетический tool» — [не нашёл].

### §2.4 Reasoning / thinking в истории

| Семейство | Обязан ли клиент возвращать | Достоверность |
|---|---|---|
| Gemini 3/4 | `thoughtSignature` на первом `functionCall` каждого шага текущего хода — обязательно (400). На прошлых ходах не валидируется («Only current turn is required»). При параллельных вызовах подпись только на первом. С Gemini 3.5 Flash модель использует контекст рассуждений всех прошлых ходов, если подписи присутствуют | [доки] |
| DeepSeek (V3.2+, V4) | При запросах с `tools` — `reasoning_content` во всех последующих запросах, «even for turns where the model did not perform a tool call»; иначе 400 `The reasoning_content in the thinking mode must be passed back to the API.` Без `tools` API его игнорирует. Замер llm-rosetta #948: заполнение только хода с вызовом или только последнего хода всё равно даёт 400 | [доки] + [issue] |
| Anthropic | Блоки `thinking` (с `signature`) и `redacted_thinking` можно хранить и возвращать без изменений; обязательны при tool use в текущем ходе | [общие знания, не перепроверено] |
| OpenAI Responses | `reasoning` items с `encrypted_content` для stateless | [общие знания, не перепроверено] |

### §2.5 Кеш префикса

| Поставщик | Механизм / поле | Достоверность |
|---|---|---|
| OpenAI | автоматический; `usage.prompt_tokens_details.cached_tokens` | [общие знания, не перепроверено] |
| Anthropic | явные `cache_control: {"type":"ephemeral"}` (TTL 5 мин, опц. 1 ч); `cache_creation_input_tokens`, `cache_read_input_tokens` | [общие знания, не перепроверено]; поля присутствуют в `usage` потока — [доки-вторичные] mozex.dev |
| Gemini | неявный кеш + явный `cachedContents`; `usageMetadata.cachedContentTokenCount` | [общие знания, не перепроверено] |
| Bedrock | `cachePoint`-блоки; в Converse `inputTokens` не включает кешированный префикс | [issue] hexuria PR #130 |
| DeepSeek | `prompt_cache_hit_tokens` / `prompt_cache_miss_tokens` | [общие знания, не перепроверено] |

### §2.6 Лимиты и ошибки квот

| Поставщик | Заголовки / коды | Достоверность |
|---|---|---|
| OpenAI | `x-ratelimit-limit-requests`, `x-ratelimit-remaining-requests`, `x-ratelimit-reset-requests` (по докам OpenAI «Rate limits»: пример `1s` — «The time until the rate limit (based on requests) resets to its initial state»), `x-ratelimit-reset-tokens` (пример `6m0s`), а также `x-ratelimit-reset-project-tokens`; 429 | [доки] developers.openai.com «Rate limits» |
| Anthropic | `anthropic-ratelimit-requests-limit/-remaining/-reset` (по докам Claude «Rate limits»: «The time when the request rate limit will be fully replenished, provided in RFC 3339 format»); `retry-after` («The number of seconds to wait until you can retry the request… Not every 429 carries it; the spend-cap 429 never does»); 429 `rate_limit_error`, 529 `overloaded_error` | [доки] Claude Platform Docs «Rate limits» для заголовков; коды ошибок — [общие знания, не перепроверено] |
| Bedrock | `ThrottlingException` (HTTP 429), `ServiceUnavailableException` (503), `ModelStreamErrorException` (424) | [доки] ConverseStreamOutput (424) + [общие знания] |
| Gemini | 429 `RESOURCE_EXHAUSTED`, 503 `UNAVAILABLE` | [общие знания, не перепроверено] |
| llama.cpp | 503 «Loading model»; `/health?fail_on_no_slot` → 503 «no slot available» (старые версии) | [доки-вторичные] |

Рекомендованный бэкофф: экспоненциальный с джиттером, уважать `retry-after` — [общие знания, не перепроверено].

### §2.7 Узнать модели и их возможности

| Эндпоинт | Что отдаёт | Достоверность |
|---|---|---|
| llama.cpp `/props`, `/v1/models`, `/models` | `total_slots`, `default_generation_settings.n_ctx`, модели с тегами (router) | [исходники] test_basic.py |
| vLLM `/v1/models` | `max_model_len` | [общие знания] |
| Ollama `/api/show` | `model_info["<arch>.context_length"]`, `capabilities` (`completion`, `tools`, `vision`, `thinking`) | [общие знания, не перепроверено] |
| LM Studio `/api/v0/models` | `max_context_length`, `state` | [общие знания, не перепроверено] |
| OpenRouter `/api/v1/models` | `context_length`, `top_provider.max_completion_tokens`, `architecture.input_modalities`, `supported_parameters` | [общие знания, не перепроверено] |
| OpenAI `/v1/models` | только `id`, `created`, `owned_by` | [общие знания, не перепроверено] |
| Anthropic `/v1/models` | `id`, `display_name`, `created_at` | [общие знания, не перепроверено] |
| Gemini `models.list` | `inputTokenLimit`, `outputTokenLimit`, `supportedGenerationMethods`, `thinking` | [общие знания, не перепроверено] |
| models.dev, LiteLLM `model_prices_and_context_window.json` | открытые JSON-карточки; лицензия LiteLLM — MIT | [общие знания, не перепроверено]; частота обновления — [не нашёл] |

### §2.8 Подсчёт токенов и остановка по длине

| Поставщик | Подсчёт до запроса | Обрыв по длине | Достоверность |
|---|---|---|---|
| OpenAI Chat | нет эндпоинта | `finish_reason:"length"` | [общие знания] |
| Anthropic | `POST /v1/messages/count_tokens` | `stop_reason:"max_tokens"` в `message_delta`, usage кумулятивный | [общие знания] + [доки] про кумулятивность |
| Gemini | `models/{m}:countTokens` | `finishReason:"MAX_TOKENS"` | [общие знания] |
| Bedrock | `CountTokens` | `stopReason:"max_tokens"`, usage в `metadata` | [общие знания] + [доки] про перечень |
| llama.cpp | `POST /tokenize` | `finish_reason:"length"`; окно задаётся `-c, --ctx-size N` (по умолчанию 4096, `0` = из модели), читается через `/props` (`n_ctx` на слот) | [доки-вторичные] README-копия |
| Ollama | отдельного эндпоинта нет | `done_reason:"length"`; окно — `num_ctx`/`OLLAMA_CONTEXT_LENGTH` | [общие знания, не перепроверено] |
| vLLM | `/tokenize` | `finish_reason:"length"`; окно — `--max-model-len` | [общие знания, не перепроверено] |

### §2.9 Локальные движки — запуск и живость

**llama.cpp** [доки-вторичные simplified.guide; исходники test_basic.py]:
- `/health` и `/v1/health`: 200 `{"status":"ok"}` после загрузки; 503 `{"error":{"code":503,"message":"Loading model","type":"unavailable_error"}}` во время загрузки;
- в режиме сна `/health` не будит модель и не сбрасывает таймер — для этого нужен `/props`;
- router-режим: `--no-models-autoload` и `?autoload=true|false`;
- слоты: `-np N`; окно на слот = `n_ctx / n_slots`.

**Ollama** [общие знания, не перепроверено]:
- `GET /` → `Ollama is running`; `/api/ps` — загруженные модели;
- первый запрос блокирует до загрузки (`load_duration` в ответе); пустой запрос загружает модель, `done_reason:"load"`;
- параллелизм — `OLLAMA_NUM_PARALLEL`.

**LM Studio, vLLM, SGLang, TGI, koboldcpp, TabbyAPI, text-generation-webui, Jan, mlx_lm.server, LocalAI, llamafile** — [не нашёл] проверенных данных в этой сессии.

### Сводная таблица по §2.3

| Семейство | `tool`/`tool_result` без вызова | Синтетика задним числом | `user` с префиксом | Источник |
|---|---|---|---|---|
| OpenAI Chat | 400 | да (пара подряд) | да | issue llama_index #13715 |
| OpenAI Responses | 400 | да (`function_call` + `call_id`) | да | OpenAI Community 1142327 |
| Azure OpenAI | 400 (как OpenAI) | да | да | Microsoft Q&A 5756407 |
| Anthropic | 400 | да + `tools` | да (prefill не нужен) | langgraph #5582; доки «Handle tool calls» |
| Bedrock Converse | 400 ValidationException | да, только с `toolConfig` | да (так уплощают langchain-aws, Roo) | dify #7328; Roo PR #10155 |
| Gemini 3/4 | 400 при `functionCall` без подписи | да, с заглушкой (strongly discouraged) | да | доки thought-signatures |
| Vertex Gemini | как Gemini | только `skip_thought_signature_validator` | да | pydantic-ai #3881 |
| Mistral | [не нашёл] | да, id = 9 символов a-zA-Z0-9 | да | gptel #1203 |
| DeepSeek thinking | [не нашёл] | да + `reasoning_content` | да | доки DeepSeek |
| vLLM (Mistral-токенизатор) | — | ломается на коротких id | да | vllm #59212 |
| Cohere, Ollama, llama.cpp, прочие локальные | [не нашёл] | [не нашёл] | да (шаблон чата) | — |

## Recommendations

1. Принять как базовый путь «результат = `user` с префиксом». Он не зависит от валидаторов, подписей и форматов id.
2. Для Anthropic 4.6+/Mythos/Fable 5 не завершать ленту ассистентом; продолжение оборванного ответа делать через `user`-сообщение. В ленте без гарантии чередования склеивать соседние сообщения одной роли перед отправкой в Anthropic, иначе хвост ассистента станет prefill.
3. Если когда-либо включать синтетику:
   - держать таблицу ограничений по поставщику (Mistral id, Bedrock `toolConfig`, Gemini подпись, DeepSeek `reasoning_content`);
   - не вставлять синтетику в уже отправленный префикс.

## Caveats

- Поиск в этой сессии был ограничен. Многие строки помечены [общие знания, не перепроверено]; их нельзя считать проверенными на 2026-10-19.
- Документация Gemini переходит на Interactions API. Статус заглушки подписи в новых гайдах неясен: по сообщению в aakshintala/fiber #342 она больше не документирована, legacy-страница её ещё содержит.

### Чего не удалось найти

- Точные тексты ошибок для `functionResponse` без вызова (Gemini), для `tool` без вызова у Mistral, Cohere, Ollama, локальных серверов.
- Исходные строки обёрток результата в файлах Cline, OpenHands, Continue, Goose, Aider: пути найдены, строки — только по трассам/памяти.
- Систематические замеры качества «user-префикс против синтетики».
- Подробные отличия диалектов xAI, Groq, Together, Fireworks, Perplexity, Cerebras, SambaNova и большинства локальных серверов; правила по нескольким system-сообщениям и чередованию ролей по каждому поставщику.
- Частота обновления и лицензия models.dev.

## Источники

Medium @yetsmarch (Cline prompt flow); github lei4519/blog #117; docs.continue.dev agent/model-setup; gist maoxiaoke; OpenHands PR #4711; platform.claude.com prompting best practices; api-docs.deepseek.com/guides/thinking_mode; ai.google.dev thought-signatures; learn.microsoft.com azure foundry api-version-lifecycle; CrestApps.Core #247; developers.openai.com chat completions create; help.openai.com/articles/10478918; mastra #10937; support.tmssoftware.com (function call output); Microsoft Q&A 5756407; abliteration.ai anthropic-messages-api; Medium @gurpartap.sandhu3; docs.anthropic.com/en/api/streaming; diskd-ai/claude-api streaming.md; discuss.ai.google.dev (model thoughts; OpenAI compatibility thought_signature); smithy.io amazon-eventstream; pkg.go.dev kfet/skipstone/eventstream; docs.aws.amazon.com transcribe event-stream; hidekazu-konishi Bedrock Converse deep dive; docs.aws.amazon.com nova2 streaming-responses; API_runtime_ConverseStreamOutput; hexuria/open-ai-gateway PR #130; emblica/aws-event-stream-parser-rs; floci-io/floci PR #2889; mistral-vibe #1075; zed #53034; neuro-san-studio #1471; pydantic-ai #3881; openclaw #57672; simplified.guide llama-cpp health; HF llama.cpp-prismml test_basic.py; HF ping98k llama-cpp-server-doc-qa; vllm #59212; jundot/omlx #1995; news.ycombinator.com 46902630; platform.claude.com release notes; whats-new-claude-4-6; oh-my-openagent #1528; opencode #29760; strands-agents #1694; crewAI #4798; stepcodex; livekit #4907; platform.claude.com handle-tool-calls; llama_index #13715; community.openai.com 577207; langgraph #5582; claude-code #13039; dify #7328; pydantic-ai #1966; repost.aws (disable bedrock tool); gptel #1203; openai-agents-python #873; community.openai.com 1142327; redpanda-data/ai-sdk-go PR #212; Roo-Code PR #10743; aakshintala/fiber #342; mm9942/Harwness PR #102; retsu-AI/qq PR #242; git.robby.blue cline responses.ts; gist coderplay; deepwiki cline; Roo-Code PR #10155; OpenHands #5090, #11378; continue #11671, #11070; goose environment-variables.md; goose-docs tool-shim; goose providers; MiXaiLL76/auto_ai_router PR #268; ai.google.dev whats-new-gemini-3.5; n8n #29119; llm-rosetta #948; mozex.dev anthropic-php streaming; NousResearch nous-llama.cpp server README; hastekit agent-sdk-go bedrock_responses; HF Aliguinga01 llama.cpp server README.
