<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
> **Приложение Intergentum: ресерч «таксономии классов задач» для маппинга задача→тир** (Opus deep research, 04.08.2026). Статус: топливо/обоснование. Ключевое: двухосевая декларация (операция × сложность), тир = флор + максимум сигналов, критика task-routing нейтрализована декларативностью (класс объявляет роль, не рантайм-классификатор). Потребители: методология create_agent (арх ролей §7 v26.47), стоковые роли, селекторы. При конфликте с арх-доками побеждает арх-док.

# Таксономии и классификации «классов задач» для LLM применительно к декларативному маппингу «класс задачи → тир модели» в агентной системе

## TL;DR
- **Единой канонической таксономии «классов задач» для выбора модели не существует**; на практике сходятся два ортогональных уровня — «операция/действие» (суммаризация, извлечение, генерация кода, планирование…) и «предметный домен» (legal/finance/medical/code), закреплённые в Domain–Action taxonomy из Arch-Router (arXiv:2506.16655) — плюс независимая ось «сложность/глубина рассуждения», которую и стоит держать отдельным измерением, а не смешивать с типом операции.
- **Разрыв между мелкой (≈4–8B) и флагманской моделью резко зависит от класса**: на извлечении/классификации/суммаризации он мал (единицы процентов/F1), на многошаговом рассуждении, математике и длинногоризонтных агентных задачах — катастрофичен (15–40 п.п.); это и есть эмпирическая опора для маппинга «класс → тир».
- **Главное ограничение подхода задокументировано первоисточниками**: (а) Arch-Router прямо критикует task-based routing за хрупкость на размытых и многотуровых запросах; (б) внутриклассовая дисперсия сложности (IRT-difficulty внутри одного типа задачи) часто сопоставима с межклассовой, поэтому «класс → тир» задаёт лишь нижнюю границу тира, а не точный выбор. Для холодного старта это приемлемо, но требует fallback-класса и механизма эскалации.

## Key Findings

1. **Роутерные таксономии.** Arch-Router (Katanemo, arXiv:2506.16655, 19 июн 2025) вводит двухуровневую **Domain–Action taxonomy** — именно тот формат, что нужен для ручного декларативного описания. LiteLLM `complexity_router` использует 4 тира **SIMPLE/MEDIUM/COMPLEX/REASONING** с явными весами измерений. Оба — прямые прототипы для конфига.
2. **Бенчмарковые таксономии** дают готовые перечни классов: MT-Bench (8 категорий), BFCL (иерархия simple/multiple/parallel/multi-turn/relevance/irrelevance), GAIA (3 уровня сложности), RouterBench (categories датасетов).
3. **NLP-таксономии** (Super-NaturalInstructions — 76 типов, FLAN — 12 кластеров, Dolly — 7 категорий) — источник «операционных» классов из практики разметки.
4. **Эмпирическая карта реального спроса** — Anthropic Economic Index/Clio (O*NET + bottom-up таксономия) показывает, ЧТО люди реально просят.
5. **Замеры разрыва по классам** дают конкретные цифры для назначения тиров.
6. **Агентные подтаксономии** (MAST — 14 режимов провала) показывают, какой шаг ломается первым при даунгрейде.
7. **Пределы подхода** — критика task-based routing и внутриклассовая дисперсия.

## Details

### 1. Существующие таксономии задач — карта

#### 1.1 Роутерные таксономии (первоисточники)

**Arch-Router — Domain–Action Taxonomy [подтверждено статьёй arXiv:2506.16655].**
Двухуровневая иерархия: **Domain** — «высокоуровневый тематический контекст запроса» (примеры из статьи: legal, finance, healthcare, programming, travel); **Action** — «конкретная операция, которую хочет пользователь» (примеры: summarization, code generation, translation, booking appointment, image editing, code explanation). Дословная мотивация авторов: разделение Domain и Action «avoids an unwieldy flat list of composite labels (e.g., finance summarization and legal advice) and introduces a natural fallback. If a query is too vague to match an Action, the router can still resolve the Domain». Политики задаются на естественном языке (`{"name": ..., "description": ...}`), маппинг политики→модель делается отдельной функцией T, которую можно править без переобучения роутера. Пример из репозитория katanemo (Ollama): маршруты `medical`, `emotional`, `activity` с NL-описаниями, выход — `{"route": "route_name"}`. Это **ровно декларативный ручной формат**, идеально подходящий под требование заказчика (класс известен заранее). Модель — Arch-Router-1.5B на базе Qwen2.5-1.5B, обучена на 43k примеров, средняя латентность ~51ms; в статье заявлена **общая точность роутинга 93.17%** (span-level 94.98%, full-conversation 88.48%), что в среднем на **+7.71% выше**, чем у GPT-4o и Claude-3.7-Sonnet в задаче matching human preferences [замер вендора].

