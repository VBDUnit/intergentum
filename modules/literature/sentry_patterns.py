# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""RU/EN phrase catalogue adapted from the supplied slop_sentry.py."""
import re

# Allow the start of quoted dialogue. Only a short pair can bridge adjacent lines.
SHORT_CONTRAST = (
    (re.compile(r"""(?:^|(?<=[.!?]))[ \t]*(?:[—–-][ \t]+)?(?:[«“"‘][ \t]*)?не[ \t]+[а-яё][а-яё-]*(?:[ \t]+[а-яё][а-яё-]*){0,2}"""
                r"""\.(?:[ \t]+|[ \t]*\n[ \t]*)[а-яё][а-яё-]*(?:[ \t]+[а-яё][а-яё-]*){0,2}(?=[ \t]*(?:[.!?…:—–»”"’]|$))""", re.I),
     'short contrast candidate RU'),
    (re.compile(r"""(?:^|(?<=[.!?]))[ \t]*(?:[—–-][ \t]+)?(?:[«“"‘][ \t]*)?not[ \t]+[a-z][a-z'-]*(?:[ \t]+[a-z][a-z'-]*){0,2}"""
                r"""\.(?:[ \t]+|[ \t]*\n[ \t]*)[a-z][a-z'-]*(?:[ \t]+[a-z][a-z'-]*){0,2}(?=[ \t]*(?:[.!?…:—–»”"’]|$))""", re.I),
     'short contrast candidate EN'),
)

CONTRAST_PATTERNS = [
    (re.compile(r'\bэто\s+не\s+\w[\w\s,]{0,60}?,?\s+это\s+\w', re.I), 'антитеза A: «это не X, это Y»'),
    (re.compile(r'\bне\s+просто\s+\w[\w\s,]{0,60}?,?\s+(?:а|это)\s+\w', re.I), 'антитеза B: «не просто X, а/это Y»'),
    (re.compile(r'\bне\s+\w[\w\s]{0,40}?,\s+а\s+\w', re.I), 'антитеза C: «не X, а Y»'),
    (re.compile(r'\bне\s+\w[\w\s]{0,40}?\s+—\s+\w', re.I), 'антитеза D: «не X — Y»'),
    (re.compile(r'\b\w[\w\s]{0,40}?,\s+а\s+не\s+(?!(?:хочешь|хотите|хотел[аи]? бы|мог(?:ли|ла)? бы)\b)\w', re.I), 'антитеза E: «X, а не Y»'),
    (re.compile(r'\bне\s+\w[\w\s]{0,30}?,\s+не\s+\w[\w\s]{0,30}?\s+—\s+\w', re.I), 'антитеза H: тройная «не X, не Y — Z»'),
    (re.compile(r'\b(?:вопрос|дело|суть|задача)\s+не\s+в\s+том', re.I), 'антитеза I: «вопрос не в том...»'),
    (re.compile(r'\b(?:хватит|перестань|прекрати|перестаньте)\s+\w[\w\s,]{0,40}?\s+(?:начни|начните|начинай|пора)\s+\w', re.I), 'антитеза J: «хватит X, начни Y»'),
    (re.compile(r'\bnot\s+just\s+\w[\w\s,]{0,60}?,?\s+(?:it.?s|but)\s+\w', re.I), 'антитеза F: «not just X, it\'s/but Y»'),
    (re.compile(r'\bnot\s+\w[\w\s]{0,40}?,\s+but\s+\w', re.I), 'антитеза G: «not X, but Y»'),
    (re.compile(r'\bstop\s+\w[\w\s]{0,40}?,?\s+start\s+\w', re.I), 'антитеза J-EN: «stop X, start Y»'),
    *SHORT_CONTRAST,
]

