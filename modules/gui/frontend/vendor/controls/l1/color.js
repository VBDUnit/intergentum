// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// color — модель цвета для контролов выбора (ColorPalette, ColorField,
// ColorPicker). Без DOM.
//
// Значение наружу — строка HEX: '#RRGGBB' или, с альфой, '#RRGGBBAA'.
// Внутри — {r, g, b, a} (0..255, a 0..1) и HSV для полей, чтобы тон не
// прыгал на сером и чёрном (у них тона нет — его держит поле).
//
// parseHex — «умный» ввод текста:
//   пробелы по краям не мешают, регистр не важен, решётка необязательна;
//   3 / 6 цифр — без альфы, 4 / 8 — с альфой ('#f80c' = '#ff8800cc');
//   без опции альфы введённая альфа отбрасывается (цвет принимается).
//   Всё остальное — null: поле подсвечивает ошибку и цвет не трогает.

export function parseHex(text, alpha) {
  if (text == null) return null;
  let s = String(text).trim().toLowerCase();
  if (s[0] === '#') s = s.slice(1);
  if (!/^[0-9a-f]+$/.test(s) || ![3, 4, 6, 8].includes(s.length)) return null;
  if (s.length <= 4) s = s.split('').map((c) => c + c).join('');
  const n = (i) => parseInt(s.slice(i, i + 2), 16);
  const c = {r: n(0), g: n(2), b: n(4), a: s.length === 8 ? n(6) / 255 : 1};
  if (!alpha) c.a = 1;
  return c;
}

const h2 = (v) => Math.round(Math.max(0, Math.min(255, v))).toString(16).padStart(2, '0').toUpperCase();
export function toHex(c, alpha) {
  if (!c) return '';
  return '#' + h2(c.r) + h2(c.g) + h2(c.b) + (alpha ? h2(c.a * 255) : '');
}
export function toCss(c) {
  if (!c) return 'transparent';
  return c.a >= 1 ? toHex(c, false) : 'rgba(' + c.r + ',' + c.g + ',' + c.b + ',' + (+c.a.toFixed(3)) + ')';
}
export function sameColor(a, b, alpha) { return !!a && !!b && toHex(a, alpha) === toHex(b, alpha); }

// HSV: h 0..360, s 0..1, v 0..1.
export function rgbToHsv({r, g, b}) {
  const R = r / 255, G = g / 255, B = b / 255;
  const mx = Math.max(R, G, B), mn = Math.min(R, G, B), d = mx - mn;
  let h = 0;
  if (d) {
    if (mx === R) h = ((G - B) / d) % 6;
    else if (mx === G) h = (B - R) / d + 2;
    else h = (R - G) / d + 4;
    h *= 60; if (h < 0) h += 360;
  }
  return {h, s: mx ? d / mx : 0, v: mx};
}
export function hsvToRgb({h, s, v}) {
  const f = (n) => { const k = (n + h / 60) % 6; return v - v * s * Math.max(0, Math.min(k, 4 - k, 1)); };
  return {r: Math.round(f(5) * 255), g: Math.round(f(3) * 255), b: Math.round(f(1) * 255)};
}

// Светлый ли цвет (для обводки выбранного образца и текста поверх).
export function isLight({r, g, b}) { return (0.299 * r + 0.587 * g + 0.114 * b) > 160; }

