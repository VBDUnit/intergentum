# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""SVG document layer (MVP).

Two halves:
  1. a narrow, SAFE scanner that turns an ``<svg>`` document into a generic node
     tree, and
  2. a renderer that walks the tree and draws each shape onto a Graphics session
     -- so the whole render is armed by the vegetative organism.

Deliberately built so the deferred features slot in WITHOUT reworking anything:
  * generic ``_SvgNode`` tree           -> a new element is a new handler; the
                                            parser never changes
  * ``_ELEMENT_HANDLERS`` dispatch table -> register <text>/<image> later
  * ``_resolve_paint`` -> Solid / Url(#id) / None; ``url(#id)`` already carries a
    <defs> lookup hook, so gradients drop in without touching shape handlers
  * ``_SvgContext`` holds inherited props + the current transform matrix (CTM) ->
    add a field (font-size) or a CSS-cascade step later; handlers untouched
  * the CTM lives HERE (geometry is flattened then transformed before it reaches
    Graphics), so supersampling stays an independent Graphics-level mechanism --
    no collision between the two transforms

Security: the document is parsed under the organism -- a pre-emptive flinch by
length, per-element stress, attribute-value length gates, nesting depth charged
exponentially via ``h.descend()`` (billion-laughs / deep-nesting / <use> cycles
burn out), and NO custom-entity expansion (only the five standard XML entities
and length-capped numeric character references).
"""
import math

from ._core import Homeostasis, Limits, MalformedError, armed, need_organism
from ._draw import flatten_path, parse_svg_path, Pen
from ._draw import LinearGradientBrush, RadialGradientBrush
from ._paint import Canvas, Graphics
# NOTE: `downscale` lives at the package level (__init__) because it is a
# frame/animation-aware wrapper over _resize's pixel work. Importing it here at
# module load time would be circular (the package imports _svg before defining
# downscale), so we import it lazily at the single call site below.

# --------------------------------------------------------------------------
# Backstops (formulas/organism do the real work; these are last-resort walls).
# --------------------------------------------------------------------------
_CSS_SELECTOR_POINT = 2_000       # a CSS selector: honest tens of chars, heavy ~200 -> x10
_CSS_NAME_POINT = 1_000           # a CSS property name: honest ~10-30, heavy ~100 -> x10
_SVG_ATTR_POINT = 10_000_000      # one attribute value: a heavy path `d` ~1M chars -> x10
# Points (heavy-honest x 10), FEARED past -- no walls, no silent clamps:
# Convenience default for render_svg(fit_max=...): agents rarely need more than this
# many pixels on the larger side. NOT a protection -- the hormones are.
SVG_FIT_MAX_DEFAULT = 2048
_SVG_CANVAS_POINT = 2_000_000_000  # declared output pixels incl. supersample (like photos)
_SVG_SS_POINT = 16                 # supersample factor: honest 1-4, heavy 8 -> a factor, 2x
_SVG_MARKUP_POINT = 100_000_000    # markup chars: heavy honest map/diagram ~10 MB -> x10
# markup gets its own LOGARITHMIC initial-serotonin estimate,
# plus a hard "beyond this the markup just does not render" ceiling.
_SVG_RESERVE_FLOOR = 2_000_000     # a tiny document still gets a workable reserve
# One element is one action of the task. A heavy honest document (a detailed map,
# a dense chart) has ~200k elements; x10 -> ~2M is where a flood must die. The
# default markup reserve is ~1.5e8, so an element costs ~40 on parse (drawing it
# then pays its own way): even a flood of EMPTY elements burns out at ~3M, and a
# flood of drawn shapes sooner. A genuinely bigger document takes the multiplier.
_SVG_ELEMENT_COST = 40
_SVG_NODE_BYTES = 256              # crude over-estimate of one node's live bytes (cortisol)
_SVG_USE_POINT = 500_000          # nodes ONE <use> expands to: a heavy symbol/logo ~50k -> x10
_SVG_USE_TOTAL_POINT = 10_000_000  # nodes all <use>s of a task expand to: a sprite map of
                                   # 10k icons x 100 nodes ~1M heavy-honest -> x10
_SVG_B64_POINT = 50_000_000       # one embedded base64 image: heavy ~5M chars -> x10
_SVG_WS = " \t\r\n"


# ==========================================================================
# 1. Node tree + safe scanner
# ==========================================================================
class _SvgNode:
    __slots__ = ("tag", "attrs", "children", "text")

    def __init__(self, tag):
        self.tag = tag
        self.attrs = {}
        self.children = []
        self.text = ""


_STD_ENTITIES = {"lt": "<", "gt": ">", "amp": "&", "quot": '"', "apos": "'"}


def _decode_entities(s):
    """Expand only the five standard XML entities and numeric character refs.
    Custom ``&name;`` are left literal -- no DTD entity expansion (the classic
    billion-laughs vector simply does not exist here)."""
    if "&" not in s:
        return s
    out = []
    i, n = 0, len(s)
    while i < n:
        ch = s[i]
        if ch != "&":
            out.append(ch)
            i += 1
            continue
        j = s.find(";", i + 1, i + 12)     # a real ref is short; cap the scan
        if j == -1:
            out.append("&")
            i += 1
            continue
        name = s[i + 1:j]
        if name[:1] == "#":
            try:
                code = int(name[2:], 16) if name[1:2] in "xX" else int(name[1:])
            except ValueError:
                out.append(s[i:j + 1])
                i = j + 1
                continue
            if 0 <= code <= 0x10FFFF:
                out.append(chr(code))
            i = j + 1
            continue
        rep = _STD_ENTITIES.get(name)
        if rep is not None:
            out.append(rep)
            i = j + 1
        else:
            out.append("&")               # unknown entity: leave literal
            i += 1
    return "".join(out)


def _parse_attrs(s, org):
    """Parse the attribute text of a start tag into a dict."""
    attrs = {}
    i, n = 0, len(s)
    while i < n:
        while i < n and s[i] in _SVG_WS:
            i += 1
        if i >= n:
            break
        start = i
        while i < n and s[i] not in _SVG_WS and s[i] != "=":
            i += 1
        name = s[start:i]
        while i < n and s[i] in _SVG_WS:
            i += 1
        if i < n and s[i] == "=":
            i += 1
            while i < n and s[i] in _SVG_WS:
                i += 1
            if i < n and s[i] in "\"'":
                q = s[i]
                i += 1
                vstart = i
                while i < n and s[i] != q:
                    i += 1
                raw = s[vstart:i]
                i += 1
            else:                          # unquoted value
                vstart = i
                while i < n and s[i] not in _SVG_WS:
                    i += 1
                raw = s[vstart:i]
            org.strangeness(len(raw), _SVG_ATTR_POINT)   # feared, not refused
            if name:
                attrs[name] = _decode_entities(raw)
        elif name:
            attrs[name] = ""               # valueless attribute
    return attrs


def _parse_svg_document(text, org):
    """Scan an SVG document into a generic node tree, under the organism."""
    if isinstance(text, (bytes, bytearray)):
        text = text.decode("utf-8", "replace")
    if not isinstance(text, str):
        raise MalformedError("svg document must be text")
    n = len(text)
    org.stress(n or 1)                     # flinch by document size, charged ahead

    root = None
    stack = []                             # list of (node, _Descent-or-None)
    i = 0
    while i < n:
        lt = text.find("<", i)
        if lt == -1:
            break
        if lt > i and stack:               # text content -> current node (hook)
            chunk = _decode_entities(text[i:lt])
            org.charge(len(chunk))     # live tree memory (cortisol, real bytes)
            stack[-1][0].text += chunk
        i = lt
        nxt = text[i + 1:i + 2]
        if nxt == "!":
            if text.startswith("<!--", i):
                end = text.find("-->", i + 4)
                i = n if end == -1 else end + 3
            elif text.startswith("<![CDATA[", i):
                end = text.find("]]>", i + 9)
                if stack and end != -1:
                    org.charge(end - (i + 9))   # live memory (cortisol)
                    stack[-1][0].text += text[i + 9:end]
                i = n if end == -1 else end + 3
            else:                          # <!DOCTYPE ...>  -- skip, no entity subset
                i = _skip_bang(text, i, n)
            continue
        if nxt == "?":                     # <?xml ...?>  processing instruction
            end = text.find("?>", i + 2)
            i = n if end == -1 else end + 2
            continue
        if nxt == "/":                     # end tag
            gt = text.find(">", i + 2)
            if gt == -1:
                break
            if stack:
                _node, desc = stack.pop()
                if desc is not None:
                    desc.__exit__(None, None, None)
            i = gt + 1
            continue
        # start tag (possibly self-closing)
        gt = text.find(">", i + 1)
        if gt == -1:
            break
        inner = text[i + 1:gt]
        self_close = inner.endswith("/")
        if self_close:
            inner = inner[:-1]
        j = 0
        m = len(inner)
        while j < m and inner[j] not in _SVG_WS:
            j += 1
        tag = inner[:j]
        org.stress(_SVG_ELEMENT_COST)  # one element = one action of the task
        attrs = _parse_attrs(inner[j:], org)
        # cortisol: the node tree is real, persistent live memory, charged by REAL
        # bytes (never a logarithm -- that would blind it to a node-count memory
        # bomb). Crude over-estimate.
        org.charge(_SVG_NODE_BYTES
                   + sum(len(k) + len(v) for k, v in attrs.items()))
        node = _SvgNode(_localname(tag))
        node.attrs = attrs
        if stack:
            stack[-1][0].children.append(node)
        elif root is None:
            root = node
        if not self_close:
            desc = None
            desc = org.descend()       # charge base**depth BEFORE descending
            desc.__enter__()
            stack.append((node, desc))
        i = gt + 1
    # close any tags left open by truncated input
    while stack:
        _node, desc = stack.pop()
        if desc is not None:
            desc.__exit__(None, None, None)
    return root


def _skip_bang(text, i, n):
    """Skip a ``<! ... >`` declaration; if it has an internal ``[ ... ]`` subset,
    skip past that too -- WITHOUT parsing any entity definitions inside it."""
    depth = 0
    k = i + 2
    while k < n:
        c = text[k]
        if c == "[":
            depth += 1
        elif c == "]":
            if depth:
                depth -= 1
        elif c == ">" and depth == 0:
            return k + 1
        k += 1
    return n


def _localname(tag):
    """Drop an XML namespace prefix (``svg:rect`` -> ``rect``)."""
    c = tag.find(":")
    return tag[c + 1:] if c != -1 else tag


# ==========================================================================
# 2. Affine matrix (a, b, c, d, e, f):  x' = a*x + c*y + e ; y' = b*x + d*y + f
# ==========================================================================
_IDENT = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _mat_mul(m1, m2):
    """Return m such that apply(m, p) == apply(m1, apply(m2, p))."""
    a1, b1, c1, d1, e1, f1 = m1
    a2, b2, c2, d2, e2, f2 = m2
    return (a1 * a2 + c1 * b2,
            b1 * a2 + d1 * b2,
            a1 * c2 + c1 * d2,
            b1 * c2 + d1 * d2,
            a1 * e2 + c1 * f2 + e1,
            b1 * e2 + d1 * f2 + f1)


def _mat_apply(m, x, y):
    return (m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5])


def _mat_scale(m):
    """A single representative scale factor (for stroke width / flatten tol):
    sqrt(|det|), the area-preserving geometric mean of the axis scales."""
    det = abs(m[0] * m[3] - m[1] * m[2])
    return math.sqrt(det) if det > 0 else 1.0


def _parse_transform(s, *, org):
    """Parse an SVG ``transform`` attribute into one composed matrix."""
    m = _IDENT
    i, n = 0, len(s)
    while i < n:
        while i < n and s[i] in _SVG_WS + ",":
            i += 1
        if i >= n:
            break
        j = i
        while j < n and (s[j].isalpha()):
            j += 1
        name = s[i:j]
        lp = s.find("(", j)
        rp = s.find(")", lp + 1) if lp != -1 else -1
        if lp == -1 or rp == -1:
            break
        nums = _num_list(s[lp + 1:rp], org=org)
        i = rp + 1
        if name == "matrix" and len(nums) == 6:
            t = tuple(nums)
        elif name == "translate" and nums:
            t = (1.0, 0.0, 0.0, 1.0, nums[0], nums[1] if len(nums) > 1 else 0.0)
        elif name == "scale" and nums:
            sx = nums[0]
            sy = nums[1] if len(nums) > 1 else sx
            t = (sx, 0.0, 0.0, sy, 0.0, 0.0)
        elif name == "rotate" and nums:
            ang = math.radians(nums[0])
            ca, sa = math.cos(ang), math.sin(ang)
            r = (ca, sa, -sa, ca, 0.0, 0.0)
            if len(nums) >= 3:
                cx, cy = nums[1], nums[2]
                t = _mat_mul(_mat_mul((1.0, 0.0, 0.0, 1.0, cx, cy), r),
                             (1.0, 0.0, 0.0, 1.0, -cx, -cy))
            else:
                t = r
        elif name == "skewX" and nums:
            t = (1.0, 0.0, math.tan(math.radians(nums[0])), 1.0, 0.0, 0.0)
        elif name == "skewY" and nums:
            t = (1.0, math.tan(math.radians(nums[0])), 0.0, 1.0, 0.0, 0.0)
        else:
            continue
        m = _mat_mul(m, t)
    return m


def _num_list(s, org):
    """Parse a run of numbers separated by whitespace/commas (transform args,
    points lists). Tolerant of tight packing via reuse of the path scanner idea."""
    out = []
    i, n = 0, len(s)
    while i < n:
        while i < n and s[i] in _SVG_WS + ",":
            i += 1
        if i >= n:
            break
        start = i
        if s[i] in "+-":
            i += 1
        seen = False
        while i < n and s[i].isdigit():
            i += 1
            seen = True
        if i < n and s[i] == ".":
            i += 1
            while i < n and s[i].isdigit():
                i += 1
                seen = True
        if not seen:
            break
        if i < n and s[i] in "eE":
            k = i + 1
            if k < n and s[k] in "+-":
                k += 1
            if k < n and s[k].isdigit():
                i = k + 1
                while i < n and s[i].isdigit():
                    i += 1
        tok = s[start:i]
        org.numeral_tax(len(tok))            # pay for the length BEFORE float()
        out.append(float(tok))
    return out


# ==========================================================================
# 3. Colour + length + paint resolution
# ==========================================================================
_SVG_COLORS = {
    "black": (0, 0, 0), "white": (255, 255, 255), "red": (255, 0, 0),
    "green": (0, 128, 0), "lime": (0, 255, 0), "blue": (0, 0, 255),
    "yellow": (255, 255, 0), "cyan": (0, 255, 255), "aqua": (0, 255, 255),
    "magenta": (255, 0, 255), "fuchsia": (255, 0, 255), "gray": (128, 128, 128),
    "grey": (128, 128, 128), "silver": (192, 192, 192), "maroon": (128, 0, 0),
    "olive": (128, 128, 0), "navy": (0, 0, 128), "teal": (0, 128, 128),
    "purple": (128, 0, 128), "orange": (255, 165, 0), "pink": (255, 192, 203),
    "brown": (165, 42, 42), "gold": (255, 215, 0), "indigo": (75, 0, 130),
    "violet": (238, 130, 238), "transparent": (0, 0, 0, 0),
}

# a paint is one of:
#   ("solid", (r, g, b, a))   -- a concrete colour
#   ("url", "id")             -- fill="url(#id)"  (defs hook; MVP skips the draw)
#   None                      -- fill/stroke="none"
_PAINT_NONE = None


def _parse_paint(value, *, org):
    """Resolve a fill/stroke value into a paint tuple (see above). Returns the
    sentinel ``"inherit"`` when the value should fall through to the parent."""
    if value is None:
        return "inherit"
    v = value.strip()
    if not v or v == "inherit":
        return "inherit"
    if v == "none":
        return _PAINT_NONE
    if v[:4] == "url(":
        end = v.find(")")
        ref = v[4:end if end != -1 else len(v)].strip()
        if ref[:1] == "#":
            ref = ref[1:]
        return ("url", ref)
    col = _parse_color(v, org=org)
    return ("solid", col) if col is not None else "inherit"


def _parse_color(v, *, org):
    """Return (r, g, b, a) 0..255, or None if unrecognised."""
    v = v.strip()
    low = v.lower()
    if low in _SVG_COLORS:
        c = _SVG_COLORS[low]
        return c if len(c) == 4 else (c[0], c[1], c[2], 255)
    if v[:1] == "#":
        h = v[1:]
        # #RGB / #RGBA (each nibble doubled) and #RRGGBB / #RRGGBBAA (byte pairs) --
        # one path, alpha as the optional 4th component (default opaque), exactly like
        # rgba() below. A bad length / non-hex digit is unrecognised (returns None),
        # never a silent black.
        try:
            if len(h) in (3, 4):
                comps = [int(h[k] * 2, 16) for k in range(len(h))]
            elif len(h) in (6, 8):
                comps = [int(h[k:k + 2], 16) for k in range(0, len(h), 2)]
            else:
                return None
        except ValueError:
            return None
        a = comps[3] if len(comps) == 4 else 255
        return (comps[0], comps[1], comps[2], a)
    if low[:4] == "rgba" or low[:3] == "rgb":
        lp = v.find("(")
        rp = v.find(")", lp + 1)
        if lp != -1 and rp != -1:
            parts = _num_list(v[lp + 1:rp].replace("%", " "), org=org)
            if len(parts) >= 3:
                r, g, b = (int(round(p)) for p in parts[:3])
                a = int(round(parts[3] * 255)) if len(parts) >= 4 else 255
                clamp = lambda x: 0 if x < 0 else (255 if x > 255 else x)
                return (clamp(r), clamp(g), clamp(b), clamp(a))
    return None


_ABS_UNITS = (("px", 1.0), ("pt", 96.0 / 72.0), ("pc", 16.0),
              ("mm", 96.0 / 25.4), ("cm", 96.0 / 2.54), ("in", 96.0))


def _parse_length(s, default=0.0, ref=None, em=None, *, org):
    """A length -> px. Handles '%' (of ``ref``), 'em'/'ex' (of font-size ``em``)
    and absolute units px/pt/pc/mm/cm/in. '%'/'em' resolve only when ref/em are
    given; otherwise the bare number is used (as before)."""
    if s is None:
        return default
    t = str(s).strip()
    if not t:
        return default
    rel = None
    factor = 1.0
    tl = t.lower()
    if tl.endswith("%"):
        rel = "pct"; t = t[:-1]
    elif tl.endswith("em"):
        rel = "em"; t = t[:-2]
    elif tl.endswith("ex"):
        rel = "ex"; t = t[:-2]
    else:
        for u, f in _ABS_UNITS:
            if tl.endswith(u):
                factor = f; t = t[:-len(u)]; break
    nums = _num_list(t, org=org)
    if not nums:
        return default
    v = nums[0]
    if rel == "pct":
        return v / 100.0 * ref if ref is not None else v
    if rel == "em":
        return v * em if em is not None else v
    if rel == "ex":
        return v * em * 0.5 if em is not None else v
    return v * factor


def _lx(ctx, s, d=0.0):
    return _parse_length(s, d, ctx.vw, ctx.font_size, org=ctx.org)          # horizontal % -> vw


def _ly(ctx, s, d=0.0):
    return _parse_length(s, d, ctx.vh, ctx.font_size, org=ctx.org)          # vertical % -> vh


def _ld(ctx, s, d=0.0):
    diag = math.sqrt(ctx.vw * ctx.vw + ctx.vh * ctx.vh) / math.sqrt(2.0)
    return _parse_length(s, d, diag, ctx.font_size, org=ctx.org)            # other % -> diagonal


# ==========================================================================
# 4. Render context (inherited properties + CTM)
# ==========================================================================
_INHERITED = ("fill", "stroke", "stroke_width", "fill_rule",
              "fill_opacity", "stroke_opacity",
              "linecap", "linejoin", "miterlimit", "dasharray", "dashoffset",
              "font_size", "text_anchor")


class _SvgContext:
    __slots__ = ("ctm", "fill", "stroke", "stroke_width", "fill_rule",
                 "opacity", "fill_opacity", "stroke_opacity", "defs",
                 "linecap", "linejoin", "miterlimit", "dasharray", "dashoffset",
                 "font_size", "text_anchor", "pixel_format", "stylesheet",
                 "vw", "vh", "org")

    def __init__(self):
        self.org = None                           # set once at the root (render_svg)
        self.ctm = _IDENT
        self.fill = ("solid", (0, 0, 0, 255))     # SVG initial: black fill
        self.stroke = _PAINT_NONE                 # SVG initial: no stroke
        self.stroke_width = 1.0
        self.fill_rule = "nonzero"
        self.opacity = 1.0
        self.fill_opacity = 1.0
        self.stroke_opacity = 1.0
        self.linecap = "butt"
        self.linejoin = "miter"
        self.miterlimit = 4.0
        self.dasharray = None                     # None | list of user-space lengths
        self.dashoffset = 0.0
        self.font_size = 16.0                     # SVG initial 'medium'
        self.text_anchor = "start"
        self.defs = {}                            # id -> node (shared, for <use>)
        self.pixel_format = "bgra8"               # render target format (for <image>)
        self.stylesheet = ()                      # CSS rules from <style> (shared)
        self.vw = 0.0                             # user-space viewport (for '%')
        self.vh = 0.0

    def child(self):
        c = _SvgContext()
        for name in _INHERITED:
            setattr(c, name, getattr(self, name))
        c.ctm = self.ctm
        c.defs = self.defs
        c.pixel_format = self.pixel_format
        c.stylesheet = self.stylesheet
        c.org = self.org                          # the SAME organism for every child
        c.vw = self.vw
        c.vh = self.vh
        return c


def _parse_css(text, org):
    """Parse a <style> body into an ordered list of (rank, kind, name, decls).
    Simple selectors only: '*' (rank 0), tag (1), .class (2), #id (3); comma
    groups supported. Charged by length + per rule."""
    rules = []
    if not text:
        return rules
    org.stress(1 + len(text) // 64)               # flinch by stylesheet length
    i = 0
    n = len(text)
    while i < n:
        c = text.find("/*", i)                    # strip comments cheaply
        b = text.find("{", i)
        if b == -1:
            break
        if c != -1 and c < b:
            end = text.find("*/", c + 2)
            i = n if end == -1 else end + 2
            continue
        sel_part = text[i:b]
        close = text.find("}", b + 1)
        body = text[b + 1:(close if close != -1 else n)]
        i = n if close == -1 else close + 1
        org.stress(1)                             # per rule
        decls = {}
        for decl in body.split(";"):
            if ":" in decl:
                k, v = decl.split(":", 1)
                k = k.strip().lower()
                if k:
                    org.strangeness(len(k), _CSS_NAME_POINT)   # feared, never dropped
                    decls[k] = v.strip()
        if not decls:
            continue
        for sel in sel_part.split(","):
            sel = sel.strip()
            if not sel:
                continue
            org.strangeness(len(sel), _CSS_SELECTOR_POINT)   # feared, never dropped
            if sel == "*":
                rules.append((0, "any", None, decls))
            elif sel[0] == ".":
                rules.append((2, "class", sel[1:], decls))
            elif sel[0] == "#":
                rules.append((3, "id", sel[1:], decls))
            elif sel.replace("-", "").replace("_", "").isalnum():
                rules.append((1, "tag", sel.lower(), decls))
            # anything else (combinators, attribute/pseudo selectors) -> skip (MVP)
    return rules


def _match_css(node, sheet, org):
    """Effective declarations for a node from the stylesheet, merged in cascade
    order (rank asc, then document order). Matching is charged per element by the
    rule count so a big sheet x many elements burns emergently."""
    if not sheet:
        return None
    org.stress(len(sheet))                        # element x rules matching cost
    tag = node.tag
    classes = node.attrs.get("class", "").split()
    nid = node.attrs.get("id")
    matched = []
    for idx, (rank, kind, name, decls) in enumerate(sheet):
        if (kind == "any"
                or (kind == "tag" and name == tag)
                or (kind == "class" and name in classes)
                or (kind == "id" and name == nid)):
            matched.append((rank, idx, decls))
    if not matched:
        return None
    matched.sort(key=lambda t: (t[0], t[1]))      # specificity, then document order
    eff = {}
    for _, _, decls in matched:
        eff.update(decls)                         # higher rank / later wins
    return eff


def _collect_styles(node, org, out):
    """Walk the tree gathering every <style> element's rules into ``out`` (in
    document order). Charged + depth-gated like the id walk."""
    with org.descend():
        if node.tag == "style":
            out.extend(_parse_css(node.text, org))
        for child in node.children:
            _collect_styles(child, org, out)


def _apply_style(ctx, node, org):
    """Fold a node's properties into ctx in CSS cascade order (low -> high):
    presentation attributes < matched <style> rules (tag<class<id) < inline
    ``style=``. (Fixes the earlier bug where inline style lost to presentation
    attributes.)"""
    attrs = dict(node.attrs)                       # presentation attributes (lowest)
    css = _match_css(node, ctx.stylesheet, org)    # author stylesheet (middle)
    if css:
        attrs.update(css)                          # overrides presentation
    style = node.attrs.get("style")
    if style:                                       # inline style (highest)
        for decl in style.split(";"):
            if ":" in decl:
                k, val = decl.split(":", 1)
                attrs[k.strip()] = val.strip()      # style= overrides presentation attributes

    tf = attrs.get("transform")
    if tf:
        ctx.ctm = _mat_mul(ctx.ctm, _parse_transform(tf, org=org))

    p = _parse_paint(attrs.get("fill"), org=org)
    if p != "inherit":
        ctx.fill = p
    p = _parse_paint(attrs.get("stroke"), org=org)
    if p != "inherit":
        ctx.stroke = p
    if "stroke-width" in attrs:
        ctx.stroke_width = _parse_length(attrs["stroke-width"], ctx.stroke_width, org=org)
    fr = attrs.get("fill-rule")
    if fr in ("nonzero", "evenodd"):
        ctx.fill_rule = fr
    for key, slot in (("opacity", "opacity"),
                      ("fill-opacity", "fill_opacity"),
                      ("stroke-opacity", "stroke_opacity")):
        if key in attrs:
            ctx.__setattr__(slot, _clamp01(_parse_length(attrs[key], 1.0, org=org)))

    cap = attrs.get("stroke-linecap")
    if cap in ("butt", "round", "square"):
        ctx.linecap = cap
    join = attrs.get("stroke-linejoin")
    if join in ("miter", "round", "bevel"):
        ctx.linejoin = join
    if "stroke-miterlimit" in attrs:
        ml = _num_list(attrs["stroke-miterlimit"], org=org)
        if ml and ml[0] >= 1.0:
            ctx.miterlimit = ml[0]
    da = attrs.get("stroke-dasharray")
    if da is not None:
        if da.strip() in ("none", ""):
            ctx.dasharray = None
        else:
            vals = [v for v in _num_list(da, org=org) if v >= 0]
            ctx.dasharray = vals if (vals and any(v > 0 for v in vals)) else None
    if "stroke-dashoffset" in attrs:
        off = _num_list(attrs["stroke-dashoffset"], org=org)
        if off:
            ctx.dashoffset = off[0]
    if "font-size" in attrs:
        pfs = ctx.font_size                        # parent size: em/% reference
        fsv = _parse_length(attrs["font-size"], pfs, ref=pfs, em=pfs, org=org)
        if fsv > 0:
            ctx.font_size = fsv
    ta = attrs.get("text-anchor")
    if ta in ("start", "middle", "end"):
        ctx.text_anchor = ta
    return attrs


def _clamp01(x):
    return 0.0 if x < 0 else (1.0 if x > 1 else x)


# ---- gradients: <linearGradient>/<radialGradient> + url(#id) --------------
def _grad_coord(s, default, obb, *, org):
    """One gradient coordinate. In objectBoundingBox space a bare number and a
    percentage are both fractions; in userSpaceOnUse a bare number is a user
    length (percent is treated as a fraction, an MVP approximation)."""
    if s is None:
        return default
    s = s.strip()
    if s.endswith("%"):
        v = _num_list(s[:-1], org=org)
        return (v[0] / 100.0) if v else default
    v = _num_list(s, org=org)
    return v[0] if v else default


def _grad_offset(s, *, org):
    if s is None:
        return 0.0
    s = s.strip()
    v = _num_list(s[:-1] if s.endswith("%") else s, org=org)
    off = (v[0] / 100.0 if s.endswith("%") else v[0]) if v else 0.0
    return 0.0 if off < 0 else (1.0 if off > 1 else off)


def _parse_stops(node, opacity_mul, *, org):
    """Read <stop> children into [(offset, (r,g,b,a)), ...], sorted by offset."""
    stops = []
    for ch in node.children:
        if ch.tag != "stop":
            continue
        a = dict(ch.attrs)
        style = a.get("style")
        if style:
            for decl in style.split(";"):
                if ":" in decl:
                    k, val = decl.split(":", 1)
                    a.setdefault(k.strip(), val.strip())
        col = _parse_color(a.get("stop-color", "black"), org=org) or (0, 0, 0, 255)
        sop = _clamp01(_parse_length(a.get("stop-opacity", "1"), 1.0, org=org))
        r, g, b, al = col
        al = int(round(al * sop * opacity_mul))
        stops.append((_grad_offset(a.get("offset"), org=org),
                      (r, g, b, max(0, min(255, al)))))
    stops.sort(key=lambda s: s[0])
    return stops


def _build_gradient_brush(node, ctx, bbox, opacity_mul):
    """Turn a gradient element + the shape's user-space bbox into a device-space
    gradient brush (geometry mapped through units, gradientTransform and CTM)."""
    stops = _parse_stops(node, opacity_mul, org=ctx.org)
    if not stops:
        return None
    obb = node.attrs.get("gradientUnits", "objectBoundingBox") != "userSpaceOnUse"
    gt = node.attrs.get("gradientTransform")
    gmat = _parse_transform(gt, org=ctx.org) if gt else _IDENT
    if obb:
        bx, by, bw, bh = bbox
        bboxmat = (bw or 1e-6, 0.0, 0.0, bh or 1e-6, bx, by)
        m = _mat_mul(ctx.ctm, _mat_mul(bboxmat, gmat))
    else:
        m = _mat_mul(ctx.ctm, gmat)
    if node.tag == "linearGradient":
        x1 = _grad_coord(node.attrs.get("x1"), 0.0, obb, org=ctx.org)
        y1 = _grad_coord(node.attrs.get("y1"), 0.0, obb, org=ctx.org)
        x2 = _grad_coord(node.attrs.get("x2"), 1.0, obb, org=ctx.org)
        y2 = _grad_coord(node.attrs.get("y2"), 0.0, obb, org=ctx.org)
        return LinearGradientBrush(stops, _mat_apply(m, x1, y1),
                                   _mat_apply(m, x2, y2))
    cx = _grad_coord(node.attrs.get("cx"), 0.5, obb, org=ctx.org)
    cy = _grad_coord(node.attrs.get("cy"), 0.5, obb, org=ctx.org)
    r = _grad_coord(node.attrs.get("r"), 0.5, obb, org=ctx.org)
    dx, dy = _mat_apply(m, cx, cy)
    return RadialGradientBrush(stops, dx, dy, max(1e-6, r * _mat_scale(m)))


def _resolve_fill(paint, ctx, opacity_mul, bbox, id_map):
    """A fill/stroke paint -> a solid (r,g,b,a) or a gradient brush or None."""
    if not isinstance(paint, tuple):
        return None                                   # 'none'
    if paint[0] == "solid":
        r, g, b, a = paint[1]
        a = int(round(a * opacity_mul))
        return (r, g, b, max(0, min(255, a))) if a > 0 else None
    if paint[0] == "url" and bbox is not None:
        node = id_map.get(paint[1])
        if node is not None and node.tag in ("linearGradient", "radialGradient"):
            return _build_gradient_brush(node, ctx, bbox, opacity_mul)
    return None                                       # unknown ref -> no paint


# ==========================================================================
# 5. Shape handlers (each builds path commands in user space)
# ==========================================================================
def _shape_rect(a, ctx):
    x = _lx(ctx, a.get("x")); y = _ly(ctx, a.get("y"))
    w = _lx(ctx, a.get("width")); h = _ly(ctx, a.get("height"))
    if w <= 0 or h <= 0:
        return None
    rx = a.get("rx"); ry = a.get("ry")
    if rx is None and ry is None:
        return [("M", x, y), ("L", x + w, y), ("L", x + w, y + h),
                ("L", x, y + h), ("Z",)], True
    rxv = _lx(ctx, rx) if rx is not None else _lx(ctx, ry)
    ryv = _ly(ctx, ry) if ry is not None else _ly(ctx, rx)
    rxv = min(rxv, w / 2.0); ryv = min(ryv, h / 2.0)
    return [("M", x + rxv, y),
            ("L", x + w - rxv, y), ("A", rxv, ryv, 0, 0, 1, x + w, y + ryv),
            ("L", x + w, y + h - ryv), ("A", rxv, ryv, 0, 0, 1, x + w - rxv, y + h),
            ("L", x + rxv, y + h), ("A", rxv, ryv, 0, 0, 1, x, y + h - ryv),
            ("L", x, y + ryv), ("A", rxv, ryv, 0, 0, 1, x + rxv, y), ("Z",)], True


def _shape_circle(a, ctx):
    cx = _lx(ctx, a.get("cx")); cy = _ly(ctx, a.get("cy"))
    r = _ld(ctx, a.get("r"))
    if r <= 0:
        return None
    return _ellipse_cmds(cx, cy, r, r), True


def _shape_ellipse(a, ctx):
    cx = _lx(ctx, a.get("cx")); cy = _ly(ctx, a.get("cy"))
    rx = _lx(ctx, a.get("rx")); ry = _ly(ctx, a.get("ry"))
    if rx <= 0 or ry <= 0:
        return None
    return _ellipse_cmds(cx, cy, rx, ry), True


def _ellipse_cmds(cx, cy, rx, ry):
    return [("M", cx - rx, cy),
            ("A", rx, ry, 0, 1, 0, cx + rx, cy),
            ("A", rx, ry, 0, 1, 0, cx - rx, cy), ("Z",)]


def _shape_line(a, ctx):
    x1 = _lx(ctx, a.get("x1")); y1 = _ly(ctx, a.get("y1"))
    x2 = _lx(ctx, a.get("x2")); y2 = _ly(ctx, a.get("y2"))
    return [("M", x1, y1), ("L", x2, y2)], False


def _shape_points(a, ctx, close, org):
    """<polyline> / <polygon>: the `points` list as one subpath."""
    nums = _num_list(a.get("points", ""), org=org)
    if len(nums) < 4:
        return None
    cmds = [("M", nums[0], nums[1])]
    k = 2
    while k + 1 < len(nums):
        cmds.append(("L", nums[k], nums[k + 1]))
        k += 2
    if close:
        cmds.append(("Z",))
    return cmds, close


# Every entry of _SHAPE_BUILDERS is called the same way: builder(attrs, ctx).
def _shape_polyline(a, ctx):
    return _shape_points(a, ctx, False, ctx.org)


def _shape_polygon(a, ctx):
    return _shape_points(a, ctx, True, ctx.org)


def _shape_path(a, ctx):
    d = a.get("d")
    if not d:
        return None
    return d, None                          # a string -> flatten_path parses it


# ==========================================================================
# 6. Draw one shape: flatten in user space, transform by CTM, fill + stroke
# ==========================================================================
def _draw_shape(cmds, ctx, g, org, id_map):
    scale = _mat_scale(ctx.ctm)
    tol = 0.25 / scale if scale > 1e-6 else 0.25
    subpaths = flatten_path(cmds, tol, org)          # [(points, closed)]
    m = ctx.ctm

    bbox = None                                       # user-space, for gradients
    for pts, _c in subpaths:
        for (px, py) in pts:
            if bbox is None:
                bbox = [px, py, px, py]
            else:
                if px < bbox[0]:
                    bbox[0] = px
                elif px > bbox[2]:
                    bbox[2] = px
                if py < bbox[1]:
                    bbox[1] = py
                elif py > bbox[3]:
                    bbox[3] = py
    ubbox = None
    if bbox is not None:
        ubbox = (bbox[0], bbox[1], bbox[2] - bbox[0], bbox[3] - bbox[1])

    dev = [([_mat_apply(m, px, py) for (px, py) in pts], closed)
           for (pts, closed) in subpaths]

    fill = _resolve_fill(ctx.fill, ctx, ctx.fill_opacity * ctx.opacity,
                         ubbox, id_map)
    if fill is not None:
        polys = [pts for pts, _c in dev if len(pts) >= 3]
        if polys:
            g.fill_polygons(polys, fill, ctx.fill_rule)

    stroke = _resolve_fill(ctx.stroke, ctx, ctx.stroke_opacity * ctx.opacity,
                           ubbox, id_map)
    if stroke is not None and ctx.stroke_width > 0:
        dash = None
        if ctx.dasharray:
            dash = [max(0.0, v * scale) for v in ctx.dasharray]
        pen = Pen(stroke, max(1.0, ctx.stroke_width * scale), dash=dash,
                  cap=ctx.linecap, join=ctx.linejoin,
                  miter_limit=ctx.miterlimit, dash_offset=ctx.dashoffset * scale)
        for pts, closed in dev:
            if len(pts) >= 2:
                g.polyline(pts, pen, closed=closed)


# ==========================================================================
# 7. Element dispatch + tree walk
# ==========================================================================
_SHAPE_BUILDERS = {
    "rect": _shape_rect, "circle": _shape_circle, "ellipse": _shape_ellipse,
    "line": _shape_line, "polyline": _shape_polyline, "polygon": _shape_polygon,
    "path": _shape_path,
}


def _handle_shape(node, ctx, g, org, id_map):
    built = _SHAPE_BUILDERS[node.tag](node.attrs, ctx)
    if built is None:
        return
    cmds, _closed = built
    _draw_shape(cmds, ctx, g, org, id_map)


def _handle_group(node, ctx, g, org, id_map):
    op = ctx.opacity                              # this group's OWN opacity (not inherited)
    if op < 1.0 and hasattr(g, "canvas"):
        # honest group opacity: flatten children to an offscreen, composite ONCE
        # at op (so overlapping members don't double-darken). SAME organism.
        cv = g.canvas
        off = Canvas(cv.width, cv.height, cv.pixel_format, homeostasis=org)
        nbytes = len(off.data)
        org.charge(nbytes)                        # cortisol: the offscreen buffer
        try:
            og = Graphics(off, organism=org)
            for child in node.children:
                _render_node(child, ctx, og, org, id_map)
            g.alpha_blit(off, 0, 0, op)
        finally:
            org.release(nbytes)
    else:
        for child in node.children:
            _render_node(child, ctx, g, org, id_map)


def _handle_use(node, ctx, g, org, id_map):
    ref = node.attrs.get("href") or node.attrs.get("xlink:href") or ""
    if ref[:1] == "#":
        ref = ref[1:]
    target = id_map.get(ref)
    if target is None:
        return
    x = _parse_length(node.attrs.get("x"), org=org); y = _parse_length(node.attrs.get("y"), org=org)
    if x or y:
        ctx = ctx.child()
        ctx.ctm = _mat_mul(ctx.ctm, (1.0, 0.0, 0.0, 1.0, x, y))
    # believe the worst the reference promises: fear the size of what it EXPANDS
    # to (its subtree with every nested <use> already expanded) before expanding
    # it -- a branching bomb (10 uses of 10 uses of ...) dies here at once, not
    # after a billion nodes have been drawn; then the same size joins the task's
    # running total, so many expansions each below the point still add up.
    n = _expanded_size(target, org, id_map)
    org.bit_gate(n)
    org.strangeness(n, _SVG_USE_POINT)
    org.fear_total("svg_use_nodes", n, _SVG_USE_TOTAL_POINT)
    _render_node(target, ctx, g, org, id_map)   # depth charged by _render_node


def _expanded_size(node, org, id_map):
    """Nodes `node` turns into when drawn: itself, its children, and for every
    <use> the expanded size of what it references. Memoised per node for the
    render (each node is sized once); the walk descends like the render, so a
    reference ring burns out on the shared depth exponent here too."""
    memo = id_map.sizes
    key = id(node)
    got = memo.get(key)
    if got is not None:
        return got
    with org.descend():
        org.stress(1)
        n = 1
        if node.tag == "use":
            ref = node.attrs.get("href") or node.attrs.get("xlink:href") or ""
            target = id_map.get(ref[1:] if ref[:1] == "#" else ref)
            if target is not None:
                n += _expanded_size(target, org, id_map)
        for ch in node.children:
            n += _expanded_size(ch, org, id_map)
    memo[key] = n
    return n


class _IdMap(dict):
    """id -> element, plus the per-render memo of expanded sizes."""
    __slots__ = ("sizes",)

    def __init__(self):
        dict.__init__(self)
        self.sizes = {}


def _handle_defs(node, ctx, g, org, id_map):
    return                                        # collected already; not drawn


def _text_color(ctx):
    if not (isinstance(ctx.fill, tuple) and ctx.fill[0] == "solid"):
        return None                               # MVP: text uses a solid fill
    cr, cg, cb, ca = ctx.fill[1]
    ca = int(round(ca * ctx.fill_opacity * ctx.opacity))
    if ca <= 0:
        return None
    return (cr, cg, cb, max(0, min(255, ca)))


def _text_runs(node, ctx, g, org):
    """Lay out <text> + <tspan>/<a> children into positioned runs in user space:
    (text, ux, uy, size, color, anchor, advance_w). The pen advances by each
    run's width; a tspan x/y repositions it, dx/dy offsets it. (The node model
    stores a node's text as one string, so text/tspan interleaving order is not
    preserved -- own text is emitted first, then tspans: an MVP omission.)"""
    runs = []
    pen = [_lx(ctx, node.attrs.get("x"), 0.0), _ly(ctx, node.attrs.get("y"), 0.0)]
    pen[0] += _lx(ctx, node.attrs.get("dx"), 0.0)
    pen[1] += _ly(ctx, node.attrs.get("dy"), 0.0)

    def emit(raw, cctx):
        s = " ".join((raw or "").split())
        if not s:
            return
        color = _text_color(cctx)
        if color is None:
            return
        size = cctx.font_size
        aw = g.measure_text(s, size).advance_w    # width in user units
        runs.append((s, pen[0], pen[1], size, color, cctx.text_anchor, aw))
        pen[0] += aw

    emit(node.text, ctx)
    for ch in node.children:
        if ch.tag not in ("tspan", "a"):
            continue
        cctx = ctx.child()
        _apply_style(cctx, ch, org)               # tspan fill / font-size / anchor
        if ch.attrs.get("x") is not None:
            pen[0] = _lx(cctx, ch.attrs.get("x"))
        if ch.attrs.get("y") is not None:
            pen[1] = _ly(cctx, ch.attrs.get("y"))
        pen[0] += _lx(cctx, ch.attrs.get("dx"), 0.0)
        pen[1] += _ly(cctx, ch.attrs.get("dy"), 0.0)
        emit(ch.text, cctx)
    return runs


_ANCHOR_FRAC = {"start": 0.0, "middle": 0.5, "end": 1.0}


def _handle_text(node, ctx, g, org, id_map):
    runs = _text_runs(node, ctx, g, org)
    if not runs:
        return
    ctm = ctx.ctm
    scale = _mat_scale(ctm) or 1.0
    _a, b, c, _d, _e, _f = ctm
    rotated = (abs(b) > 1e-9 or abs(c) > 1e-9)     # off-diagonal -> glyphs must turn
    fmt = ctx.pixel_format
    for (s, ux, uy, size, color, anchor, aw) in runs:
        ux2 = ux - aw * _ANCHOR_FRAC.get(anchor, 0.0)   # anchor in user space
        sd = max(1.0, size * scale)
        if not rotated:
            dx, dy = _mat_apply(ctm, ux2, uy)
            m = g.measure_text(s, sd)
            g.text(dx, dy - m.ascent, s, sd, color, h_align="left", v_align="top")
            continue
        if not hasattr(g, "canvas"):
            continue
        # rotated: render the run upright to an offscreen at DEVICE scale, then
        # place it through the full CTM with draw_image (glyphs turn with it).
        m = g.measure_text(s, sd)
        ow = int(math.ceil(m.advance_w)) + 1
        oh = int(math.ceil(m.ascent + m.descent)) + 1
        if ow <= 0 or oh <= 0:
            continue
        off = Canvas(ow, oh, fmt, homeostasis=org)
        nbytes = len(off.data)
        org.charge(nbytes)                         # cortisol: text offscreen
        try:
            Graphics(off, organism=org).text(0, 0, s, sd, color,
                                             h_align="left", v_align="top")
            inv_s = 1.0 / scale
            # offscreen(device px) -> user(1/scale), top-left at (ux2, uy-ascent)
            local = (inv_s, 0.0, 0.0, inv_s, ux2, uy - m.ascent / scale)
            g.draw_image(off, _mat_mul(ctm, local), sampling="bilinear")
        finally:
            org.release(nbytes)


def _image_placement_matrix(iw, ih, x, y, w, h, par):
    """Map the image's native pixels into the user-space rect (x,y,w,h) honouring
    preserveAspectRatio ('none' stretches; otherwise uniform meet/slice + align)."""
    toks = (par or "").split()
    align = toks[0] if toks else "xMidYMid"
    if align == "none":
        return (w / iw, 0.0, 0.0, h / ih, x, y)
    slice_ = (len(toks) >= 2 and toks[1] == "slice")
    sx, sy = w / iw, h / ih
    s = max(sx, sy) if slice_ else min(sx, sy)
    tx, ty = x, y
    dx, dy = w - iw * s, h - ih * s
    if "xMid" in align:
        tx += dx / 2.0
    elif "xMax" in align:
        tx += dx
    if "YMid" in align:
        ty += dy / 2.0
    elif "YMax" in align:
        ty += dy
    return (s, 0.0, 0.0, s, tx, ty)


def _decode_data_uri(href, org, want_format):
    """Decode a base64 data: URI to a Canvas in ``want_format`` under the SHARED
    organism (an embedded PNG/JPEG bomb burns the SVG's own budget).
    Returns None for anything we do not decode (external ref, non-base64)."""
    from . import decode as dec               # the public decoder (lazy: no import cycle)
    comma = href.find(",")
    if comma == -1:
        raise MalformedError("svg <image>: malformed data URI")
    header = href[5:comma]                     # between 'data:' and ','
    if ";base64" not in header:
        return None                            # only base64 payloads (MVP)
    payload = href[comma + 1:]
    org.stress(1 + len(payload) // 8)          # charge for the blob
    org.strangeness(len(payload), _SVG_B64_POINT)
    org.charge(len(payload))                   # the decoded bytes, rounded toward
                                               # danger, BEFORE b64decode (released by
                                               # render_svg's scope)
    import base64
    try:
        raw = base64.b64decode(payload, validate=False)
    except ValueError:                 # binascii.Error is a ValueError
        raise MalformedError("svg <image>: bad base64 payload") from None
    org.charge(len(raw))                       # cortisol: the compressed blob
    try:
        anim = dec(raw, homeostasis=org, want_format=want_format)
    finally:
        org.release(len(raw))
    if not anim.frames:
        return None
    return Canvas.from_frame(anim.frames[0], homeostasis=org)


def _handle_image(node, ctx, g, org, id_map):
    href = node.attrs.get("href") or node.attrs.get("xlink:href")
    if not href:
        return
    href = href.strip()
    if not href.startswith("data:"):
        return                                 # external refs are not fetched
    org.stress(1 + len(href) // 64)            # charge for the attribute
    img = _decode_data_uri(href, org, ctx.pixel_format)
    if img is None or img.width <= 0 or img.height <= 0:
        return
    x = _lx(ctx, node.attrs.get("x"), 0.0)
    y = _ly(ctx, node.attrs.get("y"), 0.0)
    w = _lx(ctx, node.attrs.get("width"), 0.0)
    h = _ly(ctx, node.attrs.get("height"), 0.0)
    if w <= 0 or h <= 0:
        return                                 # no explicit size -> nothing (MVP)
    local = _image_placement_matrix(img.width, img.height, x, y, w, h,
                                    node.attrs.get("preserveAspectRatio"))
    m = _mat_mul(ctx.ctm, local)               # source -> user space -> device
    g.draw_image(img, m, sampling="auto", edge="transparent", opacity=ctx.opacity)


# tag -> handler. Register <text>, <image>, gradient <defs> resolution, etc.
# here later; nothing above needs to change.
_ELEMENT_HANDLERS = {
    "g": _handle_group, "a": _handle_group, "svg": _handle_group,
    "use": _handle_use, "defs": _handle_defs,
    "text": _handle_text,
    "image": _handle_image,
    "rect": _handle_shape, "circle": _handle_shape, "ellipse": _handle_shape,
    "line": _handle_shape, "polyline": _handle_shape, "polygon": _handle_shape,
    "path": _handle_shape,
}
# elements deliberately skipped in the MVP (registered so they are silently
# ignored rather than mis-handled; give them real handlers to enable):
_SKIP_TAGS = frozenset((
    "tspan", "style", "title", "desc", "metadata",
    "clipPath", "mask", "filter", "linearGradient", "radialGradient",
    "pattern", "symbol", "marker", "switch",
))


def _url_ref(value):
    """Extract 'id' from url(#id) (SVG clip-path/mask/fill references)."""
    if not value:
        return None
    v = value.strip()
    if v.startswith("url(") and "#" in v:
        return v[v.index("#") + 1:].rstrip(") ").strip().strip("'\"")
    return None


def _clip_coverage(clip_node, ctx, W, H, fmt, org, id_map):
    """Render a <clipPath>'s children to an offscreen and take the ALPHA channel
    as gray8 coverage (userSpaceOnUse: the clipped element's CTM)."""
    off = Canvas(W, H, fmt, homeostasis=org)
    org.charge(len(off.data))                     # cortisol: clip offscreen
    try:
        og = Graphics(off, organism=org)
        cctx = ctx.child()
        for ch in clip_node.children:
            _render_node(ch, cctx, og, org, id_map)
        return Canvas(W, H, "gray8", bytes(off.data[3::4]), homeostasis=org)   # alpha -> coverage
    finally:
        org.release(len(off.data))


def _mask_coverage(mask_node, ctx, W, H, fmt, org, id_map):
    """Render a <mask>'s children and build gray8 coverage = luminance x alpha
    (the SVG default 'luminance' mask type)."""
    off = Canvas(W, H, fmt, homeostasis=org)
    org.charge(len(off.data))                     # cortisol: mask offscreen
    try:
        og = Graphics(off, organism=org)
        mctx = ctx.child()
        for ch in mask_node.children:
            _render_node(ch, mctx, og, org, id_map)
        data = off.data
        n = W * H
        org.stress(1 + n // 2)                    # per-pixel luminance pass
        out = bytearray(n)
        for i in range(n):
            o = i * 4
            a = data[o + 3]
            if a:
                lum = (19 * data[o] + 183 * data[o + 1] + 54 * data[o + 2]) >> 8
                out[i] = (lum * a) // 255          # bgra8: B,G,R at o,o+1,o+2
        return Canvas(W, H, "gray8", bytes(out), homeostasis=org)
    finally:
        org.release(len(off.data))


def _mul_gray8(m1, m2, org):
    """Per-pixel product of two gray8 coverage buffers (clip AND mask)."""
    d1, d2 = m1.data, m2.data
    n = min(len(d1), len(d2))
    org.stress(1 + n // 2)
    out = bytearray(n)
    for i in range(n):
        out[i] = (d1[i] * d2[i]) // 255
    return Canvas(m1.width, m1.height, "gray8", bytes(out), homeostasis=org)


def _render_clipped(node, ctx, g, org, id_map, handler, clip_ref, mask_ref):
    """Draw the element to an offscreen, then composite it through the clip and/or
    mask coverage. Same organism; every buffer is cortisol-charged."""
    cv = g.canvas
    W, H, fmt = cv.width, cv.height, cv.pixel_format
    off = Canvas(W, H, fmt, homeostasis=org)
    org.charge(len(off.data))                     # cortisol: element offscreen
    try:
        handler(node, ctx, Graphics(off, organism=org), org, id_map)
        cov = None
        if clip_ref:
            cn = id_map.get(clip_ref)
            if cn is not None and cn.tag == "clipPath":
                cov = _clip_coverage(cn, ctx, W, H, fmt, org, id_map)
        if mask_ref:
            mn = id_map.get(mask_ref)
            if mn is not None and mn.tag == "mask":
                mc = _mask_coverage(mn, ctx, W, H, fmt, org, id_map)
                cov = mc if cov is None else _mul_gray8(cov, mc, org)
        if cov is None:
            g.alpha_blit(off, 0, 0, 1.0)
        else:
            g.alpha_blit(off, 0, 0, 1.0, mask=cov)
    finally:
        org.release(len(off.data))


def _render_node(node, ctx, g, org, id_map):
    tag = node.tag
    if tag in _SKIP_TAGS:
        return
    handler = _ELEMENT_HANDLERS.get(tag)
    if handler is None:
        return
    with org.descend():                    # reference/structure depth -> exponent
        child_ctx = ctx.child()
        _apply_style(child_ctx, node, org)
        clip_ref = _url_ref(node.attrs.get("clip-path"))
        mask_ref = _url_ref(node.attrs.get("mask"))
        if (clip_ref or mask_ref) and hasattr(g, "canvas"):
            _render_clipped(node, child_ctx, g, org, id_map, handler,
                            clip_ref, mask_ref)
        else:
            handler(node, child_ctx, g, org, id_map)


def _collect_ids(node, id_map, org):
    """Index every id'd element for <use>. Charged + depth-gated like the walk."""
    with org.descend():
        nid = node.attrs.get("id")
        if nid and nid not in id_map:
            id_map[nid] = node
        for child in node.children:
            _collect_ids(child, id_map, org)


# ==========================================================================
# 8. Viewport + public entry point
# ==========================================================================
def _svg_viewport(root, *, org):
    """Return (pixel_width, pixel_height, root_ctm) from width/height/viewBox."""
    w = _parse_length(root.attrs.get("width"), 0.0, org=org)
    h = _parse_length(root.attrs.get("height"), 0.0, org=org)
    vb = _num_list(root.attrs.get("viewBox", ""), org=org)
    have_vb = len(vb) == 4 and vb[2] > 0 and vb[3] > 0
    if not (math.isfinite(w) and math.isfinite(h)) or (
            have_vb and not all(math.isfinite(v) for v in vb)):
        raise MalformedError("svg: canvas size is not a finite number")   # junk, not a limit
    if w > 0 and h > 0:
        W, H = int(math.ceil(w)), int(math.ceil(h))
        if have_vb:
            minx, miny, vbw, vbh = vb
            s = min(w / vbw, h / vbh)                     # uniform 'meet'
            tx = -minx * s + (w - vbw * s) / 2.0
            ty = -miny * s + (h - vbh * s) / 2.0
            ctm = (s, 0.0, 0.0, s, tx, ty)
        else:
            ctm = _IDENT
    elif have_vb:
        minx, miny, vbw, vbh = vb
        W, H = int(math.ceil(vbw)), int(math.ceil(vbh))
        ctm = (1.0, 0.0, 0.0, 1.0, -minx, -miny)
    else:
        raise MalformedError("svg: no width/height or viewBox to size the canvas")
    if W <= 0 or H <= 0:
        raise MalformedError("svg: canvas size out of range")
    return W, H, ctm


def _svg_markup_reserve(nchars, ntags, multiplier):
    """A LOGARITHMIC initial-serotonin estimate for markup.

    Grows only ~ln with document size / tag count, so honest heavy
    markup renders while a flood's death-point stays roughly constant regardless
    of how big the document is. ``multiplier`` is the honest
    lever. Numbers here are example FORM, tune per calibration."""
    # the DECLARED canvas size is enemy input -- it may only raise fear (it is
    # feared by declared_fear after parsing), never buy reserve. The drawing work gets
    # a fixed base term instead of a log of the declared area.
    draw = 1.0e7 * math.log(1.0 + math.e)
    markup = 4.0e6 * math.log(nchars + math.e) + 4.0e6 * math.log(ntags + math.e)
    return max(_SVG_RESERVE_FLOOR, int((draw + markup) * multiplier))


def render_svg(text, limits=None, multiplier=1.0, pixel_format="bgra8",
               supersample=1, antialias=True, aa_samples=4, aa_gamma=True,
               homeostasis=None, fit_max=SVG_FIT_MAX_DEFAULT):
    """Render an SVG document string onto a new Canvas and return it.

    The whole operation -- parse AND draw -- runs under ONE vegetative organism.
    That organism is the CALLER's ``homeostasis`` when given (so an
    SVG render joins a shared budget under TyphonHeavy); otherwise a fresh organism
    is born here, seeded by the markup reserve estimator: a logarithmic
    initial serotonin from the document's char count and opening-tag count ONLY, with
    ``multiplier`` (0..1000) as the honest lever for genuinely heavy markup. The
    declared canvas size never buys reserve -- it is feared in advance.
    Absurd markup, supersample or canvas die of the charge; nothing is
    refused by a wall or silently clamped.

    ``fit_max`` (default 2048, ON) is a CONVENIENCE, orthogonal to the vegetative
    protection: an agent almost never wants a 30000x30000 raster, so when the
    document's width or height exceeds ``fit_max`` it is rendered proportionally
    scaled down so that its larger side equals ``fit_max`` (the scale goes into the
    view matrix -- the big canvas is never built). ``fit_max=None`` (or 0) renders
    at the declared size. Either way the hormones guard what is actually built."""
    src = (text.decode("utf-8", "replace")
           if isinstance(text, (bytes, bytearray)) else text)
    if not isinstance(src, str):
        raise MalformedError("svg document must be text")
    ss = int(supersample) if supersample else 1
    if ss < 1:
        ss = 1                                 # no supersampling asked (not a limit)
    if homeostasis is not None:
        org = homeostasis                      # caller's organism -> shared budget
    else:
        if limits is None:
            mult = 0.0 if multiplier < 0 else (1000.0 if multiplier > 1000 else multiplier)
            sero = _svg_markup_reserve(len(src), src.count("<"), mult)
            limits = Limits(step_budget=sero)
        org = Homeostasis(limits)
    org.stress(1)
    org.strangeness(len(src), _SVG_MARKUP_POINT)    # absurd markup dies here
    org.strangeness(ss, _SVG_SS_POINT)              # absurd supersample factor
    with org.scope():          # net-zero: parse tree + offscreens are transient;
        # released on exit, the returned canvas is the caller/facade fact-state
        root = _parse_svg_document(src, org)
        if root is None or root.tag != "svg":
            raise MalformedError("svg: missing root <svg> element")
        W, H, ctm = _svg_viewport(root, org=org)
        # convenience (not protection): fit the larger side into fit_max, keeping
        # the aspect ratio; the scale enters the view matrix before any canvas exists
        if fit_max and max(W, H) > fit_max:
            k = float(fit_max) / float(max(W, H))
            W = max(1, int(round(W * k)))
            H = max(1, int(round(H * k)))
            ctm = _mat_mul((k, 0.0, 0.0, k, 0.0, 0.0), ctm)
        # fear the output canvas (incl. supersample) before it exists;
        # the Canvas then charges its bytes to cortisol before allocating.
        org.declared_fear(W * ss, H * ss, _SVG_CANVAS_POINT)
        if ss > 1:
            ctm = _mat_mul((float(ss), 0.0, 0.0, float(ss), 0.0, 0.0), ctm)
        canvas = Canvas(W * ss, H * ss, pixel_format, homeostasis=org)
        g = Graphics(canvas, organism=org, antialias=antialias,
                     aa_samples=aa_samples, aa_gamma=aa_gamma)     # SAME organism -> one budget

        id_map = _IdMap()
        _collect_ids(root, id_map, org)
        sheet = []
        _collect_styles(root, org, sheet)             # gather <style> rules once

        ctx = _SvgContext()
        ctx.org = org                                 # the task's organism rides the context
        ctx.ctm = ctm
        ctx.pixel_format = pixel_format               # for <image> decode want_format
        ctx.stylesheet = tuple(sheet)
        _vb = _num_list(root.attrs.get("viewBox", ""), org=org)
        if len(_vb) == 4 and _vb[2] > 0 and _vb[3] > 0:
            ctx.vw, ctx.vh = _vb[2], _vb[3]           # '%' resolves against the viewBox
        else:
            ctx.vw, ctx.vh = float(W), float(H)       # logical size (ss is device-only)
        _apply_style(ctx, root, org)           # <svg>'s own presentation attrs
        ctx.ctm = ctm                          # keep the viewport CTM (ignore transform on root)
        for child in root.children:
            _render_node(child, ctx, g, org, id_map)
        if ss > 1:
            from . import downscale          # lazy: package is fully loaded by call time
            small = downscale(canvas.to_frame(), W * H, max_width=W, max_height=H,
                              gamma="full", bleed="on", homeostasis=org)
            return Canvas.from_frame(small, homeostasis=org)
        return canvas
