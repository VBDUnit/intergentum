// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Пример для отдельной страницы. Движок уже загружен по SCRIPTS.txt.
// В документе одна точка подключения, число холстов определяет хозяин.
import {createInputRouter} from '/static/src/core/input-router.js';
import {bindAction, setInputPort} from '/static/vendor/controls/l1/input.js';

export function mount(hosts, button, onClick, {wake, ...options} = {}) {
  const router = createInputRouter(window, wake);
  setInputPort(document, router.port);
  const action = bindAction(button, onClick, () => !button.disabled);
  const engines = hosts.map(host => {
    const engine = Intergentum.graph.createEngine({...options, inputPort: router.port});
    engine.attach(host);
    return engine;
  });
  return {
    engines, router,
    addPair(id) {
      const source = router.connect();
      const pointer = source.pointer(id);
      const keyboard = source.keyboard(id);
      keyboard.bind(pointer);
      return {pointer, keyboard, close: source.close};
    },
    close() {
      action.close();
      for (const engine of engines) engine.detach();
      router.dispose();
      setInputPort(document, null);
    },
  };
}
