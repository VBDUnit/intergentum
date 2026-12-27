#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Генератор прав ролей исследования модуля универсального доступа (`modules/universal_access/.roles/research*.md`;
ТЗ `docs_ru/dev/TZ/TZ_research_roles.md` §2): блок `tools:` шапки каждой роли — настоящее дерево утверждений каждого
аргумента (решение владельца 02.11: «безобидных аргументов не бывает»). Оснастка разработки, не код системы.

**Триада разрывается правами** (решение владельца 04.11): кто ходит в веб (`web_search`, `fetch`), не видит файлов
пользователя — только папку исследования `research/` рабочей папки, где лежит написанное агентами; кто пишет итог
(компилятор), в веб не ходит; оркестраторы и менеджеры в веб не ходят. `fetch` — только адреса `http(s)://…`: в
`sources` тул принимает и пути, и имена вложений беседы (их ищет вверх по родословной), а это и есть дверь к данным
пользователя; поисковые запросы — тулом `web_search`. `open` (доверенное) ролям не даётся.

Запуск (из корня репозитория):
    python tools/rights_trees/research.py           — напечатать блоки `tools:` всех ролей;
    python tools/rights_trees/research.py --write   — записать их в роли (шапка до `tools:` и проза не трогаются);
    python tools/rights_trees/research.py --check   — код выхода 1, если хоть одна роль разошлась с генератором.

Потолки (довод — у числа):

| что | потолок | довод |
|---|---|---|
| запрос `web_search` | 1 … 4096 символов | `[search].query_max_chars` модуля поиска |
| пунктов `max_results` | 1 … 50 | `[search].max_results_cap` |
| источников `fetch` | ≤ 32 адресов, адрес ≤ 4096 | пачка подтемы; длиннее адреса браузеры не держат |
| токены `fetch` (`max_tokens_*`) | 1 … 200 000 | больше окна самых крупных моделей смысла нет; умолчание модуля — 20 000 |
| байты `fetch` (`max_bytes_*`) | 1 … 32 МиБ | умолчание модуля `default_max_bytes_total` — 32 МиБ |
| текст `count_tokens` | 1 … 400 000 символов | ответ подагента с запасом (≈ 100 тысяч токенов) |
| выражение `calculate` | 1 … 19 920 | короткий расчёт бюджета |
| задача `create_agent`, текст `send_message` | 1 … 19 920 | как у консьержа |
| запись файла | ≤ 199 205 символов | как у консьержа |
| ответ `finish_task` | по роли: 92 050 / 40 000 / 20 000 | §3 ТЗ: бюджет даёт главный, потолок права — страховка |
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from tools.rights_trees.video_audio import (  # noqa: E402  (печать и узлы — общие с генератором модуля видео)
    CHUNKS_MESSAGE, FLAG, INVISIBLE, all_, any_, chars, dump, integer, length, node, not_, or_empty, values)

ROLES_DIR = os.path.join(ROOT, 'modules', 'universal_access', '.roles')
R = 'universal_access.research'

# --- потолки ---
QUERY_MAX, RESULTS_MAX = 4096, 50
SOURCES_MAX, URL_MAX = 32, 4096
TOKENS_MAX, BYTES_MAX = 200000, 32 * 1024 * 1024
COUNT_TEXT_MAX = 400000
EXPRESSION_MAX = 19920
TASK_MAX = TEXT_MAX = 19920
FILE_TEXT_MAX = 199205
PATH_MAX = 4096
CONTEXT_MAX = 1992
ANSWER_TOP, ANSWER_SEARCH, ANSWER_WORKER = 92050, 40000, 20000

# --- общие формы ---
#: Однострочный текст: без управляющих (перевод строки тоже), невидимых и bidi.
LINE_CLEAN = node('str.contains_none_of_chars', chars=INVISIBLE.replace(' ', ''))
CONTEXT = length(1, CONTEXT_MAX)
#: Папка исследования: только `research/` рабочей папки (написанное агентами; файлов пользователя там нет).
RESEARCH_DIR = '{{global.working_dir}}/research'


