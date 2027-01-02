# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Stateless registrations. Restored calls use the restoring module context."""
from kernel.tools import ToolArgument
from modules.literature import sentry
from modules.literature.tools import voice


def _help(text):
    return {'en': text, 'ru': text}


def _text(name, help_text, optional=False):
    return ToolArgument(name, 'text', _help(help_text), optional=optional)


_INPUTS = (_text('manuscript', 'Exact draft path under fiction/_drafts/.'),
           _text('brief', 'Assigned brief path under fiction/_drafts/ with an @voices header.'))

TOOLS = {
    'fiction_voice_page': (voice.page, 'Read an exact draft window with proposed speech spans and a revision for submission.',
                           _INPUTS + (_text('start', 'First line ID, e.g. L51. Defaults to L1.', True),)),
    'fiction_voice_submit': (voice.submit, 'Check declared turns and create a private revision-bound speech card. See fiction-speech.',
                             _INPUTS + (_text('revision', 'Revision returned by fiction_voice_page.'),
                                        _text('record', 'YAML with at, choice, exit, next, scenes and optional cuts, joins, gaps.'),
                                        _text('card', 'Fresh .yaml path in fiction/_drafts/. No replacement.'))),
    'fiction_voice_check': (voice.check, 'Check the exact ordered sources, briefs and speech cards. Return coverage and descriptive evidence.',
                            (_text('files', 'Three paths per unit, each on its own line: source, brief, card. Repeat in reading order.'),
                             _text('order', 'Accepted unit@receipt tokens separated by spaces in manifest order.'),
                             _text('focus', 'One speaker ID for detail by context and listener.', True),
                             _text('manifest', 'For final matching, exact path of press/manifest.md with its Sources list.', True))),
    'fiction_scan_style': (sentry.scan_style, 'Find candidate style patterns in Russian or English prose.',
                           (ToolArgument('manuscript', 'chunks', _help('One UTF-8 attachment')),
                            _text('language', 'Language: ru or en'))),
}


def bind(ctx, name):
    handler = TOOLS[name][0]

    async def run(**arguments):
        try:
            result = await handler(ctx, **arguments)
            return ctx.kernel_dump_yaml_non_atomic(result) if isinstance(result, dict) else result
        except (ValueError, OSError) as exc:
            return f'{name} failed: {str(exc)[:360]}'
    return run