# --- ПРЕЗУМПТИВНАЯ ЗАЯВКА НА ЧЕСТНОСТЬ ---
# False vulnerability — "я сейчас буду прямой", после чего слоп.
FALSE_VULNERABILITY = [
    (re.compile(r'\b(?:let\s+me\s+be\s+(?:honest|real|blunt)|to\s+be\s+honest|honestly,|let\'?s?\s+be\s+(?:real|honest))\b', re.I), 'false-vuln EN'),
    (re.compile(r'\b(?:признаюсь|если\s+честно|честно\s+говоря|скажу\s+прямо|скажу\s+как\s+есть|буду\s+честен|буду\s+откровен)\b', re.I), 'false-vuln RU'),
]

# --- ИНФОБИЗ-РЕГИСТР / ПЕРФОРМАТИВНАЯ ПРЯМОТА ---
# "Без воды", "по пунктам", "жёсткая правда" — обещание прямоты как перформанс.
INFOBIZ_REGISTER = [
    (re.compile(r'\b(?:без\s+воды|по\s+пунктам|на\s+пальцах|разжу[её]м|разжев[ыа]ть|простыми\s+словами|говорю\s+как\s+есть|без\s+прикрас|без\s+соплей|без\s+красивых\s+слов)\b', re.I), 'инфобиз: перформативная прямота'),
    (re.compile(r'\bж[её]стк(?:ая|ую|ий|ого|ие|их)\s+(?:правд|разбор|факт)\w*', re.I), 'инфобиз: «жёсткая правда/разбор»'),
    (re.compile(r'\bчестный\s+разбор\b', re.I), 'инфобиз: «честный разбор»'),
    (re.compile(r'\b(?:секрет|правда|то|тайна),?\s+о\s+котор(?:ом|ой)\s+(?:молчат|не\s+говорят)', re.I), 'инфобиз: эксклюзивное знание'),
    (re.compile(r'\bзабудьте\s+всё,?\s+что\s+(?:вы\s+)?знали', re.I), 'инфобиз: «забудьте всё, что знали»'),
    (re.compile(r'\b(?:то,?\s+что\s+)?от\s+вас\s+скрывают', re.I), 'инфобиз: «от вас скрывают»'),
]

# --- HYPE-ЭСКАЛАЦИЯ ---
HYPE_ESCALATION = [
    (re.compile(r'\b(?:changes\s+everything|game[- ]?changer|inflection\s+point|paradigm\s+shift|revolutioniz(?:es|ed|ing))\b', re.I), 'hype EN'),
    (re.compile(r'\bменя[ею]т\s+вс[её]\b', re.I), 'hype: «меняет всё»'),
    (re.compile(r'\b(?:перелом(?:ный|ом|а)|переворачива[ею]т|революционн\w+|настоящ(?:ий|ая)\s+(?:прорыв|революция))\b', re.I), 'hype RU'),
]

# --- SUPERFICIAL PARTICIPLE (-ing / причастные хвосты) ---
# Wikipedia:Signs of AI writing называет это #1 маркером чувствительности.
SUPERFICIAL_PARTICIPLE = [
    (re.compile(r'\b(?:highlighting|showcasing|underscoring|emphasizing|demonstrating|illustrating|reflecting|reinforcing|reminding|establishing|cementing|solidifying)\s+(?:its|the|this|their|a|an)\s+\w+', re.I), 'participle EN'),
    (re.compile(r'\b[Пп]одч[её]ркива(?:я|ющ\w*)\b', re.I), 'participle RU: подчёркивая'),
    (re.compile(r'\b[Рр]аскрыва(?:я|ющ\w*)\s+\w+', re.I), 'participle RU: раскрывая'),
    (re.compile(r'\b[Дд]емонстриру(?:я|ющ\w*)\s+\w+', re.I), 'participle RU: демонстрируя'),
    (re.compile(r'\b[Оо]тража(?:я|ющ\w*)\s+\w+', re.I), 'participle RU: отражая'),
    (re.compile(r'\b[Ии]ллюстриру(?:я|ющ\w*)\s+\w+', re.I), 'participle RU: иллюстрируя'),
    (re.compile(r'\b[Уу]силива(?:я|ющ\w*)\s+\w+', re.I), 'participle RU: усиливая'),
    (re.compile(r'\b[Пп]одтвержда(?:я|ющ\w*)\s+\w+', re.I), 'participle RU: подтверждая'),
    (re.compile(r'\b[Зз]акрепля(?:я|ющ\w*)\s+\w+', re.I), 'participle RU: закрепляя'),
    (re.compile(r'\b[Нн]апомина(?:я|ющ\w*)\s+\w+', re.I), 'participle RU: напоминая'),
]

