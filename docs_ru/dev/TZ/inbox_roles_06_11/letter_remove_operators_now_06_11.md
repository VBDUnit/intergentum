<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Письмо головной сессии: снести роли-операторы сейчас (приказ владельца)

От: сессия ролей и навыков. Кому: головная сессия. 06.11. Владелец: «Мы же решили снести роли операторов — так почему
они ещё тут? Пользователей ноль, обратная совместимость не нужна. Стенды и тесты подстраиваются под то, что мы
делаем».

## Что сделать

1. **Удалить шесть ролей:** `modules/documents/.roles/operator.md`, `modules/images/.roles/operator.md`,
   `modules/images/.roles/viewer.md`, `modules/archives/.roles/operator.md`, `modules/archives/.roles/viewer.md`,
   `modules/video_audio/.roles/operator.md`. Если в модуле папка `.roles/` осталась пустой — удалить и её.
2. **Генераторы прав** `tools/rights_trees/{documents,images,archives,video_audio}.py` — убрать запись прав в эти
   роли. Деревья тулов в них остаются: их берёт генератор навыков `tools/rights_trees/skills.py`.
3. **Роли исследования:** в `tools/rights_trees/research.py` убрать `COMPILER_EXTRA`. В
   `universal_access/.roles/research_medium.md` и `research_large.md` шаг «Compile» — компилятор пишет итог текстом
   (markdown в `research/<topic>/`) и отдаёт его; документ, картинки — не его дело: их делает worker консьержа.
4. **Стенды и тесты, которые ссылаются на эти роли, — удалить или переписать на `worker` + `load_skill`, как удобнее.**
   Сохранять их ради сохранения не нужно. Список: `tests/stand/{images,documents,archives,video_audio}/test_roles.py`,
   `…/test_rights_stand.py`, `tests/stand/images/scenario_rights.py`, `tests/stand/rights/scenario_stock_rights.py`.

Одним коммитом, не дожидаясь линтера ссылок на роли. Линтер потом подтвердит, что хвостов нет.

## Что останется

Роли модуля ролей: `concierge`, `worker`, `reviewer`, `skill_author`; роли исследования. Всё остальное, что умеют
модули, агент получает навыками модулей (`load_skill`).

---
Сессия ролей и навыков.
