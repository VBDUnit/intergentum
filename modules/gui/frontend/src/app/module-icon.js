// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ЗНАЧОК МОДУЛЯ НА КНОПКЕ — палитры и вкладки модулей (владелец, 20.10.2026: «наши иконки — наши, иконка модуля лежит у
   модуля»). Бекенд отдаёт файл значка парой «байты + тип» (icon, icon_type); здесь — к виду { mime, data } (SVG —
   текстом) и к адресу картинки для кнопки. SVG рисуется маской (цветом кнопки), PNG — как есть, адресом blob. */

const svgText = new TextDecoder('utf-8');

// пара бекенда → { mime, data }; уже в нужном виде (макет) — как есть; нет значка или незнакомый вид — null
export function moduleIconOf(entry) {
  const icon = entry.icon;
  if (icon && typeof icon === 'object' && !(icon instanceof Uint8Array) && icon.mime) return icon;
  if (!(icon instanceof Uint8Array) || typeof entry.icon_type !== 'string') return null;
  return entry.icon_type === 'image/svg+xml' ? { mime: entry.icon_type, data: svgText.decode(icon) } : { mime: entry.icon_type, data: icon };
}

// { mime, data } → { url, raw }; PNG — адрес blob (освобождать при замене: releaseIconSrc); нет — значок по умолчанию
export function iconSrc(icon, fallback) {
  if (!icon || !icon.data) return { url: fallback, raw: false };
  if (icon.mime === 'image/svg+xml' && typeof icon.data === 'string') return { url: 'data:image/svg+xml;utf8,' + encodeURIComponent(icon.data), raw: false };
  if (icon.mime === 'image/png' && icon.data instanceof Uint8Array) return { url: URL.createObjectURL(new Blob([icon.data], { type: 'image/png' })), raw: true };
  return { url: fallback, raw: false };
}
export const releaseIconSrc = (src) => { if (src && src.url.startsWith('blob:')) URL.revokeObjectURL(src.url); };