# --- IMAGINE / ПРЕДСТАВЬТЕ ---
IMAGINE_WORLD = [
    (re.compile(r'\bimagine\s+(?:a\s+)?(?:world|future|scenario|moment|situation)\b', re.I), 'imagine EN'),
    (re.compile(r'\bpicture\s+(?:this|a\s+\w+)\b', re.I), 'picture EN'),
    (re.compile(r'\b[Пп]редставьте\s+(?:себе|на\s+минуту|лишь)?', re.I), 'представьте RU'),
    (re.compile(r'\b[Вв]ообразите\b', re.I), 'вообразите RU'),
    (re.compile(r'\b[Пп]редставим\s+(?:себе|на\s+\w+)', re.I), 'представим RU'),
]

# --- RLHF-ХЕДЖИ / ВВОДНЫЕ КЛИШЕ ---
RLHF_HEDGE = [
    (re.compile(r'\b(?:it\'?s\s+(?:important|worth)\s+(?:to\s+note|noting|mentioning)|please\s+note|keep\s+in\s+mind|worth\s+mentioning)\b', re.I), 'hedge EN'),
    (re.compile(r'\b(?:стоит\s+отметить|важно\s+отметить|следует\s+учитывать|необходимо\s+(?:понимать|отметить)|хотелось\s+бы\s+подчеркнуть|нельзя\s+не\s+(?:отметить|упомянуть))\b', re.I), 'hedge RU'),
]

# --- ЛЕКСИЧЕСКИЙ КЛАСТЕР DELVE & FRIENDS ---
# Эти слова по одному нормальны. Концентрация >1-2 на абзац = слоп.
DELVE_CLUSTER = [
    (re.compile(r'\b(?:delve|leverage|utilize|harness|robust|streamline|underscore|navigate|facilitate|empower|foster|garner|embark|unveil|unleash)\b', re.I), 'delve-кластер EN'),
    (re.compile(r'\b(?:является(?:ся)?|осуществляет|обеспечивает|представляет\s+собой|реализует|выступает\s+в\s+качестве)\b', re.I), 'канцелярит-глагол RU'),
    (re.compile(r'\b(?:ключев(?:ой|ая|ым)|многогранн\w+|неотъемлем\w+|комплексн\w+|бесшовн\w+|надежн\w+|всеобъемлющ\w+|персонализированн\w+)\b', re.I), 'канцелярит-прилаг RU'),
]

# --- ОТКРЫВАЮЩИЕ КЛИШЕ ---
OPENERS = [
    (re.compile(r'\bin\s+today\'?s\s+(?:fast[- ]paced|ever[- ]evolving|digital|modern)\s+(?:world|age|landscape)\b', re.I), 'opener EN'),
    (re.compile(r'\b[Вв]\s+современном\s+мире\b', re.I), 'opener RU: «в современном мире»'),
    (re.compile(r'\b[Вв]\s+эпоху\s+(?:цифровизации|цифровых\s+технологий|перемен)\b', re.I), 'opener RU: «в эпоху»'),
    (re.compile(r'\b[Нн]е\s+секрет,?\s+что\b', re.I), 'opener RU: «не секрет, что»'),
    (re.compile(r'\b[Нн]и\s+для\s+кого\s+не\s+секрет\b', re.I), 'opener RU: «ни для кого не секрет»'),
    (re.compile(r'\b[Сс]\s+развитием\s+технологий\b', re.I), 'opener RU'),
]