**LiteLLM `complexity_router` [подтверждено доками docs.litellm.ai/docs/proxy/auto_routing и кодом router_strategy/complexity_router].**
4 тира: **SIMPLE / MEDIUM / COMPLEX / REASONING**, каждый маппится на модель (или пул моделей для random-pick). Скоринг — эвристический, без внешних API-вызовов, <1ms overhead. Ключевые параметры:
- **tier_boundaries** (нормализованные баллы): дефолтные `simple_medium: 0.15`, `medium_complex: 0.35`, `complex_reasoning: 0.60`.
- **dimension_weights** (должны суммироваться ≈1.0): `tokenCount: 0.10`, `codePresence: 0.30`, `reasoningMarkers: 0.25`, `technicalTerms: 0.25`, `simpleIndicators: 0.05`, `multiStepPatterns: 0.03`, `questionComplexity: 0.02`.
- **token_thresholds**: `simple: 15` (ниже — «short»), `complex: 400` (выше — «long»).
- **reasoning_keywords** (дефолт): `step by step`, `think through`, `analyze`. **code_keywords**: `function`, `class`, `def`, `async`, `database`.
- **keyword_tier_rules** — правила прогоняются ДО скорера; при нескольких совпадениях эскалация к высшему тиру (порядок правил не меняет поведение). Пример: `["hi","hello","thanks"] → SIMPLE`, `["kubernetes","k8s","istio"] → REASONING`. Поддерживается `semantic_keyword_matching` с эмбеддингами (MAX-агрегация, чтобы одно сильное совпадение не размывалось).
- **default_model** — fallback, если тир не определён.
Это второй прямой прототип: **комбинация enum-тиров + keyword-rules + весов измерений**. Отдельный кейс из блога LiteLLM (auto-router-cost-quality-benchmark): для Claude Code раскладка SIMPLE→haiku, MEDIUM→sonnet, COMPLEX+REASONING→opus дала «Cut 75% Claude Code cost with near frontier model quality» [замер вендора].

**Коммерческие роутеры [подтверждено доками вендоров, разведано субагентом].**
- **OpenRouter Auto Beta** (`openrouter/auto-beta`) — единственный публично документированный «task type rankings»-роутер: «A fast, lightweight classifier assigns each prompt one of ~30 fine-grained task types — for example `code:debugging`, `agent:multi_step_planning`, `qa_knowledge`, `math`, `customer_support`, or `research_report`». Затем смотрит на «Share of Spend» комьюнити за trailing-7-day окно для этого типа. Полный список ~30 типов в доках не перечислен. Классификация — авто из промпта. Прежний `openrouter/auto` (на NotDiamond) помечен Deprecated и не публиковал названий категорий («task type» упоминался лишь как общий фактор).
- **Requesty** — публикует явные категории, авто-классификация за ~50ms: «automatically classifies each task (code, chat, SQL, creative writing, etc.)». Метки комбинируют задачу × размер: `chat_small`, `code_medium`, `sql`, `creative_long`, `image_insight`. Приводит confidence-splits (напр. для «title for a blog post»: Copywriting 57% / Specific Format 39% / Brainstorming 3%).
- **NotDiamond, Martian, Unify** — НЕ публикуют фиксированного набора категорий; используют обучаемый предиктор (meta-model / нейронный scorer), где «задача» задаётся загруженным пользователем eval-датасетом. Для холодного старта без данных это неприменимо напрямую.
- **Portkey** — НЕ делает авто-классификацию задачи вовсе; conditional routing работает по user-declared метаданным/параметрам (`metadata.*`, `params.*`, операторы `$eq/$and/$or/$regex`). Собственный блог Portkey прямо говорит: определение задачи — ответственность разработчика (keyword matching / upstream-теги в metadata / малый классификатор). Это **чистый пример user-declared подхода** — ближе всего к декларативной модели заказчика.

