// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// StateBank — разреженный банк UI-состояния по ключу чанка (letter_feed_design §16).
//
// Зачем отдельная вещь, а не поле в модели: состояние вида — НЕ данные. Ракурс
// 3D-просмотрщика, зум картинки, развёрнутость складки, положение ползунка в
// чанке-форме — всё это принадлежит показу, а в ядре Graph семантики GUI нет
// вовсе (GUI — один из модулей и притом необязательный).
//
// Правила:
//   1. Не трогали — записи НЕТ. Дефолт живёт в самом просмотрщике, банк молчит.
//      Поэтому 10к сообщений с картинками не создают 10к записей.
//   2. Ключ — id чанка. Нет id — состояние не переживает пул (это осознанно:
//      лучше потерять ракурс, чем перепутать его с чужим).
//   3. Ключ ВТОРОГО уровня — имя владельца ('fold', '3d', 'zoom'): два
//      просмотрщика одного чанка не должны толкаться в одной записи.
//   4. Кап с вытеснением самых старых по обращению (LRU): за долгую сессию
//      банк не растёт монотонно. Вытеснение = возврат к дефолту, не поломка.
//
// Единственный писатель — тот, кто владеет ключом второго уровня. Либа сама
// в чужие ключи не лезет.

const DEFAULT_CAP = 32768;

export class StateBank {
  constructor(cap) {
    this.cap = cap | 0 || DEFAULT_CAP;
    // Map держит порядок вставки — этого хватает для LRU: при обращении
    // переставляем ключ в конец, вытесняем с начала.
    this._m = new Map();
  }

  _touch(key) {
    const v = this._m.get(key);
    if (v === undefined) return undefined;
    this._m.delete(key);
    this._m.set(key, v);
    return v;
  }

  _evict() {
    while (this._m.size > this.cap) {
      const first = this._m.keys().next();
      if (first.done) break;
      this._m.delete(first.value);
    }
  }

  // get(id, owner) → значение или undefined («не трогали, бери свой дефолт»).
  get(id, owner) {
    if (id == null) return undefined;
    const rec = this._touch(String(id));
    return rec === undefined ? undefined : rec[owner];
  }

  // Удобство: значение или дефолт, если записи нет.
  read(id, owner, dflt) {
    const v = this.get(id, owner);
    return v === undefined ? dflt : v;
  }

  set(id, owner, value) {
    if (id == null) return;
    const k = String(id);
    let rec = this._touch(k);
    if (rec === undefined) { rec = {}; this._m.set(k, rec); }
    rec[owner] = value;
    this._evict();
  }

  // Снять запись владельца. Когда у чанка не осталось ни одного владельца,
  // запись исчезает целиком — банк обязан оставаться разреженным.
  clear(id, owner) {
    if (id == null) return;
    const k = String(id);
    const rec = this._m.get(k);
    if (!rec) return;
    if (owner === undefined) { this._m.delete(k); return; }
    delete rec[owner];
    for (const _ in rec) return;   // остались другие владельцы — оставляем
    this._m.delete(k);
  }

  has(id, owner) { return this.get(id, owner) !== undefined; }
  get size() { return this._m.size; }
  clearAll() { this._m.clear(); }
}

// Один банк на приложение: просмотрщики находят его сами и не изобретают
// своих хранилищ. Отдельные экземпляры StateBank легальны для тестов.
export const ChunkState = new StateBank();
