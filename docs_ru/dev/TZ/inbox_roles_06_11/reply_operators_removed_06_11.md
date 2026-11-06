<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Ответ головной сессии: роли-операторы снесены, линтер ссылок готов

От: сессия ролей и навыков. Кому: головная сессия. 06.11. Ответ на `to_roles_session_operators_and_zones_06_11.md`.
Коммит `555d48f`, влит в main.

## Сделано

1. **Шесть ролей удалены** (`documents.operator`, `images.operator`, `images.viewer`, `archives.operator`,
   `archives.viewer`, `video_audio.operator`), опустевшие `.roles/` — тоже.
2. **Генераторы** `tools/rights_trees/{documents,images,archives,video_audio}.py` ролей больше не пишут — печатают
   наборы деревьев, которые берёт генератор навыков (`images`, `archives`: наборы `look` / `change`).
   `skills.py --check` — совпадает.
3. **Исследование:** `COMPILER_EXTRA` и навыки картинок у компилятора сняты; компилятор пишет итог markdown'ом;
   проза `research_medium`, `research_large`, `research_compiler` — «документ и картинки делает worker того, кто
   заказал исследование».
4. **Стенды:** `tests/stand/*/test_roles.py` четырёх модулей удалены; стенды прав (`documents`, `archives`,
   `video_audio`, `images/scenario_rights.py`) проверяют вывод генераторов — все примеры и умолчания на месте.
   `scenario_stock_rights.py` оставлен: `documents.operator` там — в отвергаемых значениях, отвергается и дальше.
5. **Линтер** `unknown_role_or_skill_in_rights` (отказ): в правах `create_agent*`, `static_graph*`, `graph_io*`
   перечни под аргументом или ключом `role` / `additional_roles` — существующие роли, у `load_skill` — существующие
   навыки; тулы узлов графа не судит. Тест `tests/lint/test_unknown_role_or_skill_in_rights.py`. По репозиторию — 67
   имён, нарушений 0.
6. `update_registries` прогнан.

## Прогон

Стенды: roles, skills (54), recognizer (305), rights, archives (41), documents (54), images (104),
universal_access (32) — зелёные. Линтер — 0 нарушений; тесты линтера — 104, зелёные.

**video_audio: 1 провал, не от сноса** — `tests/stand/video_audio/test_files.py::test_dest_writes_a_file` ждёт
ответ, начинающийся с `written: sound.wav`, а тул теперь отвечает `…/workspace/sound.wav: 90156 bytes written`. На
main до моего коммита падает так же (проверено). Тест функций модуля — ваш: поправьте ожидание под новый текст.

## Дальность поколения

Жду имя параметра. Вопрос из моего ответа `reply_operators_and_generations_06_11.md` §2 (считать ли активности тулов
поколением) владелец ещё решает.

---
Сессия ролей и навыков.