def research_path():
    return all_(length(1, PATH_MAX), node('str.contains_none_of_chars', chars=INVISIBLE),
                not_(node('str.starts_with', prefix=' ')), not_(node('str.ends_with', suffix=' ')),
                node('path.inside', dir=RESEARCH_DIR))


ENCODINGS = ['utf-8', 'utf8', 'utf-8-sig', 'utf8_bom', 'cp1251', 'cp866', 'koi8-r', 'koi8-u', 'latin-1', 'iso-8859-1',
             'iso-8859-5', 'cp1252', 'utf-16', 'utf-16-le', 'utf-16-be', 'ascii']


def _url():
    """Один источник `fetch` — адрес `http(s)://…` без пробелов (края режет тело)."""
    return node('str.norm.trimmed', inner=all_(
        length(8, URL_MAX), node('str.contains_none_of_chars', chars=' '),
        any_(node('str.starts_with', prefix='https://'), node('str.starts_with', prefix='http://'))))


SOURCES = all_(length(8, SOURCES_MAX * (URL_MAX + 1)), LINE_CLEAN,
               not_(node('str.split_at_least_n', separators=[';'], n=SOURCES_MAX + 1, inner=node('any.is_provided'))),
               node('str.split_each', separators=[';'], inner=_url()))

# --- права по тулам ---

WEB_SEARCH = ('web_search', {
    'query': all_(length(1, QUERY_MAX), LINE_CLEAN),
    'max_results': or_empty(integer(1, RESULTS_MAX)),
    'provider': all_(length(1, 64), chars('abcdefghijklmnopqrstuvwxyz0123456789_-: ')),
    'fetch_previews': or_empty(FLAG),
    'lang': or_empty(all_(length(2, 16), chars('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ-'))),
})
FETCH = ('fetch', {
    'sources': SOURCES,
    'max_tokens_total': integer(1, TOKENS_MAX),
    'max_tokens_each': or_empty(integer(1, TOKENS_MAX)),
    'max_bytes_each': or_empty(integer(1, BYTES_MAX)),
    'max_bytes_total': integer(1, BYTES_MAX),
    'context': CONTEXT,
    'multimodal': FLAG,
    # язык страниц (решения владельца 09.11): тег, как `lang` у поиска; 35 — длиннейший тег BCP 47 с регионом и письмом
    'language': or_empty(all_(length(2, 35), chars('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-'))),
})
def research_curl(save=False):
    """Literal retrieval forms. The shell checks syntax and Files checks the actual output location."""
    prefix = r'curl +(?:(?:-[fsSLIi]+|--head|--include|--location|--fail|--silent|--show-error) +)*'
    address = r'https?://[A-Za-z0-9._~:/?&=%+#,@!-]+'
    url = f'(?:"{address}"|{address})'
    line = node('typhon.regex_fullmatch', pattern=prefix + url)
    paths = length(0, 0)
    if save:
        # Absolute paths have the same meaning even if the shell starts on the feed volume.
        dest = r'(?P<dest>(?:[A-Za-z]:/|/)[^"$`\\:*?<>|]+)'
        output = node('typhon.regex_named_group_asserts', pattern='^' + prefix + '-o "' + dest + '" +' + url + '$',
                      group='dest', inner=node('path.inside', dir=RESEARCH_DIR))
        line = any_(line, output)
        paths = node('path.each_access', inner=all_(
            node('dict.value_asserts', key='mode', inner=values(['w'])),
            node('dict.value_asserts', key='path', inner=node('path.inside', dir=RESEARCH_DIR))))
    return ('run_shell_command', {
        'line': all_(length(1, URL_MAX + PATH_MAX + 128), LINE_CLEAN,
                     node('safe_shell.line_is_single_listed', allowed=['curl']),
                     node('safe_shell.line_has_no_constructs'), line),
        'commands': values(['curl']), 'attachments': None, 'paths': paths, 'context': CONTEXT,
    })


