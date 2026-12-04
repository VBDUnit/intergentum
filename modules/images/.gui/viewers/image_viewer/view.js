// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Просмотрщик изображений (арх images §6 `.gui/viewers`; решение владельца 26.10).
//
// Масштаб — колесом к курсору; панорама — перетаскиванием; двойной щелчок и клавиши 0 / F — «вписать» ↔ «1:1».
// До 2× картинка сглаживается, выше — ближайший сосед; сетка пикселей проявляется плавно с 10× до 20×, толщиной в
// один экранный пиксель. Подпись — размеры, масштаб, координаты пикселя под курсором и его цвет. Вектор (svg; emf и
// wmf — через бекенд в svg) показывается вектором, без сетки. Анимацию (gif, apng) браузер проигрывает сам; пауза —
// покадровый просмотр кадрами бекенда.
//
// Чего браузер не покажет (tga, qoi, pcx, pnm, xbm, xpm, tiff, dib), бекенд отдаёт png. Тип узнаётся по байтам
// заголовка, подсказка — запасной путь. Договор с рантаймом интерфейса — в bridge.js. Просмотрщик смертен (договор
// gui §5): ракурс и кадр уходят наружу `setState` при каждом изменении и возвращаются событием `restore`.
"use strict";

(() => {
  // Числа показа — из `[options.view]` манифеста (viewer.toml); не задано или не число — умолчание здесь.
  const OPTIONS = ViewerBridge.options();
  const option = (key, fallback) => (Number.isFinite(OPTIONS[key]) && OPTIONS[key] > 0 ? OPTIONS[key] : fallback);
  const ZOOM_STEP = Math.max(option("zoom_step", 1.15), 1.01);
  const ZOOM_MIN = option("zoom_min", 0.01);
  const ZOOM_MAX = Math.max(option("zoom_max", 256), ZOOM_MIN);
  const SMOOTH_UNTIL = option("smooth_until", 2);
  const GRID_FROM = option("grid_from", 10);
  const GRID_FULL = Math.max(option("grid_full", 20), GRID_FROM + 1);
  const GRID_ALPHA = Math.min(option("grid_alpha", 0.35), 1);

  const stage = document.getElementById("stage");
  const picture = document.getElementById("picture");
  const grid = document.getElementById("grid");
  const caption = document.getElementById("caption");
  const message = document.getElementById("message");
  const framesBar = document.getElementById("frames");
  const frameLabel = document.getElementById("frame-label");
  const playButton = document.getElementById("play");

  // fitted — масштаб следит за окном; enlarged — «вписать» с увеличением, иначе не крупнее 1:1 (маленькая иконка
  // открывается как есть, а не в 1000%; решение владельца 27.10).
  const view = { scale: 1, x: 0, y: 0, fitted: true, enlarged: false };
  let source = null;        // { url, vector, width, height }
  let imageRect = null;     // начало и шаг исходных пикселей в координатах поля просмотра
  let pixels = null;        // ImageData кадра на экране (для цвета под курсором)
  let animation = null;     // { url, count, durations, index, playing }
  let pointer = null;
  let drag = null;
  let urls = [];

  // ---------- распознавание по байтам ----------

  function startsWith(bytes, signature, offset = 0) {
    if (bytes.length < offset + signature.length) return false;
    for (let i = 0; i < signature.length; i++) if (bytes[offset + i] !== signature[i]) return false;
    return true;
  }

  function hasChunk(bytes, name) {
    // PNG: поиск чанка до первого IDAT (acTL обязан стоять раньше данных).
    let at = 8;
    while (at + 8 <= bytes.length) {
      const length = (bytes[at] << 24 | bytes[at + 1] << 16 | bytes[at + 2] << 8 | bytes[at + 3]) >>> 0;
      const type = String.fromCharCode(bytes[at + 4], bytes[at + 5], bytes[at + 6], bytes[at + 7]);
      if (type === name) return true;
      if (type === "IDAT") return false;
      at += 12 + length;
    }
    return false;
  }

  function looksLikeSvg(bytes) {
    const head = new TextDecoder("utf-8", { fatal: false }).decode(bytes.subarray(0, 4096)).replace(/^﻿/, "");
    return /^\s*</.test(head) && /<svg[\s>]/i.test(head);
  }

  function kindOf(bytes, hint) {
    if (startsWith(bytes, [0x89, 0x50, 0x4e, 0x47])) return { native: "image/png", animated: hasChunk(bytes, "acTL") };
    if (startsWith(bytes, [0xff, 0xd8, 0xff])) return { native: "image/jpeg" };
    if (startsWith(bytes, [0x47, 0x49, 0x46, 0x38])) return { native: "image/gif", animated: true };
    if (startsWith(bytes, [0x42, 0x4d])) return { native: "image/bmp" };
    if (startsWith(bytes, [0, 0, 1, 0]) || startsWith(bytes, [0, 0, 2, 0])) return { native: "image/x-icon" };
    if (startsWith(bytes, [0x20, 0x45, 0x4d, 0x46], 40)) return { metafile: true };
    if (startsWith(bytes, [0xd7, 0xcd, 0xc6, 0x9a]) || startsWith(bytes, [1, 0, 9, 0])
        || startsWith(bytes, [2, 0, 9, 0])) return { metafile: true };
    if (looksLikeSvg(bytes)) return { native: "image/svg+xml", vector: true };
    if (hint === "image/emf" || hint === "image/wmf") return { metafile: true };
    return { converted: true };
  }

  // ---------- показ ----------

  function blobUrl(bytes, type) {
    const url = URL.createObjectURL(new Blob([bytes], { type }));
    urls.push(url);
    return url;
  }

  function forgetUrls() {
    for (const url of urls) URL.revokeObjectURL(url);
    urls = [];
  }

  //: Надписи человеку по кодам отказа — на языке интерфейса (`viewer.lang`); неизвестный код — общая надпись.
  const MESSAGES = {
    ru: { not_image: "Это не картинка.", not_raster: "Векторную картинку здесь не показать.",
          not_metafile: "Это не emf и не wmf.", no_frame: "Такого кадра нет.", broken: "Файл картинки повреждён.",
          raw_needs_meta: "У сырых пикселей нет сведений о размере — показать нечем.",
          other: "Картинку не удалось показать." },
    en: { not_image: "This is not an image.", not_raster: "This vector image cannot be shown here.",
          not_metafile: "This is not an emf or wmf file.", no_frame: "There is no such frame.",
          broken: "The image file is damaged.", raw_needs_meta: "These raw pixels carry no size details, so they cannot be shown.",
          other: "The image could not be shown." },
  };

  function explain(error) {
    const lang = String(ViewerBridge.lang()).slice(0, 2) === "ru" ? "ru" : "en";
    const code = error && error.code;
    return MESSAGES[lang][code] || MESSAGES[lang].other;
  }

  function say(text) {
    message.textContent = text;
    message.hidden = !text;
  }

  function load(url) {
    return new Promise((resolve, reject) => {
      picture.onload = () => resolve();
      picture.onerror = () => reject(new Error("the browser could not draw this image"));
      picture.src = url;
    });
  }

  function samplePixels() {
    pixels = null;
    if (source.vector || !picture.naturalWidth) return;
    try {
      const canvas = document.createElement("canvas");
      canvas.width = picture.naturalWidth;
      canvas.height = picture.naturalHeight;
      const context = canvas.getContext("2d", { willReadFrequently: true });
      context.drawImage(picture, 0, 0);
      pixels = context.getImageData(0, 0, canvas.width, canvas.height);
    } catch (error) {
      pixels = null;     // нет доступа к пикселям — подпись без цвета
    }
  }

  async function show(url, vector) {
    await load(url);
    source = { url, vector, width: picture.naturalWidth, height: picture.naturalHeight };
    ViewerBridge.setAspectRatio(source.width / source.height);
    samplePixels();
    if (view.fitted) fit(); else apply();
  }

  async function start() {
    say("");
    forgetUrls();
    animation = null;
    framesBar.hidden = true;
    view.fitted = true;
    view.enlarged = false;
    try {
      const chunk = await ViewerBridge.body();
      const kind = kindOf(chunk.bytes, chunk.contentType);
      if (kind.native) {
        await show(blobUrl(chunk.bytes, kind.native), !!kind.vector);
      } else if (kind.metafile) {
        const answer = await ViewerBridge.call("svg", {});
        await show(blobUrl(answer.bytes, "image/svg+xml"), true);
      } else {
        const answer = await ViewerBridge.call("png", {});
        await show(blobUrl(answer.bytes, answer.contentType || "image/png"), false);
        kind.animated = answer.contentType === "image/apng";
      }
      if (kind.animated) await prepareAnimation();
      restore();
    } catch (error) {
      say(explain(error));
    }
  }

  // ---------- состояние наружу и назад ----------

  const STATE_DELAY_MS = 250;
  let stateTimer = null;
  let restored = null;

  function publishState() {
    clearTimeout(stateTimer);
    stateTimer = setTimeout(() => ViewerBridge.setState({
      scale: view.scale, x: view.x, y: view.y, fitted: view.fitted, enlarged: view.enlarged,
      frame: animation && !animation.playing ? animation.index : null,
    }), STATE_DELAY_MS);
  }

  function restore() {
    if (!restored || !source) return;
    const state = restored;
    restored = null;
    if (state.fitted && state.enlarged) fit(true);
    if (!state.fitted && typeof state.scale === "number") {
      view.scale = Math.min(Math.max(state.scale, ZOOM_MIN), ZOOM_MAX);
      view.x = Number(state.x) || 0;
      view.y = Number(state.y) || 0;
      view.fitted = false;
      apply();
    }
    if (animation && typeof state.frame === "number") showFrame(state.frame);
  }

  ViewerBridge.on("restore", (state) => {
    restored = state || null;
    restore();
  });

  // ---------- анимация ----------

  async function prepareAnimation() {
    let info;
    try {
      info = (await ViewerBridge.call("info", {})).payload;
    } catch (error) {
      return;                       // без сведений — просто проигрывается браузером
    }
    if (!info || !(info.frame_count > 1)) return;
    animation = { url: source.url, count: info.frame_count, durations: info.durations_ms || [], index: 0,
                  playing: true };
    framesBar.hidden = false;
    paintFrameBar();
  }

  function paintFrameBar() {
    playButton.innerHTML = animation.playing ? "&#10074;&#10074;" : "&#9654;&#9654;";
    const duration = animation.durations[animation.index];
    frameLabel.textContent = animation.playing ? `${animation.count} frames`
      : `${animation.index + 1} / ${animation.count}` + (duration !== undefined ? ` · ${duration} ms` : "");
  }

  async function showFrame(index) {
    animation.index = (index + animation.count) % animation.count;
    animation.playing = false;
    paintFrameBar();
    try {
      const answer = await ViewerBridge.call("frame", { index: animation.index });
      await show(blobUrl(answer.bytes, answer.contentType || "image/png"), false);
    } catch (error) {
      say(explain(error));
    }
  }

  async function togglePlay() {
    if (!animation) return;
    if (animation.playing) {
      await showFrame(animation.index);
      return;
    }
    animation.playing = true;
    paintFrameBar();
    await show(animation.url, false);
  }

  document.getElementById("prev").addEventListener("click", () => animation && showFrame(animation.index - 1));
  document.getElementById("next").addEventListener("click", () => animation && showFrame(animation.index + 1));
  playButton.addEventListener("click", togglePlay);

  // ---------- масштаб и панорама ----------

  function fitScale() {
    const box = stage.getBoundingClientRect();
    return Math.min(box.width / source.width, box.height / source.height);
  }

  function fit(enlarge = view.enlarged) {
    if (!source) return;
    const box = stage.getBoundingClientRect();
    const scale = enlarge ? fitScale() : Math.min(fitScale(), 1);
    view.enlarged = enlarge;
    view.scale = Math.min(Math.max(scale, ZOOM_MIN), ZOOM_MAX);
    view.x = (box.width - source.width * view.scale) / 2;
    view.y = (box.height - source.height * view.scale) / 2;
    view.fitted = true;
    apply();
  }

  function zoomAt(scale, cx, cy) {
    const clamped = Math.min(Math.max(scale, ZOOM_MIN), ZOOM_MAX);
    view.x = cx - (cx - view.x) * (clamped / view.scale);
    view.y = cy - (cy - view.y) * (clamped / view.scale);
    view.scale = clamped;
    view.fitted = false;
    apply();
  }

  function oneToOne(cx, cy) {
    zoomAt(1, cx, cy);
  }

  function apply() {
    if (!source) return;
    // Размер задаётся после зума: CSS scale увеличивал и ошибку округления исходного <img> при дробном DPR.
    picture.style.width = `${source.width * view.scale}px`;
    picture.style.height = `${source.height * view.scale}px`;
    picture.style.transform = `translate(${view.x}px, ${view.y}px)`;
    picture.classList.toggle("pixelated", !source.vector && view.scale > SMOOTH_UNTIL);
    const box = stage.getBoundingClientRect();
    const rect = picture.getBoundingClientRect();
    imageRect = { x: rect.left - box.left, y: rect.top - box.top,
                  stepX: rect.width / source.width, stepY: rect.height / source.height };
    drawGrid(box);
    paintCaption();
    publishState();
  }

  function gridAlpha() {
    if (!source || source.vector || view.scale < GRID_FROM) return 0;
    const t = Math.min((view.scale - GRID_FROM) / (GRID_FULL - GRID_FROM), 1);
    return GRID_ALPHA * t * t * (3 - 2 * t);      // S-кривая
  }

  function drawGrid(box) {
    const ratio = window.devicePixelRatio || 1;
    grid.width = Math.round(box.width * ratio);
    grid.height = Math.round(box.height * ratio);
    grid.style.width = `${box.width}px`;
    grid.style.height = `${box.height}px`;
    const context = grid.getContext("2d");
    context.clearRect(0, 0, grid.width, grid.height);
    const alpha = gridAlpha();
    if (!alpha || !grid.width || !grid.height) return;
    const { x: left, y: top, stepX, stepY } = imageRect;
    const ratioX = grid.width / box.width;
    const ratioY = grid.height / box.height;
    const x0 = Math.max(0, Math.floor(-left / stepX));
    const y0 = Math.max(0, Math.floor(-top / stepY));
    const x1 = Math.min(source.width, Math.ceil((box.width - left) / stepX));
    const y1 = Math.min(source.height, Math.ceil((box.height - top) / stepY));
    context.strokeStyle = `rgba(128, 128, 128, ${alpha})`;
    context.lineWidth = 1;
    context.beginPath();
    for (let x = x0; x <= x1; x++) {
      const at = Math.round((left + x * stepX) * ratioX) + 0.5;
      context.moveTo(at, Math.round((top + y0 * stepY) * ratioY));
      context.lineTo(at, Math.round((top + y1 * stepY) * ratioY));
    }
    for (let y = y0; y <= y1; y++) {
      const at = Math.round((top + y * stepY) * ratioY) + 0.5;
      context.moveTo(Math.round((left + x0 * stepX) * ratioX), at);
      context.lineTo(Math.round((left + x1 * stepX) * ratioX), at);
    }
    context.stroke();
  }

  function hex(value) {
    return value.toString(16).padStart(2, "0");
  }

  function paintCaption() {
    if (!source) {
      caption.textContent = "";
      return;
    }
    const parts = [`${source.width}×${source.height}`, `${Math.round(view.scale * 1000) / 10}%`];
    if (pointer && imageRect) {
      const x = Math.floor((pointer.x - imageRect.x) / imageRect.stepX);
      const y = Math.floor((pointer.y - imageRect.y) / imageRect.stepY);
      if (x >= 0 && y >= 0 && x < source.width && y < source.height) {
        parts.push(`${x}, ${y}`);
        if (pixels && pixels.width === source.width) {
          const at = (y * pixels.width + x) * 4;
          const d = pixels.data;
          parts.push(`#${hex(d[at])}${hex(d[at + 1])}${hex(d[at + 2])}` + (d[at + 3] < 255 ? ` α${d[at + 3]}` : ""));
        }
      }
    }
    caption.textContent = parts.join(" · ");
  }

  function local(event) {
    const box = stage.getBoundingClientRect();
    return { x: event.clientX - box.left, y: event.clientY - box.top };
  }

  stage.addEventListener("wheel", (event) => {
    event.preventDefault();
    const at = local(event);
    const notches = event.deltaMode === 1 ? event.deltaY / 3 : event.deltaY / 100;
    zoomAt(view.scale * Math.pow(ZOOM_STEP, -notches), at.x, at.y);
  }, { passive: false });

  stage.addEventListener("pointerdown", (event) => {
    drag = { id: event.pointerId, x: event.clientX, y: event.clientY, vx: view.x, vy: view.y };
    stage.setPointerCapture(event.pointerId);
    stage.classList.add("dragging");
  });

  stage.addEventListener("pointermove", (event) => {
    pointer = local(event);
    if (drag && drag.id === event.pointerId) {
      view.x = drag.vx + event.clientX - drag.x;
      view.y = drag.vy + event.clientY - drag.y;
      view.fitted = false;
      apply();
      return;
    }
    paintCaption();
  });

  function endDrag(event) {
    if (drag && drag.id === event.pointerId) {
      drag = null;
      stage.classList.remove("dragging");
    }
  }

  stage.addEventListener("pointerup", endDrag);
  stage.addEventListener("pointercancel", endDrag);
  stage.addEventListener("pointerleave", () => {
    pointer = null;
    paintCaption();
  });

  stage.addEventListener("dblclick", (event) => {
    const at = local(event);
    // открыто «не крупнее 1:1» → вписать с увеличением (если картинка меньше окна), иначе 1:1; дальше — назад
    if (view.fitted && !view.enlarged) {
      if (fitScale() > 1) fit(true); else oneToOne(at.x, at.y);
    } else {
      fit(false);
    }
  });

  window.addEventListener("keydown", (event) => {
    const box = stage.getBoundingClientRect();
    const cx = pointer ? pointer.x : box.width / 2;
    const cy = pointer ? pointer.y : box.height / 2;
    if (event.key === "0" || event.key === "1") oneToOne(cx, cy);
    else if (event.key === "f" || event.key === "F") fit(true);
    else if (event.key === "+" || event.key === "=") zoomAt(view.scale * ZOOM_STEP, cx, cy);
    else if (event.key === "-") zoomAt(view.scale / ZOOM_STEP, cx, cy);
    else if (event.key === " " && animation) togglePlay();
    else if (event.key === "ArrowLeft" && animation) showFrame(animation.index - 1);
    else if (event.key === "ArrowRight" && animation) showFrame(animation.index + 1);
    else return;
    event.preventDefault();
  });

  new ResizeObserver(() => (view.fitted ? fit() : apply())).observe(stage);

  start();
})();
