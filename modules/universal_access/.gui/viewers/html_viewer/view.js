// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
(() => {
  const page = document.getElementById('page');
  const status = document.getElementById('status');
  const messages = {
    ru: {
      title: 'Веб-страница',
      loading: 'Загрузка страницы…',
      broken: 'Не удалось прочитать сохранённую страницу.',
      'too-large': 'Страница превышает лимит предпросмотра.',
      failed: 'Не удалось открыть страницу.',
    },
    en: {
      title: 'Web page',
      loading: 'Loading page…',
      broken: 'Could not read the saved page.',
      'too-large': 'The page exceeds the preview limit.',
      failed: 'Could not open the page.',
    },
  };
  let message = 'loading';
  function paint() {
    const labels = messages[viewer.lang] || messages.en;
    page.title = labels.title;
    status.textContent = labels[message] || labels.failed;
  }
  viewer.onLang(paint);
  viewer.onTheme(theme => document.body.classList.toggle('dark', theme === 'dark'));
  document.body.classList.toggle('dark', viewer.theme === 'dark');
  paint();
  viewer.call('preview').then(({ payload }) => {
    if (!(payload instanceof ArrayBuffer)) {
      message = payload?.error || 'failed';
      paint();
      return;
    }
    page.srcdoc = new TextDecoder().decode(payload);
    status.hidden = true;
    page.hidden = false;
  }).catch(error => {
    message = error.code || 'failed';
    paint();
  });
})();
