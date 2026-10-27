// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// TreeAnim — обратно-совместимый фасад над l1/IdSpringBank.
// Оставлен для внешних импортов; вся механика — в родовом банке
// Метод-имена сохранены (hasId вместо hasKey).

import {IdSpringBank} from '../l1/id_spring_bank.js';

export class TreeAnim {
  constructor() {
    this._bank = new IdSpringBank({trackMoved: true});
  }
  hasId(id)            { return this._bank.hasKey(id); }
  ensure(id, birthH)   { return this._bank.ensure(id, birthH); }
  setTarget(id, t)     { return this._bank.setTarget(id, t); }
  setImmediate(id, v)  { return this._bank.setImmediate(id, v); }
  current(id)          { return this._bank.current(id); }
  target(id)           { return this._bank.target(id); }
  isActive(id)         { return this._bank.isActive(id); }
  release(id)          { return this._bank.release(id); }
  setLoadMult(m)       { return this._bank.setLoadMult(m); }
  tick()               { return this._bank.tick(); }
  forEachLive(cb)      { return this._bank.forEachLive(cb); }
  drainMoved(cb)       { return this._bank.drainMoved(cb); }
}
