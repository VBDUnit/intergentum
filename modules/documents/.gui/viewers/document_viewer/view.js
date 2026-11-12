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
  const ZOOM_MAX = Math.max(option("zoom_max", 4), ZOOM_MIN);
  const PREFETCH = Math.max(0, Math.round(option("prefetch", 1)));
  const A4 = 297 / 210;

  const TEXTS = {
    ru: { not_document: "Это не документ.", no_page: "Нет такой страницы.", encrypted: "Документ зашифрован.",
          broken: "Документ повреждён или не поддерживается.", failed: "Не удалось показать документ.",
          page: "стр. {n} из {count}" },
    en: { not_document: "This is not a document.", no_page: "No such page.", encrypted: "The document is encrypted.",
          broken: "The document is broken or not supported.", failed: "The document could not be shown.",
          page: "page {n} of {count}" },
  };
  const words = () => TEXTS[String(ViewerBridge.lang()).slice(0, 2) === "ru" ? "ru" : "en"];

  const pagesBox = document.getElementById("pages");
  const message = document.getElementById("message");
  const zoomLabel = document.getElementById("zoom");
  const where = document.getElementById("where");
  let count = 0, zoom = 1, aspect = A4, slots = [], stateTimer = null;

  function say(code) {
    message.textContent = words()[code] || words().failed;
    message.hidden = false;
  }

  function width() {
    return Math.max(80, Math.round((pagesBox.clientWidth - 24) * zoom));
  }

  function layout() {
    for (const slot of slots) {
      slot.box.style.width = width() + "px";
      slot.box.style.height = Math.round(width() * slot.aspect) + "px";
    }
    zoomLabel.textContent = Math.round(zoom * 100) + "%";
  }

  async function load(slot) {
    if (slot.loading) return;
    slot.loading = true;
    try {
      // Страница — вектором: при любом масштабе резкая, буквы — кривыми (глиф хранится в svg один раз).
      const answer = await ViewerBridge.call("page", { page: slot.index, format: "svg" });
      if (!answer.bytes) throw Object.assign(new Error("failed"), { code: "failed" });
      const image = new Image();
      image.alt = "";
      image.onload = () => {
        if (image.naturalWidth > 0) slot.aspect = image.naturalHeight / image.naturalWidth;
        layout();
      };
      image.src = URL.createObjectURL(new Blob([answer.bytes], { type: answer.contentType || "image/svg+xml" }));
      slot.box.prepend(image);
    } catch (error) {
      // Отказ одной страницы — надпись в её месте, а не слой на весь просмотрщик: слой во весь кадр перехватывал
      // мышь, и уже нарисованные страницы переставали листаться (12.11). Повторного запроса нет: место помечено.
      if (error && error.code === "no_page") {
        slot.box.remove();
        return;
      }
      const note = document.createElement("div");
      note.className = "failed";
      note.textContent = words()[error && error.code] || words().failed;
      slot.box.append(note);
    }
  }

  function visible() {
    const top = pagesBox.scrollTop, bottom = top + pagesBox.clientHeight;
    let first = -1;
    slots.forEach((slot, index) => {
      const y = slot.box.offsetTop, h = slot.box.offsetHeight;
      if (y + h >= top && y <= bottom) {
        if (first < 0) first = index;
        for (let k = index; k <= Math.min(slots.length - 1, index + PREFETCH); k += 1) load(slots[k]);
      }
    });
    if (first >= 0) where.textContent = words().page.replace("{n}", first + 1).replace("{count}", count);
    clearTimeout(stateTimer);
    stateTimer = setTimeout(() => ViewerBridge.setState({ zoom, page: Math.max(first, 0) }), 250);
  }

  function setZoom(value) {
    zoom = Math.min(ZOOM_MAX, Math.max(ZOOM_MIN, value));
    layout();
    visible();
  }

  async function start(state) {
    try {
      const info = (await ViewerBridge.call("info", {})).payload || {};
      count = Number(info.page_count) || 0;
    } catch (error) {
      say(error && error.code);
      return;
    }
    slots = [];
    pagesBox.textContent = "";
    for (let index = 0; index < count; index += 1) {
      const box = document.createElement("div");
      box.className = "page";
      const number = document.createElement("span");
      number.className = "number";
      number.textContent = String(index + 1);
      box.append(number);
      pagesBox.append(box);
      slots.push({ index, box, aspect, loading: false });
    }
    ViewerBridge.setHeight(Math.round(window.innerWidth * aspect));
    if (state && typeof state.zoom === "number") zoom = state.zoom;
    layout();
    if (state && slots[state.page]) pagesBox.scrollTop = slots[state.page].box.offsetTop;
    visible();
  }

  document.getElementById("smaller").addEventListener("click", () => setZoom(zoom / ZOOM_STEP));
  document.getElementById("bigger").addEventListener("click", () => setZoom(zoom * ZOOM_STEP));
  pagesBox.addEventListener("scroll", visible, { passive: true });
  pagesBox.addEventListener("wheel", (event) => {
    if (!event.ctrlKey) return;
    event.preventDefault();
    setZoom(event.deltaY < 0 ? zoom * ZOOM_STEP : zoom / ZOOM_STEP);
  }, { passive: false });
  window.addEventListener("keydown", (event) => {
    if (event.key === "+" || event.key === "=") setZoom(zoom * ZOOM_STEP);
    if (event.key === "-") setZoom(zoom / ZOOM_STEP);
  });
  window.addEventListener("resize", () => { layout(); visible(); });
  ViewerBridge.on("restore", (state) => start(state));
  ViewerBridge.onLang(() => visible());
  start(null);
})();