**RouteLLM / RouterBench — на чём мерялись [подтверждено arXiv:2403.12031].**
RouterBench (Martian + лаб. Keutzer, UC Berkeley): 405,467 инференс-результатов, 11 моделей, задачи из 8 датасетов, покрывающих домены: **commonsense reasoning, knowledge-based understanding (MMLU), conversation (MT-Bench), math (GSM8K), coding (MBPP), RAG**, плюс HellaSwag, Winogrande, ARC. Т.е. «классы» здесь = стандартные академические датасеты, а не операционные категории. RouteLLM (LMSYS) обучался на данных Chatbot Arena preference. Arch-Router прямо критикует этот подход (см. раздел 6).

#### 1.2 Бенчмарковые таксономии как источник классов

**MT-Bench — 8 категорий [подтверждено arXiv:2306.05685, LMSYS blog].** Writing, Roleplay, Extraction, Reasoning, Math, Coding, Knowledge I (STEM), Knowledge II (humanities/social science). Категории выведены из анализа реальных промптов Chatbot Arena за 2 месяца — то есть эмпирически обоснованный минимальный набор «чат-классов». Замечено: у слабых открытых моделей резкий спад качества со 1-го на 2-й тур диалога, у сильных проприетарных — стабильность.

**BFCL v3/v4 — иерархия категорий tool-calling [подтверждено доками BFCL, arXiv].** Группы: **AST_NON_LIVE** (simple, multiple, parallel, parallel_multiple, java, javascript), **AST_LIVE** (live_simple, live_multiple, live_parallel, live_parallel_multiple), **RELEVANCE** (irrelevance, live_relevance, live_irrelevance), **MULTI_TURN** (multi_turn_base, multi_turn_miss_func, multi_turn_miss_param, multi_turn_long_context), в v4 добавлены **Memory** (memory_kv, memory_rec_sum, memory_vector) и agentic. Это готовая подтаксономия «классов вызова тула», ортогональная и очень практичная для агентной системы. Замер (arXiv:2604.08388, Goedel-Prover-V2-32B): base-модель даёт **0.00 на multi_turn** и memory, но 46.5 на simple_python — иллюстрация того, что multi-turn tool-use — отдельный тяжёлый класс.

**GAIA — 3 уровня сложности [подтверждено arXiv:2311.12983]:** Level 1 (≤5 шагов, минимум тулов), Level 2 (5–10 шагов, несколько тулов), Level 3 (длинное планирование, сложная интеграция тулов). Разрыв «человек vs агент» огромен: в оригинальной статье (Table 1) **люди — 91.0% в среднем** (L1 93.9 / L2 91.8 / L3 87.3) против **GPT-4 с плагинами — 14.6%** (L1 30.3 / L2 9.7 / **L3 0.0**), дословно: «human respondents obtain 92% vs. 15% for GPT-4 equipped with plugins». Level 1–2 «решены» фронтир-системами к 2026, Level 3 всё ещё проваливается большинством. Это ось «глубины/горизонта», не операции.

**HELM, BIG-bench, MMLU/MMLU-Pro** — источники «предметных» и «сценарных» классов. MMLU — 57 предметов, сгруппированы в STEM / humanities / social sciences / other. BIG-bench — task keywords (важно: анализ Wei 2022 показал, какие keyword-категории дают «emergent» скачки — см. раздел 3). HELM — набор сценариев × метрик (аспекты: accuracy, calibration, robustness, fairness, toxicity, efficiency).

#### 1.3 NLP-таксономии задач

**Super-NaturalInstructions — 76 типов задач [подтверждено arXiv:2204.07705, ACL 2022].** 1,616 задач, 76 broad task types. Дословно перечислены как «including but not limited to classification, extraction, infilling, sequence tagging, text rewriting, text composition». Сгруппированы в укрупнённые категории (Classification, Extraction, …). Предшественник — Natural Instructions v1 с 6 ядровыми категориями по природе input→output-трансформации.

**FLAN — 12 task clusters / 62 датасета [подтверждено arXiv:2109.01652].** Кластеры: NLI, reading comprehension, closed-book QA, commonsense reasoning, coreference resolution, translation, sentiment analysis, paraphrase detection, struct-to-text, summarization, и др. Важный негативный результат: instruction-tuning НЕ помогает на задачах, идентичных языковому моделированию (commonsense/coreference как sentence completion) — то есть «класс задачи» предсказывает не только тир, но и применимость самого подхода.

**Dolly (Databricks) — 7 категорий из практики разметки:** brainstorming, classification, closed QA, generation, information extraction, open QA, summarization. Это буквально «классы задач» из реальной инструктажной разметки — компактный, покрывающий набор, удобный для декларативного конфига.

#### 1.4 Эмпирическая карта реального спроса — Anthropic Economic Index / Clio

