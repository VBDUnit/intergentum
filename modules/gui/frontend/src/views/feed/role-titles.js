// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* НАЗВАНИЯ РОЛЕЙ — для подписи пачки роли в ленте («Роль: …») на языке окна (решение владельца 02.11).

   Пачка роли знает только внутреннее имя роли (мета role модуля ролей). Названия по языкам даёт бекенд командой
   role_titles (модуль ролей, roles_list); окно спрашивает при каждом hello (новая сессия — набор ролей мог смениться).
   Названия нет — подпись внутренним именем, как раньше. */

import { Lang } from '../../core/lang/index.js';
import { INTENT } from '../../stream/command/schema.js';

let titles = new Map();          // имя роли → { язык: название }

export function roleTitle(name) {
  const bank = titles.get(name);
  if (!bank) return name;
  return bank[Lang.current()] || bank.en || Object.values(bank)[0] || name;
}

export function startRoleTitles(mirror, commands) {
  const ask = () => commands.send(INTENT.ROLE_TITLES, {}).then((r) => {
    if (r.status !== 'done' || !r.value) return;
    titles = new Map(Object.entries(r.value.titles || {}));
  }, () => {});
  mirror.listen('notice', ({ kind }) => { if (kind === 'hello') ask(); });
  ask();                          // сразу: команда бекенду дождётся первого hello сама (макет hello не шлёт)
}
