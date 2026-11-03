// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Встроенные виды файла. Свой вид — registerView из registry.js. */

import { registerView } from './registry.js';
import { textView } from './text-view.js';
import { mdView } from './md-view.js';
import { imageView } from './image-view.js';
import { downloadView } from './download-view.js';
import { linkView } from './link-view.js';
import { moduleView } from './module-view.js';
import { settingsFormView } from '../settings/form-view.js';

for (const v of [linkView, settingsFormView, mdView, moduleView, imageView, textView, downloadView]) registerView(v);

export { registerView, describe, plan, choose, remember, explain, viewById } from './registry.js';

// Подсветки вида «текст» по расширению (editors.js).
import { registerSyntax } from '../editors.js';
import { TomlSyntax } from '../syntax/toml.js';
registerSyntax(['toml'], () => new TomlSyntax(), 'TOML');
