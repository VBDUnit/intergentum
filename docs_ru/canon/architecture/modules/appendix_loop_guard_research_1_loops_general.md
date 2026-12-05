<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
> **Приложение 1 к архитектуре loop_guard: ресерч зацикливаний LLM (общий — таксономия, причины, движки/кванты, профилактика, детекция, лечение).** Родительский док: `architecture_module_loop_guard.md`. Статус: топливо/обоснование для исполнителя — числа и источники с маркировкой достоверности; при конфликте с арх-доком побеждает арх-док (он учёл вердикты архитектора поверх ресерча).

# Глубокий ресерч: зацикливания (loops / degenerate repetition) в LLM для агентной платформы Intergentum

## TL;DR
- **Зацикливание — фундаментальное свойство авторегрессивной генерации** (самоусиление повтора: чем больше раз паттерн в контексте, тем выше вероятность его повторить — [замер] Xu et al., NeurIPS 2022), которое резко усугубляется тремя факторами, критичными именно для локального стека Intergentum: greedy/низкая температура, агрессивное квантование (Q2/Q3, квант KV-кеша) и сломанные chat-template'ы. Правильная стратегия — многослойная: превентивные сэмплеры (DRY + min-p) на движке + программный детектор в стриме + отдельный детектор tool-call-лупов + лестница «лечения» на внешнем факте.
- **Конкретные рекомендованные пороги детектора:** стрим — паттерн ≥20 символов, повторённый ≥5 раз подряд для «уверенного» срабатывания (эмпирически выведено в NPG-Muse [замер]), либо ≥3–4 для более раннего перехвата ценой ложных срабатываний; межсообщенческий — 3 идентичных сообщения агента подряд или ≥2–3 одинаковых `(tool, args, result)` триплета (пороги OpenHands / OpenClaw [код]). Легитимные повторы (списки, таблицы, код) отсекаются sequence-breaker'ами и проверкой «прогресса» (результат тула меняется → это не луп).
- **Лечение:** инструкции-«лечения» работают только как ВНЕШНИЙ факт («обнаружен повтор X, продолжай»), а не как просьба «перепроверь себя» — из-за self-correction blind spot ([замер] Huang et al., ICLR 2024; Tsui 2025). Самая надёжная эскалация — обрыв + ретрай с другой температурой/seed, затем смена кванта/модели, затем kill агента. Правило: **2 heal'а → abort/retry → эскалация → stop.**

---

## Раздел 1. Таксономия зацикливаний

Систематизация по уровню, с характерными длинами, частотностью и триггерами. Уровень достоверности маркирован: **[замер]** / **[фольклор]** / **[гипотеза]** / **[код]** (дефолт из кода фреймворка) / **[вендор]** (официальная рекомендация разработчика модели).

