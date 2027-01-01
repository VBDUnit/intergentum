// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import assert from 'node:assert/strict';

// Реальные события Chromium идут по одному разу. Во втором проходе
// источник подключён, но не повторяет уже доставленный браузером ввод.
export async function runDragInput(command, results) {
  async function evaluate(expression) {
    const out = await command('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true});
    if (out.exceptionDetails) throw Error(out.exceptionDetails.exception?.description || expression);
    return out.result.value;
  }
  async function solo(mode) {
    const points = await evaluate('stand.start(' + mode + ')');
    const remote = mode === 2;
    const at = (name, action, buttons) => remote
      ? evaluate('one.' + action + '(' + JSON.stringify(points[name]) + ', ' + buttons + ')')
      : command('Input.dispatchMouseEvent', {type: {down: 'mousePressed', up: 'mouseReleased', move: 'mouseMoved'}[action],
          button: action === 'move' ? 'none' : 'left', buttons, clickCount: action === 'move' ? 0 : 1, ...points[name]});
    async function click(name) { await at(name, 'down', 1); await at(name, 'up', 0); }
    await click('field');
    if (remote) await evaluate("one.k.send({type:'text', text:'Tea'})");
    else await command('Input.insertText', {text: 'Tea'});
    await click('a');
    await at('left', 'move', 0);
    const before = await evaluate('stand.trace()');
    assert.equal(before.dragging, true, 'Sticky pick ' + JSON.stringify({mode, points, before}));
    if (remote) await evaluate('one.escape()');
    else for (const type of ['keyDown', 'keyUp']) {
      await command('Input.dispatchKeyEvent', {type, key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27});
    }
    assert.equal((await evaluate('stand.trace()')).dragging, false, 'Escape ' + mode);
    await at('a', 'down', 1);
    await at('left', 'move', 1);
    await at('left', 'up', 0);
    await click('b');
    await at('right', 'move', 0);
    await click('right');
    await evaluate('stand.frame()');
    const after = await evaluate('stand.trace()');
    assert.deepEqual(after.calls, [['a', 'left'], ['b', 'right']], JSON.stringify({mode, after}));
    assert.equal(after.text, 'Tea');
    assert.equal(after.rich, true);
    assert.equal(after.held + after.goals, 0);
    assert.equal(after.dragging, false);
    await click('a');
    await at('left', 'move', 0);
    const space = down => remote ? evaluate("one.key('Space','" + (down ? 'keydown' : 'keyup') + "')") :
      command('Input.dispatchKeyEvent', {type: down ? 'keyDown' : 'keyUp', code: 'Space', key: ' ', windowsVirtualKeyCode: 32});
    await space(true);
    points.near = {x: points.left.x + 14, y: points.left.y + 9};
    await at('near', 'move', 0);
    await space(false);
    const pan = await evaluate('stand.trace()');
    assert.deepEqual(pan.camera, {cx: -14, cy: -9, k: 1}, 'Space pan ' + mode);
    if (remote) await evaluate('one.wheel(' + JSON.stringify(points.near) + ')');
    else await command('Input.dispatchMouseEvent', {type:'mouseWheel', ...points.near, deltaX: 0, deltaY: -10});
    await evaluate('stand.frame()');
    const zoom = await evaluate('stand.trace()');
    assert.equal(zoom.wheel, 1, 'wheel delivery ' + mode);
    assert.ok(zoom.camera.k > 1);
    if (remote) await evaluate('one.escape()');
    else for (const type of ['keyDown', 'keyUp']) {
      await command('Input.dispatchKeyEvent', {type, key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27});
    }
    return {after, pan, zoom};
  }
  try {
    const baseline = await solo(0);
    results.push('One native mouse and keyboard, no additional source');
    assert.deepEqual(await solo(1), baseline);
    results.push('Same native path, one connected silent pair, identical trace');
    assert.deepEqual(await solo(2), baseline);
    results.push('One routed pair only, identical trace');
    results.push(...await evaluate('stand.parallel()'));
  } finally { await evaluate('stand.finish()'); }
}
