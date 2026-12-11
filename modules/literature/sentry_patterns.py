# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""RU/EN phrase catalogue adapted from the supplied slop_sentry.py."""
import re

CONTRAST_PATTERNS = [
    (r'\bэто\s+не\s+\w[\w\s,]{0,60}?,?\s+это\s+\w', 'антитеза A: «это не X, это Y»'),
    (r'\bне\s+просто\s+\w[\w\s,]{0,60}?,?\s+(?:а|это)\s+\w', 'антитеза B: «не просто X, а/это Y»'),
    (r'\bне\s+\w[\w\s]{0,40}?,\s+а\s+\w', 'антитеза C: «не X, а Y»'),
    (r'\bне\s+\w[\w\s]{0,40}?\s+—\s+\w', 'антитеза D: «не X — Y»'),
    (r'\b\w[\w\s]{0,40}?,\s+а\s+не\s+\w', 'антитеза E: «X, а не Y»'),
    (r'\bне\s+\w[\w\s]{0,30}?,\s+не\s+\w[\w\s]{0,30}?\s+—\s+\w', 'антитеза H: тройная «не X, не Y — Z»'),
    (r'\b(?:вопрос|дело|суть|задача)\s+не\s+в\s+том', 'антитеза I: «вопрос не в том...»'),
    (r'\b(?:хватит|перестань|прекрати|перестаньте)\s+\w[\w\s,]{0,40}?\s+(?:начни|начните|начинай|пора)\s+\w', 'антитеза J: «хватит X, начни Y»'),
    (r'\bnot\s+just\s+\w[\w\s,]{0,60}?,?\s+(?:it.?s|but)\s+\w', 'антитеза F: «not just X, it\'s/but Y»'),
    (r'\bnot\s+\w[\w\s]{0,40}?,\s+but\s+\w', 'антитеза G: «not X, but Y»'),
    (r'\bstop\s+\w[\w\s]{0,40}?,?\s+start\s+\w', 'антитеза J-EN: «stop X, start Y»'),
    (r'(?:^|(?<=[.!?]))[ \t]*не[ \t]+[а-яё][а-яё-]*(?:[ \t]+[а-яё][а-яё-]*){0,2}'
     r'\.[ \t]+[а-яё][а-яё-]*(?:[ \t]+[а-яё][а-яё-]*){0,2}(?=[ \t]*(?:[.!?…:—–]|$))',
     'short contrast candidate RU'),
    (r"(?:^|(?<=[.!?]))[ \t]*not[ \t]+[a-z][a-z'-]*(?:[ \t]+[a-z][a-z'-]*){0,2}"
     r"\.[ \t]+[a-z][a-z'-]*(?:[ \t]+[a-z][a-z'-]*){0,2}(?=[ \t]*(?:[.!?…:—–]|$))",
     'short contrast candidate EN'),
]

# --- ПРЕЗУМПТИВНАЯ ЗАЯВКА НА ЧЕСТНОСТЬ ---
# False vulnerability — "я сейчас буду прямой", после чего слоп.
FALSE_VULNERABILITY = [
    (r'\b(?:let\s+me\s+be\s+(?:honest|real|blunt)|to\s+be\s+honest|honestly,|let\'?s?\s+be\s+(?:real|honest))\b', 'false-vuln EN'),
    (r'\b(?:признаюсь|если\s+честно|честно\s+говоря|скажу\s+прямо|скажу\s+как\s+есть|буду\s+честен|буду\s+откровен)\b', 'false-vuln RU'),
]

# --- ИНФОБИЗ-РЕГИСТР / ПЕРФОРМАТИВНАЯ ПРЯМОТА ---
# "Без воды", "по пунктам", "жёсткая правда" — обещание прямоты как перформанс.
INFOBIZ_REGISTER = [
    (r'\b(?:без\s+воды|по\s+пунктам|на\s+пальцах|разжу[её]м|разжев[ыа]ть|простыми\s+словами|говорю\s+как\s+есть|без\s+прикрас|без\s+соплей|без\s+красивых\s+слов)\b', 'инфобиз: перформативная прямота'),
    (r'\bж[её]стк(?:ая|ую|ий|ого|ие|их)\s+(?:правд|разбор|факт)\w*', 'инфобиз: «жёсткая правда/разбор»'),
    (r'\bчестный\s+разбор\b', 'инфобиз: «честный разбор»'),
    (r'\b(?:секрет|правда|то|тайна),?\s+о\s+котор(?:ом|ой)\s+(?:молчат|не\s+говорят)', 'инфобиз: эксклюзивное знание'),
    (r'\bзабудьте\s+всё,?\s+что\s+(?:вы\s+)?знали', 'инфобиз: «забудьте всё, что знали»'),
    (r'\b(?:то,?\s+что\s+)?от\s+вас\s+скрывают', 'инфобиз: «от вас скрывают»'),
]

