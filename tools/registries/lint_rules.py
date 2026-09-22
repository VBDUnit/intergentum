# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Реестр правил линтеров: строится по таблицам правил в `tools/lint/`.

Реестр отвечает на вопрос, который иначе никто не может задать: какие запреты канона покрыты линтером,
а какие держатся только на ревью. Поэтому в таблице стоит не «что проверяет линтер», а «правило → адрес
канона»: правило без адреса в системе не живёт.
"""
import os
import sys

HEADER = '# Реестр правил линтеров (генерируется `tools/registries/lint_rules.py`; руками не править)'


def update(root: str) -> str:
    if root not in sys.path:
        sys.path.insert(0, root)
    from tools.lint import run as lint_run

    rules = sorted(lint_run.ALL_RULES, key=lambda r: r.id)
    lines = [
        HEADER, '',
        f'Правил: {len(rules)}. Каждое — с парой файлов `tests/lint/<id>/bad.py` и `good.py`: '
        '`bad` обязан сработать ровно на помеченных строках, `good` — промолчать.', '',
        '| Правило | Области | Источник канона | Что запрещает |',
        '|---|---|---|---|',
    ]
    for rule in rules:
        scope = ', '.join(f'`{area}/`' for area in rule.scope)
        message = rule.message.replace('|', '\\|')
        lines.append(f'| `{rule.id}` | {scope} | {rule.source} | {message} |')
    lines += [
        '',
        '## Узаконенные исключения областей', '',
        '- `sync/` не подпадает под правило «внешний мир только актами» (`outside_world_outside_acts`) и под '
        'запрет голых примитивов потоков: слой примитивов синхронизации стоит НИЖЕ актов и обязан сам звать '
        '`time.monotonic/sleep`, `os.kill`, `/proc`, `fcntl`/`msvcrt` (кванты ожидания, живость pid, файловый '
        'замок). Ревизия захода 1.1 фазы 1, п. A.6.',
        '- `kernel/acts/builtin/` — тела встроенных актов ядра: единственная дверь ядра во внешний мир.',
        '- `kernel/entities/identifiers.py` — `base64` разрешён: кастомный хвост идентификатора хранится в base64url '
        '(арх 005 «Кастомный хвост идентификатора»); это алфавит имени, не сериализация данных. Вердикт архитектора '
        'по ревизии захода 1.2. JSON там по-прежнему запрещён.', '',
        '## Чего линтер не ловит (остаётся ревью)', '',
        '- Содержательные протечки: менеджер, знающий поведение конкретного тула или модуля, — видно '
        'только чтением, кроме случаев вида `if name == "create_agent"` в `kernel/`.',
        '- Честность паспортов эффекторов (`lossy`, `cost`), качество описаний тулов, проза утверждений.',
        '- Имена событий против реестра типов и глоссария: реестра ещё не существует — правило '
        '`event_name_postfix` проверяет пока только форму имени, не его наличие в каталоге.',
        '- Тело акта с замыканием: по тексту ловится лямбда и вложенная функция в регистрации '
        '(`anonymous_entity_body`); полноценная проверка `__closure__` — гейт регистрации в рантайме.',
    ]
    out_dir = os.path.join(root, 'docs_ru', 'dev', 'registries')
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, 'LINT_RULES.md')
    with open(out, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    return out
