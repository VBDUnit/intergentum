<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
> **Приложение 2 к архитектуре loop_guard: ресерч think-петель (Wait-лупы reasoning-моделей, маркеры, budget forcing, разрыв без отключения thinking).** Родительский док: `architecture_module_loop_guard.md`. Статус: топливо/обоснование для исполнителя — числа и источники с маркировкой достоверности; при конфликте с арх-доком побеждает арх-док (он учёл вердикты архитектора поверх ресерча).

# Раздел 8 (дополнение). Зацикливания внутри reasoning-блока `<think>…</think>`: диагностика и разрыв петли без отключения thinking

> Дополнение к основному ресёрчу по зацикливаниям LLM для платформы Intergentum. Фокус — узкий класс сбоя: модель «приходит к ответу», затем пишет «Wait…/Actually…/Alternatively…» и уходит думать заново, иногда до исчерпания бюджета токенов без `</think>`. Все рекомендации сохраняют thinking включённым.
>
> **Легенда достоверности:** [замер] — количественный результат из статьи/бенча; [фольклор] — практика из issue/тредов/вендорских README без строгого замера; [гипотеза] — правдоподобное объяснение без прямого замера; [код] — дефолт/поведение из кода фреймворка; [вендор] — официальная рекомендация разработчика модели.

---

## 8.1. Феноменология и терминология

Наблюдаемое «Wait по кругу» — это зонтичный симптом, за которым в литературе стоят несколько РАЗНЫХ явлений. Различать их важно, потому что лечатся они по-разному.

**Overthinking** [замер] — «Do NOT Think That Much for 2+3=?» (arXiv 2412.21187, Tencent AI Lab + SJTU): модель тратит избыточные ресурсы на простые задачи. Дословно из статьи: на вопрос «what is the answer of 2 plus 3?» модель QwQ-32B-Preview выдала ответ, «consists of 13 solutions» (13 отдельных решений вместо одного). И: «On average, o1-like models consumed 1,953% more tokens than conventional models to reach the same answer». Это «думает после готового ответа».