[подтверждено anthropic.com и arXiv:2503.04761, 2511.15080]. Clio маппит ~1 млн разговоров с Claude на **O*NET** (~18,000/20,000 задач Минтруда США), агрегирует в occupations и occupation groups (SOC). Плюс **bottom-up таксономия запросов** (Claude строит её сам, для запросов, не влезающих в O*NET). Ключевые факты: доминирует **«Computer and Mathematical» — 37.2% всех запросов к Claude** (модификация ПО, отладка кода, сетевой troubleshooting), второе место — «arts, design, sports, entertainment, and media» с 10.3%. В мартовском релизе 2026: из **17,998 O*NET-задач 16,644 (92.5%) показали нулевое использование Claude**, только 1,354 (~7.5%) — заметное. Навыки: высокое присутствие critical thinking, writing, programming; низкое — физические. Также видно смещение выбора тира по домену: платные пользователи Claude.ai выбирают Opus для 55% задач Computer & Mathematical (+4.4 п.п. к среднему 51%). Это карта того, ЧТО реально просят, полезная для приоритизации классов, но сама O*NET слишком дробна для маппинга на тиры.

#### 1.5 Когнитивные таксономии

**Bloom's taxonomy применительно к LLM [подтверждено arXiv-работами].** Уровни (revised): Remember, Understand, Apply, Analyze, Evaluate, Create. Есть работы, применяющие её к оценке LLM: анализ COLING 2025 (Liu et al.) по 12 бенчмаркам показал «consistent performance degradation as cognitive complexity increases» — LLM лучше на Remember/Understand, хуже на Evaluate/Create. **BloomAPR** (arXiv:2509.25465) даёт цифру: 81% на уровне Remember против 43% на Apply — падение в 38 п.п. между запоминанием и применением. LawBench свёл Bloom к 3 уровням (memorization/understanding/application). Bloom можно использовать как **прокси-ось глубины рассуждения** в декларации, но это исследовательский, не индустриальный стандарт для роутинга. Webb's Depth of Knowledge и single-hop vs multi-hop — родственные оси глубины.

### 2. Какие оси реально ортогональны и предсказывают тир

Сводя первоисточники, независимыми (ортогональными) осями являются:
- **(а) Операция/действие** — Arch-Router Action, Dolly-категории, Super-NatInst типы. Что делается с текстом.
- **(б) Предметный домен** — Arch-Router Domain, MMLU-предметы, O*NET/SOC. О чём текст.
- **(в) Сложность/глубина рассуждения** — LiteLLM тиры, GAIA-уровни, Bloom, IRT-difficulty, single/multi-hop. Сколько шагов и какого уровня.
- **(г) Технические требования** — окно контекста, модальность, структурный вывод, tool-calling, латентность. Это «карточка модели» заказчика, отдельная от семантики задачи.
- **(д) Роль в агентной иерархии** — оркестратор/планировщик/воркер/верификатор/суммаризатор (см. раздел 4).

**Что лучше предсказывает разрыв качества (marginal gain)?** Работы, использующие ось (в) сложность, показывают, что именно она — сильнейший сигнал:
- **RouteLMT** (Luo et al., 2026) идентифицирует «marginal gain, i.e., the large model's improvement over the small model, as the optimal signal for routing decisions» — то есть напрямую моделирует разрыв, а не тип задачи [подтверждено survey arXiv:2603.04445].
- **IRT-Router** (Song et al., arXiv:2506.01048) через Item Response Theory разделяет «ability» модели и «difficulty»+«discrimination» запроса — difficulty оказывается центральной переменной, а не категория.
- **InferenceDynamics** (arXiv:2505.16303, ACL 2026) профилирует модели по **capability × knowledge** (две отдельные оси = операция и домен); Mixed Routing дал 74.55% против лучшей одиночной модели 73.33% (+1.28 п.п.) на их evaluation set — то есть комбинация осей чуть лучше любой одной.
- **EmbedLLM, TagRouter, P2L, RadialRouter** — разные способы кодировать те же оси; общий вывод survey: oracle-роутеры бьют лучшую одиночную модель на 10–20 п.п., но практические классификаторы лишь приближаются к ней, иногда с отрицательным приростом (Srivatsa et al., 2024) — планка предсказательной силы категории невысока.

Вывод: **ось «сложность/глубина» предсказывает marginal gain лучше, чем «операция» или «домен» по отдельности**; операция и домен полезны как модификаторы (напр. «код» и «математика» смещают порог тира вверх). Это прямо оправдывает гибрид Arch-Router-стиля (Domain–Action) + LiteLLM-стиля (тиры сложности).

