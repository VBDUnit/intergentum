// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
(() => {
  const page = document.getElementById('page');
  const status = document.getElementById('status');
  const viewport = document.getElementById('viewport');
  const bar = document.getElementById('zoom-bar');
  const field = document.getElementById('zoom');
  const smaller = document.getElementById('smaller');
  const bigger = document.getElementById('bigger');
  const reset = document.getElementById('reset');
  const options = viewer.options;
  const min = Math.max(1, Math.min(100, Math.round(100 * (options.zoom_min ?? 0.25))));
  const max = Math.min(3000, Math.max(100, Math.round(100 * (options.zoom_max ?? 30))));
  const step = Math.max(1.01, options.zoom_step ?? 1.15);
  field.min = min;
  field.max = max;
  let percent = 100;
  const messages = {
    ru: {
      title: 'Веб-страница',
      loading: 'Загрузка страницы…',
      broken: 'Не удалось прочитать сохранённую страницу.',
      'too-large': 'Страница превышает лимит предпросмотра.',
      failed: 'Не удалось открыть страницу.',
      smaller: 'Уменьшить масштаб',
      bigger: 'Увеличить масштаб',
      zoom: 'Масштаб в процентах',
      reset: 'Сбросить масштаб до 100%',
    },
    en: {
      title: 'Web page',
      loading: 'Loading page…',
      broken: 'Could not read the saved page.',
      'too-large': 'The page exceeds the preview limit.',
      failed: 'Could not open the page.',
      smaller: 'Zoom out',
      bigger: 'Zoom in',
      zoom: 'Zoom percentage',
      reset: 'Reset zoom to 100%',
    },
  };
  let message = 'loading';
  function paint() {
    const labels = messages[viewer.lang] || messages.en;
    page.title = labels.title;
    status.textContent = labels[message] || labels.failed;
    for (const [control, key] of [[smaller, 'smaller'], [bigger, 'bigger'], [field, 'zoom'], [reset, 'reset']]) {
      control.title = labels[key];
      control.setAttribute('aria-label', labels[key]);
    }
  }
  function setZoom(value, save = true) {
    const previous = percent;
    percent = Number.isFinite(value) ? Math.max(min, Math.min(max, Math.round(value))) : percent;
    field.value = percent;
    smaller.disabled = percent === min;
    bigger.disabled = percent === max;
    page.style.zoom = percent / 100;
    // Keep the layout viewport at its original width while scaling the rendered page.
    page.style.width = `${percent}%`;
    if (save && percent !== previous) viewer.setState({ zoom: percent / 100 });
  }
  smaller.addEventListener('click', () => setZoom(percent / step));
  bigger.addEventListener('click', () => setZoom(percent * step));
  reset.addEventListener('click', () => setZoom(100));
  field.addEventListener('change', () => setZoom(field.valueAsNumber));
  field.addEventListener('keydown', event => {
    if (event.key === 'Enter') {
      event.preventDefault();
      setZoom(field.valueAsNumber);
      field.blur();
    }
  });
  viewer.on('restore', restored => setZoom(restored?.zoom * 100, false));
  viewer.onLang(paint);
  viewer.onTheme(theme => document.body.classList.toggle('dark', theme === 'dark'));
  document.body.classList.toggle('dark', viewer.theme === 'dark');
  paint();
  setZoom(percent, false);
  viewer.call('preview').then(({ payload }) => {
    if (!(payload instanceof ArrayBuffer)) {
      message = payload?.error || 'failed';
      paint();
      return;
    }
    page.srcdoc = new TextDecoder().decode(payload);
    status.hidden = true;
    viewport.hidden = false;
    bar.hidden = false;
  }).catch(error => {
    message = error.code || 'failed';
    paint();
  });
})();
