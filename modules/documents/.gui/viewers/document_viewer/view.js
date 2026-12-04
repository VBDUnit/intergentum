// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Просмотрщик документов: столбец страниц, каждая просится у бекенда (`page`) только когда видна или вот-вот станет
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
  const A4 = 297 / 210;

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

  let shown = false, active = false, wanted = [], timer = null, retryAt = 0, delay = 1000;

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

  function width() {
    return Math.max(80, Math.round((pagesBox.clientWidth - 24) * zoom));
  }

  function layout() {
    const pageWidth = width();
    for (const slot of slots) {
      slot.box.style.width = pageWidth + "px";
      slot.box.style.height = Math.round(pageWidth * slot.aspect) + "px";
    }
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
      if (image.naturalWidth > 0) slot.aspect = image.naturalHeight / image.naturalWidth;
      layout();
    } finally {
      URL.revokeObjectURL(url);
    }
  }

  function visible() {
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
  }

  function labelControls() {
    for (const control of [smaller, bigger, zoomField, reset]) {
      control.title = words()[control.id];
      control.setAttribute("aria-label", control.title);
    }
  }

  function setZoom(value, x = pagesBox.clientWidth / 2, y = pagesBox.clientHeight / 2) {
    const next = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, value));
    if (next === zoom) { updateControls(); return; }
    // The point under the pointer (or the viewport centre) stays on the same page.
    const top = pagesBox.scrollTop + y;
    const slot = slots.find(({ box }) => box.isConnected && box.offsetTop + box.offsetHeight >= top);
    const box = slot?.box;
    const across = box && (pagesBox.scrollLeft + x - box.offsetLeft) / box.offsetWidth;
    const down = box && (top - box.offsetTop) / box.offsetHeight;
    zoom = next;
    layout();
    if (box) {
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
    if (slots[restored?.page]?.box.isConnected) pagesBox.scrollTop = slots[restored.page].box.offsetTop;
    visible();
  }

  async function start() {
    message.textContent = words().preparing;
    message.setAttribute("aria-busy", "true");
    message.hidden = false;
    const info = (await ViewerBridge.call("info", {})).payload || {};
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
      slots.push({ index, box, aspect: A4, state: "waiting" });
    }
    ViewerBridge.setAspectRatio(1 / A4);
    applyState();
  }

  labelControls();
  updateControls();
  smaller.addEventListener("click", () => setZoom(zoom / ZOOM_STEP));
  bigger.addEventListener("click", () => setZoom(zoom * ZOOM_STEP));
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
    setZoom(event.deltaY < 0 ? zoom * ZOOM_STEP : zoom / ZOOM_STEP, event.clientX - rect.left, event.clientY - rect.top);
  }, { passive: false });
  window.addEventListener("keydown", (event) => {
    if (event.target === zoomField || event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.key === "+" || event.key === "=") setZoom(zoom * ZOOM_STEP);
    if (event.key === "-") setZoom(zoom / ZOOM_STEP);
  });
  window.addEventListener("resize", () => { layout(); visible(); });
  ViewerBridge.on("restore", (state) => {
    restored = state;
    if (slots.length) applyState();
  });
  ViewerBridge.on("show", () => { shown = true; visible(); });
  ViewerBridge.on("hide", () => {
    endDrag();
    shown = false;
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