### 3. Замеры «разрыва по классам задач» — конкретика

**Где мелкая модель ≈ флагман:**
- **Извлечение/структурированное извлечение.** Indico Data LLM-бенчмарк: Gemini 1.5 Flash и GPT-4o-mini «trailing their larger counterparts by less than 5 F1 points on the extraction tasks», при цене <1/50–1/100 флагмана [замер вендора]. При этом на сложном CORD-извлечении сохранялся разрыв ~40 F1 даже после декомпозиции — то есть внутри «извлечения» есть тяжёлый хвост.
- **Классификация/NER.** Специализированные малые энкодерные модели (GLiNER/GLiREL) дают сильные zero-shot результаты на FewRel/WikiZSL, конкурируя с фронтиром; на клинической классификации разрыв GPT-4 vs слабых узок (0.84 vs 0.74–0.77 accuracy — arXiv:2401.10995).
- **Суммаризация.** German public-sector бенчмарк MÖVE (arXiv:2606.13111): в topic extraction **Gemma2 9B (Small) заняла 1-е место (0.671)**, обойдя GPT-4o (0.641, 3-е). Прямая цитата: «model size appears to have a stronger effect on QA than on summarization, with small models showing a larger performance gap [only] relative to large models [on QA]». Клиническая суммаризация MIMIC-IV (PMC12872987): Gemma-3-27B лидирует в extractive.
- Обобщающий индустриальный замер (masterprompting.net, 2026): «For the top three task types — JSON extraction, simple code completion, and intent classification — SLMs are within 3–8 percentage points of frontier models» [практика/агрегатор].

**Где разрыв катастрофичен:**
- **Многошаговое рассуждение и длинные суммаризации.** Тот же источник: «For long-document summarization and multi-step reasoning, the gap jumps to 15–20 points» [практика].
- **Длинногоризонтные агентные задачи.** GAIA Level 3 — большинство фронтир-агентов проваливаются; open-source агенты дают одиночные проценты (Eliza: Level 3 = 4.36%, Level 1 = 32.21%). BFCL multi-turn: base-модели ≈0%, и даже сильные фронтир-модели резко падают (Gemini-2.5-Pro 36% multi-turn-base против 85%+ на single-turn).
- **Математика.** GSM8K/MATH — классические «emergent» задачи (см. ниже).

**Emergent abilities — где кривая плоская, где резкая [подтверждено arXiv:2206.07682, 2304.15004].**
- Wei et al. (2022): доля «emergent» задач максимальна для keyword-категорий multi-step, где нужен цепочечный вывод. Дословно про плоские кривые: «visual reasoning has the largest fraction of tasks with flat scaling curves (8/13)… Other categories with a large fraction of flat scaling curve tasks are non-language, repeated interaction, context length, computer code, and multi-step».
- Schaeffer et al. «Are Emergent Abilities a Mirage?» (NeurIPS 2023): >92% «emergent» способностей на BIG-Bench появляются лишь под нелинейными/разрывными метриками (exact match). **Практический вывод для маппинга:** резкий скачок возникает там, где задача требует правильности ВСЕХ шагов (AND-композиция): вероятность успеха на длинной цепочке = произведение пошаговых, поэтому агентные/математические задачи с exact-match дают резкий порог тира, а суммаризация/классификация с «мягкими» метриками — плавную кривую (мелкая модель деградирует мягко). Это фундаментальное обоснование, почему «класс → тир» работает жёстко для reasoning/agentic и мягко для generation/extraction.

### 4. Классы задач специфично для агентных систем

**Подтаксономия шагов агентного пайплайна** (сводя практику): планирование/декомпозиция; выбор тула и формирование аргументов; интерпретация результата тула; суммаризация/компрессия контекста; верификация/критика/self-review; финальный синтез; форматирование; маршрутизация/диспетчеризация.

