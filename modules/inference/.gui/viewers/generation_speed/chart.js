// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
(() => {
  const labels = {
    ru: { unit: 'токенов/с', seconds: 'с', chart: 'Скорость генерации по времени',
      estimate: 'Оценка по текстовым порциям, которые получил инференс',
      idle: 'Пока нет замеров', receiving: 'Идёт генерация', finished: 'История агента',
      non_streaming: 'Ответ целиком', waiting: 'Ожидаем следующую текстовую порцию',
      too_few: 'Получено недостаточно порций для замера', current: 'Последняя',
      average: 'Средняя', minimum: 'Минимум', maximum: 'Максимум', median: 'Медиана',
      samples: 'Последние замеры', boundary: 'Новое сообщение' },
    en: { unit: 'tokens/s', seconds: 's', chart: 'Generation speed over time',
      estimate: 'Estimated from the text batches received by inference',
      idle: 'No samples yet', receiving: 'Generating', finished: 'Agent history',
      non_streaming: 'Single response', waiting: 'Waiting for the next text batch',
      too_few: 'Too few batches to measure speed', current: 'Latest',
      average: 'Mean', minimum: 'Minimum', maximum: 'Maximum', median: 'Median',
      samples: 'Recent samples', boundary: 'New message' },
  };
  const keys = ['current', 'average', 'minimum', 'maximum', 'median'];
  const byId = id => document.getElementById(id);
  const panel = byId('panel');
  const canvas = byId('chart');
  const tooltip = byId('point');
  const ctx = canvas.getContext('2d');
  let update = {};
  let selected = -1;
  let plot = null;

  function smoothTrace(points, x, y) {
    const path = new Path2D();
    path.moveTo(x(points[0][0]), y(points[0][1]));
    const secants = points.slice(1).map(([at, rate], i) => (rate - points[i][1]) / (at - points[i][0]));
    // Ограниченные касательные сохраняют монотонность между реальными точками.
    const tangent = (left, right) => Math.sign(left) === Math.sign(right)
      ? Math.sign(left) * Math.min(Math.abs(left), Math.abs(right)) : 0;
    for (const [i, slope] of secants.entries()) {
      const [from, first] = points[i];
      const [to, last] = points[i + 1];
      const third = (to - from) / 3;
      const incoming = tangent(secants[i - 1] ?? slope, slope);
      const outgoing = tangent(slope, secants[i + 1] ?? slope);
      path.bezierCurveTo(x(from + third), y(first + third * incoming),
        x(to - third), y(last - third * outgoing), x(to), y(last));
    }
    return path;
  }

  function draw() {
    const locale = labels[viewer.lang] ? viewer.lang : 'en';
    const text = labels[locale];
    const format = new Intl.NumberFormat(locale, { maximumFractionDigits: 1 });
    const state = update?.status || 'idle';
    const points = update?.points || [];
    const boundaries = update?.boundaries || [];
    const stats = update?.stats;
    const sampleWindow = byId('sample-window');
    const limit = update?.limit;
    sampleWindow.hidden = !points.length || !limit;
    if (!sampleWindow.hidden) {
      sampleWindow.textContent = text.samples + ' · ' + format.format(points.length) + ' / ' + format.format(limit);
    }
    const legend = byId('message-boundary');
    legend.hidden = !boundaries.length;
    legend.textContent = text.boundary;
    const status = byId('status');
    byId('unit').textContent = text.unit;
    byId('unit').title = update?.accuracy === 'estimated' ? text.estimate : '';
    if (status.textContent !== text[state]) status.textContent = text[state];
    status.toggleAttribute('data-live', state === 'receiving');
    canvas.setAttribute('aria-label', boundaries.length ? text.chart + ' · ' + text.boundary : text.chart);
    const empty = byId('empty');
    empty.hidden = points.length > 0 || state === 'idle' || state === 'non_streaming';
    empty.textContent = state === 'receiving' ? text.waiting : text.too_few;
    for (const key of keys) {
      byId(key + '-label').textContent = text[key];
      byId(key).textContent = stats ? format.format(stats[key]) : '—';
    }
    tooltip.hidden = true;
    plot = null;
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    if (width < 72 || !height) return;
    const scale = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
    ctx.setTransform(scale, 0, 0, scale, 0, 0);
    const css = getComputedStyle(panel);
    const color = name => css.getPropertyValue('--' + name).trim();
    const range = points.reduce((maximum, [, rate]) => Math.max(maximum, rate), 0) || 1;
    const magnitude = 10 ** Math.floor(Math.log10(range / 4));
    const step = ([1, 2, 5, 10].find(n => n * magnitude >= range / 4) || 10) * magnitude;
    const top = 8;
    const bottom = height - 23;
    const right = width - 10;
    ctx.font = '11px system-ui, sans-serif';
    const left = 10 + ctx.measureText(format.format(step * 4)).width;
    const y = v => bottom - v / (step * 4) * (bottom - top);
    ctx.textAlign = 'right';
    ctx.textBaseline = 'middle';
    ctx.strokeStyle = color('grid');
    ctx.fillStyle = color('muted');
    for (let i = 0; i <= 4; i++) {
      const line = y(i * step);
      ctx.beginPath();
      ctx.moveTo(left, line);
      ctx.lineTo(right, line);
      ctx.stroke();
      if (points.length) ctx.fillText(format.format(i * step), left - 6, line);
    }
    if (!points.length || right <= left) return;

    const start = points.length === 1 ? 0 : points[0][0];
    const end = points.at(-1)[0];
    const x = t => left + (t - start) / (end - start || 1) * (right - left);
    plot = { start, end, left, right };
    ctx.textBaseline = 'alphabetic';
    const ticks = width < 260 ? [0, 1] : [0, 0.5, 1];
    for (const fraction of ticks) {
      const at = start + (end - start) * fraction;
      ctx.textAlign = fraction === 0 ? 'left' : fraction === 1 ? 'right' : 'center';
      ctx.fillText(format.format(at) + ' ' + text.seconds, x(at), height - 5);
    }

    ctx.strokeStyle = color('muted');
    ctx.setLineDash([4, 4]);
    for (const index of boundaries) {
      const mark = x((points[index - 1][0] + points[index][0]) / 2);
      ctx.beginPath();
      ctx.moveTo(mark, top);
      ctx.lineTo(mark, bottom);
      ctx.stroke();
    }
    ctx.setLineDash([]);
    const gradient = ctx.createLinearGradient(0, top, 0, bottom);
    gradient.addColorStop(0, color('area'));
    gradient.addColorStop(1, 'transparent');
    ctx.strokeStyle = color('accent');
    ctx.lineJoin = 'round';
    ctx.lineWidth = 2;
    let from = 0;
    for (const to of [...(update?.breaks || []), points.length]) {
      const segment = points.slice(from, to);
      from = to;
      if (segment.length === 1) {
        const [[at, rate]] = segment;
        ctx.beginPath();
        ctx.fillStyle = color('accent');
        ctx.arc(x(at), y(rate), 2, 0, 2 * Math.PI);
        ctx.fill();
        continue;
      }
      const trace = smoothTrace(segment, x, y);
      const area = new Path2D(trace);
      area.lineTo(x(segment.at(-1)[0]), bottom);
      area.lineTo(x(segment[0][0]), bottom);
      area.closePath();
      ctx.fillStyle = gradient;
      ctx.fill(area);
      ctx.stroke(trace);
    }
    const highlighted = points[selected] || points.at(-1);
    const [at, rate] = highlighted;
    if (points[selected]) {
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.setLineDash([3, 3]);
      ctx.moveTo(x(at), top);
      ctx.lineTo(x(at), bottom);
      ctx.stroke();
      ctx.setLineDash([]);
      tooltip.textContent = format.format(at) + ' ' + text.seconds + ' · ' + format.format(rate) + ' ' + text.unit;
      tooltip.hidden = false;
    }
    ctx.beginPath();
    ctx.fillStyle = color('accent');
    ctx.arc(x(at), y(rate), 3, 0, 2 * Math.PI);
    ctx.fill();
  }

  canvas.addEventListener('pointermove', event => {
    if (!plot) return;
    const at = plot.start + (event.offsetX - plot.left) / (plot.right - plot.left) * (plot.end - plot.start);
    const index = update.points.findIndex(([time], i, all) =>
      i === all.length - 1 || at <= (time + all[i + 1][0]) / 2);
    if (index !== selected) { selected = index; draw(); }
  });
  function clearSelection() { if (selected >= 0) { selected = -1; draw(); } }
  canvas.addEventListener('pointerleave', clearSelection);
  canvas.addEventListener('blur', clearSelection);
  canvas.addEventListener('keydown', event => {
    const count = update?.points?.length;
    if (!count || !['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
    event.preventDefault();
    const next = selected < 0 ? count - 1 : selected + (event.key === 'ArrowLeft' ? -1 : 1);
    selected = Math.max(0, Math.min(count - 1, next));
    draw();
  });
  viewer.on('data', data => {
    const time = update?.points?.[selected]?.[0];
    update = data;
    selected = time === undefined ? -1 : (data?.points || []).findIndex(([at]) => at === time);
    draw();
  });
  viewer.onLang(draw);
  function applyTheme() {
    document.documentElement.dataset.theme = viewer.theme;
    draw();
  }
  viewer.onTheme(applyTheme);
  new ResizeObserver(() => { viewer.setHeight(Math.ceil(panel.getBoundingClientRect().height)); draw(); }).observe(panel);
  applyTheme();
})();
