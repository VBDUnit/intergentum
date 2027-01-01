// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import assert from 'node:assert/strict';

// Мышь и перо идут через Chromium. Во втором проходе программная пара
// подключена до первого нажатия и не генерирует дубликатов.
export async function runGraphInput(command, results) {
  async function evaluate(expression) {
    const out = await command('Runtime.evaluate', {expression, returnByValue: true});
    if (out.exceptionDetails) throw Error(out.exceptionDetails.exception?.description);
    return out.result.value;
  }
  async function trace(pointerType, idle) {
    const p = await evaluate('graphStand.start(' + idle + ')');
    const press = (pos, type, dx = 0) => command('Input.dispatchMouseEvent', {
      type, pointerType, button: 'left', buttons: type === 'mouseReleased' ? 0 : 1,
      x: pos.x + dx, y: pos.y, clickCount: 1,
    });
    try {
      await press(p.center, 'mousePressed');
      await press(p.center, 'mouseReleased');
      await press(p.edge, 'mousePressed');
      await press(p.edge, 'mouseMoved', 25);
      await press(p.edge, 'mouseReleased', 27);
      await press(p.button, 'mousePressed');
      await press(p.button, 'mouseReleased');
      for (const type of ['keyDown', 'keyUp']) {
        const text = type === 'keyDown' ? '\r' : '';
        await command('Input.dispatchKeyEvent', {type, key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13, text, unmodifiedText: text});
      }
      return await evaluate('graphStand.trace()');
    } finally { await evaluate('graphStand.close()'); }
  }
  for (const pointerType of ['mouse', 'pen']) {
    const dom = await trace(pointerType, false);
    assert.deepEqual(dom, {clicks: ['agent'], resized: [['agent', 207, 140]],
      actions: 2, focus: true, width: 207, held: 0, pressed: 0, grabs: 0});
    assert.deepEqual(await trace(pointerType, true), dom);
    results.push(pointerType + ' and keyboard with and without a silent source');
  }
}