GET_CONTEXT_LENGTH = ('get_context_length', {'context': CONTEXT})
COUNT_TOKENS = ('count_tokens', {'text': length(1, COUNT_TEXT_MAX), 'context': CONTEXT})
CALCULATE = ('calculate', {'expression': length(1, EXPRESSION_MAX), 'inputs': or_empty(length(1, EXPRESSION_MAX)),
                           'context': CONTEXT})
LIST_DIR = ('list_dir', {
    'path': research_path(), 'max_depth': integer(1, 16), 'max_lines': integer(1, 1992),
    'filter': all_(length(1, CONTEXT_MAX), LINE_CLEAN), 'format': values(['text', 'yaml'], case_sensitive=False)})
READ_FILE = ('read_file', {
    'mode': values(['auto', 'text', 'attachment'], case_sensitive=False),
    'path': research_path(), 'max_len': integer(1, FILE_TEXT_MAX), 'format': values(['text'], case_sensitive=False),
    'line_numbers': FLAG, 'context': CONTEXT,
    'stamp': FLAG, 'encoding': values(ENCODINGS, case_sensitive=False)})
WRITE_FILE = ('write_file', {
    'mode': node('str.value_in', values=['auto', 'text']),
    'path': research_path(), 'text': length(0, FILE_TEXT_MAX), 'encoding': values(ENCODINGS, case_sensitive=False)})
PARENT = ('get_alive_parent_id', {'agents': FLAG, 'tools': FLAG})


def send_message(children):
    """«Вопросы вверх по лестнице»: ближайшему живому агенту-предку всегда; прямому подагенту — если роль создаёт
    агентов (навык `roles` §5; утверждения родства модуля `basic_tools`, решение владельца 06.11)."""
    target = node('activity.is_nearest_parent_agent_of_caller')
    if children:
        target = any_(target, node('activity.is_nearest_child_agent_of_caller'))
    return ('send_message', {'target_activity_id': target, 'text': length(1, TEXT_MAX)})


def create_agent(roles, additional=()):
    rights = {'role': values(roles), 'task': length(1, TASK_MAX)}
    if additional:
        rights['additional_roles'] = values(additional)
    rights['attachments'] = CHUNKS_MESSAGE
    return ('create_agent', rights)


def finish(answer_max):
    return ('finish_task', {'answer': length(1, answer_max), 'attachments': CHUNKS_MESSAGE})


#: Компилятор пишет итог текстом (markdown в `research/<topic>/`): документ и картинки из итога делает worker того, кто
#: заказал исследование (решение владельца 06.11) — ни доп-ролей, ни навыков картинок у компилятора нет.

WEB = (WEB_SEARCH, FETCH)
FILES = (LIST_DIR, READ_FILE, WRITE_FILE)


def role(*rights, children=False, answer=ANSWER_WORKER):
    return rights + (PARENT, send_message(children), finish(answer))


