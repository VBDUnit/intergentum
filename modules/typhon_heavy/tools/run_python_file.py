# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Read a saved program and publish the checked executor call in the tool feed."""
import sys

from kernel.entities.chunks import BinaryChunk, TextChunk
from kernel.entities.message import Message
from kernel.modules import FUNCTION_ASYNC, FUNCTION_ATOMIC, FUNCTION_NON_ATOMIC
from kernel.tools import ToolArgument
from modules.typhon_heavy import access, state
from modules.typhon_heavy.tools import run_python


SOURCE_LIMIT = 199205


class FileRunError(ValueError):
    """An expected refusal to read or launch a program."""


def source_text(result):
    if not isinstance(result, dict):
        raise FileRunError('Could not read the script as structured text.')
    if 'refused' in result:
        raise FileRunError(str(result['refused']))
    if not isinstance(result.get('path'), str) or not result['path']:
        raise FileRunError('The file reader did not identify the script path.')
    source = result.get('text')
    if not isinstance(source, str) or result.get('damaged'):
        raise FileRunError('Could not decode the complete script as text.')
    if result.get('truncated') is not False or len(source) >= SOURCE_LIMIT:
        raise FileRunError(f'The script must be shorter than {SOURCE_LIMIT} characters.')
    return source


async def child(ctx, activity, tool, args):
    attached = args.get('attachments') or ()
    if attached and ctx.kernel_module_exists_atomic(access.FILES_MODULE):
        try:
            files = iter(access.projected_inputs(attached))
        except access.AttachmentProjectionError as error:
            raise FileRunError(str(error)) from error
        selected = []
        for source in attached:
            if isinstance(source, BinaryChunk):
                original, placed, _ = next(files)
                if placed.id != original.id:
                    lookup = ctx.kernel_resolve_binary_chunk_atomic(activity.id, original.attachment_reference)
                    if lookup.ambiguous:
                        raise FileRunError(f'Ambiguous attachment ID: {original.attachment_reference}')
                    source = lookup.chunk if lookup.chunk is not None else placed
            selected.append(source)
        args = dict(args, attachments=tuple(selected))
        # Selected binaries are already addressable in this activity or its ancestors.
        attached = tuple(chunk for chunk in attached if not isinstance(chunk, BinaryChunk))
    call = ctx.kernel_generate_tool_call_text_atomic(tool, tuple(args.items()))
    chunks = (TextChunk(call), *attached)
    request = activity.feed.add_message_atomic(Message(chunks, author=activity.id))
    messages = activity.feed.snapshot_non_atomic().messages
    index = next((i for i, item in enumerate(messages) if item.id == request), len(messages))
    if index + 1 >= len(messages):
        raise FileRunError(f'No answer slot for {tool}.')
    slot = messages[index + 1]
    meta = {key.name: value for key, value in slot.meta}
    if meta.get('answer') is not True or meta.get('recognizer.tool') != tool:
        raise FileRunError(f'No answer slot for {tool}.')
    if not slot.chunks:
        await ctx.kernel_wait_activity_gone_async(slot.author)
    answer = activity.feed.get_message_atomic(slot.id)
    if answer.meta.find_visible('recognizer.refused')[1] is True:
        raise FileRunError('\n'.join(c.text for c in answer.chunks_non_atomic() if isinstance(c, TextChunk)))
    return tuple(answer.chunks_non_atomic())


def current_grants(ctx, caller, tool):
    """The recognizer supplies the complete applicable set, in publication order."""
    if not ctx.kernel_module_exists_atomic('recognizer'):
        raise FileRunError('Cannot resolve file execution rights: recognizer is unavailable.')
    functions = {item.name: item.function_class for item in
                 ctx.kernel_get_module_public_functions_atomic('recognizer')}
    if (functions.get('recognizer_is_tool_allowed') != FUNCTION_ATOMIC or
            functions.get('recognizer_get_tool_grants_chain') != FUNCTION_ATOMIC or
            functions.get('recognizer_parse_right') != FUNCTION_NON_ATOMIC):
        raise FileRunError('Cannot resolve file execution rights: recognizer functions are unavailable.')
    allowed = ctx.kernel_call_module_function_atomic('recognizer', 'recognizer_is_tool_allowed', caller, tool)
    if not allowed['allowed']:
        return []
    entries = ctx.kernel_call_module_function_atomic('recognizer', 'recognizer_get_tool_grants_chain',
                                                    caller, tool, max_results=sys.maxsize)
    grants = []
    for entry in entries:
        if entry['deny']:
            return []
        message = ctx.kernel_get_message_atomic(entry['activity'], entry['message'])
        parsed = ctx.kernel_call_module_function_non_atomic('recognizer', 'recognizer_parse_right', message)
        if parsed is None or parsed['deny']:
            raise FileRunError(f'Cannot read the current grant for {tool}.')
        grants.append((entry, message, parsed))
    return grants


def argument_rules(grants, name):
    return [spec for _, _, parsed in grants
            if (spec := parsed['constraints'].get(name)) and spec['constraint']]