# --- HYPE-ЭСКАЛАЦИЯ ---
HYPE_ESCALATION = [
    (r'\b(?:changes\s+everything|game[- ]?changer|inflection\s+point|paradigm\s+shift|revolutioniz(?:es|ed|ing))\b', 'hype EN'),
    (r'\bменя[ею]т\s+вс[её]\b', 'hype: «меняет всё»'),
    (r'\b(?:перелом(?:ный|ом|а)|переворачива[ею]т|революционн\w+|настоящ(?:ий|ая)\s+(?:прорыв|революция))\b', 'hype RU'),
]

# --- SUPERFICIAL PARTICIPLE (-ing / причастные хвосты) ---
# Wikipedia:Signs of AI writing называет это #1 маркером чувствительности.
SUPERFICIAL_PARTICIPLE = [
    (r'\b(?:highlighting|showcasing|underscoring|emphasizing|demonstrating|illustrating|reflecting|reinforcing|reminding|establishing|cementing|solidifying)\s+(?:its|the|this|their|a|an)\s+\w+', 'participle EN'),
    (r'\b[Пп]одч[её]ркива(?:я|ющ\w*)\b', 'participle RU: подчёркивая'),
    (r'\b[Рр]аскрыва(?:я|ющ\w*)\s+\w+', 'participle RU: раскрывая'),
    (r'\b[Дд]емонстриру(?:я|ющ\w*)\s+\w+', 'participle RU: демонстрируя'),
    (r'\b[Оо]тража(?:я|ющ\w*)\s+\w+', 'participle RU: отражая'),
    (r'\b[Ии]ллюстриру(?:я|ющ\w*)\s+\w+', 'participle RU: иллюстрируя'),
    (r'\b[Уу]силива(?:я|ющ\w*)\s+\w+', 'participle RU: усиливая'),
    (r'\b[Пп]одтвержда(?:я|ющ\w*)\s+\w+', 'participle RU: подтверждая'),
    (r'\b[Зз]акрепля(?:я|ющ\w*)\s+\w+', 'participle RU: закрепляя'),
    (r'\b[Нн]апомина(?:я|ющ\w*)\s+\w+', 'participle RU: напоминая'),
]

# --- IMAGINE / ПРЕДСТАВЬТЕ ---
IMAGINE_WORLD = [
    (r'\bimagine\s+(?:a\s+)?(?:world|future|scenario|moment|situation)\b', 'imagine EN'),
    (r'\bpicture\s+(?:this|a\s+\w+)\b', 'picture EN'),
    (r'\b[Пп]редставьте\s+(?:себе|на\s+минуту|лишь)?', 'представьте RU'),
    (r'\b[Вв]ообразите\b', 'вообразите RU'),
    (r'\b[Пп]редставим\s+(?:себе|на\s+\w+)', 'представим RU'),
]

# --- RLHF-ХЕДЖИ / ВВОДНЫЕ КЛИШЕ ---
RLHF_HEDGE = [
    (r'\b(?:it\'?s\s+(?:important|worth)\s+(?:to\s+note|noting|mentioning)|please\s+note|keep\s+in\s+mind|worth\s+mentioning)\b', 'hedge EN'),
    (r'\b(?:стоит\s+отметить|важно\s+отметить|следует\s+учитывать|необходимо\s+(?:понимать|отметить)|хотелось\s+бы\s+подчеркнуть|нельзя\s+не\s+(?:отметить|упомянуть))\b', 'hedge RU'),
]

