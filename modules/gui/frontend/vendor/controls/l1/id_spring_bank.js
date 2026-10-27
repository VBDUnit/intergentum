// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// IdSpringBank — родовой SoA-банк пружин по id.
// Один код, независимые экземпляры для разных клиентов
// (heights TreeView, morph TreeView, opacity dying-строк, …).
//
// Устройство: SoA-ленты v/vStar/k/eps + Uint8 live/active,
// Map<id, slot> + freelist. Рост ×1.5 при переполнении. Tick вручную:
// клиент дёргает bank.tick() в relax-фазе своего каркаса, возвращает
// true если хоть одна пружина двинулась.
//
// Множитель нагрузки — одна ручка для эксперимента (DESIGN §4).

export class IdSpringBank {
  constructor(opts = {}) {
    const cap = opts.cap || 64;
    this._v   = new Float32Array(cap);
    this._vs  = new Float32Array(cap);
    this._k   = new Float32Array(cap);
    this._eps = new Float32Array(cap);
    this._live   = new Uint8Array(cap);
    this._active = new Uint8Array(cap);
    this._byId = new Map();
    this._free = [];
    this._head = 0;
    this._loadMult = 1;
    this._defK   = opts.k   || 0.12;   // ~6 кадров до сходимости
    this._defEps = opts.eps || 0.5;
    // Учёт сдвинувшихся (opt-in, opts.trackMoved): клиенту с тысячами каналов
    // незачем каждый кадр обходить все — он забирает только тех, кто двинулся
    // с прошлого drainMoved (шаг пружины, финальный щелчок в цель, setImmediate).
    this._track = !!opts.trackMoved;
    this._ids  = [];
    this._mark = new Uint8Array(cap);
    this._moved = [];
  }
  _touch(s) {
    if (!this._track || this._mark[s]) return;
    this._mark[s] = 1;
    this._moved.push(s);
  }

  _grow(need) {
    if (this._v.length >= need) return;
    let cap = this._v.length;
    while (cap < need) cap = Math.ceil(cap * 1.5);
    const nv  = new Float32Array(cap); nv.set(this._v);   this._v   = nv;
    const nvs = new Float32Array(cap); nvs.set(this._vs); this._vs  = nvs;
    const nk  = new Float32Array(cap); nk.set(this._k);   this._k   = nk;
    const ne  = new Float32Array(cap); ne.set(this._eps); this._eps = ne;
    const nl  = new Uint8Array(cap);   nl.set(this._live);   this._live   = nl;
    const na  = new Uint8Array(cap);   na.set(this._active); this._active = na;
    const nm  = new Uint8Array(cap);   nm.set(this._mark);   this._mark   = nm;
  }
  _allocSlot() {
    if (this._free.length) return this._free.pop();
    this._grow(this._head + 1);
    return this._head++;
  }

  hasKey(id) { return this._byId.has(id); }
  ensure(id, initial = 0) {
    let s = this._byId.get(id);
    if (s != null) return s;
    s = this._allocSlot();
    this._v[s] = initial; this._vs[s] = initial;
    this._k[s] = this._defK; this._eps[s] = this._defEps;
    this._live[s] = 1; this._active[s] = 0;
    this._byId.set(id, s);
    this._ids[s] = id;
    return s;
  }
  setTarget(id, t) {
    const s = this._byId.get(id);
    if (s == null) return;
    if (this._vs[s] === t) return;
    this._vs[s] = t;
    this._active[s] = 1;
  }
  setImmediate(id, v) {
    const s = this._byId.get(id);
    if (s == null) return;
    this._v[s] = v; this._vs[s] = v; this._active[s] = 0;
    this._touch(s);
  }
  current(id) { const s = this._byId.get(id); return s == null ? 0 : this._v[s]; }
  target(id)  { const s = this._byId.get(id); return s == null ? 0 : this._vs[s]; }
  isActive(id) { const s = this._byId.get(id); return s != null && this._active[s] === 1; }
  release(id) {
    const s = this._byId.get(id);
    if (s == null) return;
    this._byId.delete(id);
    this._ids[s] = undefined;
    this._free.push(s);
    this._live[s] = 0; this._active[s] = 0;
  }
  setLoadMult(m) { this._loadMult = Math.max(0.05, Math.min(1, m)); }

  tick() {
    if (this._head === 0) return false;
    const mult = this._loadMult;
    let anyActive = false;
    for (let s = 0; s < this._head; s++) {
      if (this._active[s] !== 1) continue;
      const d = this._vs[s] - this._v[s];
      const abs = d < 0 ? -d : d;
      if (abs < this._eps[s]) {
        this._v[s] = this._vs[s];
        this._active[s] = 0;
        this._touch(s);
        continue;
      }
      this._v[s] += d * this._k[s] * mult;
      this._touch(s);
      anyActive = true;
    }
    return anyActive;
  }

  // Сдвинувшиеся с прошлого вызова: cb(id, v). Отпущенные по дороге пропускаются;
  // слот, переиспользованный под новый id, отдаётся под новым — безвредно.
  drainMoved(cb) {
    const m = this._moved;
    for (let k = 0; k < m.length; k++) {
      const s = m[k];
      this._mark[s] = 0;
      const id = this._ids[s];
      if (id !== undefined) cb(id, this._v[s]);
    }
    m.length = 0;
  }

  // Пометки грязи по id — клиент решает какие пружины нужно отразить в DOM.
  // Итерирует все живые id (недорого: у клиента их обычно ~окно + переходы).
  forEachLive(cb) {
    for (const [id, s] of this._byId) cb(id, this._v[s], this._vs[s], this._active[s] === 1);
  }
}