async def add_weak_rights(ctx, activity, tool, argument, specs, base):
    if not ctx.kernel_module_exists_atomic('roles') or not any(
            f.name == 'roles_build_rights' and f.function_class == FUNCTION_ASYNC
            for f in ctx.kernel_get_module_public_functions_atomic('roles')):
        raise FileRunError('Cannot prepare file execution: roles_build_rights is unavailable.')
    # An additional restriction keeps the same triad declarations as the underlying grant.
    document = ctx.kernel_parse_strict_yaml_non_atomic(base['text'])[0]
    kept = document.get('taboo_kept', [])
    rights = []
    for spec in specs:
        field = {'constraint': spec['constraint']}
        if spec.get('uses'):
            field['uses'] = list(spec['uses'])
        rights.append({'tool': tool, 'taboo_kept': kept, 'arguments': {argument: field}})
    messages = await ctx.kernel_call_module_function_async('roles', 'roles_build_rights', rights, False)
    for message in messages:
        activity.feed.add_message_atomic(message)


async def run_python_file(path, packages=None, attachments=None, paths=None, inputs=None, context=None,
                          hidden_script=None):
    options = dict(packages=packages, attachments=attachments, paths=paths, inputs=inputs, context=context)
    ctx = state.CTX
    activity = ctx.kernel_get_current_activity_atomic()
    if hidden_script is not None:
        return 'Omit hidden_script. Supply the path to the .py file.'
    if not path.casefold().endswith('.py'):
        return 'Supply the path to one .py file.'
    caller = activity.emitter_id
    try:
        readers = current_grants(ctx, caller, 'read_file')
        if argument_rules(readers, 'path'):
            exact = {'assert': 'str.value_in', 'values': [path], 'case_sensitive': True}
            await add_weak_rights(ctx, activity, 'read_file', 'path',
                                  [{'constraint': ctx.kernel_dump_strict_yaml_non_atomic(exact)}], readers[0][0])
        answer = await child(ctx, activity, 'read_file',
                             dict(path=path, max_len=str(SOURCE_LIMIT), format='yaml', mode='text'))
        # A deferred launch refusal can arrive as several text chunks in the ordinary answer slot.
        if len(answer) > 1 and all(isinstance(chunk, TextChunk) for chunk in answer):
            raise FileRunError('\n'.join(chunk.text for chunk in answer))
        if len(answer) != 1 or not isinstance(answer[0], TextChunk):
            raise FileRunError(f'Could not read {path} as script text. Check the path and read access. '
                               'For a new script, save it with write_file before running it.')
        try:
            data = ctx.kernel_load_yaml_non_atomic(answer[0].text)
        except ValueError:
            raise FileRunError('Could not decode the file reader response.') from None
        args = {'script': source_text(data)}
        args.update((key, value) for key, value in options.items() if value is not None)
        outer = current_grants(ctx, caller, 'run_python_file')
        if not outer:
            raise FileRunError('The file runner right is no longer available.')
        target = current_grants(ctx, caller, 'run_python')
        original = argument_rules(target, 'script')
        if original:
            extra = argument_rules(outer, 'hidden_script')
            if extra:
                await add_weak_rights(ctx, activity, 'run_python', 'script', extra, target[0][0])
            else:
                # The inherited script rules already constrain this exact inner call.
                await add_weak_rights(ctx, activity, 'run_python', 'script',
                                      [{'constraint': 'assert: const.true'}], target[0][0])
        if paths is None and state.SETTINGS.scripts.auto_working_dir:
            chosen = await access.automatic_paths(((caller, 'run_python_file', dict(options, path=path)),
                                                   (activity.id, 'run_python', args)))
            if chosen is not None:
                args['paths'] = chosen
        # The completed answer already occupies the last slot. Forwarding delivers it on exit.
        await child(ctx, activity, 'run_python', args)
    except FileRunError as error:
        return str(error)


def build_descriptor():
    descriptor = run_python.build_descriptor()
    languages = ('en', 'ru')
    source = ToolArgument('path', 'text', dict.fromkeys(languages, 'Path to one saved .py script.'))
    policy = ToolArgument('hidden_script', 'text', dict.fromkeys(languages, 'Policy only. Omit when calling.'),
                          optional=True)
    descriptor.update(name='run_python_file', description=dict.fromkeys(languages,
                      'Run a Python script from file. Pass its .py path. Supply packages, paths, attachments and inputs as needed. '
                      'Omit internal arguments. {{#if system_font_dir}}System fonts in {{system_font_dir}} are available for reading without a paths entry. {{/if}}The script must be shorter than 199205 characters. '
                      'Pass full attachment IDs in attachments. Open files under feed_attachments_dir using the names in attachment_filenames.values(), in selection order. For a workspace file use its permitted disk path. '
                      'Write the script once in your writable temporary folder. Inspect failing lines with '
                      'read_file_lines, edit with apply_diff, and run the same path again.'),
                      arguments=(source, *descriptor['arguments'][1:], policy))
    return descriptor


TOOLS = ((build_descriptor, run_python_file),)