# --- ЛЕКСИЧЕСКИЙ КЛАСТЕР DELVE & FRIENDS ---
# Эти слова по одному нормальны. Концентрация >1-2 на абзац = слоп.
DELVE_CLUSTER = [
    (r'\b(?:delve|leverage|utilize|harness|robust|streamline|underscore|navigate|facilitate|empower|foster|garner|embark|unveil|unleash)\b', 'delve-кластер EN'),
    (r'\b(?:является(?:ся)?|осуществляет|обеспечивает|представляет\s+собой|реализует|выступает\s+в\s+качестве)\b', 'канцелярит-глагол RU'),
    (r'\b(?:ключев(?:ой|ая|ым)|многогранн\w+|неотъемлем\w+|комплексн\w+|бесшовн\w+|надежн\w+|всеобъемлющ\w+|персонализированн\w+)\b', 'канцелярит-прилаг RU'),
]

# --- ОТКРЫВАЮЩИЕ КЛИШЕ ---
OPENERS = [
    (r'\bin\s+today\'?s\s+(?:fast[- ]paced|ever[- ]evolving|digital|modern)\s+(?:world|age|landscape)\b', 'opener EN'),
    (r'\b[Вв]\s+современном\s+мире\b', 'opener RU: «в современном мире»'),
    (r'\b[Вв]\s+эпоху\s+(?:цифровизации|цифровых\s+технологий|перемен)\b', 'opener RU: «в эпоху»'),
    (r'\b[Нн]е\s+секрет,?\s+что\b', 'opener RU: «не секрет, что»'),
    (r'\b[Нн]и\s+для\s+кого\s+не\s+секрет\b', 'opener RU: «ни для кого не секрет»'),
    (r'\b[Сс]\s+развитием\s+технологий\b', 'opener RU'),
]

# --- ЗАКРЫВАЮЩИЕ КЛИШЕ ---
CLOSERS = [
    (r'\bin\s+conclusion\b|\bin\s+summary\b|\bultimately,|\bat\s+the\s+end\s+of\s+the\s+day\b', 'closer EN'),
    (r'\b[Пп]одводя\s+итог\b|\b[Тт]аким\s+образом,?\s|\b[Рр]езюмируя\s+вышесказанное\b|\b[Вв]\s+заключение\s+хотелось', 'closer RU'),
    (r'\bhappy\s+coding\b|\bthanks?\s+for\s+reading\b', 'tech-closer EN'),
    (r'\b[Сс]пасибо\s+за\s+(?:внимание|прочтение)\b', 'tech-closer RU'),
]

# --- GREAT QUESTION И ЧАТБОТ-МЕТА ---
CHATBOT_META = [
    (r'\b(?:great\s+question|absolutely|I\'?d\s+be\s+happy\s+to\s+help|let\s+me\s+break\s+this\s+down|let\'?s\s+dive\s+into|as\s+an\s+AI\s+language\s+model)\b', 'чатбот-мета EN'),
    (r'\b[Оо]тличный\s+вопрос\b|\b[Дд]авайте\s+разбер[её]мся\b|\b[Вв]\s+этой\s+статье\s+мы\s+рассмотрим\b|\b[Рр]ад\s+помочь\b|\b[Дд]авайте\s+(?:погрузимся|разберёмся|разберемся)\b', 'чатбот-мета RU'),
]

# --- TECH-СПЕЦИФИКА ---
TECH_PATTERNS = [
    (r'Co-authored-by:\s*(?:Claude|GPT|ChatGPT|Copilot|AI)', 'tech: AI-coauthor trailer'),
    (r'🤖\s*Generated\s+with', 'tech: 🤖 Generated with'),
    (r'^#{1,6}\s*[🚀✨💡🎯📦🔥⚡🛠️🎨📊✅❌⭐🌟💪🧩🔧]', 'tech: emoji в заголовке', re.MULTILINE),
    (r'\b(?:Best\s+Practices|Common\s+Pitfalls|Key\s+Takeaways|TL;DR|Conclusion|Features|Prerequisites|Installation|Quickstart|Getting\s+Started)\s*$', 'tech: ритуальная секция', re.MULTILINE),
    (r'\b(?:Лучшие\s+практики|Ключевые\s+выводы|Особенности|Предварительные\s+требования|Быстрый\s+старт|Начало\s+работы)\s*$', 'tech: ритуальная секция RU', re.MULTILINE),
    (r'```\w*\n(?:pip\s+install|npm\s+install|yarn\s+add)\s+(?:foo|bar|example|package-name)', 'tech: placeholder в code-блоке'),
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