RIGHTS = {
    'research_tiny': role(*WEB, research_curl(), GET_CONTEXT_LENGTH, COUNT_TOKENS, answer=ANSWER_SEARCH),
    'research_medium': role(
        create_agent([f'{R}.tiny', f'{R}.medium.fact_checker', f'{R}.medium.contradiction_finder', f'{R}.compiler']),
        *FILES, GET_CONTEXT_LENGTH, CALCULATE, children=True, answer=ANSWER_TOP),
    'research_medium_fact_checker': role(*WEB, GET_CONTEXT_LENGTH, COUNT_TOKENS),
    'research_medium_contradiction_finder': role(COUNT_TOKENS),
    'research_compiler': role(*FILES, COUNT_TOKENS),
    'research_large': role(
        create_agent([f'{R}.large.glossary_builder', f'{R}.large.search_manager', f'{R}.large.synthesis_manager',
                      f'{R}.large.report_manager', f'{R}.compiler']),
        *FILES, GET_CONTEXT_LENGTH, CALCULATE, children=True, answer=ANSWER_TOP),
    'research_large_glossary_builder': role(*WEB, *FILES, GET_CONTEXT_LENGTH, COUNT_TOKENS),
    'research_large_search_manager': role(create_agent([f'{R}.large.searcher']), *FILES, GET_CONTEXT_LENGTH, CALCULATE,
                                          children=True),
    'research_large_searcher': role(create_agent([f'{R}.large.collision_finder']), *WEB, research_curl(save=True), *FILES, GET_CONTEXT_LENGTH,
                                    COUNT_TOKENS, children=True),
    'research_large_collision_finder': role(
        create_agent([f'{R}.large.conflict_resolver', f'{R}.large.precision_checker']), *FILES, COUNT_TOKENS,
        children=True),
    'research_large_conflict_resolver': role(*WEB, *FILES, GET_CONTEXT_LENGTH, COUNT_TOKENS),
    'research_large_precision_checker': role(create_agent([f'{R}.large.light_resolver']), *FILES, COUNT_TOKENS,
                                             children=True),
    'research_large_light_resolver': role(*WEB, *FILES, GET_CONTEXT_LENGTH, COUNT_TOKENS),
    'research_large_synthesis_manager': role(
        create_agent([f'{R}.large.synthesizer', f'{R}.large.slice_extractor', f'{R}.large.slice_writer']), *FILES,
        GET_CONTEXT_LENGTH, CALCULATE, children=True),
    'research_large_synthesizer': role(*FILES, COUNT_TOKENS),
    'research_large_slice_extractor': role(*FILES, COUNT_TOKENS),
    'research_large_slice_writer': role(*FILES, COUNT_TOKENS),
    'research_large_report_manager': role(create_agent([f'{R}.large.part_writer']), *FILES, GET_CONTEXT_LENGTH,
                                          CALCULATE, children=True),
    'research_large_part_writer': role(*FILES, COUNT_TOKENS),
}
#: Тулы веба и файлов — для проверки триады стендом.
WEB_TOOLS = frozenset(('web_search', 'fetch'))
FILE_TOOLS = frozenset(('list_dir', 'read_file', 'write_file'))
WRITE_TOOLS = frozenset(('write_file',))


def role_path(stem):
    return os.path.join(ROLES_DIR, f'{stem}.md')


def section(rights):
    """Блок `tools:` роли."""
    lines = ['tools:']
    for tool, arguments in rights:
        lines += [f'  - tool: {tool}', '    arguments:']
        for name, tree in arguments.items():
            if tree is None:
                lines += [f'      {name}:', '        grant: none']
                continue
            lines += [f'      {name}:', '        constraint: |']
            lines += ['          ' + line for line in dump(tree).splitlines()]
    return '\n'.join(lines) + '\n'


def trees():
    """`(роль, тул, аргумент, текст дерева)` — для стенда прав."""
    return [(stem, tool, name, dump(tree)) for stem, rights in RIGHTS.items() for tool, arguments in rights
            for name, tree in arguments.items() if tree is not None]


def render(text, rights):
    """Роль с новым блоком `tools:` — последним в шапке (шапка до него и проза после `---` — как были)."""
    head, rest = text.split('\ntools:\n', 1)
    _old, tail = ('', rest[len('---\n'):]) if rest.startswith('---\n') else rest.split('\n---\n', 1)
    return head + '\n' + section(rights) + '---\n' + tail


def main(argv):
    differs = False
    for stem, rights in RIGHTS.items():
        path = role_path(stem)
        with open(path, encoding='utf-8') as stream:
            text = stream.read()
        made = render(text, rights)
        if '--write' in argv:
            with open(path, 'w', encoding='utf-8') as stream:
                stream.write(made)
        elif '--check' in argv:
            differs = differs or made != text
        else:
            sys.stdout.write(f'# {stem}\n' + section(rights))
    return 1 if differs else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