**Какой шаг ломается первым при даунгрейде?**
- **Планирование/декомпозиция — самый чувствительный.** Практика (mbrenndoerfer.com): «decomposition… is the step that most strongly determines whether the plan will succeed. A bad decomposition cannot be rescued by a good executor». Работа «World-Model Collapse as a Phase Transition» (arXiv:2606.31399) даёт механистический вывод: «World-state collapse appears before plan collapse» — сначала рушится удержание состояния мира, потом план; ось нагрузки — cardinality состояния и плотность зависимостей.
- **MAST — 14 режимов провала [подтверждено arXiv:2503.13657, Cemri et al., NeurIPS 2025].** 1642 execution traces, 7 фреймворков, κ=0.88, доля провалов по системам 41–86.7%. 3 категории с долями: **Specification / System Design Issues — 41.77%**, **Inter-Agent Misalignment — 36.94%**, **Task Verification — 21.30%**. Полный список FM:
  - FC1 System Design: FM-1.1 Disobey Task Specification (самый частый одиночный режим, ~11.8–15.2%), FM-1.2 Disobey Role Specification, FM-1.3 Step Repetition (~15.7%), FM-1.4 Loss of Conversation History, FM-1.5 Unaware of Termination Conditions (~12.4%).
  - FC2 Inter-Agent Misalignment: FM-2.1 Conversation Reset, FM-2.2 Fail to Ask for Clarification, FM-2.3 Task Derailment, FM-2.4 Information Withholding, FM-2.5 Ignored Other Agent's Input, FM-2.6 Reasoning-Action Mismatch.
  - FC3 Task Verification: FM-3.1 Premature Termination (6.2%), FM-3.2 No/Incomplete Verification (8.2%), FM-3.3 Incorrect Verification (9.1%).
  - Ключевой замер (arXiv:2601.17915, IBM+Berkeley): FM-3.3 Incorrect Verification даёт **наибольший разрыв между провальными и успешными трассами** (напр. 66% vs 14% для Gemini-3-Flash) — то есть верификация — самый «дискриминирующий» шаг, где сила модели решает исход. Также важно: GPT-4o в MetaGPT давал существенно меньше FC1/FC2-провалов, чем Claude 3.7 Sonnet — то есть провалы зависят и от конкретной модели, не только тира.
  - Вывод MAST для заказчика: **планирование и верификация — кандидаты на высший тир; интерпретация результата тула и форматирование — на низший.**

**Практики тиринга в orchestrator-worker [подтверждено блогами Anthropic и вторичными]:**
- Anthropic multi-agent research (Engineering blog, июнь 2025): lead-агент (Opus 4) планирует и синтезирует, субагенты (Sonnet 4) исполняют параллельно, отдельный citation-проход. Замер: мульти-агент с Opus-lead + Sonnet-субагентами **обошёл одиночный Claude Opus 4 на 90.2%** на их internal research-eval, ценой **~15× токенов** относительно обычного чата; при этом объём потраченных токенов сам по себе объясняет 80% дисперсии качества. Claude Code: read-only агент **Explore на Haiku** для быстрого поиска по кодовой базе.
- **SPOQ** (arXiv:2606.03115) даёт явную таблицу тиров: Worker=Opus (исполнение), Reviewer=Sonnet (QA), Investigator=Haiku (триаж падений сборки) — и явно объявляет её платформо-независимой capability-mapping (Claude Opus/Sonnet/Haiku ≈ OpenAI GPT-4/GPT-4-turbo/GPT-3.5 ≈ Gemini Ultra-Pro/Pro/Flash).
- Augment Code guide: Opus 4.6 — координация, Sonnet 4.6 — имплементация, Haiku 4.5 — навигация по файлам, GPT-5.2 — ревью; предупреждение: единая модель на все роли одновременно переплачивает на простом и недотягивает на сложном.

### 5. Как таксономию задают технически в декларативных системах

Форматы (плюсы/минусы для холодного старта, где данных нет):
- **Natural-language policy (Arch-Router).** `{"name","description"}` на естественном языке. Плюс: не требует обучения, интерпретируемо, легко добавлять маршруты, есть естественный fallback на Domain. Минус: нужна модель-роутер для рантайм-классификации — но в системе заказчика класс известен заранее, поэтому NL-описание используется как **документация/валидация**, а не для рантайм-парсинга. **Оптимально для холодного старта.**
- **Enum-теги (LiteLLM тиры, Requesty, OpenRouter Auto Beta).** Жёсткий список (SIMPLE/…/REASONING или code/chat/sql). Плюс: детерминизм, тривиальный маппинг на тир. Минус: закрытый набор, нет градаций внутри тега.
- **Keyword rules (LiteLLM keyword_tier_rules).** Плюс: 0-latency, прозрачно. Минус: хрупко на перефразировках (частично лечится semantic matching с эмбеддингами).
- **Embedding-прототипы (OrchestraLLM, semantic keyword matching).** Плюс: устойчивость к формулировкам. Минус: нужны эталонные примеры (мини-данные), т.е. не чистый холодный старт.
- **JSON-schema аннотации / metadata (Portkey).** User-declared метаданные + условные правила. Плюс: полностью декларативно, класс объявляется явно (совпадает с моделью заказчика). Минус: сам шлюз не классифицирует — но это и не нужно.