// Палитра по умолчанию: именованные цвета CSS, упорядочены по тону и
// светлоте (серые — отдельным рядом). Подпись — имя (подсказка образца).
const NAMED_SRC =
  'aliceblue:f0f8ff antiquewhite:faebd7 aqua:00ffff aquamarine:7fffd4 azure:f0ffff beige:f5f5dc bisque:ffe4c4 ' +
  'black:000000 blanchedalmond:ffebcd blue:0000ff blueviolet:8a2be2 brown:a52a2a burlywood:deb887 cadetblue:5f9ea0 ' +
  'chartreuse:7fff00 chocolate:d2691e coral:ff7f50 cornflowerblue:6495ed cornsilk:fff8dc crimson:dc143c ' +
  'darkblue:00008b darkcyan:008b8b darkgoldenrod:b8860b darkgray:a9a9a9 darkgreen:006400 darkkhaki:bdb76b ' +
  'darkmagenta:8b008b darkolivegreen:556b2f darkorange:ff8c00 darkorchid:9932cc darkred:8b0000 darksalmon:e9967a ' +
  'darkseagreen:8fbc8f darkslateblue:483d8b darkslategray:2f4f4f darkturquoise:00ced1 darkviolet:9400d3 ' +
  'deeppink:ff1493 deepskyblue:00bfff dimgray:696969 dodgerblue:1e90ff firebrick:b22222 floralwhite:fffaf0 ' +
  'forestgreen:228b22 fuchsia:ff00ff gainsboro:dcdcdc ghostwhite:f8f8ff gold:ffd700 goldenrod:daa520 gray:808080 ' +
  'green:008000 greenyellow:adff2f honeydew:f0fff0 hotpink:ff69b4 indianred:cd5c5c indigo:4b0082 ivory:fffff0 ' +
  'khaki:f0e68c lavender:e6e6fa lavenderblush:fff0f5 lawngreen:7cfc00 lemonchiffon:fffacd lightblue:add8e6 ' +
  'lightcoral:f08080 lightcyan:e0ffff lightgoldenrodyellow:fafad2 lightgray:d3d3d3 lightgreen:90ee90 ' +
  'lightpink:ffb6c1 lightsalmon:ffa07a lightseagreen:20b2aa lightskyblue:87cefa lightslategray:778899 ' +
  'lightsteelblue:b0c4de lightyellow:ffffe0 lime:00ff00 limegreen:32cd32 linen:faf0e6 maroon:800000 ' +
  'mediumaquamarine:66cdaa mediumblue:0000cd mediumorchid:ba55d3 mediumpurple:9370db mediumseagreen:3cb371 ' +
  'mediumslateblue:7b68ee mediumspringgreen:00fa9a mediumturquoise:48d1cc mediumvioletred:c71585 ' +
  'midnightblue:191970 mintcream:f5fffa mistyrose:ffe4e1 moccasin:ffe4b5 navajowhite:ffdead navy:000080 ' +
  'oldlace:fdf5e6 olive:808000 olivedrab:6b8e23 orange:ffa500 orangered:ff4500 orchid:da70d6 palegoldenrod:eee8aa ' +
  'palegreen:98fb98 paleturquoise:afeeee palevioletred:db7093 papayawhip:ffefd5 peachpuff:ffdab9 peru:cd853f ' +
  'pink:ffc0cb plum:dda0dd powderblue:b0e0e6 purple:800080 rebeccapurple:663399 red:ff0000 rosybrown:bc8f8f ' +
  'royalblue:4169e1 saddlebrown:8b4513 salmon:fa8072 sandybrown:f4a460 seagreen:2e8b57 seashell:fff5ee ' +
  'sienna:a0522d silver:c0c0c0 skyblue:87ceeb slateblue:6a5acd slategray:708090 snow:fffafa springgreen:00ff7f ' +
  'steelblue:4682b4 tan:d2b48c teal:008080 thistle:d8bfd8 tomato:ff6347 turquoise:40e0d0 violet:ee82ee ' +
  'wheat:f5deb3 white:ffffff whitesmoke:f5f5f5 yellow:ffff00 yellowgreen:9acd32';

function sortByHue(list) {
  const grey = [], col = [];
  for (const x of list) { const hsv = rgbToHsv(parseHex(x.hex)); (hsv.s < 0.12 ? grey : col).push({x, hsv}); }
  grey.sort((a, b) => b.hsv.v - a.hsv.v);
  // По тону полосами по 30°, внутри — от светлых к тёмным.
  col.sort((a, b) => Math.floor(a.hsv.h / 30) - Math.floor(b.hsv.h / 30) || (b.hsv.v * (1 - b.hsv.s / 2)) - (a.hsv.v * (1 - a.hsv.s / 2)));
  return grey.concat(col).map((e) => e.x);
}

export const NAMED_COLORS = sortByHue(NAMED_SRC.split(' ').map((p) => { const [name, h] = p.split(':'); return {hex: '#' + h.toUpperCase(), name}; }));

// Короткий ряд «основных» — как Standard Colors в WPF.
export const STANDARD_COLORS = ['#FFFFFF', '#808080', '#000000', '#FF0000', '#FFA500', '#FFFF00', '#008000',
  '#00FFFF', '#0000FF', '#800080', '#FF00FF', '#8B4513'].map((hex) => ({hex, name: NAMED_COLORS.find((c) => c.hex === hex)?.name || hex}));
