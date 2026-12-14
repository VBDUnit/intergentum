// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Просмотрщик документов: колонка или сетка страниц. Каждая просится у бекенда (`page`) только когда видна или вот-вот станет
// видна (`prefetch`); масштаб — кнопками, клавишами + / − и колесом с Ctrl. Сведения (`info`) — число страниц.
// Состояние наружу — масштаб и верхняя видимая страница. Надписи — на языке интерфейса.
"use strict";

(() => {
  const OPTIONS = ViewerBridge.options();
  const option = (key, fallback) => (typeof OPTIONS[key] === "number" ? OPTIONS[key] : fallback);
  const ZOOM_STEP = Math.max(option("zoom_step", 1.15), 1.01);
  const ZOOM_MIN = option("zoom_min", 0.25);
  const ZOOM_MAX = Math.max(option("zoom_max", 30), ZOOM_MIN);
  const PREFETCH = Math.max(0, Math.round(option("prefetch", 1)));
  const A4_RATIO = 210 / 297;

  const TEXTS = {
    ru: { not_document: "Это не документ.", no_page: "Нет такой страницы.", encrypted: "Документ зашифрован.",
          broken: "Не удалось прочитать документ.", failed: "Не удалось показать документ.",
          "too-large": "Страница не поместилась в лимит предпросмотра.", busy: "Просмотрщик временно занят.",
          smaller: "Уменьшить масштаб", bigger: "Увеличить масштаб", zoom: "Масштаб в процентах", reset: "Сбросить масштаб до 100%",
          preparing: "Подготавливаем документ…", page: "стр. {n} из {count}" },
    en: { not_document: "This is not a document.", no_page: "No such page.", encrypted: "The document is encrypted.",
          broken: "Could not read the document.", failed: "The document could not be shown.",
          "too-large": "The page exceeds the preview limit.", busy: "The viewer is temporarily busy.",
          smaller: "Zoom out", bigger: "Zoom in", zoom: "Zoom percentage", reset: "Reset zoom to 100%",
          preparing: "Preparing document…", page: "page {n} of {count}" },
  };
  const words = () => TEXTS[String(ViewerBridge.lang()).slice(0, 2) === "ru" ? "ru" : "en"];

  const pagesBox = document.getElementById("pages");
  const message = document.getElementById("message");
  const zoomField = document.getElementById("zoom");
  const where = document.getElementById("where");
  let count = 0, zoom = 1, slots = [], initialized = false, restored = null, saved = null, documentError = null;

  let inferPageRatio = false;
  let hold = null;
  let shown = false, active = false, wanted = [], timer = null, retryAt = 0, delay = 1000;

  const darkTheme = matchMedia("(prefers-color-scheme: dark)");
  const shadowShapes = new Set();
  const shadowImages = new Map();
  let theme;

  function applyShadow(shape) {
    const url = shadowImages.get(theme + "-" + shape);
    pagesBox.style.setProperty("--page-shadow-" + shape, url ? `url("${url}")` : "none");
  }

  async function loadShadow(requestedTheme, shape) {
    const key = requestedTheme + "-" + shape;
    if (shadowImages.has(key)) return;
    shadowImages.set(key, null); // Кадр запрошен. Постоянный отказ тоже кешируется.
    try {
      const { bytes, contentType } = await ViewerBridge.call("gui.asset", { name: "shadow-" + key + ".png" });
      if (!bytes || contentType !== "image/png") return;
      // Один URL на кадр внутри документа. При выгрузке iframe браузер освобождает его.
      shadowImages.set(key, URL.createObjectURL(new Blob([bytes], { type: contentType })));
      if (requestedTheme === theme) applyShadow(shape);
    } catch (error) {
      // Декоративный ресурс можно запросить при следующем показе после заморозки.
      if (["frozen", "busy", "cancelled"].includes(error?.code)) shadowImages.delete(key);
    }
  }

  function syncShadows() {
    for (const shape of shadowShapes) {
      applyShadow(shape);
      if (shown) loadShadow(theme, shape);
    }
  }

  function syncTheme() {
    const hostTheme = ViewerBridge.theme();
    const next = hostTheme || (darkTheme.matches ? "dark" : "light");
    if (next === theme) return;
    theme = next;
    document.documentElement.dataset.theme = theme;
    syncShadows();
  }

  function setShadowShape(element, ratio) {
    const shape = ratio < 1 ? "portrait" : "landscape";
    element.dataset.shadowShape = shape;
    if (shadowShapes.has(shape)) return;
    shadowShapes.add(shape);
    syncShadows();
  }

  async function pump() {
    if (!shown || active || timer !== null || documentError) return;
    const slot = wanted.find(item => item.state === "waiting");
    if (initialized && !slot) return;
    const remaining = retryAt - Date.now();
    if (remaining > 0) {
      timer = setTimeout(() => { timer = null; pump(); }, remaining);
      return;
    }
    active = true;
    try {
      if (initialized) await load(slot);
      else await start();
      delay = 1000;
    } catch (error) {
      const code = error?.code || "failed";
      if (code === "busy") {
        retryAt = Date.now() + delay;
        delay = Math.min(delay * 2, 16000);
      } else if (code === "frozen" && !shown) {
        // The current demand is reconsidered on show.
      } else if (!slot) {
        say(code);
      } else if (code === "no_page") {
        slot.box.remove();
      } else {
        slot.state = "failed";
        slot.error = code;
        slot.note = document.createElement("div");
        slot.note.className = "failed";
        slot.note.textContent = words()[code] || words().failed;
        slot.box.append(slot.note);
        slot.box.removeAttribute("aria-busy");
      }
    } finally {
      active = false;
      visible();
    }
  }

  function say(code) {
    message.removeAttribute("aria-busy");
    documentError = code || "failed";
    message.textContent = words()[documentError] || words().failed;
    message.hidden = false;
  }

  function layout() {
    pagesBox.style.setProperty("--zoom", String(zoom));
    pagesBox.classList.toggle("overview", zoom < 0.5);
  }

  function setPlaceholderRatio(ratio) {
    pagesBox.style.setProperty("--placeholder-ratio", String(ratio));
    setShadowShape(pagesBox, ratio);
    ViewerBridge.setAspectRatio(ratio);
  }

  async function load(slot) {
    const answer = await ViewerBridge.call("page", { page: slot.index, format: "svg" });
    if (!answer.bytes) throw new Error("failed");
    const image = new Image();
    image.alt = "";
    image.draggable = false;
    const url = URL.createObjectURL(new Blob([answer.bytes], { type: answer.contentType || "image/svg+xml" }));
    try {
      image.src = url;
      await image.decode();
      slot.box.prepend(image);
      slot.state = "ready";
      slot.box.removeAttribute("aria-busy");
      if (image.naturalWidth && image.naturalHeight) {
        const ratio = image.naturalWidth / image.naturalHeight;
        // A restored/scrolled view may render its first page well into the document.
        const anchor = inferPageRatio && pagesBox.scrollTop > 0 && anchorAt(pagesBox.clientWidth / 2, 0);
        slot.box.style.aspectRatio = String(ratio);
        setShadowShape(slot.box, ratio);
        if (inferPageRatio) {
          inferPageRatio = false;
          setPlaceholderRatio(ratio);
          if (anchor) pagesBox.scrollTop = anchor.box.offsetTop + anchor.down * anchor.box.offsetHeight;
        }
      }
    } finally {
      URL.revokeObjectURL(url);
    }
  }

  let pendingPage = null;

  function visible() {
    if (!shown) return;
    if (!initialized) { pump(); return; }
    if (!pagesBox.clientWidth || !pagesBox.clientHeight) return;
    // Preparation can finish while the host pane is hidden.
    if (pendingPage?.isConnected) pagesBox.scrollTop = pendingPage.offsetTop;
    pendingPage = null;
    if (hold?.frame) {
      // Page demand and state messages can run less often than the visual animation.
      const now = performance.now();
      if (now < hold.nextScan) return;
      hold.nextScan = now + 120;
    }
    const top = pagesBox.scrollTop, bottom = top + pagesBox.clientHeight;
    let first = -1, last = -1;
    wanted = [];
    slots.forEach((slot, index) => {
      if (!slot.box.isConnected) return;
      const y = slot.box.offsetTop, h = slot.box.offsetHeight;
      if (y + h >= top && y <= bottom) {
        if (first < 0) first = index;
        last = index;
        wanted.push(slot);
      }
    });
    if (last >= 0) {
      wanted.push(...slots.slice(last + 1, last + 1 + PREFETCH).filter(slot => slot.box.isConnected));
    }
    pump();
    if (first < 0) return;
    where.textContent = words().page.replace("{n}", first + 1).replace("{count}", count);
    if (saved?.page !== first || saved.zoom !== zoom) {
      saved = { zoom, page: first };
      ViewerBridge.setState(saved);
    }
  }

  const smaller = document.getElementById("smaller");
  const bigger = document.getElementById("bigger");
  const reset = document.getElementById("reset");
  const percentage = () => Math.round(zoom * 100) + "%";

  function updateControls() {
    zoomField.value = percentage();
    smaller.disabled = zoom <= ZOOM_MIN;
    bigger.disabled = zoom >= ZOOM_MAX;
    reset.hidden = percentage() === "100%";
  }

  function labelControls() {
    for (const control of [smaller, bigger, zoomField, reset]) {
      control.title = words()[control.id];
      control.setAttribute("aria-label", control.title);
    }
  }

  function anchorAt(x, y) {
    const left = pagesBox.scrollLeft + x, top = pagesBox.scrollTop + y;
    const rect = pagesBox.getBoundingClientRect();
    let box = document.elementFromPoint(rect.left + x, rect.top + y)?.closest(".page");
    if (!box) {
      // In the gap between pages, keep the nearest page in either layout.
      let nearest = Infinity;
      for (const slot of slots) {
        const page = slot.box;
        if (!page.isConnected) continue;
        const dx = Math.max(page.offsetLeft - left, left - page.offsetLeft - page.offsetWidth, 0);
        const dy = Math.max(page.offsetTop - top, top - page.offsetTop - page.offsetHeight, 0);
        const distance = dx * dx + dy * dy;
        if (distance < nearest) { nearest = distance; box = page; }
      }
    }
    return box && { box, x, y, across: (left - box.offsetLeft) / box.offsetWidth,
      down: (top - box.offsetTop) / box.offsetHeight };
  }

  function centreAnchor() {
    return anchorAt(pagesBox.clientWidth / 2, pagesBox.clientHeight / 2);
  }

  function setZoom(value, anchor = centreAnchor()) {
    const next = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, value));
    if (next === zoom) { updateControls(); return; }
    zoom = next;
    layout();
    if (anchor?.box.isConnected) {
      const { box, x, y, across, down } = anchor;
      pagesBox.scrollLeft = box.offsetLeft + across * box.offsetWidth - x;
      pagesBox.scrollTop = box.offsetTop + down * box.offsetHeight - y;
    }
    updateControls();
    visible();
  }

  function applyState() {
    if (typeof restored?.zoom === "number") zoom = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, restored.zoom));
    layout();
    updateControls();
    pendingPage = slots[restored?.page]?.box;
    visible();
  }

  async function start() {
    message.textContent = words().preparing;
    message.setAttribute("aria-busy", "true");
    message.hidden = false;
    const info = (await ViewerBridge.call("info", {})).payload || {};
    inferPageRatio = info.format === "pptx" || info.format === "docx";
    setPlaceholderRatio(info.format === "pptx" ? 16 / 9 : A4_RATIO);
    count = Number(info.page_count) || 0;
    const sources = Array.isArray(info.source_units) ? info.source_units : [];
    initialized = true;
    message.hidden = true;
    message.removeAttribute("aria-busy");
    for (let index = 0; index < count; index += 1) {
      const box = document.createElement("div");
      box.className = "page";
      box.setAttribute("aria-busy", "true");
      const number = document.createElement("span");
      number.className = "number";
      const source = sources[index];
      number.textContent = source?.name ? `${source.number} · ${source.name}` : String(source?.number ?? index + 1);
      if (source?.name) number.title = source.name;
      box.append(number);
      pagesBox.append(box);
      slots.push({ index, box, state: "waiting" });
    }
    applyState();
  }

  labelControls();
  updateControls();
  function stopHold() {
    if (!hold) return;
    clearTimeout(hold.delay);
    cancelAnimationFrame(hold.frame);
    hold = null;
    visible();
  }

  function startHold(button, source) {
    if (!shown || button.disabled) return;
    stopHold();
    const direction = button === bigger ? 1 : -1;
    const anchor = centreAnchor();
    setZoom(zoom * ZOOM_STEP ** direction, anchor);
    if (button.disabled) return;
    hold = { source, delay: 0, frame: 0, nextScan: 0 };
    hold.delay = setTimeout(() => {
      const start = performance.now();
      let previous = start;
      function advance(now) {
        const seconds = Math.max(0, Math.min(now - previous, 50)) / 1000;
        previous = now;
        const stepsPerSecond = 2 + 8 * Math.min(1, (now - start) / 1000);
        setZoom(zoom * ZOOM_STEP ** (direction * seconds * stepsPerSecond), anchor);
        if (button.disabled) stopHold();
        else hold.frame = requestAnimationFrame(advance);
      }
      hold.frame = requestAnimationFrame(advance);
    }, 300);
  }

  for (const button of [smaller, bigger]) {
    button.addEventListener("pointerdown", (event) => {
      if (!event.isPrimary || event.button !== 0) return;
      button.setPointerCapture(event.pointerId);
      startHold(button, event.pointerId);
    });
    for (const name of ["pointerup", "pointercancel", "lostpointercapture"]) {
      button.addEventListener(name, (event) => { if (hold?.source === event.pointerId) stopHold(); });
    }
    // Keyboard and assistive activation can emit a click without a pointer press.
    button.addEventListener("click", (event) => {
      if (!event.detail) setZoom(button === bigger ? zoom * ZOOM_STEP : zoom / ZOOM_STEP);
    });
  }
  window.addEventListener("blur", stopHold);
  window.addEventListener("pagehide", stopHold);
  document.addEventListener("visibilitychange", () => { if (document.hidden) stopHold(); });
  reset.addEventListener("click", () => setZoom(1));
  zoomField.addEventListener("focus", () => zoomField.select());
  zoomField.addEventListener("blur", () => {
    const text = zoomField.value.replace(/\s/g, "");
    if (text !== percentage() && /^\d+(?:[.,]\d+)?%?$/.test(text)) {
      const percent = Number(text.replace("%", "").replace(",", "."));
      if (Number.isFinite(percent)) setZoom(percent / 100);
    }
    updateControls();
  });
  zoomField.addEventListener("keydown", (event) => {
    if (event.key === "Escape") zoomField.value = percentage();
    if (event.key === "Enter" || event.key === "Escape") {
      event.preventDefault();
      zoomField.blur();
    }
  });

  let drag = null;
  pagesBox.addEventListener("pointerdown", (event) => {
    if (drag || !event.isPrimary || event.button !== 0) return;
    const rect = pagesBox.getBoundingClientRect();
    if (event.clientX - rect.left >= pagesBox.clientWidth || event.clientY - rect.top >= pagesBox.clientHeight) return;
    pagesBox.setPointerCapture(event.pointerId);
    drag = { id: event.pointerId, x: event.clientX, y: event.clientY, left: pagesBox.scrollLeft, top: pagesBox.scrollTop };
    pagesBox.classList.add("dragging");
  });
  pagesBox.addEventListener("pointermove", (event) => {
    if (drag?.id !== event.pointerId) return;
    pagesBox.scrollLeft = drag.left + drag.x - event.clientX;
    pagesBox.scrollTop = drag.top + drag.y - event.clientY;
  });
  function endDrag() {
    if (!drag) return;
    if (pagesBox.hasPointerCapture(drag.id)) pagesBox.releasePointerCapture(drag.id);
    drag = null;
    pagesBox.classList.remove("dragging");
  }
  for (const name of ["pointerup", "pointercancel", "lostpointercapture"]) {
    pagesBox.addEventListener(name, (event) => { if (drag?.id === event.pointerId) endDrag(); });
  }
  pagesBox.addEventListener("scroll", visible, { passive: true });
  pagesBox.addEventListener("wheel", (event) => {
    if (!event.ctrlKey) return;
    event.preventDefault();
    const rect = pagesBox.getBoundingClientRect();
    setZoom(event.deltaY < 0 ? zoom * ZOOM_STEP : zoom / ZOOM_STEP, anchorAt(event.clientX - rect.left, event.clientY - rect.top));
  }, { passive: false });
  window.addEventListener("keydown", (event) => {
    if (event.target === zoomField || event.altKey || event.ctrlKey || event.metaKey) return;
    let button;
    if (event.key === "-") button = smaller;
    else if (event.key === "+" || event.key === "=") button = bigger;
    else if ((event.key === " " || event.key === "Enter") && [smaller, bigger].includes(event.target)) button = event.target;
    if (!button) return;
    event.preventDefault();
    if (!event.repeat) startHold(button, event.code || event.key);
  });
  window.addEventListener("keyup", (event) => {
    if (hold?.source === (event.code || event.key)) stopHold();
  });
  new ResizeObserver(visible).observe(pagesBox);
  ViewerBridge.on("restore", (state) => {
    restored = state;
    if (slots.length) applyState();
  });
  syncTheme();
  darkTheme.addEventListener("change", syncTheme);
  ViewerBridge.on("theme", syncTheme);
  ViewerBridge.on("show", () => { shown = true; visible(); syncShadows(); });
  ViewerBridge.on("hide", () => {
    shown = false;
    stopHold();
    endDrag();
    clearTimeout(timer);
    timer = null;
  });
  ViewerBridge.onLang(() => {
    labelControls();
    if (documentError) say(documentError);
    else if (!initialized) message.textContent = words().preparing;
    for (const slot of slots) {
      if (slot.note) slot.note.textContent = words()[slot.error] || words().failed;
    }
    visible();
  });
})();
