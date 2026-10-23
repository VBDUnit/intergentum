# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Рендерер текста ядра — объект за дверями `Kernel` (арх 040 §6.4; ТЗ 1.12 §1 п.2–3, §2.2; записка §1–§2).

Своего реестра, жизненного цикла и событий нет; ядро создаёт рендерер при первом обращении. Внешний мир —
только через ядро: снимок глобальных переменных одним `kernel_global_read_batch_atomic` (когерентный снимок
версионированного чтения, арх 040 §5.1), местное время одним актом `sys.time.local` (`system_acts.local_datetime`),
проверка деревьев `{{#iif}}` движком деревьев. Попытка синхронно и асинхронный рендер — два драйвера одного
прохода (`engine.render_nodes`).
"""
import re

from kernel import system_acts
from kernel.atomic import GATE_RENDER, assert_allowed_here
from kernel.entities.random import IdentifierRandom, process_random
from kernel.render import engine
from kernel.render.errors import RenderAssertionError, RenderReservedNameError
from kernel.render.options import DEFAULT, AsyncDecision, TextRenderOptions
from kernel.render.parser import TextTemplate, data_names, lod_branch_counts, parse_template, tree_parse_error
from kernel.rules import NOT_PROVIDED, AssertionCheckError, AssertionTreeError, AsyncAssertionInSyncCheckError
from kernel.rules import CheckContext

#: Постобработка `clear_space`: пробелы и табуляции перед знаком препинания — статичный шаблон из кода.
_SPACE_BEFORE_PUNCTUATION = re.compile(r'[ \t]+([,.;:!?])')


class _GiveUp(Exception):
    """Внутренний сигнал попытки: решение по асинхронному утверждению — «сдаться»; наружу не выходит."""


def _check_reserved(data):
    for key in data:
        if not isinstance(key, str):
            continue
        folded = key.casefold()
        if folded == 'jinja_data' or folded.startswith(('global', 'now')) or folded == 'this' or key.startswith('@'):
            raise RenderReservedNameError(f'ключ данных «{key}» — зарезервированное имя рендера')


class TextRenderer:
    def __init__(self, kernel):
        self._kernel = kernel

    # --- разбор ---

    def _estimate(self, options):
        estimator = options.token_estimator
        multimodal = self._kernel.multimodal
        return lambda text: multimodal.estimate_text_tokens(text, estimator=estimator)

    def _parse_tree(self, body, line, column):
        try:
            return self._kernel.rules.kernel_parse_assertion_tree_non_atomic(body, format='toml')
        except AssertionTreeError as error:
            raise tree_parse_error(error, line, column) from error

    def parse(self, template, options=None):
        assert_allowed_here(GATE_RENDER)
        options = self._options(options)
        return parse_template(template, jinja=options.substitute_jinja, variants=options.substitute_variants,
                              estimate=self._estimate(options), parse_tree=self._parse_tree)

    def data_names(self, template, options=None):
        """Имена данных шаблона (`parser.data_names`): разобранный — как есть, текст — разбором с опциями."""
        if not isinstance(template, TextTemplate):
            template = self.parse(template, options)
        return data_names(template)

    def lod_branch_counts(self, template, options=None):
        """Число веток блоков `{{#lod}}` (`parser.lod_branch_counts`): разобранный — как есть, текст — разбором."""
        if not isinstance(template, TextTemplate):
            template = self.parse(template, options)
        return lod_branch_counts(template)

    # --- подготовка прохода ---

    @staticmethod
    def _options(options):
        if options is None:
            return DEFAULT
        if not isinstance(options, TextRenderOptions):
            raise TypeError(f'опции рендера — TextRenderOptions, получено {type(options).__name__}')
        return options

    def _prepare(self, template, data, options):
        assert_allowed_here(GATE_RENDER)
        options = self._options(options)
        if data is None:
            data = {}
        if not isinstance(data, dict):
            raise TypeError(f'данные рендера — словарь, получено {type(data).__name__}')
        _check_reserved(data)
        if isinstance(template, TextTemplate):
            if (template.substitute_jinja, template.substitute_variants) != (options.substitute_jinja,
                                                                              options.substitute_variants):
                raise ValueError('шаблон разобран с другими флагами миров (substitute_jinja / substitute_variants), '
                                 'чем у опций рендера')
        else:
            template = parse_template(template, jinja=options.substitute_jinja,
                                      variants=options.substitute_variants, estimate=self._estimate(options),
                                      parse_tree=self._parse_tree)
        known = options.known_values or {}
        globals_ = {}
        if options.substitute_globals:
            names = sorted({name for name, text in template.global_paths if text not in known})
            if names:
                answers = self._kernel.globals.kernel_global_read_batch_atomic(names)
                globals_ = dict(zip(names, answers))
        now = None
        if options.substitute_now and any(text not in known for text in template.now_paths):
            now = system_acts.local_datetime()
        language = options.language or self._kernel.language
        random = IdentifierRandom(seed=options.seed, name='render-random') if options.seed is not None \
            else process_random()
        state = engine.RenderState(template, options, random, globals_, now, language, NOT_PROVIDED)
        state.serotonin.charge(len(template.source))
        return state

    def _finish(self, state):
        text = ''.join(state.out)
        if state.options.clear_space:
            text = _SPACE_BEFORE_PUNCTUATION.sub(r'\1', text)
        return text

    def _context(self, state):
        if state.now is None:
            state.now = system_acts.local_datetime()      # одно мгновение на проход и для деревьев
        return CheckContext(reason_depth=0, now=state.now, language=state.options.language)

    def _known(self, state, node):
        verdicts = state.options.known_verdicts
        if verdicts is not None and node.tag is not None and node.tag in verdicts:
            return verdicts[node.tag]
        return None

    def _assertion_error(self, state, node, error):
        line, column = state.template.position(node.offset)
        return RenderAssertionError(f'проверка дерева {{{{#iif}}}} упала: {error}', line, column)

    # --- попытка синхронно ---

    def _verdict_sync(self, state, request):
        node = request.node
        known = self._known(state, node)
        if known is not None:
            return known
        context = self._context(state)
        try:
            return node.tree.check(request.value, context) is True
        except AsyncAssertionInSyncCheckError:
            pass
        except AssertionCheckError as error:
            raise self._assertion_error(state, node, error) from error
        decide = state.options.on_async_assertion

        def decision(tree_node):
            answer = AsyncDecision.GIVE_UP if decide is None else decide(node.tag, tree_node)
            if answer is AsyncDecision.GIVE_UP:
                raise _GiveUp
            if not isinstance(answer, AsyncDecision):
                raise TypeError(f'on_async_assertion вернула {answer!r}, а не AsyncDecision')
            return answer is AsyncDecision.TRUE
        replaced = self._kernel.rules.kernel_assertion_tree_replace_async_nodes_non_atomic(node.tree, decision)
        try:
            return replaced.check(request.value, context) is True
        except AssertionCheckError as error:
            raise self._assertion_error(state, node, error) from error

    def try_render(self, template, data=None, options=None):
        state = self._prepare(template, data, options)
        walk = engine.render_nodes(state, state.template.nodes, 0, [engine._Frame(data if data is not None else {})])
        try:
            request = next(walk)
            while True:
                request = walk.send(self._verdict_sync(state, request))
        except StopIteration:
            return self._finish(state)
        except _GiveUp:
            walk.close()
            return None

    # --- асинхронно ---

    async def _verdict_async(self, state, request):
        node = request.node
        known = self._known(state, node)
        if known is not None:
            return known
        try:
            return await node.tree.check_async(request.value, self._context(state)) is True
        except AssertionCheckError as error:
            raise self._assertion_error(state, node, error) from error

    async def render_async(self, template, data=None, options=None):
        state = self._prepare(template, data, options)
        walk = engine.render_nodes(state, state.template.nodes, 0, [engine._Frame(data if data is not None else {})])
        try:
            request = next(walk)
            while True:
                request = walk.send(await self._verdict_async(state, request))
        except StopIteration:
            return self._finish(state)