**1.1. Токен-луп (один токен/символ по кругу).** Длина паттерна = 1 токен, длина хвоста — до `max_tokens`. Типовой пример: модель генерирует JSON и «залипает» на пробеле/переносе — 13-й пробел индентации получает высокую вероятность, затем 14-й, и запускается бесконечная генерация пробелов ([замер/репорт] outlines issues #690, #450). Триггеры: greedy-декодинг, структурная генерация под грамматикой (грамматика разрешает бесконечный пробел внутри JSON-строки), деградация распределения. Частотность у слабых/квантованных моделей — высокая.

**1.2. Фразовый луп (предложение/фраза по кругу).** Классический «All work and no play makes Jack a dull boy» из демонстрации DRY в vLLM ([замер] vLLM PR #11368). Длина паттерна — от нескольких токенов до предложения. Каноничный кейс из академии: повтор предложений в человеческом тексте крайне редок — Xu et al. (NeurIPS 2022) пишут: «This phenomenon is counter-intuitive since there are few consecutive sentence-level repetitions in the human corpus (e.g., 0.02% in Wikitext-103)» [замер]. При этом у greedy-декодинга доля повторяющихся n-грамм огромна: Welleck et al. («Neural Text Generation with Unlikelihood Training», arXiv:1908.04319) измерили: «the average percentage of repeated n-grams in model continuations with greedy decoding (43%) far exceeds that of humans (0.5%), computed over prefixes drawn from a validation corpus» [замер].

**1.3. Структурный луп (маркдаун-списки, повторяющиеся заголовки).** Модель генерирует «Add a way to...», «Add a way to...» по пунктам, или повторяет одну и ту же секцию. Встречается в производственных задачах генерации кода/диаграмм: Wang, Zou & Min (arXiv 2512.04419, «Solving LLM Repetition Problem in Production») выделяют три паттерна — повтор бизнес-правил, повтор анализа связей вызовов методов, повтор синтаксиса PlantUML [замер]. Длина паттерна — строка/абзац.

**1.4. Семантический луп (перифразы одного и того же).** Самый сложный для детекции: модель повторяет смысл разными словами. В ролевых сценариях — «повторяет одни и те же описания/диалог с небольшими изменениями» ([фольклор] обсуждение Qwen3-30B-A3B на HF). Точная n-gram детекция его НЕ ловит; нужна нечёткая (embedding/Jaccard).

**1.5. Диалоговый/межсообщенческий луп.** Агент шлёт одинаковые или почти одинаковые сообщения раз за разом. В OpenHands это «Agent Monologue» — 3+ последовательных сообщения без прогресса ([код] OpenHands Stuck Detector).

**1.6. Tool-call-луп (повторный вызов того же тула с теми же аргументами).** Ключевой для Intergentum. Агент вызывает `search("quantum computing")` с байт-в-байт идентичными аргументами снова и снова ([фольклор/код] tool-loop-guard, DEV Community). Триггер: неоднозначная обратная связь тула («more results may be available», «prices change frequently») — модель интерпретирует это как повод повторить. Демо-замер AWS (Strands Agents): неоднозначный тул вызвал 14 вызовов против 2 при явном состоянии SUCCESS [замер-демо].

**1.7. «Извинительный луп» / self-correction loop.** Циклы самокоррекции: «I am sorry, but I cannot... I am sorry, but I cannot...» ([замер] пример из localaimaster по DRY). Reasoning-модели зацикливаются в `<think>`: «it can get hung up repeatedly second guessing itself in a loop» ([фольклор] обсуждение FuseO1/R1-Distill на HF).

**Академическая нота [замер]:** Mahaut & Franzon (arXiv 2504.01100, «Repetitions are not all alike») показывают, что поведенчески похожие повторы порождаются РАЗНЫМИ механизмами — ICL-индуцированный повтор опирается на выделенную сеть attention-голов (induction heads), тогда как «естественный» повтор в свободном тексте — на другой механизм. Вывод: единого «выключателя» лупов не существует, нужна многослойная защита.

---

## Раздел 2. Причины — механика возникновения

**2.1. Свойства декодинга.** Максимизационные методы (greedy, beam search) систематически ведут к дегенерации. Holtzman et al. (ICLR 2020, «The Curious Case of Neural Text Degeneration»): «maximization-based decoding methods such as beam search lead to degeneration — output text that is bland, incoherent, or gets stuck in repetitive loops» [замер]. Нуклеус-сэмплинг (top-p) был предложен именно как лекарство. Вендоры подтверждают: карточка Qwen3-32B — «For thinking mode... use Temperature=0.6, TopP=0.95, TopK=20, and MinP=0. DO NOT use greedy decoding, as it can lead to performance degradation and endless repetitions» [вендор].

**2.2. Самоусиление через контекст (in-context reinforcement) — центральный механизм.** Xu et al. (NeurIPS 2022): «The sentence-level repetitions have a self-reinforcement effect: the more times a sentence is repeated in the context, the higher the probability of continuing to generate that sentence; 3) The sentences with higher initial probabilities usually have a stronger self-reinforcement effect» [замер]. Вероятность повторного токена растёт почти монотонно с числом исторических повторов. **Практический вывод для Intergentum:** если не вычистить повтор из контекста, модель воспроизведёт его снова.

**2.3. Деградация от квантования.** Честное разделение по достоверности:
- [замер] KV-кеш: наивный 4-битный KV-кеш можно применять без вреда, но наивный 2-битный «will bring a crash for the generation, and thus should not be adopted» (LLMC benchmark, arXiv 2405.06001).
- [замер] Веса: самые агрессивные 3-битные конфигурации дают наибольшую деградацию; Q3_K_S даёт крупнейший рост перплексии на WikiText-2 (arXiv 2601.14277, оценка квантов llama.cpp на Llama-3.1-8B).
- [замер] «q4_0 cliff» KV-кеша: сходство вывода с f16-эталоном падает со 100% до 81.6% на q8_0 и до 8.3% на q4_0 — «that is not a smooth gradient — it's a cliff» (localbench / inventivehq benchmark).
- [фольклор] **Прямая связь «квант → луп» — это анекдоты сообщества, не контролируемый замер.** Показательный кейс: David Vassallo для Qwen3.6-35B-A3B пишет, что переключение `--kv-cache-dtype` обратно в auto и подъём repetition_penalty до 1.1 «did the trick»; его гипотеза — ошибки от кванта KV-кеша мешали модели «залочиться» в луп. Разбор issue #115 (eugr/spark-vllm-docker) вскрывает типичную ловушку: сначала кажется, что квант KV-кеша виноват («Switching to auto/BF16 the issue was immediately resolved»), потом автор сам себя опровергает («This is false, it was just luck... the issue is present regardless of kv-cache quantization»). Стресс-тесты в llama.cpp discussion #20969 отдельно проверяют экстремальные KV-кванты на «amber amber amber… retrieval looping» и «Wait I I I long-output stutter» как известные failure modes [фольклор].

**Вывод по 2.3:** есть контролируемые замеры деградации перплексии/сходства (q3, q4_0 KV cliff, 2-bit crash), но **публичного бенча «loop-rate vs bit-width» не существует** — связь надо трактовать как сильную гипотезу. Практическая граница: q4_k_m — безопасный минимум для агентных задач; q3 и ниже — зона риска; KV-кеш держать не ниже q8_0.

**2.4. Артефакты длинного контекста и KV-кеша.** «Lost in the middle» — деградация внимания к середине длинного контекста. Репорты по ролевым сценариям: «Repetition always happen when I use the model on long contexts with YaRN enabled» и «Unusably repetitive at just 8k context» ([фольклор] обсуждения Qwen3 на HF). Механизм: чем длиннее и однообразнее контекст, тем сильнее самоусиление (см. 2.2).

**2.5. Сломанные chat-template'ы — частая причина у локальщиков [замер/репорт]. Критично для Intergentum.** Симптомы неправильного парсинга шаблона на сервере: сырой `<tool_call>` XML в чате, `</think>` теги в ответах, пустые аргументы тулов, «responses that trail off into repetition loops» ([репорт] netclaw troubleshooting llama.cpp). Конкретный баг: для GLM-4.5-Air наблюдали, что модель «struggling to find the stop token and entering chat completion repetition loops» именно при применении кастомного jinja-шаблона во время tool-call ([репорт] unsloth GLM-4.5-Air discussion #9). Официальные jinja-шаблоны Gemma 2 / Llama 3.2 / Qwen 2.5 ломались в llama.cpp (issue #11866). Рекомендация: для Qwen3/DeepSeek-R1 обязателен флаг `--jinja` (и `--reasoning-format deepseek`), иначе модель течёт и зацикливается.

**2.6. Reasoning-дистилляты и `<think>`-петли.** DeepSeek документируют, что R1-Zero страдал «endless repetition, poor readability, and language mixing», и предписывают: «Set the temperature within the range of 0.5-0.7 (0.6 is recommended) to prevent endless repetitions or incoherent outputs» ([вендор] DeepSeek-R1 card). Qwen3-Thinking: temp=0.6, top_p=0.95, top_k=20, min_p=0; при сильных лупах — presence_penalty до 1.5, но выше → смешение языков ([вендор] Qwen docs).

**2.7. Почему луп именно на ФОРМАТЕ вызова тула.** Механика: (а) грамматика/структурная генерация разрешает вырожденный повтор внутри строкового поля — при этом repetition_penalty бессилен (см. 4.1); (б) распознаватель Intergentum парсит вызов текстом, и если модель «увидела» удачный текстовый вызов в контексте, самоусиление тянет её повторить его дословно; (в) сломанный шаблон/невыставленный stop-токен не даёт корректно завершить вызов.

---

## Раздел 3. Корреляции: на чём чаще зацикливается

**3.1. Движки (llama.cpp vs vLLM vs exllama vs MLX).** Разница есть и обусловлена ДЕФОЛТАМИ сэмплеров и порядком их применения [замер/код]. Дефолтный порядок сэмплеров llama.cpp: `penalties;dry;top_n_sigma;top_k;typ_p;top_p;min_p;xtc;temperature`. Совет сообщества (Daniel Han/Unsloth для QwQ-32B): переставить DRY ПОСЛЕ температуры — `top_k;top_p;min_p;temperature;dry;typ_p;xtc`, потому что дефолтный порядок «can interact badly with some quantized models» [фольклор]. Дефолтная температура llama.cpp = 0.2 (низкая → провоцирует лупы, если не переопределить). vLLM: репорты о регрессиях со стримингом/MTP (speculative decoding), провоцирующих лупы и поломку tool-calling ([репорт] Qwen3.6-35B на vLLM nightly).

**3.2. Кванты (K-кванты vs imatrix vs AWQ/GPTQ; пороговый размер).** [замер] Ниже Q3 деградация резко растёт; Q2_K без imatrix «degrade badly without an importance matrix — do not ship them blind». Пороговая рекомендация: **q4_k_m — безопасный минимум для агентных задач; q3 и ниже — зона риска лупов; KV-кеш ниже q8_0 — зона риска (q4_0 cliff).** imatrix существенно снижает деградацию на низких битах.

**3.3. Архитектуры (dense vs MoE; конкретные модели).** [фольклор/вендор] MoE (Qwen3-30B-A3B, Qwen3.6-35B-A3B) — заметные репорты лупов, особенно на длинном контексте и с YaRN. Reasoning-дистилляты (DeepSeek-R1-Distill, QwQ) — чемпионы по `<think>`-лупам без правильной температуры. Модели-«рекордсмена устойчивости» назвать по контролируемому замеру нельзя (такого бенча нет); есть лишь вендорские best-practices.

**3.4. Параметры сэмплинга, провоцирующие лупы.** [замер/вендор] greedy (temp=0) и очень низкая температура; presence_penalty=0 на длинных reasoning-задачах (репорт: «loop issues when setting presence_penalty to 0 + temp 0.6 on general long reasoning tasks»; лечится presence_penalty 1.5 + temp 1). top_p=1.0 + низкая temp. Отсутствие любого anti-repetition сэмплера на слабой квантованной модели.

---

## Раздел 4. Профилактика — что настроить, чтобы НЕ возникало

**4.1. repetition_penalty — и почему он ЗЛО для агентных задач [замер/анализ].** Классический penalized sampling (Keskar et al., CTRL 2019) домножает логиты уже виденных токенов. Проблема №1 для Intergentum: он наивно применяется КО ВСЕМ токенам в окне (дефолт llama.cpp `repeat-last-n=64`), включая структурные токены JSON/YAML (`{`, `"`, `:`, отступы) — и ломает форматы. Проблема №2: при структурной генерации под грамматикой он вообще не помогает — тестировали repeat_penalty 1.0/1.15/1.5, «identical seeds fail identically at all values», потому что грамматика не может отвергнуть вырожденный токен ([замер] ollama issue #15502, gemma). Проблема №3: продакшн-замер показал, что presence/frequency/repetition penalty имели «minimal-to-negative effect» на худшем агенте, а высокие значения ухудшали качество ([замер] Tony Seah, «from 15% to 0%»). **Вывод: repetition_penalty держать ≤1.1 или не использовать в агентных лентах; вместо него — DRY.**

**4.2. presence/frequency penalty (OpenAI-style) [замер/вендор].** Аддитивный штраф; presence — плоский за факт появления, frequency — пропорционально числу. Полезен для reasoning-моделей (Qwen3/DeepSeek рекомендуют presence_penalty до 1.5 против лупов), но выше 2 → смешение языков и потеря качества. Для структурированных агентных ответов — осторожно.

**4.3. no_repeat_ngram [замер].** Жёсткий бан повторения n-грамм (обычно size=3, родом из суммаризации BART). Минус: жёсткое запрещение при коде/таблицах ломает легитимные повторы; в крайних случаях все кандидаты забанены и выбор становится случайным ([репорт] OpenNMT #1445). Для агентных задач с кодом — опасен.

**4.4. DRY (Don't Repeat Yourself) — рекомендуемый дефолт [замер/код].** Автор p-e-w (2024). Динамический n-gram штраф, экспоненциально растущий с длиной совпадения: `penalty = dry_multiplier * dry_base ^ (match_length - dry_allowed_length)`. Ключевое преимущество для Intergentum: срабатывает только ПОСЛЕ `allowed_length` токенов точного совпадения, поэтому «code generation works fine» — не штрафует короткие легитимные повторы. **Дефолты (llama.cpp): `dry_multiplier=0.8, dry_base=1.75, dry_allowed_length=2, dry_penalty_last_n=-1` (весь контекст), sequence_breakers=`['\n', ':', '"', '*']`.** Для упрямых лупов multiplier → 1.0–1.5. Для кода: allowed_length → 3 и добавить breakers `;`, `{`, `}`. Поддержка: llama.cpp, Ollama (`PARAMETER`), KoboldCpp, oobabooga, SillyTavern, Aphrodite; в vLLM — через PR #11368 (долго не мёржился).

**4.5. XTC (Exclude Top Choices) [код].** Автор p-e-w. Переворачивает усечение: с заданной вероятностью УДАЛЯЕТ самые вероятные токены (оставляя минимум один жизнеспособный). Дефолты llama.cpp: `xtc_probability=0` (выкл), `xtc_threshold=0.1` (>0.5 выключает). Для креатива хорош, но для АГЕНТНЫХ/структурных задач Intergentum — **НЕ рекомендуется:** он намеренно уводит от наиболее вероятного (правильного формата) токена.

**4.6. min_p / top_p / typical_p связки [замер].** min-p (Nguyen et al., 2024, «Turning Up the Heat») — динамическое усечение с порогом, масштабируемым по уверенности топ-токена; лучше top-p балансирует когерентность/разнообразие на высоких температурах. Рекомендация авторов: использовать min-p как ОСНОВНОЙ метод усечения и не комбинировать много усекающих сэмплеров (double normalization). Для Intergentum: `min_p=0.02–0.05` + умеренная температура — хорошая база.

**4.7. Температурные стратегии [замер/вендор].** Для reasoning: 0.6 (DeepSeek/Qwen). Для общих задач: 0.7. Против лупов на длинном reasoning — поднять temp до 1.0 + presence_penalty 1.5 (парадоксально, но выше temp даёт модели «выскочить» из аттрактора). Никогда не greedy на reasoning-моделях.

**4.8. Промпт-уровень [замер/фольклор].** Явные критерии завершения в системнике снижают tool-call-лупы («Answer in a maximum of 5 tool calls. If you cannot, state what you found and stop»). Формулировки-«termination conditions» в описаниях тулов уменьшают число стартующих лупов. Отрицания модель плохо понимает («Don't be scared» → слышит «be scared») — формулировать позитивно.

**4.9. Специфика агентных лент.** Делать историю tool-call видимой модели (инъекция «Repeated calls detected: search{...} called 3x») — модель видит свой луп и с большей вероятностью прервёт ([код] alanwest, DEV Community). Хирургические правки вместо перезаписи файлов — меньше токенов в результатах тулов, медленнее переполнение контекста.

---

## Раздел 5. Детекция — алгоритмы и пороги

**5.1. n-gram окна (базовый уровень).** Скользящее окно хвоста + подсчёт повторов n-грамм. Дёшево, ловит токен/фразовые лупы. Порог из production ([код] TokenCircuit): `max_repeats=3, window_size=3`.

**5.2. Suffix automaton / суффиксные структуры (рекомендуется для стрима) [замер].** NPG-Muse (arXiv 2508.20373, Прил. A.2) строит суффиксный автомат по выводу за O(n): «with O(n) time complexity... enables real-time detection even in extensive outputs». **Конкретные пороги, выведенные эмпирически:** «We define repetition as any substring of at least 20 characters repeated consecutively 5 times within a model response. This parameter setting, derived from empirical observations, effectively captures genuine repetition while avoiding false positives» [замер]. Алгоритм: топологическая сортировка состояний + подсчёт `occ` снизу вверх, приоритизация по частоте/длине/позиции. В их RL-контексте при детекции — штраф −1. **Это лучший баланс точности/цены для стрима Intergentum.**

**5.3. Хеширование скользящих окон (межсообщенческий уровень).** Кольцо хешей последних N сообщений (уже есть в Intergentum) — ловит диалоговые лупы. Fingerprinting: хешировать `(tool_name, result_preview)`; 3 идентичных фингерпринта подряд = застревание ([фольклор] Steve Kinney; «one production system saw the same answer repeated 58 times before anyone intervened»).

**5.4. Нечёткая детекция перифраз (embedding/Jaccard) — оправдана ли по цене?** [фольклор/замер] Комбинация структурной (tool+arg types) и семантической (Jaccard по выводу тула) детекции ловит и точные, и перифразные лупы. НО: есть негативный результат сообщества — пороги семантического сходства, откалиброванные на синтетике, плохо переносятся; near-duplicate вызовы проскакивают мимо exact-match. **Вывод для Intergentum: embedding-детекцию применять ТОЧЕЧНО и только на межсообщенческом уровне (там мало сравнений и цена приемлема), НЕ в токен-стриме. Jaccard/шинглы — дешёвая альтернатива embedding'ам.**

**5.5. Как отличить легитимный повтор от лупа [замер/код].** Ключевые приёмы: (1) **sequence-breakers** — не считать повтором то, что разделено `\n`, `:`, `|` (границы строк таблиц/списков); (2) для нумерованных/маркированных списков — сравнивать структуру строки БЕЗ инкрементных частей (номер, значение): повтор шаблона строки легитимен, если меняется контент; (3) **«проверка прогресса»** — для tool-loop не просто «тот же tool+args», а «тот же tool+args И тот же результат» (полинг статуса легитимно повторяет вызов, но результат меняется → это НЕ луп) ([код] OpenClaw/zeroclaw: same tool + same args + same output hash, N раз); (4) порог длины паттерна ≥20 символов отсекает мелкие естественные повторы.

---

## Раздел 6. Лечение — что делать, когда возникло

**6.1. Обрыв + ретрай с другим seed/температурой [замер/фольклор].** Самое надёжное. Поднять температуру (например 0.6→1.0), сменить seed. Обоснование: выше temp даёт распределению «выскочить» из аттрактора самоусиления. Production-замер ([замер] Wang et al. 2512.04419): beam search с `early_stopping=True` «serves as a universal post-hoc mechanism» для всех трёх паттернов, но лечит симптом, а не причину.

**6.2. Вычистка повторов из контекста перед продолжением (дефолт Intergentum) — работает ли? [замер-подтверждение + подводный камень].** Да, есть теоретическое обоснование: раз повтор в контексте самоусиливается (Xu et al. 2022), удаление всех вхождений кроме первого снижает вероятность повтора. **ПОДВОДНЫЙ КАМЕНЬ, подтверждённый:** если оставить хоть часть паттерна или его ПРИЧИНУ (например, неоднозначный результат тула), модель воспроизведёт луп заново. Практика сообщества это подтверждает: «Minimize context window to clear the pattern... lowered the context window down to minimal exchanges (5 exchanges/75 tokens)... then added the context back in slowly» ([фольклор] Qwen3-30B-A3B discussion). **Вывод: вычистка + одновременно менять условие (temp/seed/инструкция), иначе луп вернётся.**

**6.3. Инструкции-«лечения»: КАКИЕ ТЕКСТЫ РАБОТАЮТ [замер — критично].** Ключевой научный факт: модели плохо чинятся по «перепроверь себя». Huang et al. (ICLR 2024, «Large Language Models Cannot Self-Correct Reasoning Yet»): «our findings indicate that LLMs struggle to self-correct their reasoning in this setting. In most instances, the performance after self-correction declines» [замер]. Но есть **self-correction blind spot** (Tsui 2025, Self-Correction Bench): модели НЕ исправляют ошибку в собственном выводе, но УСПЕШНО исправляют ту же ошибку, поданную как ВНЕШНИЙ вход. Минимальный триггер «Wait» реактивирует спящую коррекцию. **Практический вывод для банков лечащих текстов Intergentum: формулировать как ВНЕШНИЙ ДЕТЕКТИРОВАННЫЙ ФАКТ, а не как саморефлексию.**

**6.4. Смена модели/провайдера как эскалация [фольклор].** Если после N heal'ов луп держится — это часто дефект конкретного кванта/шаблона; смена на другой квант (q4_k_m вместо q3) или другую модель надёжнее, чем дальнейшие heal'ы.

**6.5. Когда честнее убить агента [код].** OpenClaw-иерархия: `reflect → suggest_pivot → compress_restart → graceful_exit`. Если compaction+retry не разорвал луп (тот же `(tool,args,result)` триплет снова) → abort с ошибкой `compaction_loop_persisted`. Убивать, когда: (а) исчерпан бюджет heal'ов; (б) луп воспроизводится после вычистки контекста; (в) нет измеримого прогресса N шагов подряд.

---

## Раздел 7. ВЫХОД — практические рекомендации для модуля Intergentum

### (а) Дефолтные пороги детектора

**Уровень СТРИМ (токен/фраза/структура):**
- Окно анализа: хвост ~4К символов (текущий Intergentum — оставить).
- Быстрый путь (n-gram/хеш): паттерн, повторённый ≥4 раза подряд → «подозрение»; ≥6 раз → «уверенно».
- Точный путь (suffix automaton, по NPG-Muse): паттерн **≥20 символов, повторённый ≥5 раз подряд → «уверенное зацикливание»** [замер]. Для более раннего срабатывания в агентном режиме допустимо ≥3–4 (ценой роста false positive на коде — компенсировать sequence-breakers).
- Sequence-breakers для отсечения легитимного: `\n`, `:`, `"`, `|`, `*`, `;`, `{`, `}`.
- **Порог, меняющий рекомендацию:** если на своих логах false-positive rate на коде/таблицах >2–3%, поднимать L_min до 30–40 символов или R_min до 6; если пропускаются реальные лупы — снижать R_min до 3.

**Уровень МЕЖСООБЩЕНЧЕСКИЙ:**
- 3 идентичных (по content-hash) сообщения агента подряд → «monologue loop» (порог OpenHands).
- Ping-pong: 2 чередующихся action-observation пары × 6 циклов (OpenHands).
- Одинаковая `(tool, args)` ошибка × 3 подряд → error loop (OpenHands).

### (б) Лестница реакций (сколько heal'ов до stop)
1. **heal #1** (мягкий): прервать → вычистить повторы кроме первого вхождения → инъекция внешнего факта + поднять temp на +0.2–0.4.
2. **heal #2** (сильный): вычистка + ретрай с temp≈1.0, новый seed, включить/усилить DRY (multiplier → 1.0).
3. **abort→retry #3**: молчаливый обрыв + полный ретрай шага с другим seed.
4. **эскалация #4**: смена кванта/модели/провайдера (если доступно).
5. **stop**: остановка агента с ошибкой (по образцу `loop_persisted`).

**Рекомендация: 2 heal'а → 1 abort/retry → эскалация → stop (макс. 3–4 вмешательства).** Обоснование: если 2 разных heal'а не помогли, дальнейшие с высокой вероятностью бесполезны (self-reinforcement + дефект кванта/шаблона), а бюджет токенов горит (LangChain: провальный run на gpt-4o может стоить до $0.40).

### (в) 5–10 шаблонов лечащих инструкций (рус/англ) с обоснованием

Все сформулированы как ВНЕШНИЙ ФАКТ (обход self-correction blind spot), кратко, без «перепроверь себя»:

1. RU: «Система обнаружила повтор фрагмента «{X}». Не воспроизводи его. Продолжи со следующего смыслового шага.» / EN: «The system detected a repeated fragment "{X}". Do not reproduce it. Continue from the next distinct step.» — *внешний факт + явный запрет + указание направления.*
2. RU: «Обнаружено зацикливание. Дай финальный ответ одним абзацем без списков.» / EN: «A loop was detected. Give the final answer in a single paragraph, no lists.» — *смена формата ломает структурный луп.*
3. RU: «Стоп. Предыдущий вызов инструмента уже выполнен, результат получен: {result}. Используй его, не вызывай инструмент снова.» / EN: «Stop. The previous tool call already returned: {result}. Use it; do not call the tool again.» — *для tool-call-лупа: внешний факт о наличии результата.*
4. RU: «Wait. Зафиксирован повтор. Что должно быть иначе на этом шаге?» / EN: «Wait. A repetition was recorded. What must be different at this step?» — *«Wait» реактивирует коррекцию (Tsui 2025).*
5. RU: «Детектор повторов сработал. Сформулируй мысль другими словами и двигайся к завершению задачи.» / EN: «The repetition detector fired. Rephrase and move toward completing the task.» — *для семантического лупа.*
6. RU: «Достигнут предел повторов. Заверши ответ сейчас: приведи только итог и остановись.» / EN: «Repetition limit reached. Finish now: output only the conclusion and stop.» — *принудительная терминация.*
7. RU: «Инструмент {tool} с аргументами {args} уже вызывался {N} раз с тем же результатом. Смени стратегию или заверши.» / EN: «Tool {tool} with args {args} was already called {N}× with the same result. Change strategy or finish.» — *делает луп видимым in-context (alanwest).*
8. RU (для reasoning): «Рассуждение зациклилось. Прекрати анализ, дай ответ в \boxed{}.» / EN: «Reasoning looped. Stop analyzing, give the answer in \boxed{}.» — *обрывает `<think>`-петлю.*
9. RU: «Внешняя проверка: последние {N} строк идентичны. Пропусти их и перейди к невыполненной части задачи.» / EN: «External check: the last {N} lines are identical. Skip them and move to the unfinished part of the task.» — *внешний факт + смещение фокуса на прогресс.*

### (г) Что пробрасывать в настройки провайдеров превентивно (per-движок)

**llama.cpp / LM Studio / KoboldCpp:**
- DRY: `dry_multiplier=0.8, dry_base=1.75, dry_allowed_length=2, dry_penalty_last_n=-1`, breakers `\n : " * ; { }`.
- Порядок сэмплеров: `top_k;top_p;min_p;temperature;dry;typ_p` (DRY после temperature — совет Unsloth для квантов).
- `min_p=0.02–0.05`; `temperature=0.6` (reasoning) / `0.7` (общие); НЕ greedy.
- `repeat_penalty ≤1.1` (или выкл в агентных лентах).
- Обязательно `--jinja` для Qwen3/DeepSeek; проверять корректность шаблона.

**vLLM / SGLang:**
- Для Qwen3-Thinking: `temperature=0.6, top_p=0.95, top_k=20, min_p=0`, presence_penalty до 1.5 при лупах.
- KV-кеш не ниже q8_0 (избегать q4_0 cliff); при лупах на MoE — вернуть `kv-cache-dtype` в auto/bf16.
- Осторожно со speculative decoding/MTP + streaming (регрессии → лупы).

**Ollama:**
- DRY через `PARAMETER`; min_p; temperature как выше.

**Облачные (Claude/GPT/Gemini/DeepSeek) — вторично:**
- Только presence_penalty/frequency_penalty (нет DRY). presence_penalty 0.3–0.8 для чата; для structured output — 0 и полагаться на constrained decoding + программный детектор.

### (д) Tool-call-лупы — детекция и реакция (отдельно)

**Детекция:**
- Ключ = `(tool_name, hash(args))`. Считать вхождения.
- **«Луп без прогресса»: `same tool + same args + same output_hash` × N подряд (N=2–3).** Это надёжнее, чем просто повтор вызова, т.к. легитимный полинг меняет результат.
- Короткое окно после compaction/retry (armed guard): если тот же триплет повторяется в окне → abort с `compaction_loop_persisted`.

**Реакция (staged):**
1. При 2-м идентичном `(tool+args+result)` → инъекция шаблона #3/#7 (внешний факт: «результат уже есть»).
2. При 3-м → форсировать финализацию (шаблон #6) или suggest_pivot (предложить альтернативный тул).
3. При持续 повторе → abort шага, эскалация.

**Пороги из реальных фреймворков (для калибровки Intergentum) [код]:**
- **OpenHands Stuck Detector:** 4 одинаковых action-observation → stuck; 3 action-error → stuck; 3 monologue-сообщения; 6 ping-pong циклов.
- **LangChain AgentExecutor:** `max_iterations` дефолт 15.
- **OpenClaw:** boredom-window по последним N действиям, `(tool, args, result)` триплет.
- **Practice-эвристика (Medium):** same tool + similar inputs 2–3 раза → stop/switch; >2 ревизий плана → форсировать исполнение.

---

## Каверзы и ограничения (Caveats)
- **Нет единого «выключателя»:** поведенчески одинаковые лупы имеют разные механизмы (induction heads vs естественный повтор — Mahaut & Franzon 2504.01100), поэтому нужна многослойная защита.
- **Связь «квант → луп» — преимущественно фольклор.** Контролируемые замеры есть по деградации перплексии/сходства (q3, q4_0 KV cliff, 2-bit crash), но публичного бенча «loop-rate vs bit-width» нет. Относиться как к сильной гипотезе, не как к доказанному закону.
- **Пороги детектора — компромисс.** ≥20 символов × 5 повторов (NPG-Muse) минимизирует false positive, но может пропустить ранний луп; агрессивные пороги ловят раньше ценой ложных срабатываний на коде/таблицах. **Калибровать на своих логах.**
- **repetition_penalty не универсален** и вреден для форматов; DRY лучше, но и он не «серебряная пуля» (в структурной генерации под грамматикой ни один penalty не помогает — нужен либо контроль whitespace-паттерна, либо программный детектор).
- **Embedding-детекция перифраз** дорога и плохо калибруется (негативный результат сообщества) — применять точечно, только межсообщенчески.
- **Self-correction:** просьбы «перепроверь себя» не работают и могут ухудшить результат (Huang et al. 2024); работает только внешний факт (self-correction blind spot, Tsui 2025).
- Часть числовых порогов (OpenHands, TokenCircuit, tool-loop-guard, LangChain) взяты из кода/доков фреймворков — это **инженерные дефолты [код/фольклор], а не результат контролируемых экспериментов.**

---

## Ключевые источники по разделам

**Академические [замер]:** Holtzman et al., ICLR 2020 (nucleus sampling, arXiv/OpenReview); Welleck et al. 2019 (unlikelihood, arXiv:1908.04319); Xu et al., NeurIPS 2022 «Learning to Break the Loop» + DITTO (arXiv:2206.02369); Nguyen et al. 2024 «Turning Up the Heat: Min-p» (arXiv:2407.01082); «Look-back Decoding» (EMNLP 2023); contrastive search/decoding (Su & Collier 2022, Li et al. 2023); Huang et al., ICLR 2024 «LLMs Cannot Self-Correct Reasoning Yet» (arXiv:2310.01798); Tsui 2025 «Self-Correction Bench» (arXiv:2507.02778); Mahaut & Franzon 2504.01100; NPG-Muse arXiv:2508.20373 (suffix-automaton детектор); Wang/Zou/Min arXiv:2512.04419 (production repetition); LLMC benchmark arXiv:2405.06001; квант-бенч arXiv:2601.14277.

**Практические — сэмплеры [замер/код]:** DRY (llama.cpp server/completion README; koboldcpp PR #982; vLLM PR #11368; p-e-w discussion oobabooga #5677); XTC (oobabooga PR #6335); min_p paper repo; llama.cpp discussion #9660 (дефолты сэмплеров).

**Практические — баги/шаблоны/кванты [репорт/фольклор]:** llama.cpp issues #11866, #11402, #19647, #20305 (jinja/шаблоны); unsloth GLM-4.5-Air discussion #9; ollama issue #15502 (grammar+repetition); netclaw troubleshooting; David Vassallo blog (Qwen3.6-35B); eugr/spark-vllm-docker #115; llama.cpp discussion #20969; localbench/inventivehq KV-cache benchmark; HF discussions Qwen3-30B-A3B/Qwen3.5-27B (presence_penalty, YaRN).

**Практические — агентные лупы [код/фольклор]:** OpenHands Stuck Detector (docs + source); OpenClaw/zeroclaw loop-detection (#2152); tool-loop-guard, TokenCircuit, LoopGain (DEV Community / GitHub); AWS «why agents fail» (Strands); LangChain AgentExecutor `max_iterations`; вендорские карточки Qwen3 / DeepSeek-R1 (temperature/presence_penalty против лупов).