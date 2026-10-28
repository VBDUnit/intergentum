# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Parser: tokens to the object model.

Recursive descent, driven by the command dictionary rather than by a grammar,
because LaTeX maths has no grammar in any formal sense. What it has is a
catalogue of commands and a handful of rules that do not fit a straightforward
descent at all:

    `\\frac12` -- a command with arguments swallows the next single token when
    there are no braces, so a half is written without any.

    `\\over` -- an infix command that redefines the whole group it appears in,
    taking everything to its left as a numerator and everything to its right as
    a denominator. A plain descent cannot see that coming, so a group is first
    parsed flat and then rebuilt.

    `^` and `_` -- postfix operators over whatever came before, in either
    order, and a group may carry both.

The parser is lenient by design. Formulas are often typed from memory rather
than from the manual, and a formula that renders imperfectly is more use than
an exception. Every accommodation it makes is recorded, so leniency does not
become silence.
"""

from types import MappingProxyType
from ._organism import _mx_org
from ._mathlex import (_mx_tokenise, _MX_T_CHAR, _MX_T_COMMAND, _MX_T_OPEN,
                       _MX_T_CLOSE, _MX_T_SUP, _MX_T_SUB, _MX_T_AMP, _MX_T_EOF)
from ._mathmodel import (_mx_Symbol, _mx_Row, _mx_Scripts, _mx_Fraction,
                         _mx_Radical, _mx_BigOp, _mx_Delimited, _mx_Accent,
                         _mx_Overline, _mx_GroupChar, _mx_Matrix, _mx_Aligned,
                         _mx_Function, _mx_Phantom, _mx_Space,
                         _mx_StyleChange, _mx_Overlay)
from ._mathsyms import (_MX_SYMBOLS, _MX_BIG_OPERATORS, _MX_FUNCTIONS,
                        _MX_ACCENTS, _MX_DELIMITERS, _MX_DELIMITER_CHARS,
                        _MX_SPACES,
                        _MX_VARIANTS, _MX_ENVIRONMENTS, _MX_BIG_SIZES,
                        _MX_STYLE_COMMANDS, _mx_command_names)

# Characters whose atom class is not "ordinary".
_MX_CHAR_CLASS = MappingProxyType({
    "+": "Bin", "-": "Bin", "*": "Bin", "/": "Ord",
    "=": "Rel", "<": "Rel", ">": "Rel",
    ",": "Punct", ";": "Punct", ":": "Rel",
    "(": "Open", "[": "Open",
    ")": "Close", "]": "Close",
    "!": "Close", "|": "Ord",
})


class _mx_InfixMark:
    r"""A placeholder left in a flat list where an infix command was found.

    `\over` cannot be handled while descending, because it claims everything
    to its left as a numerator and everything to its right as a denominator --
    neither of which is known at the moment it appears. So it leaves a mark and
    the group is rebuilt around it once the whole run has been read.
    """

    __slots__ = ("infix",)
    KIND = "infix"
    SLOTS = ()
    ATOM = "Ord"

    def __init__(self, infix):
        self.infix = infix


class _mx_Parser:
    __slots__ = ("tokens", "index", "organism", "trace", "levels")

    def __init__(self, tokens, organism=None):
        self.tokens = tokens
        self.index = 0
        self.organism = _mx_org(organism)
        self.trace = []
        self.levels = []

    # ------------------------------------------------------------- helpers

    def note(self, message):
        self.organism.stress(1)
        if len(self.trace) < 32:
            self.trace.append(message)

    def peek(self):
        return self.tokens[self.index]

    def take(self):
        token = self.tokens[self.index]
        if token.kind != _MX_T_EOF:
            self.index += 1
        self.organism.stress(1)
        return token

    def descend(self):
        """One level deeper, paid before the level is read.

        A formula is dangerous in exactly one way: a tiny input can unfold into
        an enormous tree. A hundred nested fractions is a hundred characters of
        source, so depth is what costs, not length. The organism prices depth
        on one counter shared with layout, so nesting cannot be laundered
        between the two.
        """
        level = self.organism.descend()
        level.__enter__()
        self.levels.append(level)

    def ascend(self):
        self.levels.pop().__exit__(None, None, None)

    # -------------------------------------------------------------- groups

    def parse(self):
        items = self.parse_list(stop_at_close=False)
        return _mx_finish_row(items)

    def parse_group(self):
        """One argument: a braced group, or a single token if unbraced.

        Depth is paid in parse_atom, which every nested construct passes
        through whatever command opened it, so a group costs its level there.
        """
        token = self.peek()
        if token.kind == _MX_T_OPEN:
            self.take()
            items = self.parse_list(stop_at_close=True)
            if self.peek().kind == _MX_T_CLOSE:
                self.take()
            else:
                self.note("a group was left unclosed")
            return _mx_finish_row(items)
        if token.kind in (_MX_T_EOF, _MX_T_CLOSE):
            self.note("an argument was missing")
            return _mx_Row(items=[])
        # An unbraced argument is exactly one token and takes no scripts of
        # its own: in `x^2_i` the 2 is the whole superscript and the _i
        # belongs to the x. Letting the argument attach scripts greedily
        # swallows the subscript and loses it without a sound.
        return _mx_finish_row(self.parse_atom(attach=False))

    def parse_optional(self):
        """A bracketed argument, as in \\sqrt[3]{x}. Absent is normal."""
        saved = self.index
        token = self.peek()
        if token.kind != _MX_T_CHAR or token.value != "[":
            return None
        self.take()
        items = []
        while True:
            token = self.peek()
            if token.kind == _MX_T_EOF:
                self.index = saved
                self.note("an optional argument was left unclosed")
                return None
            if token.kind == _MX_T_CHAR and token.value == "]":
                self.take()
                break
            items.extend(self.parse_atom())
        return _mx_finish_row(items)

    def parse_list(self, stop_at_close, stop_commands=()):
        """A flat run of atoms, then the infix commands are resolved."""
        items = []
        while True:
            token = self.peek()
            if token.kind == _MX_T_EOF:
                break
            if token.kind == _MX_T_CLOSE:
                if stop_at_close:
                    break
                self.take()
                self.note("a stray closing brace was ignored")
                continue
            if token.kind == _MX_T_COMMAND and token.value in stop_commands:
                break
            if token.kind == _MX_T_COMMAND and token.value in ("right", "end"):
                break
            items.extend(self.parse_atom())
        return _mx_resolve_infix(items, self)

    # --------------------------------------------------------------- atoms

    def parse_atom(self, attach=True):
        """One item plus whatever postfix scripts attach to it.

        Every way of nesting -- a braced group, a command's argument, a style
        switch, an optional argument, a script -- reads its contents through
        here, so this is where a level of depth is paid for, once per level
        and before the level is read.
        """
        self.descend()
        try:
            return self._parse_atom(attach)
        finally:
            self.ascend()

    def _parse_atom(self, attach):
        token = self.take()
        if token.kind == _MX_T_CHAR:
            node = _mx_char_node(token.value)
        elif token.kind == _MX_T_OPEN:
            self.index -= 1
            node = self.parse_group()
        elif token.kind == _MX_T_COMMAND:
            node = self.parse_command(token)
        elif token.kind in (_MX_T_SUP, _MX_T_SUB):
            # scripts with nothing before them: an empty base, which is the
            # idiom for a prescript and also what a stray ^ amounts to
            self.index -= 1
            node = _mx_Row(items=[])
        elif token.kind == _MX_T_AMP:
            return [_MX_ALIGN_MARK]
        else:
            return []
        if node is None:
            return []
        if isinstance(node, list):
            return node
        if not attach:
            return [node]
        return [self.attach_scripts(node)]

    def attach_scripts(self, base):
        """`^` and `_` in either order; two of the same is an error in LaTeX."""
        sup = sub = None
        while True:
            token = self.peek()
            if token.kind == _MX_T_SUP:
                self.take()
                if sup is not None:
                    self.note("two superscripts in a row")
                    base = _mx_Scripts(base=base, sup=sup)
                    sup = None
                sup = self.parse_group()
            elif token.kind == _MX_T_SUB:
                self.take()
                if sub is not None:
                    self.note("two subscripts in a row")
                    base = _mx_Scripts(base=base, sub=sub)
                    sub = None
                sub = self.parse_group()
            else:
                break
        if sup is None and sub is None:
            return base
        if getattr(base, "KIND", None) == "bigop":
            # limits belong to the operator, not to a wrapper around it
            return _mx_BigOp(op=base.slot("op"), lower=sub or base.slot("lower"),
                             upper=sup or base.slot("upper"),
                             limits=base.limits)
        if getattr(base, "KIND", None) == "function" and base.takes_limits:
            return _mx_BigOp(op=base, lower=sub, upper=sup)
        if getattr(base, "KIND", None) == "groupchar":
            # A brace's label belongs in its own slot: attaching it as an
            # ordinary script hangs it off the right-hand corner instead of
            # centring it over or under the brace.
            label = sub if base.under else sup
            leftover = sup if base.under else sub
            node = _mx_GroupChar(body=base.slot("body"), char=base.char,
                                 under=base.under, label=label)
            if leftover is not None:
                return _mx_Scripts(base=node,
                                   sub=leftover if not base.under else None,
                                   sup=leftover if base.under else None)
            return node
        return _mx_Scripts(base=base, sup=sup, sub=sub)

    # ------------------------------------------------------------ commands

    def parse_command(self, token):
        name = token.value

        if name in _MX_SYMBOLS:
            codepoint, atom = _MX_SYMBOLS[name]
            # Lowercase Greek is set in italic and uppercase upright: that is
            # the convention, not a preference, and getting it backwards makes
            # every physics formula look wrong without looking broken.
            variant = "italic" if _mx_is_lowercase_greek(codepoint) \
                else "upright"
            return _mx_Symbol(chr(codepoint), atom=atom, style_name=variant)

        if name in _MX_BIG_OPERATORS:
            codepoint, stacks = _MX_BIG_OPERATORS[name]
            operator = _mx_Symbol(chr(codepoint), atom="Op",
                                  style_name="upright")
            return _mx_BigOp(op=operator, limits=None if stacks else False)

        if name in _MX_FUNCTIONS:
            return _mx_Function(name=name,
                                takes_limits=_MX_FUNCTIONS[name])

        if name in ("frac", "dfrac", "tfrac"):
            numerator = self.parse_group()
            denominator = self.parse_group()
            node = _mx_Fraction(num=numerator, den=denominator)
            if name == "dfrac":
                return _mx_StyleChange(body=node, force_style=0)
            if name == "tfrac":
                return _mx_StyleChange(body=node, force_style=2)
            return node

        if name == "binom":
            numerator = self.parse_group()
            denominator = self.parse_group()
            return _mx_Delimited(left=0x0028, right=0x0029, body=[
                _mx_Fraction(num=numerator, den=denominator,
                             rule_thickness=0)])

        if name == "sqrt":
            degree = self.parse_optional()
            return _mx_Radical(body=self.parse_group(), degree=degree)

        if name in _MX_ACCENTS:
            codepoint, wide = _MX_ACCENTS[name]
            base = self.parse_group()
            if codepoint is None:
                return _mx_Overline(body=base)
            return _mx_Accent(base=base, accent=codepoint, wide=wide)

        if name == "underline":
            return _mx_Overline(body=self.parse_group(), under=True)

        if name in ("overbrace", "underbrace"):
            under = name == "underbrace"
            char = 0x23DF if under else 0x23DE
            return _mx_GroupChar(body=self.parse_group(), char=char,
                                 under=under)

        if name == "left":
            return self.parse_delimited()

        if name in _MX_SPACES:
            return _mx_Space(amount=_MX_SPACES[name])

        if name in _MX_VARIANTS:
            return _mx_StyleChange(body=self.parse_group(),
                                   variant=_MX_VARIANTS[name])

        if name in _MX_STYLE_COMMANDS:
            # applies to the rest of the group, so swallow it
            rest = self.parse_list(stop_at_close=True)
            return _mx_StyleChange(body=_mx_finish_row(rest),
                                   force_style=_MX_STYLE_COMMANDS[name])

        if name in ("phantom", "hphantom", "vphantom", "smash"):
            body = self.parse_group()
            if name == "hphantom":
                return _mx_Phantom(body=body, keep_height=False,
                                   keep_depth=False)
            if name == "vphantom":
                return _mx_Phantom(body=body, keep_width=False)
            if name == "smash":
                return _mx_Phantom(body=body, keep_height=False,
                                   keep_depth=False)
            return _mx_Phantom(body=body)

        if name == "not":
            base = _mx_finish_row(self.parse_atom())
            return _mx_Overlay(base=base,
                               over=_mx_Symbol("/", atom="Ord",
                                               style_name="upright"))

        if name in _MX_BIG_SIZES:
            token = self.take()
            codepoint = _mx_delimiter_of(token)
            if codepoint is None:
                self.note("%r is not a delimiter" % (token.value,))
                return None
            return _mx_Symbol(chr(codepoint), atom="Ord",
                              style_name="upright")

        if name == "begin":
            return self.parse_environment()

        if name in ("over", "atop", "choose"):
            return _mx_InfixMark(name)

        if name in ("limits", "nolimits", "right", "end"):
            # handled by their surroundings; reaching here means they were
            # used where they cannot apply
            self.note("\\%s has nothing to apply to here" % name)
            return None

        if name in _MX_DELIMITERS:
            codepoint = _MX_DELIMITERS[name]
            if codepoint is None:
                return None
            return _mx_Symbol(chr(codepoint), atom="Ord",
                              style_name="upright")

        self.note("unknown command \\%s" % name)
        return _mx_Row(items=[_mx_char_node(char) for char in name])

    def parse_delimited(self):
        left_token = self.take()
        left = _mx_delimiter_of(left_token)
        self.descend()
        try:
            body = self.parse_list(stop_at_close=True)
        finally:
            self.ascend()
        right = None
        if (self.peek().kind == _MX_T_COMMAND
                and self.peek().value == "right"):
            self.take()
            right = _mx_delimiter_of(self.take())
        else:
            self.note("\\left without a matching \\right")
        return _mx_Delimited(left=left, right=right, body=body)

    def parse_environment(self):
        name_node = self.parse_group()
        name = _mx_row_text(name_node)
        spec = _MX_ENVIRONMENTS.get(name)
        if spec is None:
            self.note("unknown environment %r" % name)
            spec = (None, None, "center", False)
        left, right, align, aligned = spec
        if name == "array":
            self.parse_group()          # the column specification, ignored

        rows = [[]]
        current = []
        self.descend()
        try:
            while True:
                token = self.peek()
                if token.kind == _MX_T_EOF:
                    self.note("environment %r was left unclosed" % name)
                    break
                if token.kind == _MX_T_COMMAND and token.value == "end":
                    self.take()
                    self.parse_group()
                    break
                if token.kind == _MX_T_AMP:
                    self.take()
                    rows[-1].append(_mx_finish_row(current))
                    current = []
                    continue
                if token.kind == _MX_T_COMMAND and token.value == "\\":
                    self.take()
                    rows[-1].append(_mx_finish_row(current))
                    current = []
                    rows.append([])
                    continue
                current.extend(self.parse_atom())
        finally:
            self.ascend()
        rows[-1].append(_mx_finish_row(current))
        rows = [row for row in rows if row]

        grid = _mx_Aligned(rows=rows) if aligned else _mx_Matrix(rows=rows,
                                                                 align=align)
        if left is None and right is None:
            return grid
        return _mx_Delimited(left=left, right=right, body=[grid])


# A marker for `&` outside an environment, so it is not silently dropped.
_MX_ALIGN_MARK = _mx_Space(amount=0.0)


def _mx_delimiter_of(token):
    if token.kind == _MX_T_CHAR:
        return _MX_DELIMITER_CHARS.get(token.value)
    if token.kind == _MX_T_COMMAND:
        return _MX_DELIMITERS.get(token.value)
    if token.kind == _MX_T_OPEN:
        return 0x007B
    if token.kind == _MX_T_CLOSE:
        return 0x007D
    return None


def _mx_is_lowercase_greek(codepoint):
    return (0x03B1 <= codepoint <= 0x03C9 or codepoint in
            (0x03D1, 0x03D5, 0x03D6, 0x03F0, 0x03F1, 0x03F5))


def _mx_char_node(char):
    r"""A literal character.

    Letters carry no variant of their own so that an enclosing \mathbb or
    \mathrm can decide; naming the variant here would win over the enclosing
    command and quietly ignore it. Digits and signs are always upright.
    """
    if char.isdigit():
        return _mx_Symbol(char, atom="Ord", style_name="upright")
    if char.isalpha():
        return _mx_Symbol(char, atom="Ord", style_name=None)
    return _mx_Symbol(char, atom=_MX_CHAR_CLASS.get(char, "Ord"),
                      style_name="upright")


def _mx_row_text(node):
    """The literal text of a row of symbols, for environment names."""
    if getattr(node, "KIND", None) == "symbol":
        return node.literal
    if getattr(node, "KIND", None) == "row":
        return "".join(_mx_row_text(child)
                       for child in (node.slot("items") or []))
    return ""


def _mx_finish_row(items):
    if isinstance(items, list):
        if len(items) == 1:
            return items[0]
        return _mx_Row(items=items)
    return items


def _mx_resolve_infix(items, parser):
    """Rebuild a group around an infix command, if it contains one.

    `{a \\over b}` means everything before the command is the numerator and
    everything after is the denominator. Nothing in a recursive descent sees
    that until it is too late, so the group is parsed flat and rebuilt here.
    """
    for position, item in enumerate(items):
        if not isinstance(item, _mx_InfixMark):
            continue
        marker = item.infix
        left = _mx_finish_row(items[:position])
        right = _mx_finish_row(items[position + 1:])
        if marker == "over":
            return [_mx_Fraction(num=left, den=right)]
        if marker == "atop":
            return [_mx_Fraction(num=left, den=right, rule_thickness=0)]
        if marker == "choose":
            return [_mx_Delimited(left=0x0028, right=0x0029, body=[
                _mx_Fraction(num=left, den=right, rule_thickness=0)])]
    return items


def _mx_parse(source, organism=None):
    """Parse a formula. Returns (node, trace)."""
    org = _mx_org(organism)
    tokens = _mx_tokenise(source, org)
    parser = _mx_Parser(tokens, org)
    node = parser.parse()
    return node, parser.trace


def _mx_supported_commands():
    """Every command understood, taken from the dictionary itself."""
    return _mx_command_names()