**Fallback-класс.** Arch-Router встраивает его архитектурно (Domain-level, если Action не распознан). LiteLLM — `default_model`. **Рекомендация:** обязательный класс `general/other` → средний тир (не самый дешёвый, чтобы «непонятная» задача не проваливалась), с логированием для последующей ручной доклассификации.

### 6. Провалы и критика подхода «класс → тир»

**Прямая критика task-based routing (Arch-Router) [подтверждено статьёй].** Дословно: task-based подходы «struggle in settings where task boundaries blur or overlap. They are particularly brittle in multi-turn interactions, where the user's intent may evolve or drift, requiring adaptive reclassification that most static routers are not designed to handle without retraining or manual intervention». **Важно для заказчика:** эта критика бьёт по РАНТАЙМ-классификации промпта, а не по декларативному объявлению класса из роли агента. Поскольку в системе заказчика класс задаётся ролью/декларацией и не дрейфует внутри одного субагента, главный аргумент Arch-Router против task-routing здесь **нейтрализуется архитектурно** — это сильный довод в пользу подхода заказчика.

**Внутриклассовая дисперсия сложности — фундаментальный предел.** IRT-работы (IRT-Router, «Agent psychometrics» arXiv:2604.00594, «What Ingredients…» arXiv:2106.00794) показывают, что difficulty — свойство КОНКРЕТНОГО экземпляра, не класса; внутри одного датасета/типа разброс difficulty большой, и «discrimination»-параметр (насколько пример разделяет сильные и слабые модели) сильно варьирует внутри класса. Внутри «кодинга» дисперсия сложности огромна (от «переименуй переменную» до «спроектируй распределённый консенсус»). Прямого числа «внутриклассовая дисперсия > межклассовой» в найденных источниках нет [гипотеза, косвенно подтверждённая IRT-данными], но направление однозначно: **категория задаёт лишь нижнюю границу требуемого тира, конкретный экземпляр может требовать больше.** Практическое следствие: маппинг «класс → тир» надёжен как ФЛОР (минимальный тир), но должен сопровождаться механизмом эскалации (детектор провала/каскад — вне рамок этого ресёрча, но необходим).

**Смешанные запросы.** Один запрос = несколько классов (Requesty честно показывает confidence-splits 57/39/3). При декларативном подходе это решается тем, что субагент имеет ОДНУ роль → один класс; композитные запросы декомпозируются оркестратором на моно-классовые подзадачи.

## Recommendations

**Этап 1 (холодный старт, MVP) — минимальный набор классов.** Рекомендую **двухосевую декларацию**, повторяющую Arch-Router + LiteLLM, но адаптированную под известность класса:

1. **Ось «операция» (обязательная, ~8–10 значений)** — на базе пересечения Dolly + MT-Bench + Arch-Router Action, как наиболее эмпирически обоснованных компактных наборов:
   - `extraction` (извлечение/парсинг/NER) → **низкий тир** (4–8B достаточно; разрыв <5 F1). Ломается ниже порога на: сложных вложенных схемах, длинных документах.
   - `classification` → **низкий тир**. Ломается на: тонких доменных различениях, многоклассовости с редкими классами.
   - `summarization` → **низкий–средний тир** (малые модели часто не хуже; но длинные документы → средний). Ломается на: длинном контексте >32–64K, фактологической точности.
   - `format_transform` (переформатирование, JSON-вывод, редактура) → **низкий тир**.
   - `generation` (написание текста, короткий код) → **средний тир**.
   - `code_generation` (нетривиальный код) → **средний–высокий тир**.
   - `reasoning_math` (математика, многошаговый логический вывод) → **высокий тир** (emergent, резкий порог).
   - `planning_decomposition` → **высокий тир** (ломается первым при даунгрейде).
   - `verification_critique` → **высокий тир** (самый дискриминирующий шаг по MAST FM-3.3).
   - `tool_interpretation` (интерпретация результата тула, диспетчеризация) → **низкий–средний тир**.
