// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import assert from 'node:assert/strict';

// Реальные события Chromium идут по одному разу. Во втором проходе
// источник подключён, но не повторяет уже доставленный браузером ввод.
export async function runDragInput(command, results, links) {
  async function evaluate(expression) {
    const out = await command('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true});
    if (out.exceptionDetails) throw Error(out.exceptionDetails.exception?.description || expression);
    return out.result.value;
  }
  async function controls(mode) {
    const remote = mode === 2;
    const at = (name, action, buttons) => remote
      ? evaluate('one.' + action + '(' + JSON.stringify(points[name]) + ', ' + buttons + ')')
      : command('Input.dispatchMouseEvent', {type: {down: 'mousePressed', up: 'mouseReleased', move: 'mouseMoved'}[action],
          button: action === 'move' && !buttons ? 'none' : 'left', buttons, clickCount: action === 'move' ? 0 : 1, ...points[name]});
    async function click(name) { await at(name, 'down', 1); await at(name, 'up', 0); }
    const points = await evaluate((links ? 'links.reset(' : 'stand.start(') + mode + ')');
    return {points, remote, at, click};
  }
  async function solo(mode) {
    const {points, remote, at, click} = await controls(mode);
    if (links) {
      await click('one');
      await evaluate('stand.frame()');
      await at('left', 'down', 1);
      await at('right', 'move', 1);
      await at('right', 'up', 0);
      await evaluate('stand.frame()');
      const draft = await evaluate('links.trace()');
      assert.equal(draft.note, 'default', JSON.stringify({mode, points, draft}));
      if (remote) {
        await evaluate("one.k.send({type:'text', text:'Tea'}); one.key('Enter'); one.key('Enter','keyup')");
      } else {
        await command('Input.insertText', {text: 'Tea'});
        for (const type of ['keyDown', 'keyUp']) {
          await command('Input.dispatchKeyEvent', {type, key: 'Enter', code: 'Enter', windowsVirtualKeyCode: 13});
        }
      }
      await evaluate('stand.frame()');
      await click('left');
      if (remote) await evaluate("one.k.send({type:'text', text:'Back'})");
      else await command('Input.insertText', {text: 'Back'});
      const after = await evaluate('links.trace()');
      assert.deepEqual(after.queries, [{mode: 'one', from: 'left'}], JSON.stringify({mode,draft,after}));
      assert.equal(after.writes.length, 1, JSON.stringify(after));
      assert.equal(after.writes[0].note, 'Tea');
      assert.equal(after.writes[0].to, 'right');
      assert.equal(after.modes + after.held + after.pending, 0);
      assert.deepEqual(after.text, ['Back', '']);
      return {draft, after};
    }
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
  async function mixedNative(type) {
    const {points, click} = await controls(0);
    const send = async (phase, point) => {
      if (type === 'touch') {
        return command('Input.dispatchTouchEvent', {type: ['touchStart', 'touchMove', 'touchEnd'][phase],
          touchPoints: phase === 2 ? [] : [{...point, id: 11}]});
      }
      return command('Input.dispatchMouseEvent', {type: ['mousePressed', 'mouseMoved', 'mouseReleased'][phase],
        pointerType: type, button: 'left', buttons: phase === 2 ? 0 : 1, clickCount: phase === 1 ? 0 : 1, ...point});
    };
    await send(0, points.one); await send(2, points.one);
    await evaluate('stand.frame()');
    await click('left');
    await command('Input.insertText', {text: 'Mouse'});
    const before = await evaluate('links.trace()');
    assert.deepEqual(before.text, ['Mouse', ''], JSON.stringify({type,before}));
    assert.equal(before.queries.length, 0);
    assert.equal(before.modes, 1);
    await send(0, points.left); await send(1, points.right); await send(2, points.right);
    await evaluate('stand.frame()');
    const trace = await evaluate('links.trace()');
    assert.equal(trace.note, 'default', JSON.stringify({type,trace}));
    await command('Input.insertText', {text: 'Native'});
    for (const phase of ['keyDown', 'keyUp']) {
      await command('Input.dispatchKeyEvent', {type: phase, key:'Enter', code:'Enter', windowsVirtualKeyCode:13});
    }
    await evaluate('stand.frame()');
    const after = await evaluate('links.trace()');
    assert.deepEqual(after.text, ['Mouse', '']);
    assert.equal(after.writes.length, 1);
    assert.equal(after.writes[0].note, 'Native');
    assert.equal(after.held + after.pending + after.modes, 0);
    results.push('Native ' + type + ' draws without consuming the mouse click or losing the system keyboard');
  }
  try {
    if (links) await evaluate('stand.links()');
    const baseline = await solo(0);
    results.push('One native mouse and keyboard, no additional source');
    assert.deepEqual(await solo(1), baseline);
    results.push('Same native path, one connected silent pair, identical trace');
    assert.deepEqual(await solo(2), baseline);
    results.push('One routed pair only, identical trace');
    if (links) for (const type of ['pen', 'touch']) await mixedNative(type);
    results.push(...await evaluate(links ? 'links.parallel()' : 'stand.parallel()'));
  } finally { await evaluate('stand.finish()'); }
}
