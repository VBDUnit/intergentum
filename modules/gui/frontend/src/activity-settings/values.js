// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Модель формы вкладки модуля: шаблон + значения модуля (без DOM — проверяется тестами). Значения вписываются в
   текст шаблона тем же edit.setValue, что правит файлы настроек, — типы, when и подписи работают, как у настроек
   модулей. */

import { buildModel } from '../files/settings/model.js';
import { setValue, applyEdits } from '../files/settings/edit.js';

/* Шаблон + значения модуля → модель формы. settings — { ключ: Setting }; fill — как в шапке файла. */
export function modelWithValues(template, settings, fill) {
  let text = template, m = buildModel(text);
  if (!m.ok) return m;
  for (const f of [...m.fields.values()]) {
    const key = f.path.join('.');
    const s = settings[key];
    if (!s) continue;
    let v = s.value;
    if (v == null && fill) v = fill(key, s);
    if (v == null) continue;
    const cur = m.fields.get(key);
    if (!cur) continue;
    const next = applyEdits(text, setValue(text, m, cur, v));
    if (next === text) continue;
    const mm = buildModel(next);
    if (!mm.ok) continue;                 // значение не легло в шаблон — остаётся умолчание шаблона
    text = next; m = mm;
  }
  // варианты от модуля (провайдеры, политики) — вместо списка шаблона
  for (const f of m.fields.values()) {
    const s = settings[f.path.join('.')];
    if (!s || !Array.isArray(s.options)) continue;
    const labels = {};
    for (const o of s.options) labels[o.value] = typeof o.label === 'string' ? { en: o.label } : o.label;
    f.mk = { ...(f.mk || {}), values: s.options.map((o) => o.value), labels };
    if (f.type === 'string') f.type = 'enum';
  }
  return m;
}