2. **Ось «сложность» (обязательная, 3 значения)** — как модификатор тира поверх операции, в стиле LiteLLM/GAIA: `single_step` / `multi_step` / `long_horizon`. Она сдвигает тир вверх независимо от операции.
3. **Ось «домен» (опциональная тег-строка)** — legal/finance/medical/code/general; используется только для (а) выбора доменно-специализированной модели если есть, (б) повышения тира в высокорисковых доменах.
4. **Технические требования — НЕ класс задачи, а фильтр по «карточке модели»** (окно контекста, модальность, structured output, tool-calling): держать отдельной осью-селектором, как уже устроено у заказчика.
5. **Роль в иерархии — вывести тир по умолчанию из роли:** orchestrator/planner → высокий; verifier/critic → высокий; worker → по операции; summarizer/formatter → низкий. Опора: Anthropic (Opus-lead/Sonnet-worker/Haiku-explore), SPOQ (Opus/Sonnet/Haiku).

**Обоснование «почему именно столько»:** MT-Bench эмпирически свёл реальный чат-спрос к 8 категориям; Dolly-разметка — к 7; Arch-Router показал, что 2 уровня (domain+action) — оптимум выразительности/простоты. ~10 операций + 3 сложности + опц. домен = достаточная гранулярность без комбинаторного взрыва плоских меток (которого Arch-Router явно советует избегать).

**Какие оси схлопнуть, какие держать раздельно:**
- **Держать раздельно:** операция ⟂ сложность ⟂ технические требования. Это доказанно ортогональные и по-разному влияющие на выбор оси (сложность → тир, операция → тип модели, тех.требования → фильтр).
- **Схлопнуть:** «домен» в большинстве случаев можно схлопнуть в операцию/оставить опциональным тегом — он слабо предсказывает тир сам по себе (кроме высокорисковых доменов и наличия спец-моделей).
- Не создавать композитных плоских меток («finance_summarization») — прямой антипаттерн по Arch-Router.

**Этап 2 (после накопления трасс) — калибровка порогов.** Когда появятся логи: (1) для каждого класса замерить фактический разрыв тиров на своих задачах (мини-eval в стиле RouterBench/AIQ); (2) снизить тир там, где мелкая модель не проигрывает (переплата за флагман «доказуемо бессмысленна» — по вашим данным, аналогично Indico/MÖVE); (3) добавить детектор провала/каскадную эскалацию для классов с высокой внутриклассовой дисперсией (code_generation, reasoning_math). **Порог перехода к обучаемому роутеру:** когда объём однородного трафика на класс превысит ~тысячи размеченных исходами примеров — тогда IRT-Router/InferenceDynamics-подход начнёт бить статический маппинг (survey: oracle +10–20 п.п. headroom).

**Бенчмарки для проверки тиров при закупке моделей:** BFCL (tool-calling по категориям), GAIA-уровни (агентная сложность), MT-Bench (операции), MMLU-Pro (домены). Различать заявленное вендором и независимые замеры.

## Caveats
- **Даты и версии:** Arch-Router — 19 июн 2025; MAST/Cemri — arXiv:2503.13657, принят на NeurIPS 2025 (1642 трассы, κ=0.88); InferenceDynamics — ACL 2026; LiteLLM complexity_router — активно менялся (Auto Router v2, дефолтные веса могут отличаться между версиями, проверяйте актуальный код). Числовые доли MAST слегка разнятся между версиями препринта (41.77/36.94/21.30 против 44.2/32.3/… в производных работах) — приведены оба.
- **Вендорские замеры vs независимые:** цифры «−75% cost», «+90.2%», «<5 F1» — из блогов вендоров (Anthropic, LiteLLM, Indico) и содержат маркетинговую рамку; независимые академические замеры (MÖVE, MIMIC-IV, emergent-abilities-работы) надёжнее для абсолютных выводов.
- **Внутриклассовая дисперсия:** прямого числового доказательства «внутри > между» в открытых источниках не найдено; вывод опирается на IRT-теорию и косвенные данные. Это ключевой риск подхода — закладывайте эскалацию.
- **Модельные слаги и цены** (Opus 4.x, GPT-5.x, Haiku 4.5 и т.п.) в источниках 2026 г. быстро устаревают; для маппинга используйте абстрактные тиры (T0/T1/T2/T3), а конкретные модели подставляйте через карточку.
- **OpenRouter Auto (NotDiamond)** помечен Deprecated; полный список ~30 task types Auto Beta не опубликован — доступны лишь 6 примеров.
- Ряд агрегаторов (emergentmind, futureagi, beehiiv, masterprompting) — вторичные источники; их числа помечены как [практика/агрегатор] и требуют перепроверки по первоисточнику перед использованием в проде.