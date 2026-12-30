# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Проверка глав справки на изолированных стендах Typhon без модуля ролей."""
import dataclasses

from kernel.render import TEMPLATE_ONLY
from tests._support.frames import as_module


def check_chapters(case, tool, chapters):
    info = case.kernel.tools.kernel_get_tool_info_atomic(tool)
    for path, phrases in chapters.items():
        chain, exact = info.help.trace(path)
        case.assertTrue(exact, path)
        for language in ('ru', 'en'):
            body = info.description_body(language, node=chain[-1])
            for lod in (0.0, 0.5, 1.0):
                with case.subTest(tool=tool, chapter=path, language=language, lod=lod):
                    keys = body.data_names(lod)
                    with as_module('tester'):
                        values = case.kernel.modules.kernel_call_module_function_non_atomic(
                            info.owner, 'get_tool_description_variable_value', keys, tool, None, None)
                    case.assertEqual(set(values), set(keys))
                    if 'feed_files' in keys:
                        case.assertFalse(values['feed_files'])  # Оба стенда работают без модуля Files.
                    options = dataclasses.replace(TEMPLATE_ONLY, lod=lod, language=language)
                    text = case.kernel.kernel_try_render_text_non_atomic(body.template, values, options)
                    case.assertIsNotNone(text)
                    for phrase in phrases:
                        case.assertIn(phrase, text)
                    for obsolete in ('No try/except', 'Нет try/except', 'no dir()', 'there is no exception handling',
                                     'Save deliverables under', 'feed_attachments_dir'):
                        case.assertNotIn(obsolete, text)
