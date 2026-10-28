# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""The command dictionary: the single source of truth about what exists.

Everything downstream reads this file -- the parser, the published list of
supported commands, the documentation. A list of commands written out by hand
somewhere else would drift from the implementation without anyone noticing,
which is the same failure that once made a proof sheet of eighty-five correct
glyphs look like full coverage.

Each symbol carries its atom class, because that, and not its shape, decides
the space around it: the same character can be a binary operator in one place
and an ordinary sign in another.
"""

# name: (codepoint, atom class)
from types import MappingProxyType

_MX_SYMBOLS = MappingProxyType({
    # Greek, lowercase
    "alpha": (0x03B1, "Ord"), "beta": (0x03B2, "Ord"),
    "gamma": (0x03B3, "Ord"), "delta": (0x03B4, "Ord"),
    "epsilon": (0x03F5, "Ord"), "varepsilon": (0x03B5, "Ord"),
    "zeta": (0x03B6, "Ord"), "eta": (0x03B7, "Ord"),
    "theta": (0x03B8, "Ord"), "vartheta": (0x03D1, "Ord"),
    "iota": (0x03B9, "Ord"), "kappa": (0x03BA, "Ord"),
    "lambda": (0x03BB, "Ord"), "mu": (0x03BC, "Ord"),
    "nu": (0x03BD, "Ord"), "xi": (0x03BE, "Ord"),
    "pi": (0x03C0, "Ord"), "varpi": (0x03D6, "Ord"),
    "rho": (0x03C1, "Ord"), "varrho": (0x03F1, "Ord"),
    "sigma": (0x03C3, "Ord"), "varsigma": (0x03C2, "Ord"),
    "tau": (0x03C4, "Ord"), "upsilon": (0x03C5, "Ord"),
    "phi": (0x03D5, "Ord"), "varphi": (0x03C6, "Ord"),
    "chi": (0x03C7, "Ord"), "psi": (0x03C8, "Ord"),
    "omega": (0x03C9, "Ord"),
    # Greek, uppercase
    "Gamma": (0x0393, "Ord"), "Delta": (0x0394, "Ord"),
    "Theta": (0x0398, "Ord"), "Lambda": (0x039B, "Ord"),
    "Xi": (0x039E, "Ord"), "Pi": (0x03A0, "Ord"),
    "Sigma": (0x03A3, "Ord"), "Upsilon": (0x03A5, "Ord"),
    "Phi": (0x03A6, "Ord"), "Psi": (0x03A8, "Ord"),
    "Omega": (0x03A9, "Ord"),
    # binary operators
    "pm": (0x00B1, "Bin"), "mp": (0x2213, "Bin"),
    "times": (0x00D7, "Bin"), "div": (0x00F7, "Bin"),
    "cdot": (0x22C5, "Bin"), "ast": (0x2217, "Bin"),
    "star": (0x22C6, "Bin"), "circ": (0x2218, "Bin"),
    "bullet": (0x2022, "Bin"), "oplus": (0x2295, "Bin"),
    "ominus": (0x2296, "Bin"), "otimes": (0x2297, "Bin"),
    "oslash": (0x2298, "Bin"), "odot": (0x2299, "Bin"),
    "cup": (0x222A, "Bin"), "cap": (0x2229, "Bin"),
    "setminus": (0x2216, "Bin"), "wedge": (0x2227, "Bin"),
    "vee": (0x2228, "Bin"),
    # relations
    "leq": (0x2264, "Rel"), "le": (0x2264, "Rel"),
    "geq": (0x2265, "Rel"), "ge": (0x2265, "Rel"),
    "neq": (0x2260, "Rel"), "ne": (0x2260, "Rel"),
    "ll": (0x226A, "Rel"), "gg": (0x226B, "Rel"),
    "approx": (0x2248, "Rel"), "equiv": (0x2261, "Rel"),
    "sim": (0x223C, "Rel"), "simeq": (0x2243, "Rel"),
    "cong": (0x2245, "Rel"), "propto": (0x221D, "Rel"),
    "in": (0x2208, "Rel"), "notin": (0x2209, "Rel"),
    "ni": (0x220B, "Rel"), "subset": (0x2282, "Rel"),
    "supset": (0x2283, "Rel"), "subseteq": (0x2286, "Rel"),
    "supseteq": (0x2287, "Rel"), "parallel": (0x2225, "Rel"),
    "perp": (0x22A5, "Rel"), "mid": (0x2223, "Rel"),
    # arrows
    "to": (0x2192, "Rel"), "rightarrow": (0x2192, "Rel"),
    "gets": (0x2190, "Rel"), "leftarrow": (0x2190, "Rel"),
    "leftrightarrow": (0x2194, "Rel"),
    "Rightarrow": (0x21D2, "Rel"), "Leftarrow": (0x21D0, "Rel"),
    "Leftrightarrow": (0x21D4, "Rel"), "mapsto": (0x21A6, "Rel"),
    "uparrow": (0x2191, "Rel"), "downarrow": (0x2193, "Rel"),
    # miscellaneous ordinary symbols
    "infty": (0x221E, "Ord"), "partial": (0x2202, "Ord"),
    "nabla": (0x2207, "Ord"), "forall": (0x2200, "Ord"),
    "exists": (0x2203, "Ord"), "emptyset": (0x2205, "Ord"),
    "angle": (0x2220, "Ord"), "prime": (0x2032, "Ord"),
    "ldots": (0x2026, "Ord"), "cdots": (0x22EF, "Ord"),
    "vdots": (0x22EE, "Ord"), "ddots": (0x22F1, "Ord"),
    "hbar": (0x210F, "Ord"), "ell": (0x2113, "Ord"),
    "Re": (0x211C, "Ord"), "Im": (0x2111, "Ord"),
    "aleph": (0x2135, "Ord"), "degree": (0x00B0, "Ord"),
    "therefore": (0x2234, "Rel"), "because": (0x2235, "Rel"),
    # punctuation
    "colon": (0x003A, "Punct"),
})

# Large operators: (codepoint, whether limits stack by default in display)
_MX_BIG_OPERATORS = MappingProxyType({
    "sum": (0x2211, True), "prod": (0x220F, True), "coprod": (0x2210, True),
    "int": (0x222B, False), "iint": (0x222C, False),
    "iiint": (0x222D, False), "oint": (0x222E, False),
    "oiint": (0x222F, False), "oiiint": (0x2230, False),
    "bigcup": (0x22C3, True), "bigcap": (0x22C2, True),
    "bigoplus": (0x2A01, True), "bigotimes": (0x2A02, True),
    "bigwedge": (0x22C0, True), "bigvee": (0x22C1, True),
})

# Function names set upright. The flag says whether limits go under the name.
_MX_FUNCTIONS = MappingProxyType({
    "sin": False, "cos": False, "tan": False, "cot": False,
    "sec": False, "csc": False, "arcsin": False, "arccos": False,
    "arctan": False, "sinh": False, "cosh": False, "tanh": False,
    "coth": False, "log": False, "ln": False, "lg": False,
    "exp": False, "det": False, "dim": False, "ker": False,
    "deg": False, "gcd": False, "arg": False, "Pr": False,
    "hom": False, "sgn": False,
    "lim": True, "limsup": True, "liminf": True,
    "max": True, "min": True, "sup": True, "inf": True,
})

# Accents: (codepoint, whether it stretches across the base)
_MX_ACCENTS = MappingProxyType({
    "hat": (0x0302, False), "widehat": (0x0302, True),
    "tilde": (0x0303, False), "widetilde": (0x0303, True),
    "bar": (0x0304, False), "overline": (None, True),
    "vec": (0x20D7, False), "dot": (0x0307, False),
    "ddot": (0x0308, False), "breve": (0x0306, False),
    "check": (0x030C, False), "acute": (0x0301, False),
    "grave": (0x0300, False), "mathring": (0x030A, False),
})

# Delimiters usable after \left and \right, and with \big and friends.
# Plain characters and commands are separate tables: '|' typed as a character
# is a single bar, while the command \| is the double bar.
_MX_DELIMITER_CHARS = MappingProxyType({
    "(": 0x0028, ")": 0x0029, "[": 0x005B, "]": 0x005D,
    "|": 0x007C, "/": 0x002F, ".": None,
})
_MX_DELIMITERS = MappingProxyType({
    "{": 0x007B, "}": 0x007D,
    "lbrace": 0x007B, "rbrace": 0x007D,
    "langle": 0x27E8, "rangle": 0x27E9,
    "lceil": 0x2308, "rceil": 0x2309,
    "lfloor": 0x230A, "rfloor": 0x230B,
    "vert": 0x007C, "Vert": 0x2016, "|": 0x2016,
    "uparrow": 0x2191, "downarrow": 0x2193,
    "backslash": 0x005C,
})

# Explicit spaces, as a fraction of an em.
_MX_SPACES = MappingProxyType({
    ",": 3.0 / 18.0, ":": 4.0 / 18.0, ";": 5.0 / 18.0,
    "!": -3.0 / 18.0, " ": 1.0 / 3.0,
    "quad": 1.0, "qquad": 2.0,
    "thinspace": 3.0 / 18.0, "enspace": 0.5,
})

# Font variants selected by a command.
_MX_VARIANTS = MappingProxyType({
    "mathrm": "upright", "mathit": "italic", "mathbf": "bold",
    "mathsf": "sans", "mathtt": "monospace", "mathcal": "script",
    "mathscr": "script", "mathbb": "double-struck",
    "mathfrak": "fraktur", "boldsymbol": "bold-italic",
    "text": "upright", "operatorname": "upright",
})

# Environments that build a grid.
# name: (left delimiter, right delimiter, column alignment, is aligned)
_MX_ENVIRONMENTS = MappingProxyType({
    "matrix": (None, None, "center", False),
    "pmatrix": (0x0028, 0x0029, "center", False),
    "bmatrix": (0x005B, 0x005D, "center", False),
    "Bmatrix": (0x007B, 0x007D, "center", False),
    "vmatrix": (0x007C, 0x007C, "center", False),
    "Vmatrix": (0x2016, 0x2016, "center", False),
    "cases": (0x007B, None, "left", False),
    "aligned": (None, None, "center", True),
    "align": (None, None, "center", True),
    "array": (None, None, "center", False),
    "substack": (None, None, "center", False),
})

# Fixed delimiter sizes. The multipliers are TeX's.
_MX_BIG_SIZES = MappingProxyType({
    "big": 1.2, "Big": 1.8, "bigg": 2.4, "Bigg": 3.0,
    "bigl": 1.2, "Bigl": 1.8, "biggl": 2.4, "Biggl": 3.0,
    "bigr": 1.2, "Bigr": 1.8, "biggr": 2.4, "Biggr": 3.0,
})

# Style-forcing commands.
_MX_STYLE_COMMANDS = MappingProxyType({
    "displaystyle": 0, "textstyle": 2,
    "scriptstyle": 4, "scriptscriptstyle": 6,
})


def _mx_command_names():
    """Every command the parser understands. Derived, never hand-written."""
    names = set()
    for table in (_MX_SYMBOLS, _MX_BIG_OPERATORS, _MX_FUNCTIONS,
                  _MX_ACCENTS, _MX_SPACES, _MX_VARIANTS, _MX_BIG_SIZES,
                  _MX_STYLE_COMMANDS):
        names.update(table)
    names.update(("frac", "dfrac", "tfrac", "binom", "sqrt", "left", "right",
                  "over", "atop", "choose", "begin", "end", "limits",
                  "nolimits", "overbrace", "underbrace", "underline", "not",
                  "phantom", "hphantom", "vphantom", "smash"))
    names.update(_MX_DELIMITERS)
    return sorted(names)