# --- ЗАКРЫВАЮЩИЕ КЛИШЕ ---
CLOSERS = [
    (re.compile(r'\bin\s+conclusion\b|\bin\s+summary\b|\bultimately,|\bat\s+the\s+end\s+of\s+the\s+day\b', re.I), 'closer EN'),
    (re.compile(r'\b[Пп]одводя\s+итог\b|\b[Тт]аким\s+образом,?\s|\b[Рр]езюмируя\s+вышесказанное\b|\b[Вв]\s+заключение\s+хотелось', re.I), 'closer RU'),
    (re.compile(r'\bhappy\s+coding\b|\bthanks?\s+for\s+reading\b', re.I), 'tech-closer EN'),
    (re.compile(r'\b[Сс]пасибо\s+за\s+(?:внимание|прочтение)\b', re.I), 'tech-closer RU'),
]

# --- GREAT QUESTION И ЧАТБОТ-МЕТА ---
CHATBOT_META = [
    (re.compile(r'\b(?:great\s+question|absolutely|I\'?d\s+be\s+happy\s+to\s+help|let\s+me\s+break\s+this\s+down|let\'?s\s+dive\s+into|as\s+an\s+AI\s+language\s+model)\b', re.I), 'чатбот-мета EN'),
    (re.compile(r'\b[Оо]тличный\s+вопрос\b|\b[Дд]авайте\s+разбер[её]мся\b|\b[Вв]\s+этой\s+статье\s+мы\s+рассмотрим\b|\b[Рр]ад\s+помочь\b|\b[Дд]авайте\s+(?:погрузимся|разберёмся|разберемся)\b', re.I), 'чатбот-мета RU'),
]

# --- TECH-СПЕЦИФИКА ---
TECH_PATTERNS = [
    (re.compile(r'Co-authored-by:\s*(?:Claude|GPT|ChatGPT|Copilot|AI)', re.I), 'tech: AI-coauthor trailer'),
    (re.compile(r'🤖\s*Generated\s+with', re.I), 'tech: 🤖 Generated with'),
    (re.compile(r'^#{1,6}\s*[🚀✨💡🎯📦🔥⚡🛠️🎨📊✅❌⭐🌟💪🧩🔧]', re.I | re.MULTILINE), 'tech: emoji в заголовке'),
    (re.compile(r'\b(?:Best\s+Practices|Common\s+Pitfalls|Key\s+Takeaways|TL;DR|Conclusion|Features|Prerequisites|Installation|Quickstart|Getting\s+Started)\s*$', re.I | re.MULTILINE), 'tech: ритуальная секция'),
    (re.compile(r'\b(?:Лучшие\s+практики|Ключевые\s+выводы|Особенности|Предварительные\s+требования|Быстрый\s+старт|Начало\s+работы)\s*$', re.I | re.MULTILINE), 'tech: ритуальная секция RU'),
    (re.compile(r'```\w*\n(?:pip\s+install|npm\s+install|yarn\s+add)\s+(?:foo|bar|example|package-name)', re.I), 'tech: placeholder в code-блоке'),
]

# --- ГРУППИРОВКА ---
GROUPS = {
    'contrast': CONTRAST_PATTERNS,
    'false_vulnerability': FALSE_VULNERABILITY,
    'infobiz': INFOBIZ_REGISTER,
    'hype': HYPE_ESCALATION,
    'participle': SUPERFICIAL_PARTICIPLE,
    'imagine': IMAGINE_WORLD,
    'hedge': RLHF_HEDGE,
    'delve_cluster': DELVE_CLUSTER,
    'openers': OPENERS,
    'closers': CLOSERS,
    'chatbot_meta': CHATBOT_META,
    'tech': TECH_PATTERNS,
}

DEFAULT_GROUPS = ['contrast', 'false_vulnerability', 'infobiz', 'hype', 'participle', 'imagine', 'hedge', 'openers', 'closers', 'chatbot_meta']
STRICT_EXTRA = ['delve_cluster']
TECH_EXTRA = ['tech']