**Underthinking** [замер] — «Thoughts Are All Over the Place» (arXiv 2501.18585, NeurIPS'25): модель часто переключается между мыслями, не углубляя ни одну. Ключевые числа: в неверных ответах в среднем на **225%** больше токенов и на **418%** больше переключений мысли, чем в верных; underthinking чаще на трудных задачах и коррелирует с неверным ответом. Метрика ξ_UT (underthinking score) измеряет долю токенов до первой верной мысли в неверных ответах. Замерялось на QwQ-32B-Preview и DeepSeek-R1-671B (MATH500, GPQA Diamond, AIME2024). Это «мечется между гипотезами».

Наблюдаемое в Intergentum «Wait по кругу» — это, как правило, **пересечение обоих**: модель и переключается (underthinking), и не может остановиться (overthinking-хвост).

**Подтипы, которые детектор Intergentum должен различать:**

- **(а) Осцилляция между 2–3 гипотезами** — классический underthinking; маркеры «Alternatively», «Another approach». Семантически новый текст, но продвижения нет.
- **(б) Бесконечная верификация готового ответа** — overthinking-хвост; маркеры «Wait, let me double-check», «But let me verify». Финализация уже была.
- **(в) Вырождение в буквальный лексический повтор** — «Circular Reasoning» (arXiv 2601.05693, ICT CAS): самоусиливающийся захват, где сгенерированный текст становится посылкой для собственного повторения. Различают numerical loops (повтор цифр) и statement loops (повтор фраз). Важнейшее свойство для ранней детекции: **семантический повтор ПРЕДШЕСТВУЕТ текстовому**.
- **(г) Невозможность сгенерировать `</think>`** — токен `</think>` вероятностный (для Qwen3.5, по разбору Moonglade, это token ID 248069); нет гарантии, что он вообще будет эмитирован.
- **(д) Агентная петля** — переобдумывание выбора тула; в issue HF Qwen3.6-35B-A3B (discussion #19) наблюдалось «Let's enable get_weather. Then I will call get_weather. Actually, I need to check if get_weather requires parameters» с последующим зацикливанием.

Терминология у практиков и в статьях: overthinking, underthinking, thought oscillation / thought switching, «Wait-loop», reasoning collapse / state collapse, circular reasoning, self-reinforcing loop, failure to terminate reasoning, no-`</think>` truncation, endless/infinite thinking.

---

## 8.2. Механика: почему модель не может закрыть `</think>`

**Причина 1 — `</think>` вероятностный, а не гарантированный** [гипотеза/фольклор]. Разбор Moonglade (lyn.one, апрель 2026) перечисляет факторы, снижающие вероятность `</think>`: (1) сложные промпты удлиняют цепочку, модель теряет момент остановки; (2) петли повтора самоусиливаются — начав повторять фразу, модель понижает вероятность `</think>`; (3) **квантование сдвигает распределение** — низкая точность (Q3, Q4) деградирует способность вовремя выдавать низкочастотные токены вроде `</think>`; (4) короткие контекстные окна (Ollama динамически дефолтит 4k/32k/256k по VRAM) обрезают до естественного конца мысли.

**Причина 2 — самоусиление маркеров рефлексии** [замер, косвенно]. «Circular Reasoning» показывает механизм V-образного внимания (self-reinforcing V-shaped attention): после импаса модель захватывается в цикл. Каждый «Wait» повышает вероятность следующего — маркеры рефлексии в контексте служат кондиционированием на ещё больше рефлексии.

**Причина 3 — RL/SFT на длинные трейсы** [замер]. Модели оптимизированы под длинный reasoning в предположении «больше = лучше». s1 (arXiv 2501.19393) прямо строит budget forcing на этом: добавление «Wait» при попытке закрыть мысль удлиняет трейс. DeepSeek-R1-Zero, по признанию самих авторов (arXiv 2501.12948), страдал: «DeepSeek-R1-Zero encounters challenges such as endless repetition, poor readability, and language mixing» — эти болезни частично наследуют дистилляты.

**Причина 4 — сломанные chat-templates и reasoning-парсеры** [фольклор/код]. Массовая проблема Qwen3: Unsloth перевыпускали ВСЕ GGUF из-за багов jinja-шаблона (`[::-1]` и др.), ломавших распознавание `<think>`/`</think>` в llama.cpp и LM Studio. Если `<think>` захардкожен в шаблоне, а движок не согласован по `--reasoning-format`/`--reasoning-parser`, то `</think>` может не распознаваться (парситься как обычный текст) — агент видит «бесконечный think». Совет из тредов Unsloth: использовать `--jinja` (добавляет think-токен) либо выставить reasoning-format в `qwen3`, а не `none`.

**Причина 5 — квантование и низкий min_p** [фольклор/вендор]. Daniel Han (Unsloth): llama.cpp по умолчанию использует min_p=0.1, что может ломать QwQ-32B; надо форсить min_p=0.0. QwQ «sensitive to quantization — first and last few layers should be left unquantized». Greedy decoding у Qwen/QwQ приводит к endless repetitions [вендор].

**Причина 6 — длинный контекст и агентные ленты** [замер/фольклор]. Issue QwenLM/Qwen3.6 #115: Qwen3.5-27B на vLLM 0.17.0 при большом объёме входных данных деградирует в gibberish/повторы, «during the reasoning phase when thinking is enabled». То есть много tool-результатов в контексте повышает риск срыва в петлю.

**Специфика дистиллятов vs нативных reasoning-моделей** [замер]. LoopBench («Circular Reasoning», 2601.05693): DeepSeek-R1-Distill-Qwen-7B имеет очень высокую восприимчивость к петлям (суммарный показатель 92.07%), тогда как нативно обученный DeepSeek-R1-0528-Qwen3-8B — 22.93%. То есть дистилляты заметно более склонны к петлям, чем нативные reasoning-модели того же размера.

**Специфика MoE** [фольклор]. Массовые баг-репорты именно по Qwen3.5/3.6-35B-A3B и 30B-A3B (MoE) — endless reasoning loops (HF discussions #19, #20; QwenLM/Qwen3.6 issues #88, #145). Прямого механистического замера, что MoE хуже dense, не найдено; связь может быть с конкретными релизами/шаблонами, а не с MoE как таковым.

---

## 8.3. Эмпирика и числа

**Доля усечённого think без `</think>`** [замер]. QwenLM/Qwen3.6 issue #88 (LiveCodeBench, Qwen3.5-35B-A3B, официальный релиз, vLLM offline, 175 задач × 8 сэмплов): **17.4% выходов имели усечённый think** (не выдали `</think>` до исчерпания бюджета). Из усечённых **84% показывали repetition rate выше 30%**. Корреляция с трудностью: лёгкие задачи ~6% усечения, трудные — **27.5%**. Сэмплинг был вендорский: temp=0.6, top_p=0.95, top_k=20, min_p=0.0, repetition_penalty=1.0, max_tokens=81920.

**Токены в норме и в петле** [замер]. Underthinking-статья (2501.18585): неверные ответы = +225% токенов, +418% переключений. «When More Thinking Hurts» (arXiv 2604.10739): для R1-32B ранние токены дают +3.2% на 500 токенов, но за пределами 12K токенов маржинальная полезность становится ОТРИЦАТЕЛЬНОЙ. SmartSwitch пример (2510.19767): трейс DeepSeek-R1 из 74 разных мыслей, каждая ~150 токенов, финал — «Maximum tokens exceeded» без ответа.

**Частота маркеров на верных vs неверных** [замер]. Из «Know When to Stop» (arXiv 2607.00482), цитирует Zhou et al. 2026: маркер «alternatively» в **4.1–4.3× чаще** в НЕВЕРНЫХ трейсах Nemotron на всех масштабах; explicit reconsideration (hedging) предшествует отказу от подхода в **>67%** negative flips; частота отказов растёт монотонно с числом токенов.

**TIP grid search** [замер] (2501.18585): grid α∈[3,5,10,20,30], β∈[300,400,500,600,700] на dev-сете AIME 2022–2023. При α=3 рост β с 300 до 600 даёт accuracy 35.2%→39.8% (максимум). Итог: выбраны **α=3, β=600**. На QwQ-32B-Preview число switching-токенов падало: MATH500-Hard 12.6→5.7, GPQA Diamond 21.1→7.3, при этом интервал между переключениями рос (445.6→517.6 и 356.8→432.5 токенов).

**Mirage / test-time scaling** [замер] (arXiv 2506.04210, NeurIPS'25): рост thinking даёт немонотонную кривую — сначала улучшение, потом спад из-за overthinking; объяснение — дополнительное думанье увеличивает дисперсию выхода, создавая иллюзию улучшения при подрыве точности.

**s1 budget forcing** [замер] (2501.19393): при принудительном закрытии на ~30000 thinking-токенах модель «finish with a best guess when stuck in an infinite loop»; это чуть лучше, чем без BF. «Wait» лучше нейтральных фраз (Table 4): AIME24 **53.3% (Wait) vs 50.0% (Hmm / без экстраполяции)**; budget forcing поднял AIME24 с 50% до 57%.

**Markovian Thinker** [замер] (2510.06557, Appendix G): budget forcing в их ablation — при раннем финализировании обрезают на ПЕРВОМ маркере финализации и добавляют «Wait\n», регенерируют от полного промпта; кап продолжений = 20. Предупреждение: форсирование затирает полезную частичную работу. «Reasoning Cache» (arXiv 2602.03773) подтверждает: простое добавление «Wait…» редко меняет финальный ответ после первых итераций.

**NoWait** [замер] (arXiv 2506.08343, EMNLP'25 Findings): подавление «Wait»/«Hmm»/«Alternatively» через logit processor «reduces chain-of-thought trajectory length by up to 27%-51% in five R1-style model series, without compromising model utility» (QwQ-32B, Phi4, Qwen3, Kimi-VL, QvQ).

**Квантованные / малые модели** [замер/фольклор]. Прямых бенчей по q4_k_m мало. LoopBench (2601.05693) даёт susceptibility по размерам: R1-Distill-Qwen-7B — 92.07%, -14B — 75.57%, -32B — 66.85%, QwQ-32B — 46.00%, Qwen3-8B — 35.57%. Тенденция: меньше = хуже. Разбор Moonglade прямо связывает Q3/Q4 квантование со сдвигом вероятности `</think>` вниз [гипотеза].

---

## 8.4. Детекция петли внутри think (ядро для Intergentum)

### 8.4.1. Маркеры переключения/отката

Реальные списки из кода/статей:

- **TIP** (2501.18585): в самой статье приводится только пример «alternatively»; формально V̂ ⊂ V — множество токенов переключения (α трактуется как штраф, снижающий их логиты). [замер/код]
- **CyclicReflex** (2506.11077): «reflection tokens», примеры «wait», «but», «alternatively». [замер]
- **Публичные реализации TIP/CyclicReflex** (по описанию PathCal, arXiv 2605.23074): конкретный набор `{wait, Wait, but, But, Alternatively}`, с bare- и leading-space-вариантами под токенизатор. [код]
- **NoWait** (2506.08343): подавляет «Wait», «Hmm», «Alternatively». [замер/код]
- **SmartSwitch** (2510.19767, Table 10 — ЕДИНСТВЕННЫЙ полностью опубликованный список): `Alternatively,` / `Alternative` / `Alternative:` / `Alternative approach:` / `Wait, alternatively,` / `Let me try another method` / `Let me try another approach` / `Wait, another approach:` / `Wait, alternate approach:` / `Wait, let me try another method` / `Wait, let me try another approach`. [код]
- **opencode** (issue #25129): практический детектор буквального повтора — regex `(.)\1{10,}` → `RepetitiveThinkingError`, abort+retry. [код]

**Рекомендуемый для Intergentum объединённый список.** EN: `Wait`, `But wait`, `Hold on`, `Actually`, `Alternatively`, `Alternative approach`, `Another approach`, `Hmm`, `Let me reconsider`, `Let me try another`, `Let me double-check`, `Wait, let me`, `Perhaps`, `On second thought`. RU: `Подожди`, `Хотя`, `Стоп`, `Или же`, `На самом деле`, `Другой подход`, `Давайте пересмотрим`, `Погодите`, `Хм`.

### 8.4.2. Маркеры финализации внутри think

Идея, оригинальная для Intergentum: считать, сколько раз модель «пришла к ответу» и передумала. Маркеры: «So the answer is», «Therefore the answer», «Final answer», «The answer is», «Thus», «In conclusion»; рус. «Итак, ответ», «Значит, ответ», «Таким образом». Готового open-source детектора именно счётчика финализаций внутри think не найдено — Markovian Thinker обрезает по ПЕРВОМУ маркеру финализации, но не считает их. Это оригинальный вклад Intergentum. [гипотеза]

### 8.4.3. Метрики

- **Дистанция между маркерами в токенах** [замер/код]: SmartSwitch делит мысль на сегменты, порог длины мысли T_prev = **200 токенов** (свыше — дробить по `\n\n`). TIP: интервал между переключениями в норме ~356–517 токенов (QwQ). Значит частые переключения с интервалом < ~150–200 токенов = подозрение.
- **Семантическое сходство последовательных мыслей** (embedding/Jaccard) [гипотеза]: «Circular Reasoning» показывает, что семантический повтор предшествует текстовому — embedding-детекция теоретически ловит раньше. НО в стриме на слабом железе embedding дорог; Jaccard по n-граммам дешевле и оправдан для подтипа (в).
- **CUSUM для ранней детекции** [замер]: «Circular Reasoning» применяет Cumulative Sum (CUSUM) для отлова прекурсоров петли до текстового повтора.
- **Энтропия/уверенность** [замер]: certainty-guided reasoning (arXiv 2509.07820) — ранний выход по порогу уверенности. Дорого для чисто текстового стрима без доступа к логитам.

### 8.4.4. Порог по доле think-токенов от бюджета

Вендорского консенсуса нет. Разумный дефолт для Intergentum [гипотеза]: think ≤ 50–70% от max_tokens, иначе форсировать закрытие — чтобы гарантированно осталось место под финальный ответ + текстовый вызов тула. Moonglade прямо указывает: max_tokens — «wrong safety net», т.к. делится между think и ответом; при исчерпании в think получаешь пустой ответ и `finish_reason: "length"`.

### 8.4.5. Готовые реализации в фреймворках

- **vLLM**: `thinking_token_budget` (SamplingParams) + `--reasoning-config` с `reasoning_end_str`; счёт токенов от `reasoning_start_str`, по достижении бюджета форсит `reasoning_end_str`. PR #20859 (июль 2025, архитектурно спорный), затем PR #37112 (переиспользует `--reasoning-parser`, без новых CLI-аргументов). [код]
- **llama.cpp**: `--reasoning-budget` (числовое N>0 в сборках после commit acb7c79) + `--reasoning-budget-message`. [код]
- **SGLang**: нет native enforcement по умолчанию; Discussion #6064 предлагает ручной two-stage (stop=[`</think>`] + форс-строка). [код]
- **opencode**: regex-детектор повтора (выше). [код]
- **mlx-lm**: детектирует think-токены, но НЕ энфорсит лимит (presentation-only). [код]
- **Ollama**: thinking budget не реализован (feature request #10925 открыт). [код]

### 8.4.6. Легитимно долгое размышление vs петля

Признаки НЕПРОДУКТИВНОЙ петли: (1) семантически повторяющиеся мысли (высокий Jaccard между сегментами); (2) ≥2–3 маркера финализации с последующим откатом; (3) интервал между switching-маркерами < 150 токенов на протяжении многих сегментов; (4) буквальный повтор (regex). Признаки ПРОДУКТИВНОГО думанья: новые сущности/числа/переменные в каждом сегменте, монотонное продвижение, отсутствие возврата к уже отвергнутому. Ключевой дифференциатор из «Circular Reasoning»: в петле семантическое разнообразие падает ещё ДО текстового повтора.

---

## 8.5. Разрыв петли БЕЗ отключения thinking

> Отклонённая альтернатива [вендор/замер]: полное отключение thinking (`enable_thinking=false`, `/no_think`, `--reasoning-budget 0`, hard switch в chat template) — по ТЗ не рассматриваем: у слабых локальных 7b–35b моделей reasoning — основной источник качества и корректности текстовых вызовов тулов.

### 8.5.1. Budget forcing на завершение (s1, Muennighoff et al.)

Механика [замер]: при попытке модели закрыть мысль рано — подавить `</think>` и добавить «Wait» (удлинить); при превышении бюджета — принудительно вставить `</think>`-делимитер + префикс ответа. Ключ [замер]: s1 показал, что вставка делимитера с «Final Answer:» перед hard-cut ЛУЧШЕ, чем сырое обрезание (подтверждено llama.cpp issue #20632 со ссылкой на arXiv 2505.05315: «the S1 approach performs better than directly truncating the full reasoning trajectory, underscoring the importance of preserving the solution segment»).

Готовые строки-мостики из реальных источников: llama.cpp `--reasoning-budget-message` пример «OK, I've thought long enough. Let's answer.»; vLLM issue #39573 использует « Now formulate the final answer.</think>»; SGLang Discussion #6064 «Considering the limited time, I'll provide the solution now.\n</think>».

### 8.5.2. Реализации на уровне движков (состояние на август 2026)

- **vLLM** [код]: `thinking_token_budget` работает в mainline после PR #37112 (vLLM ≥0.20). Баги: (1) issue #39573 — не энфорсится при MTP/speculative decoding (работает при выключенном spec-decode); (2) issue #44676 — при tool-call внутри `<think>` бюджет-холдер не считает `<tool_call>` как неявный конец reasoning, из-за чего форсит `</think>` в СЕРЕДИНУ JSON-аргументов, ломая tool call (в проде HR-ассистента ~0.5% вызовов испорчено).
- **llama.cpp** [код/фольклор]: раньше `--reasoning-budget` был заглушкой (только 0/-1). После commit acb7c79 — полноценный сэмплер, считает reasoning-токены и форсит завершение. НО: HF-тред Qwen3.6-35B-A3B discussion #19: пользователи сообщают, что числовое значение «does jack all to Qwen 3.5 in llama-server», работает только -1/0 — состояние по сборкам нестабильное, ПРОВЕРЯТЬ на своей версии. Issue #20632: инъекция происходит ровно на токене N без грации, обрывая мысль на полуслове. PR #25961 добавляет soft-warning + intro-message + grace period (мотивация PR — именно «rein-in the tendency of low-temperature models from entering a thought-loop… as does Qwen3.6-27B at lower-temperature settings»).
- **SGLang** [код]: native budget нестабилен (issue #25536 — не энфорсился на Qwen3.6-27B-FP8, hardcoded token IDs не совпадали, бюджет превышался в 7×). Практика — ручной two-stage.
- **Ollama / LM Studio** [код]: budget не реализован / только toggle.

### 8.5.3. TIP через logit_bias

Параметры [замер]: **α=3** (penalty strength), **β=600** (penalty duration, токенов после переключения). Формула (по CyclicReflex-нотации): ẑ = z + α для v∈V̂ при t<T₀, иначе z (в TIP α — штраф, снижающий логиты switching-токенов на протяжении окна β). Реализация в Intergentum: через `logit_bias` (OpenAI-совместимый API) или `logit_processors` (vLLM/SGLang) — отрицательный bias на token-id маркеров на протяжении β токенов после каждого переключения.

Побочки [замер/гипотеза]: SmartSwitch критикует TIP — «suppresses the decoding probability of the thought-switching tokens indiscriminately, regardless of whether the current thought has become unpromising». Выигрыш ограничен: TIP 31.3% vs SmartSwitch 40.0% vs vanilla 28.9% (R1-Distill-1.5B/AIME24). Риск обхода синонимами (модель пишет «Hmm»/«Let me reconsider» вместо «Wait») — нужен широкий список маркеров.

**CyclicReflex** [замер] как альтернатива TIP: не постоянный штраф, а циклическая триангулярная модуляция логитов. Формула δ(t)=A·|4·((t−C/4) mod C)/C − 2| − A, колеблется между +A и −A (δ(C/4)=A, δ(3C/4)=−A). Оптимум в статье: **A=5.0, период C=600** (публичная реализация — период ~1200). Двунаправленность (то поощряет, то подавляет переключение) лучше одностороннего штрафа TIP.

**NoWait** [замер] — как суффикс к TIP против overthinking-хвоста: подавление «Wait»/«Hmm»/«Alternatively». Осторожно: для underthinking-петли (подтип а) может УСУГУБИТЬ — модель не сможет откатиться от плохого пути.

### 8.5.4. Сэмплеры против петель

[вендор] Qwen/QwQ (thinking-режим): temp=0.6, top_p=0.95, top_k=20–40, min_p=0.0, **presence_penalty 0–2** для подавления endless repetitions. Из HF README Qwen3 (квантованные): «adjust the presence_penalty parameter between 0 and 2… We strongly recommend setting this value to 1.5 for quantized models. However, using a higher value may occasionally result in language mixing and a slight decrease in model performance». НЕ использовать greedy. Для Qwen3.5-122b-a10b reasoning-режим вендор рекомендует presence_penalty=1.5.

[фольклор] Daniel Han (Unsloth) для QwQ-32B: repetition_penalty=1.1 + dry-multiplier=0.5, но КРИТИЧНО — порядок сэмплеров: `--samplers "top_k;top_p;min_p;temperature;dry;typ_p;xtc"`, иначе rep-penalty сам вызывает петли. min_p форсить 0.0 (не дефолтный 0.1). DRY внутри think работает, но может ломать легитимные повторы (таблицы, код) — Qwen3-VL issue #1611 прямо предупреждает, что рост repetition penalty ломает транскрипцию повторяющегося текста.

### 8.5.5. Промпт-уровень

[замер] TIP-статья: «solve problems in a single thought process». [фольклор] явные бюджеты «think for at most N sentences», «commit to one approach». SmartSwitch [замер]: «Think step by step. Explore each idea thoroughly before moving on» дал почти ноль улучшения (29.0% vs 28.9% vanilla), т.е. одиночный промпт слабее decoding-интервенций.

### 8.5.6. Ретрай-стратегии

Обрыв + перегенерация с другим seed/температурой [фольклор]. Обрезка think до последней финализации + продолжение (Markovian Thinker Appendix G). Предупреждение [замер]: форсирование затирает полезную частичную работу; certainty-guided reasoning (2509.07820) показал, что budget forcing может ДЕГРАДИРОВАть точность (DeepSeek-70B) из-за reasoning drift при ненужном продолжении.

### 8.5.7. Агентный контекст

[замер] «Dissecting model behavior through agent trajectories» (arXiv 2606.17454): приём «tool calling with a reasoning nudge» — квантитативная подсказка в промпте («make 50+ tool calls», «ideal tool call count is 100») «helps break long reasoning chains and pushes the model toward interacting with the environment». Плюс: сузить набор тулов, дать явный критерий завершения, вынести решение «какой тул» в отдельный вызов — но БЕЗ отключения thinking у основной модели (по ТЗ). Критично [код] vLLM #44676: при форс-закрытии think в агентном контексте не резать середину `<tool_call>` — трактовать начало вызова как неявный конец reasoning.

---

## 8.6. Практические рекомендации для модуля Intergentum

### 8.6.1. Дефолтные пороги детектора think-петли

**Подозрение (мягкое вмешательство):**
- ≥4 switching-маркеров при среднем интервале < 200 токенов; ИЛИ
- ≥2 маркера финализации с последующим откатом; ИЛИ
- think перевалил за 50% выделенного бюджета токенов.

**Уверенное срабатывание (форс-закрытие/ретрай):**
- ≥6 switching-маркеров при интервале < 150 токенов; ИЛИ
- ≥3 маркера финализации с откатом; ИЛИ
- буквальный повтор regex `(.)\1{10,}` или повтор хвостовой n-граммы (Jaccard хвоста > 0.8); ИЛИ
- think ≥ 70% бюджета токенов.

(Все пороги — [гипотеза], откалиброванные по SmartSwitch L=200, TIP-интервалам ~356–517 в норме, opencode-regex; требуют настройки под конкретную модель/квант.)

### 8.6.2. Лестница реакций для think-петли

1. **Мягко (heal)**: при «подозрении» — превентивный logit_bias (TIP α=3/β=600, либо CyclicReflex A=5/C=600) на switching-маркеры + промпт-нудж. Не прерывает генерацию.
2. **Средне**: при первом «уверенном» — budget forcing: подавить продолжение, вставить мостик + `</think>`, выделить фиксированный бюджет на финальный ответ.
3. **Жёстко (abort→retry)**: если после форс-закрытия ответ пустой/битый — обрыв, ретрай с другим seed + temp 0.6, обрезка think до последней финализации.
4. **Stop**: после N ретраев (напр. 3, как cap в Markovian Thinker; там cap=20 на микрофорсинг, но для агента разумнее 3) — отдать «best guess» или эскалация.

Стыковка с общей лестницей heal→abort→stop: think-петля — специализированная ветка внутри heal, срабатывающая РАНЬШЕ общего детектора повторов (т.к. ловит семантику до буквального повтора).

### 8.6.3. Строки-мостики для форс-закрытия think (готовые)

EN (обоснование — из s1/llama.cpp/vLLM; естественность важнее краткости):
1. `\n</think>\n\n**Final Answer:** ` — s1-стиль, минимальный, доказанно лучше сырого обрезания.
2. ` OK, I've thought long enough. Let's answer.</think>\n\n` — llama.cpp default, естественный «выбор» модели.
3. ` Now formulate the final answer.</think>\n\n` — vLLM issue #39573.
4. `\nConsidering the limited time, I'll provide the solution now.\n</think>\n\n` — SGLang #6064.
5. ` I have enough to commit to one answer now.</think>\n\n` — против осцилляции гипотез.

RU:
6. `\n</think>\n\n**Ответ:** `
7. ` Так, я думал достаточно. Формулирую ответ.</think>\n\n`
8. ` Достаточно, останавливаюсь на одном варианте.</think>\n\n`

Обоснование формулировок: мостик должен (а) содержать `</think>`, (б) содержать «переключатель намерения» («answer now», «commit», «Формулирую»), (в) НЕ содержать слов-маркеров переключения («Wait», «Alternatively»), иначе спровоцирует новый виток. Бюджет на финальный ответ после закрытия — фиксированный резерв (см. 8.4.4), не остаток; для агента с текстовым tool-call выделять с запасом на полный синтаксис вызова.

### 8.6.4. Пер-движковые настройки (пробрасывать превентивно)

- **vLLM**: `--reasoning-parser qwen3` (или deepseek_r1), `--reasoning-config '{"reasoning_end_str":" <мостик></think>"}'`, `thinking_token_budget` в SamplingParams. ВНИМАНИЕ: отключить MTP/speculative если нужен точный бюджет (#39573); трактовать `<tool_call>` как конец think (#44676).
- **llama.cpp**: `--jinja` + правильный `--reasoning-format`, `--reasoning-budget N` (ПРОВЕРИТЬ, что N>0 реально работает на вашей сборке!), `--reasoning-budget-message`, `--samplers "top_k;top_p;min_p;temperature;dry;typ_p;xtc"`, min_p=0.0. Использовать fixed Unsloth-шаблоны.
- **SGLang**: не полагаться на native budget; ручной two-stage со `stop=["</think>"]` + форс-строка.
- **Sampling-профиль для reasoning** [вендор]: temp=0.6, top_p=0.95, top_k=20–40, min_p=0.0, presence_penalty 0.5–1.5, БЕЗ greedy, БЕЗ высокого repetition_penalty без переупорядочивания сэмплеров.

### 8.6.5. Как не сломать текстовые вызовы тулов при форс-закрытии

Критично для Intergentum (текстовый tool-calling, нативного нет): (1) НИКОГДА не форсить `</think>` внутри уже начавшегося текстового вызова тула — детектор Intergentum должен распознавать начало синтаксиса вызова и приостанавливать форс (аналог vLLM #44676, но для текстового формата); (2) после форс-закрытия выделять достаточный бюджет на полный вызов тула, не 96 токенов; (3) мостик вставлять только на границе мысли (после `\n\n` или завершённого предложения — как в llama.cpp grace-period PR #25961), не вклиниваясь в структуру вызова; (4) сохранять reasoning-режим — не переключать модель в non-thinking, т.к. это роняет корректность вызовов у слабых 7b–35b моделей.

---

## Каверзы и ограничения

- **Данные преимущественно по флагманам и математике** [важно]. TIP/underthinking/overthinking/SmartSwitch/CyclicReflex мерялись на QwQ-32B-Preview, DeepSeek-R1-671B, R1-Distill-1.5B/7B/32B на MATH500/AIME/GPQA. Перенос на q4_k_m 7b–35b в АГЕНТНЫХ задачах (не математика) — экстраполяция, требует своей калибровки.
- **Числа порогов Intergentum — [гипотеза]**, не замер. Интервалы TIP (356–517 токенов) — для QwQ на математике; для агентных лент могут отличаться.
- **Квантование**: связь Q3/Q4 ↔ падение вероятности `</think>` — правдоподобна (Moonglade), но строгого замера «доля усечений vs уровень кванта» на одной модели не найдено. LoopBench даёт susceptibility по размерам, но не по уровню кванта.
- **MoE**: баг-репорты сконцентрированы на Qwen3.5/3.6 MoE, но нет доказательства, что дело в MoE-архитектуре, а не в конкретных релизах/шаблонах.
- **llama.cpp `--reasoning-budget N>0`**: состояние нестабильно по сборкам — на части версий/моделей (Qwen3.5) не работает; ОБЯЗАТЕЛЬНО тестировать на целевой сборке. SGLang thinking_budget также ломался (#25536).
- **Счётчик финализаций внутри think** — оригинальная идея Intergentum; готовых реализаций-аналогов с замерами эффективности не найдено. Markovian Thinker обрезает по первому маркеру, но не считает.
- **presence_penalty для разрыва петли** — вендорская рекомендация Qwen (1.5 для квантов), но высокие значения дают language mixing; на русскоязычном агенте это конкретный риск смешения языков.
- **NoWait/TIP-подавление и budget forcing противонаправлены**: подавление switching-маркеров хорошо против overthinking, но может усугубить underthinking (не даст откатиться от тупика). Intergentum должен выбирать интервенцию по ПОДТИПУ петли (8.1), а не применять одну универсально.
- **Разграничение источника marker-списков**: ни TIP, ни CyclicReflex не публикуют полный список токенов в тексте статьи (только пример «alternatively»/«wait»/«but»); конкретный набор `{wait, Wait, but, But, Alternatively}` — из ПУБЛИЧНЫХ реализаций (по описанию PathCal), а не из оригинальных статей. Полностью опубликован только список SmartSwitch (Table 10).
- Некоторые процитированные arXiv-препринты имеют «будущие» номера (2601.*, 2602.*, 2604.*, 2605.*, 2606.*, 2607.*) — это свежие работы конца 2025 — середины 2026; трактовать как раннюю литературу, не как устоявшийся консенсус.

---

### Ключевые источники
Академия: arXiv 2412.21187 (Overthinking), 2501.18585 (Underthinking/TIP), 2501.19393 (s1/budget forcing), 2506.04210 (Mirage), 2506.08343 (NoWait), 2506.11077 (CyclicReflex), 2510.06557 (Markovian Thinker), 2510.19767 (SmartSwitch), 2509.07820 (certainty-guided), 2601.05693 (Circular Reasoning/LoopBench), 2604.10739 (When More Thinking Hurts), 2605.23074 (PathCal), 2607.00482 (Know When to Stop), 2501.12948 (DeepSeek-R1).
Практика: GitHub QwenLM/Qwen3.6 #88/#115/#145, vLLM #20859/#37112/#39573/#44676, llama.cpp #20632/#21445/PR#25961, sglang #6064/#25536, opencode #25129, ramalama #2137; HF discussions Qwen3.6-35B-A3B #19/#20, unsloth Qwen3/QwQ GGUF template-fix треды; Unsloth QwQ-32B guide; разбор Moonglade (lyn.one).