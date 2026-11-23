# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""imgcodec public API.

The decoded-image currency is the model in _core: a decode always yields an
Animation (a still is a one-frame, eternal Animation); each Frame is a finished,
standalone picture. Transforms (convert/downscale/gamma_filter) are polymorphic
over Frame | Animation and carry per-frame timing/metadata through. The non-
throwing try_* twins return a DecodeResult (truthy iff ok). The raw codec/resize
engines stay tuple-based internally (proven, fast); this module is the single
tuple<->model adapter.
"""

import functools

from ._core import (
    armed, need_organism,
    ImageError, MalformedError, UnsupportedError, LimitExceededError, Burnout, DecodeError,
    CortisolOverflow,
    Limits, HostLimits, DecodeOptions, HOST_LIMIT_FIELDS, DECODE_OPTION_FIELDS,
    is_host_only, DEFAULT, UNLIMITED, pixel_formats, bytes_per_pixel,
    format_channels, format_bits, format_kind, format_order, has_alpha,
    _convert_raw,
    PlayDirection, FrameMeta, Frame, AnimMeta, Animation, DecodeResult,
    make_frame, build_animation, still_animation, Fraction, Homeostasis,
    charge_transform, output_bytes,
    _frame_from_raw, _split_details,
    frame_to_bitmap, frame_from_bitmap,
    add, subtract, difference, multiply, channel_sums, compare,
    ChannelSums, Comparison,
)
from . import _native
from ._native import NativeCoreError, set_backend, backend_info, NATIVE_ABI
from .host import set_host, get_host, HostMethods, WorkerLost
from . import _png
from . import _jpeg
from ._jpegenc import encode_jpeg, set_jpeg_lut
from . import _gif
from . import _apng
from . import _bmp
from . import _tga
from . import _qoi
from . import _pnm
from . import _pcx
from . import _ico
from . import _xbm
from . import _tiff
from . import _svgconv
from ._resize import (_downscale_raw, _gamma_filter_raw, choose_factor,
    _rot_flip_raw,
    _fill_channels_raw, _scrub_transparent_raw, _channel_stats_raw,
    _extract_channel_bytes, _insert_channel_bytes,
    _count_hidden_raw, _threshold_raw, _threshold_adaptive_raw,
    _apply_color_curve, _curve_from_points)
from ._draw import (
    fill, fill_rect, draw_line, fill_ellipse, blit, alpha_blit, blend_rect,
    draw_polyline, draw_rect, draw_ellipse, choose_ellipse_segments,
    flatten_path, parse_svg_path, draw_path, draw_arc, bounds, path_bounds, fill_polygon, fill_path,
    Brush, SolidBrush, GradientBrush, as_brush,
    linear_brush, radial_brush, conic_brush, corner_brush,
    LinearGradientBrush, RadialGradientBrush, ConicGradientBrush, CornerGradientBrush,
    Pen, as_pen,
)
from ._text import draw_text, draw_text_rect, measure_text, measure_wrapped, text_extents, Wobble
from ._fontreg import Font, FontNotFound
from ._fontdb import FontInfo, skipped_fonts, font_dirs, set_system_fonts, system_fonts_enabled
from . import _fontdb, _fontreg
from ._sfnt import FontError
from ._paint import Canvas, Graphics, pack_color, watermark, add_caption, tile_watermark
from ._paint import _resample_sprite, _resample_area
from ._svg import render_svg
from ._effects import Curve, Brightness, Contrast, Levels, Gamma
from ._analysis import ChannelStats, HiddenPixels, ContentBounds, Rect
from ._colorscope import COLOR_SCOPE_PRESETS, COLOR_SCOPE_LAYOUTS, ColorScopeResult, build_scope
from ._ascii import convolve, sobel, blur, binarize, to_ascii
from ._collage import collage, plan_collage, CollagePlan, CollageCell
from ._parallel import (ParallelConfig, set_parallel_config, get_parallel_config,
                        shutdown_pool, logical_cores, parallel_downscale, reset_shrink)

__all__ = [
    "ImageError", "MalformedError", "UnsupportedError",
    "LimitExceededError", "Burnout", "CortisolOverflow", "DecodeError",
    "Limits", "HostLimits", "DecodeOptions", "HOST_LIMIT_FIELDS",
    "DECODE_OPTION_FIELDS", "is_host_only", "DEFAULT", "UNLIMITED",
    "pixel_formats", "bytes_per_pixel",
    "PlayDirection", "FrameMeta", "Frame", "AnimMeta", "Animation",
    "DecodeResult", "make_frame", "build_animation", "still_animation", "Fraction",
    "sniff", "probe", "decode", "decode_png", "decode_bmp", "decode_dib",
    "decode_tga",
    "decode_tiff",
    "decode_qoi", "decode_pnm", "decode_pcx",
    "decode_ico", "decode_xbm", "decode_xpm",
    "emf_to_svg",
    "wmf_to_svg", "metafile_to_svg",
    "encode_png", "encode_gif", "encode_jpeg", "convert",
    "color_scope", "color_scope_png", "ColorScopeResult", "COLOR_SCOPE_PRESETS", "COLOR_SCOPE_LAYOUTS",
    "downscale", "resize", "choose_factor", "gamma_filter",
    "try_probe", "try_decode", "try_decode_png", "try_encode_png", "try_encode_gif",
    "try_convert", "try_downscale", "try_resize", "try_gamma_filter", "inspect",
    # drawing / watermarking
    "Canvas", "Graphics", "pack_color", "watermark", "add_caption", "tile_watermark",
    "render_svg",
    "convolve", "sobel", "blur", "binarize", "to_ascii", "collage", "plan_collage", "CollagePlan", "CollageCell",
    "fill", "fill_rect", "draw_line", "fill_ellipse", "blit", "alpha_blit", "blend_rect",
    "draw_polyline", "draw_rect", "draw_ellipse", "choose_ellipse_segments",
    "flatten_path", "parse_svg_path", "draw_path", "draw_arc", "bounds", "path_bounds", "fill_polygon", "fill_path",
    "Brush", "SolidBrush", "GradientBrush", "as_brush",
    "linear_brush", "radial_brush", "conic_brush", "corner_brush",
    "LinearGradientBrush", "RadialGradientBrush", "ConicGradientBrush", "CornerGradientBrush",
    "Pen", "as_pen",
    "draw_text", "draw_text_rect", "measure_text", "measure_wrapped", "text_extents", "Wobble",
    "Font", "FontError", "FontNotFound", "FontInfo", "system_fonts", "find_font",
    "resolve_font", "set_system_fonts", "system_fonts_enabled",
    # the host door and the native-core switch
    "set_host", "get_host", "HostMethods", "WorkerLost",
    "set_backend", "backend_info", "NativeCoreError", "NATIVE_ABI",
    # effects: tone / geometry / channel ops / threshold / analysis / clone
    "apply_curve", "brightness", "contrast", "levels",
    "rotate90", "flip_h", "flip_v", "upright",
    "fill_channels", "extract_channel", "insert_channel",
    "split_channels", "merge_channels", "force_opaque", "scrub_transparent",
    "channel_stats", "count_hidden_pixels", "content_bounds", "crop", "trim", "Rect", "threshold", "threshold_adaptive",
    "clone_frame", "clone_animation",
    # plain-tuple bitmap interchange
    "to_bitmap", "from_bitmap", "to_bitmaps", "from_bitmaps",
    "try_from_bitmap", "try_from_bitmaps",
    # per-element buffer arithmetic (render-diff tooling)
    "add", "subtract", "difference", "multiply", "channel_sums", "compare",
    "ChannelSums", "Comparison",
]


# --------------------------------------------------------------------------
# tuple <-> model adapter helpers
# --------------------------------------------------------------------------



def _probe_dict(data, limits, org):
    """Return (source_format, raw probe dict) via the decoder registry."""
    dec = _find_decoder(data, org)
    if dec is None:
        raise MalformedError("unrecognized image format")
    return dec.fmt, dec().probe_dict(data, limits, org)


def _net_zero(org, fn):
    """Wrap a per-frame fn(Frame)->Frame so the cortisol it charges is released on
    exit -- on the success path, on an early return, and on any exception. The
    returned frame's bytes persist; only the organism's live-memory
    accounting returns to baseline (a stateless op hands its output
    to the caller and must not leave the shared organism's ceiling permanently
    raised). This is the ONE structural place that makes every mapped transform
    net-zero, instead of a scattered try/finally per op."""
    def wrapped(fr):
        with org.scope():
            return fn(fr)
    return wrapped


def _map_frames(image, fn):
    """Apply fn(Frame)->Frame across a Frame or every frame of an Animation,
    preserving playback metadata. Returns the same container kind."""
    if isinstance(image, Animation):
        new_frames = tuple(fn(fr) for fr in image.frames)
        m = image.meta
        return build_animation(new_frames, direction=m.direction,
                               loop_count=m.loop_count, source_format=m.source_format,
                               format_details=m.format_details)
    if isinstance(image, Frame):
        return fn(image)
    raise TypeError("expected a Frame or Animation")


def _without_orientation(details):
    """format_details minus the EXIF orientation mark: after a lossless turn or
    mirror the mark no longer describes these pixels, and a reader that trusted
    it would turn the picture a second time."""
    if "exif_orientation" not in details:
        return details
    d = dict(details)
    del d["exif_orientation"]
    return d


def _reframe(fr, w, h, pf, buf):
    """New Frame with new pixels/size but the source frame's timing/metadata."""
    return make_frame(w, h, pf, buf, duration_ms=fr.duration_ms,
                      pixel_aspect=fr.pixel_aspect, dpi_x=fr.dpi_x, dpi_y=fr.dpi_y,
                      format_details=fr.format_details)


# --------------------------------------------------------------------------
# sniff / probe / decode (throwing)
# --------------------------------------------------------------------------

# Decoder registry: dispatch order matters -- ApngDecoder must precede PngDecoder
# so an animated PNG is claimed as animated and a still PNG falls through.
_DECODERS = (_apng.ApngDecoder, _png.PngDecoder, _jpeg.JpegDecoder,
             _gif.GifDecoder, _tiff.TiffDecoder, _qoi.QoiDecoder,
             _pnm.PnmDecoder, _ico.IcoDecoder, _bmp.BmpDecoder,
             _pcx.PcxDecoder, _bmp.DibDecoder, _tga.TgaDecoder,
             _xbm.XbmDecoder, _xbm.XpmDecoder)


def _find_decoder(data, org):
    """First registered decoder whose signature matches, or None. A sniffer that
    refuses the bytes as junk (MalformedError & co.) just skips its format; a
    VEGETATIVE panic is never swallowed (a bomb must not be masked as "format
    not recognised"), and any other exception is a bug that surfaces."""
    for dec in _DECODERS:
        try:
            if dec.sniff_with(data, org):
                return dec
        except LimitExceededError:
            raise
        except ImageError:
            continue
    return None


def sniff(data, homeostasis=None):
    """Format by signature via the decoder registry: 'png'|'jpeg'|'gif'|'bmp'|'dib'
    | None. Never raises on junk; a vegetative panic propagates. Not O(1):
    telling PNG from APNG walks the chunks, so it is armed like any op."""
    homeostasis = armed(homeostasis)   # never a free public op
    homeostasis.stress(1)
    dec = _find_decoder(data, homeostasis)
    return dec.fmt if dec is not None else None


def _imageerror_backstop(fn):
    """Top-level safety net: the throwing entry points must only ever
    raise inside the ImageError hierarchy. ImageError passes through untouched;
    anything else is wrapped as DecodeError so no raw IndexError/struct.error/etc.
    can escape the public boundary."""
    @functools.wraps(fn)          # sets __wrapped__ so inspect.signature sees the real
    def wrapper(*args, **kwargs):  # signature THROUGH the wrapper (a facade threading the
        try:                       # shared organism must be able to read the param name)
            return fn(*args, **kwargs)
        except ImageError:
            raise
        except Exception as e:
            raise DecodeError(f"unexpected {type(e).__name__}: {e}") from e
    return wrapper


@_imageerror_backstop
def probe(data, limits=DEFAULT, homeostasis=None):
    """Header-only metadata as an AnimMeta (one FrameMeta for PNG/JPEG stills).
    The full format-specific probe dict is preserved in format_details, so the
    whole layout and per-frame sizes are visible before a full decode."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
        # self-arm at the probe layer: floor-1 + fear the DECLARED input size
        # (believe the worst the file claims). The SAME organism is threaded
        # into every per-format prober (one organism per task, no second birth).
    homeostasis.stress(1)
    homeostasis.stress(1 + len(data) // 4096)
    if sniff(data, homeostasis) == "gif":
        return _gif.probe_gif(data, limits, homeostasis)
    if sniff(data, homeostasis) == "png" and _apng.is_animated_png(data, homeostasis):
        return _apng.probe_apng(data, limits, homeostasis)
    src, pd = _probe_dict(data, limits, homeostasis)
    container, frame = _split_details(pd)
    fm = FrameMeta(pd["width"], pd["height"], pd["native_format"],
                   duration_ms=-1, format_details=frame)
    return AnimMeta(1, PlayDirection.FORWARD, 0, -1, (fm,), src, container)


@_imageerror_backstop
def decode(data, limits=DEFAULT, want_format=None, scale=1, gamma="off", homeostasis=None,
           auto_orient=False):
    """Decode to an Animation (a PNG/JPEG still is a one-frame, eternal Animation).

    scale (1|2|4|8) and gamma ("off"|"full") select a reduced-resolution JPEG
    decode; they apply to JPEG only (PNG requires scale=1, gamma="off").

    auto_orient=True stands the picture upright by its EXIF orientation, exactly
    as upright() does (default False: the pixels as stored).

    homeostasis: pass a shared organism to spend ONE collective vegetative budget
    across several decode calls (e.g. decoding many images in a batch); if None,
    a fresh one is derived from limits."""
    org = homeostasis if homeostasis is not None else Homeostasis(limits)
    dec = _find_decoder(data, org)      # routing rides the task's organism
    if dec is None:
        raise MalformedError("unrecognized image format")
    # net-zero: the decode process charges its output buffer + scratch
    # into the (possibly shared) organism; release it all on exit so the decoded
    # image's bytes are handed to the caller without leaving the shared organism's
    # cortisol permanently raised. Covers the error path too.
    with org.scope():
        anim = dec().decode(data, limits, want_format, org, scale, gamma)
        if auto_orient:
            anim = upright(anim, homeostasis=org)
        return anim


@_imageerror_backstop
def decode_png(data, limits=DEFAULT, want_format=None, homeostasis=None):
    """Decode a PNG to an Animation (single eternal frame)."""
    homeo = homeostasis if homeostasis is not None else Homeostasis(limits)
    with homeo.scope():          # net-zero: scratch+output charged here, released on exit;
        w, h, pf, buf = _png._decode_png_raw(data, limits, want_format, homeo)
        pd = _png.probe_png(data, limits, homeo)
        if homeo.repaired:
            pd = dict(pd)
            pd["repaired"] = True
            pd["repair_notes"] = tuple(homeo.repair_notes)
        frame = _frame_from_raw(w, h, pf, buf, pd)
        container, _ = _split_details(pd)
        return still_animation(frame, source_format="png", format_details=container)


@_imageerror_backstop
def decode_bmp(data, limits=DEFAULT, want_format=None, homeostasis=None):
    """Decode a BMP (with the 'BM' file header) to a still Animation."""
    homeo = homeostasis if homeostasis is not None else Homeostasis(limits)
    with homeo.scope():          # net-zero
        w, h, pf, buf = _bmp._decode_bmp_raw(data, limits, want_format, homeo)
        pd = _bmp.probe_bmp(data, limits, homeo)
        frame = _frame_from_raw(w, h, pf, buf, pd)
        container, _ = _split_details(pd)
        return still_animation(frame, source_format="bmp", format_details=container)


@_imageerror_backstop
def decode_dib(data, limits=DEFAULT, want_format=None, homeostasis=None):
    """Decode a packed DIB (a BMP body with NO 14-byte file header, as found on
    the clipboard or embedded in documents) to a still Animation."""
    homeo = homeostasis if homeostasis is not None else Homeostasis(limits)
    with homeo.scope():          # net-zero
        w, h, pf, buf = _bmp._decode_bmp_raw(data, limits, want_format, homeo)
        pd = _bmp.probe_bmp(data, limits, homeo)
        frame = _frame_from_raw(w, h, pf, buf, pd)
        container, _ = _split_details(pd)
        return still_animation(frame, source_format="dib", format_details=container)


@_imageerror_backstop
def decode_tga(data, limits=DEFAULT, want_format=None, homeostasis=None):
    """Decode a TGA (Truevision Targa) to a still Animation."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return _decode_still(_tga.TgaDecoder(), "tga", data, limits, want_format, homeostasis)


@_imageerror_backstop
def decode_tiff(data, limits=DEFAULT, want_format=None, homeostasis=None):
    """Decode a baseline TIFF (first image) to a still Animation."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return _decode_still(_tiff.TiffDecoder(), "tiff", data, limits, want_format, homeostasis)


def _decode_still(dec, source_format, data, limits, want_format, homeostasis):
    homeo = homeostasis if homeostasis is not None else Homeostasis(limits)
    with homeo.scope():          # net-zero: scratch+output released on exit (all the
        w, h, pf, buf = dec.decode_raw(data, limits, want_format, homeo)  # shared-helper
        pd = dec.probe(data, limits, homeo)                                # decoders at once
        frame = _frame_from_raw(w, h, pf, buf, pd)
        container, _ = _split_details(pd)
        return still_animation(frame, source_format=source_format, format_details=container)


@_imageerror_backstop
def decode_qoi(data, limits=DEFAULT, want_format=None, homeostasis=None):
    """Decode a QOI image to a still Animation."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return _decode_still(_qoi.QoiDecoder(), "qoi", data, limits, want_format, homeostasis)


@_imageerror_backstop
def decode_pnm(data, limits=DEFAULT, want_format=None, homeostasis=None):
    """Decode a Netpbm (PBM/PGM/PPM) image to a still Animation."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return _decode_still(_pnm.PnmDecoder(), "pnm", data, limits, want_format, homeostasis)


@_imageerror_backstop
def decode_pcx(data, limits=DEFAULT, want_format=None, homeostasis=None):
    """Decode a PCX image to a still Animation."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return _decode_still(_pcx.PcxDecoder(), "pcx", data, limits, want_format, homeostasis)


@_imageerror_backstop
def decode_ico(data, limits=DEFAULT, want_format=None, homeostasis=None):
    """Decode an ICO/CUR (largest image) to a still Animation."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return _decode_still(_ico.IcoDecoder(), "ico", data, limits, want_format, homeostasis)


@_imageerror_backstop
def decode_xbm(data, limits=DEFAULT, want_format=None, homeostasis=None):
    """Decode an X BitMap (XBM) to a still Animation."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return _decode_still(_xbm.XbmDecoder(), "xbm", data, limits, want_format, homeostasis)


@_imageerror_backstop
def decode_xpm(data, limits=DEFAULT, want_format=None, homeostasis=None):
    """Decode an X PixMap (XPM) to a still Animation."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return _decode_still(_xbm.XpmDecoder(), "xpm", data, limits, want_format, homeostasis)


@_imageerror_backstop
def emf_to_svg(data, limits=DEFAULT, homeostasis=None):
    """Convert an EMF (Enhanced Metafile) to an SVG document string.

    This is a converter, not a raster decoder: it returns SVG text. Feed the
    result to the SVG engine if you want pixels. Baseline record coverage
    (lines, polygons, rectangles, ellipses, pen/brush); unknown records are
    skipped. The whole parse is armed by the vegetative organism."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    conv = _svgconv.EmfToSvg(limits, homeostasis)
    return conv.convert(data)


@_imageerror_backstop
def wmf_to_svg(data, limits=DEFAULT, homeostasis=None):
    """Convert a WMF (Windows Metafile) to an SVG document string. Handles the
    placeable header, window mapping, pen/brush objects, lines/polygons/rectangles/
    ellipses and basic text; unknown records are skipped. Armed by the organism."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    conv = _svgconv.WmfToSvg(limits, homeostasis)
    return conv.convert(data)


@_imageerror_backstop
def metafile_to_svg(data, limits=DEFAULT, homeostasis=None):
    """Convert an EMF or WMF metafile to SVG, choosing by signature."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    homeostasis.stress(1)                       # being asked costs, pre-sniff
    if _svgconv.EmfToSvg.sniff(data):
        return _svgconv.EmfToSvg(limits, homeostasis).convert(data)
    if _svgconv.WmfToSvg.sniff(data):
        return _svgconv.WmfToSvg(limits, homeostasis).convert(data)
    raise MalformedError("not an EMF or WMF metafile")


def encode_png(image, limits=DEFAULT, level=6, homeostasis=None):
    """Encode to PNG bytes. A Frame or single-frame Animation -> still PNG; a
    multi-frame Animation -> animated PNG (APNG). Per-frame delays come from each
    frame's duration_ms; the loop count comes from the animation's loop_count."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    if isinstance(image, Animation):
        if image.meta.frame_count == 1:
            return _png.PngEncoder().encode(image.frames[0], limits, level,
                                              homeostasis=homeostasis)
        return _apng.ApngEncoder().encode(image, limits, level, homeostasis=homeostasis)
    elif isinstance(image, Frame):
        return _png.PngEncoder().encode(image, limits, level, homeostasis=homeostasis)
    raise TypeError("encode_png expects a Frame or Animation")


def encode_gif(image, limits=DEFAULT, dither=False, matte=None, palette="global",
               homeostasis=None):
    """Encode to GIF bytes. A Frame or single-frame Animation -> still GIF89a; a
    multi-frame Animation -> animated GIF. Per-frame delays come from each frame's
    duration_ms (GIF stores centiseconds; browsers stretch delays under 20 ms to
    100 ms), the loop count from the animation's loop_count (0 = forever).

    GIF holds at most 256 colours: an image with <= 256 colours is stored EXACTLY;
    more are reduced by a deterministic median cut (``dither=True`` adds
    Floyd-Steinberg error diffusion -- off by default, it softens hard edges of
    charts and diagrams). ``palette="global"`` (default) shares one palette across
    the animation (no flicker, smaller); ``"local"`` gives each frame its own.
    Transparency is 1-bit: alpha < 128 becomes transparent, unless ``matte=(r,g,b)``
    flattens translucency onto that colour. Frames must share width and height;
    sides are limited to 65535 by the format."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    if isinstance(image, (Frame, Animation)):
        return _gif.GifEncoder().encode(image, limits, dither, matte, palette,
                                        homeostasis=homeostasis)
    raise TypeError("encode_gif expects a Frame or Animation")


# Encoder registry, keyed on the target format (APNG is PNG's animated variant,
# selected inside encode_png by frame count). Grows with future encoders.
_ENCODERS = {"png": _png.PngEncoder, "gif": _gif.GifEncoder}


@_imageerror_backstop
def convert(image, target_format, limits=DEFAULT, homeostasis=None):
    """Convert pixel format of a Frame or every frame of an Animation."""
    org = homeostasis if homeostasis is not None else Homeostasis(limits)
    def one(fr):
        charge_transform(org, fr.width, fr.height, target_format)  # cortisol on output fmt
        w, h, pf, d = _convert_raw((fr.width, fr.height, fr.pixel_format, fr.data),
                                   target_format, org=org)
        return _reframe(fr, w, h, pf, d)
    return _map_frames(image, _net_zero(org, one))


@_imageerror_backstop
def color_scope(image, preset="card-rgb", *, frame=0, rect=None, sampling="fast",
                scales=True, captions=True, width=None, height=None, tone_layout=None,
                channel_layout=None, histogram_layout=None, language="en",
                limits=DEFAULT, homeostasis=None):
    """Measure an 8-bit view of one raster frame and render a color scope card or plot.

    See COLOR_SCOPE_PRESETS for the available instruments and COLOR_SCOPE_LAYOUTS
    for optional overrides. Rect is (x, y, width, height) or "WxH+X+Y".
    The fast mode samples only regions over 500,000 positions. Alpha zero is
    excluded after conversion; other RGB codes are used as stored. The result
    contains a BGR8 Frame, structured readings and their localized text.
    """
    return build_scope(image, preset, frame=frame, rect=rect, sampling=sampling,
                       scales=scales, captions=captions, width=width, height=height,
                       tone_layout=tone_layout, channel_layout=channel_layout,
                       histogram_layout=histogram_layout, language=language,
                       org=armed(homeostasis, limits), convert=convert)


@_imageerror_backstop
def color_scope_png(image, preset="card-rgb", *, max_frames=None, limits=DEFAULT,
                    homeostasis=None, **options):
    """Return (PNG bytes, text) for a raster file's bytes, Frame or Animation.

    Decode the stored raster without EXIF rotation. The codec and the scope
    share one organism. max_frames optionally enforces the caller's door quota.
    """
    org = armed(homeostasis, limits)
    org.stress()
    with org.scope():
        if isinstance(image, bytes):
            org.charge(len(image))
            image = decode(image, limits=limits, auto_orient=False, homeostasis=org)
        frames = image.frames if isinstance(image, Animation) else (image,)
        if max_frames is not None and len(frames) > max_frames:
            raise LimitExceededError(f"at most {max_frames} input frames")
        org.stress(1 + len(frames) // 8)
        org.charge(sum(len(frame.data) + 512 for frame in frames))
        result = color_scope(image, preset, homeostasis=org, **options)
        org.charge(len(result.frame.data) + 8192)
        return encode_png(result.frame, homeostasis=org), result.text


def downscale(image, max_pixels, max_width=None, max_height=None, *,
              gamma, bleed, alpha_floor=1, limits=DEFAULT, parallel=None, homeostasis=None):
    """Integer box-downscale a Frame or every frame of an Animation to fit the
    given limits. gamma and bleed are required keyword-only (see _resize)."""
    org = homeostasis if homeostasis is not None else Homeostasis(limits)
    def one(fr):
        w0, h0, pf0 = fr.width, fr.height, fr.pixel_format
        # serotonin: a box-downscale READS every channel of the whole input, so the
        # charge is format-aware (wide formats cost more) -- but a channel-pixel is
        # << 1. Death point: a heavy-honest input is a 200-Mpx
        # photo, x10 = 2e9 px must fit the default budget, so the sweep is charged
        # coarsely, up front. Absurd inputs are stopped by cortisol for the
        # output buffer, charged before allocation.
        org.stress(1 + (w0 * h0 * format_channels(pf0)) // 64)
        # cortisol: peak = input (still live) + output; charge the OUTPUT buffer
        # (smaller than the input) before it is allocated.
        n = choose_factor(w0, h0, max_pixels, max_width, max_height)
        ow, oh = (w0 // n or 1), (h0 // n or 1)
        org.charge(output_bytes(ow, oh, pf0))
        if n == 1:
            return _reframe(fr, w0, h0, pf0, bytearray(fr.data))
        nc = _native.native_core()
        if (nc is not None and gamma == "off" and bleed == "on"
                and format_bits(pf0) == 8 and format_kind(pf0) != "float"):
            # native straight box mean (proven byte-identical); bpp == channels at 8 bit
            out = _native.nat_downscale(nc, fr.data, w0, h0, format_channels(pf0), n, ow, oh, org)
            return _reframe(fr, ow, oh, pf0, out)
        out = parallel_downscale((w0, h0, pf0, fr.data), n, gamma, bleed, alpha_floor,
                                 org, parallel)
        return _reframe(fr, ow, oh, pf0, out)
    return _map_frames(image, _net_zero(org, one))


_RESIZE_METHODS = ("nearest", "bilinear", "area")


def resize(image, width, height, method="bilinear", limits=DEFAULT, homeostasis=None):
    """Resize a Frame (or every frame of an Animation) to exactly width x height.

    ``method`` maps onto OpenCV's interpolation flags:
      "nearest"  -- INTER_NEAREST: whole source pixels, no new colours;
      "bilinear" -- INTER_LINEAR: 2x2 interpolation at pixel centres;
      "area"     -- INTER_AREA: each output pixel is the mean of the source area it
                    covers, with fractional weights -- ANY scale, not only integer
                    factors (downscale() is the fast integer-factor box).
    Edges clamp (no fading into transparency), there is no size-dependent automatic
    switch, and every pixel format is resampled on its real samples (16-bit and
    float included). Alpha formats interpolate in premultiplied alpha. The aspect
    ratio is the caller's business: width and height are taken as given."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    org = homeostasis
    if method not in _RESIZE_METHODS:
        raise ValueError("resize: method must be one of %s" % ", ".join(_RESIZE_METHODS))
    org.fear_sides(width, height)              # caller's sides before any product
    if not isinstance(width, int) or not isinstance(height, int) or width < 1 or height < 1:
        raise ValueError("resize: width and height must be positive ints")

    def one(fr):
        w0, h0, pf0 = fr.width, fr.height, fr.pixel_format
        nch = format_channels(pf0)
        if method == "area":                   # reads the whole input + writes the output
            org.stress(1 + ((w0 * h0 + width * height) * nch) // 16)
        else:                                  # per output pixel: 1 or 4 texels
            org.stress(1 + (width * height * nch) // 16)
        org.charge(output_bytes(width, height, pf0))   # the result, before it exists
        if (width, height) == (w0, h0):
            return _reframe(fr, w0, h0, pf0, bytearray(fr.data))
        if method == "area":
            out = _resample_area(fr, pf0, width, height, org)
        else:
            inv = (w0 / width, 0.0, 0.0, h0 / height, 0.0, 0.0)
            out = _resample_sprite(org, fr, 0, 0, w0, h0, inv, pf0, method, "clamp",
                                          0, 0, width, height, True)
        return _reframe(fr, width, height, pf0, out)
    return _map_frames(image, _net_zero(org, one))


def try_resize(image, width, height, method="bilinear", limits=DEFAULT, homeostasis=None):
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return _guard(resize, image, width, height, method, limits, homeostasis=homeostasis)


def gamma_filter(image, g, limits=DEFAULT, parallel=None, homeostasis=None):
    """Apply a per-channel gamma curve to a Frame or every frame of an Animation."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return _effect(image, Gamma(g)._apply_raw, limits=limits, org=homeostasis, parallel=parallel)


# ---- effects: curves, tone, rotate/flip, channel ops, threshold ----------

def _maxval(fmt):
    return 1.0 if format_kind(fmt) == "float" else (255 if format_bits(fmt) == 8 else 65535)


def _resolve_chanval(fmt, v):
    if v is None:
        return None
    if isinstance(v, str):
        s = v.lower()
        if s == "max":
            return _maxval(fmt)
        if s == "min":
            return 0.0 if format_kind(fmt) == "float" else 0
        raise ValueError("channel value must be a number or 'max'/'min'")
    return v


def _effect(image, raw, *args, limits=DEFAULT, org=None, px_divisor=4096, parallel=None,
            geometry=False):
    """Map a pure (w,h,fmt,data) transform over frames, WITH the shared
    vegetative charge at the common point: one organism threaded
    through all frames of the task; each frame charges serotonin
    (coarse sweep) + cortisol (output buffer) up front via
    charge_transform. Per-op cost tuned by px_divisor. `parallel` is an optional
    per-call ParallelConfig override (used by the raw ops that parallelize).
    geometry=True (a turn / mirror) drops the EXIF orientation mark."""
    org = org if org is not None else Homeostasis(limits)
    def one(fr):
        charge_transform(org, fr.width, fr.height, fr.pixel_format, px_divisor)
        w, h, pf, d = raw((fr.width, fr.height, fr.pixel_format, fr.data), *args,
                          org=org, parallel=parallel)
        if geometry:
            return make_frame(w, h, pf, d, duration_ms=fr.duration_ms,
                              pixel_aspect=fr.pixel_aspect, dpi_x=fr.dpi_x, dpi_y=fr.dpi_y,
                              format_details=_without_orientation(fr.format_details))
        return _reframe(fr, w, h, pf, d)
    return _map_frames(image, _net_zero(org, one))


def apply_curve(image, points, limits=DEFAULT, parallel=None, homeostasis=None):
    """Map colour channels through a curve given as (x,y) points in [0,1]
    (alpha untouched). Frame or Animation in/out."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return _effect(image, Curve(points)._apply_raw, limits=limits, org=homeostasis, parallel=parallel)


def apply_curves(image, b=None, g=None, r=None, a=None, limits=DEFAULT, homeostasis=None):
    """Per-channel colour curves. Each of b/g/r/a is a list of (x,y) points in
    [0,1], or None to leave that channel untouched (alpha defaults to identity /
    pass-through). Points are sorted by x internally. The engine detects when all
    colour channels carry one identical curve and takes the fast whole-buffer
    translate path; different per-channel curves fall back to per-channel strides.
    On gray formats a colour curve maps onto the single luma channel."""
    roles = (("b", b), ("g", g), ("r", r), ("a", a))
    org = homeostasis if homeostasis is not None else Homeostasis(limits)
    def one(fr):
        fmt = fr.pixel_format
        order = format_order(fmt)
        # channel letters, not a string: "r" in "gray" would be a substring hit and
        # send a red curve to sample 1 and an alpha curve to sample 2
        letters = ("gray",) if order == "gray" else tuple(order)
        curves = {}
        given = [(role, pts) for role, pts in roles if pts is not None]
        if letters == ("gray",):
            colour = [pts for role, pts in given if role != "a"]
            if len(given) != len(colour):
                raise UnsupportedError("apply_curves: format %s has no 'a' channel" % fmt)
            if len(colour) > 1:
                raise UnsupportedError(
                    "apply_curves: %s has ONE channel -- give one colour curve "
                    "(b, g or r), not %d" % (fmt, len(colour)))
            if colour:
                curves[0] = _curve_from_points(colour[0])   # gray: colour curve -> luma
        for role, pts in given:
            if letters == ("gray",):
                break
            if role in letters:
                curves[letters.index(role)] = _curve_from_points(pts)
            else:
                raise UnsupportedError(
                    "apply_curves: format %s has no %r channel" % (fmt, role))
        if not curves:
            org.stress(1)                               # a no-op still costs 1
            return fr
        charge_transform(org, fr.width, fr.height, fmt)
        w, h, pf, d = _apply_color_curve((fr.width, fr.height, fmt, fr.data), curves, org)
        return _reframe(fr, w, h, pf, d)
    return _map_frames(image, _net_zero(org, one))


def brightness(image, amount, limits=DEFAULT, parallel=None, homeostasis=None):
    """Shift colour channels by amount (normalised; +0.1 ~= +10%). Alpha kept."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return _effect(image, Brightness(amount)._apply_raw, limits=limits, org=homeostasis, parallel=parallel)


def contrast(image, amount, limits=DEFAULT, parallel=None, homeostasis=None):
    """Contrast via a monotonic S-curve about mid-grey. amount in (-1,1):
    positive steepens (more contrast), negative flattens. Alpha kept."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return _effect(image, Contrast(amount)._apply_raw, limits=limits, org=homeostasis, parallel=parallel)


def levels(image, in_black=0.0, in_white=1.0, out_black=0.0, out_white=1.0, gamma=1.0,
           limits=DEFAULT, parallel=None, homeostasis=None):
    """Photoshop-style levels in normalised [0,1] space (alpha untouched)."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return _effect(image, Levels(in_black, in_white, out_black, out_white, gamma)._apply_raw,
                   limits=limits, org=homeostasis, parallel=parallel)


def rotate90(image, times=1, limits=DEFAULT, homeostasis=None):
    """Rotate by times*90 degrees clockwise, lossless. 90/270 swap width/height
    and invert pixel aspect / dpi axes. The EXIF orientation mark is dropped from
    the result (it no longer describes the turned pixels); times=0 keeps it."""
    t = int(times) % 4
    org = homeostasis if homeostasis is not None else Homeostasis(limits)
    if t == 0:
        def one0(fr):
            org.stress(1)                          # a no-op still costs 1
            return fr
        return _map_frames(image, _net_zero(org, one0))
    mode = {1: "90", 2: "180", 3: "270"}[t]

    def one(fr):
        charge_transform(org, fr.width, fr.height, fr.pixel_format)
        w, h, pf, d = _rot_flip_raw((fr.width, fr.height, fr.pixel_format, fr.data), mode, org=org)
        pa = fr.pixel_aspect
        dx, dy = fr.dpi_x, fr.dpi_y
        if t in (1, 3):
            pa = Fraction(pa.denominator, pa.numerator) if pa.numerator else pa
            dx, dy = dy, dx
        return make_frame(w, h, pf, d, duration_ms=fr.duration_ms, pixel_aspect=pa,
                          dpi_x=dx, dpi_y=dy,
                          format_details=_without_orientation(fr.format_details))
    return _map_frames(image, _net_zero(org, one))


def flip_h(image, limits=DEFAULT, homeostasis=None):
    """Mirror left<->right (lossless, any format). Drops the EXIF orientation mark."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return _effect(image, _rot_flip_raw, "fliph", limits=limits, org=homeostasis,
                   geometry=True)


def flip_v(image, limits=DEFAULT, homeostasis=None):
    """Mirror top<->bottom (lossless, any format). Drops the EXIF orientation mark."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return _effect(image, _rot_flip_raw, "flipv", limits=limits, org=homeostasis,
                   geometry=True)


# EXIF orientation (tag 0x0112) -> the lossless steps that stand the picture
# upright, in order; the same table as Pillow's ImageOps.exif_transpose.
_UPRIGHT_STEPS = {
    1: (),
    2: ("fliph",),                 # mirrored
    3: ("180",),
    4: ("flipv",),                 # mirrored upside down
    5: ("fliph", "270"),           # transpose: mirror, then 270 clockwise
    6: ("90",),                    # held turned: 90 clockwise
    7: ("fliph", "90"),            # transverse: mirror, then 90 clockwise
    8: ("270",),
}


def upright(image, orientation=None, limits=DEFAULT, homeostasis=None):
    """Stand a photo upright by its EXIF orientation (1..8), lossless. With
    orientation=None each frame's own mark is used (format_details
    'exif_orientation', read from JPEG); a frame without one is left as it is.
    The result's mark is 1, so a second upright() changes nothing. 5..8 swap
    width/height (and pixel aspect / dpi axes). An orientation outside 1..8 is
    a ValueError."""
    if orientation is not None:
        if isinstance(orientation, bool) or not isinstance(orientation, int):
            raise TypeError("upright: orientation must be an int 1..8 or None")
        if orientation not in _UPRIGHT_STEPS:
            raise ValueError("upright: orientation must be 1..8")
    org = armed(homeostasis, limits)   # never a free public op

    def one(fr):
        org.stress(1)                          # a no-op still costs 1
        o = orientation
        if o is None:
            o = fr.format_details.get("exif_orientation")
            if o not in _UPRIGHT_STEPS:
                o = 1
        steps = _UPRIGHT_STEPS[o]
        details = fr.format_details
        if "exif_orientation" in details:
            details = dict(details)
            details["exif_orientation"] = 1    # the picture now stands as marked
        if not steps:
            return make_frame(fr.width, fr.height, fr.pixel_format, fr.data,
                              duration_ms=fr.duration_ms, pixel_aspect=fr.pixel_aspect,
                              dpi_x=fr.dpi_x, dpi_y=fr.dpi_y, format_details=details)
        img = (fr.width, fr.height, fr.pixel_format, fr.data)
        for mode in steps:
            charge_transform(org, img[0], img[1], img[2])
            img = _rot_flip_raw(img, mode, org=org)
        pa, dx, dy = fr.pixel_aspect, fr.dpi_x, fr.dpi_y
        if o >= 5:                             # a quarter turn swaps the axes
            pa = Fraction(pa.denominator, pa.numerator) if pa.numerator else pa
            dx, dy = dy, dx
        w, h, pf, d = img
        return make_frame(w, h, pf, d, duration_ms=fr.duration_ms, pixel_aspect=pa,
                          dpi_x=dx, dpi_y=dy, format_details=details)
    return _map_frames(image, _net_zero(org, one))


def fill_channels(image, b=None, g=None, r=None, a=None, limits=DEFAULT, homeostasis=None):
    """Fill only the named channels; the rest are left as-is. Values are numbers
    or 'max'/'min' (resolved per format). Asking for a channel the format lacks
    raises. Returns a new Frame/Animation (original frozen)."""
    org = homeostasis if homeostasis is not None else Homeostasis(limits)
    def one(fr):
        fmt = fr.pixel_format
        ch = format_channels(fmt)
        if a is not None and ch < 4:
            raise UnsupportedError("fill_channels: format has no alpha channel")
        if r is not None and ch < 3:
            raise UnsupportedError("fill_channels: format has no red channel")
        if g is not None and ch < 2:
            raise UnsupportedError("fill_channels: format has no green channel")
        charge_transform(org, fr.width, fr.height, fmt)
        req = [b, g, r, a]
        vals = [_resolve_chanval(fmt, req[i]) for i in range(ch)]
        w, h, pf, d = _fill_channels_raw((fr.width, fr.height, fmt, fr.data), vals, org=org)
        return _reframe(fr, w, h, pf, d)
    return _map_frames(image, _net_zero(org, one))


def force_opaque(image, limits=DEFAULT, homeostasis=None):
    """Set alpha to its maximum everywhere -- reveals colour smuggled under
    alpha=0. No-op for formats without alpha."""
    org = homeostasis if homeostasis is not None else Homeostasis(limits)
    def one(fr):
        if not has_alpha(fr.pixel_format):
            org.stress(1)                          # a no-op still costs 1
            return fr
        charge_transform(org, fr.width, fr.height, fr.pixel_format)
        vals = [None, None, None, _maxval(fr.pixel_format)]
        w, h, pf, d = _fill_channels_raw((fr.width, fr.height, fr.pixel_format, fr.data), vals, org=org)
        return _reframe(fr, w, h, pf, d)
    return _map_frames(image, _net_zero(org, one))


def scrub_transparent(image, limits=DEFAULT, homeostasis=None):
    """Zero the colour of fully-transparent (alpha==0) pixels -- destroys data
    hidden there while keeping the visible image and the alpha. No-op without
    alpha."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return _effect(image, _scrub_transparent_raw, limits=limits, org=homeostasis)


_CHANNEL_INDEX = {"b": 0, "blue": 0, "g": 1, "green": 1,
                  "r": 2, "red": 2, "a": 3, "alpha": 3}


def _gray_format_for(fmt):
    """The single-channel format matching a colour format's per-sample bit depth."""
    if format_kind(fmt) == "float":
        return "gray32f"
    return "gray16" if format_bits(fmt) == 16 else "gray8"


def _resolve_channel(fmt, name):
    idx = _CHANNEL_INDEX.get(str(name).lower())
    if idx is None:
        raise ValueError(
            "channel must be b/g/r/a (or blue/green/red/alpha), got %r" % (name,))
    if idx >= format_channels(fmt):
        raise UnsupportedError("format %s has no %s channel" % (fmt, name))
    return idx


def extract_channel(image, channel, limits=DEFAULT, homeostasis=None):
    """Copy ONE colour channel into a standalone gray image of the same bit depth
    (gray8/gray16/gray32f). A RAW sample copy, NOT luminance: extract_channel(img,
    "r") is exactly the red samples. channel: b/g/r/a or blue/green/red/alpha.
    Pairs with insert_channel / split_channels / merge_channels to take an image
    apart, work on a plane, and put it back. Anti-bomb by construction -- bounded by
    w*h, no radius or kernel."""
    org = homeostasis if homeostasis is not None else Homeostasis(limits)
    def one(fr):
        idx = _resolve_channel(fr.pixel_format, channel)
        gf = _gray_format_for(fr.pixel_format)
        org.stress(1 + fr.width * fr.height)                 # one output sample / pixel
        org.charge(output_bytes(fr.width, fr.height, gf))    # cortisol pre-alloc
        d = _extract_channel_bytes(fr.pixel_format, fr.data, idx, fr.width, fr.height)
        return _reframe(fr, fr.width, fr.height, gf, d)
    return _map_frames(image, _net_zero(org, one))


def insert_channel(image, channel, gray, limits=DEFAULT, homeostasis=None):
    """Write a gray plane into ONE colour channel of image, returning a new colour
    image (original frozen). gray (a Frame/Animation) must match size and bit depth.
    channel: b/g/r/a or blue/green/red/alpha."""
    org = homeostasis if homeostasis is not None else Homeostasis(limits)
    gsrc = gray.frames[0] if hasattr(gray, "frames") else gray
    def one(fr):
        idx = _resolve_channel(fr.pixel_format, channel)
        if (gsrc.width, gsrc.height) != (fr.width, fr.height):
            raise UnsupportedError("insert_channel: gray %dx%d != image %dx%d"
                                   % (gsrc.width, gsrc.height, fr.width, fr.height))
        want = _gray_format_for(fr.pixel_format)
        if gsrc.pixel_format != want:
            raise UnsupportedError("insert_channel: gray is %s, need %s for %s"
                                   % (gsrc.pixel_format, want, fr.pixel_format))
        org.stress(1 + fr.width * fr.height * format_channels(fr.pixel_format))
        org.charge(output_bytes(fr.width, fr.height, fr.pixel_format))
        d = _insert_channel_bytes(fr.pixel_format, fr.data, idx, gsrc.data,
                                  fr.width, fr.height)
        return _reframe(fr, fr.width, fr.height, fr.pixel_format, d)
    return _map_frames(image, _net_zero(org, one))


def split_channels(image, limits=DEFAULT, homeostasis=None):
    """Split into a tuple of single-channel gray images in BUFFER order (B, G, R[, A]).
    Convenience over extract_channel; ONE organism threaded through every plane."""
    org = homeostasis if homeostasis is not None else Homeostasis(limits)
    fr = image.frames[0] if hasattr(image, "frames") else image
    order = ["b", "g", "r", "a"][:format_channels(fr.pixel_format)]
    return tuple(extract_channel(image, name, homeostasis=org) for name in order)


def merge_channels(channels, target_format, limits=DEFAULT, homeostasis=None):
    """Assemble a colour image from single-channel gray planes in BUFFER order
    (B, G, R[, A]). len(channels) must equal target_format's channel count, and every
    plane must match size + bit depth. Frame-oriented (planes are Frames)."""
    org = homeostasis if homeostasis is not None else Homeostasis(limits)
    nch = format_channels(target_format)
    if len(channels) != nch:
        raise UnsupportedError("merge_channels: %s needs %d planes, got %d"
                               % (target_format, nch, len(channels)))
    planes = [c.frames[0] if hasattr(c, "frames") else c for c in channels]
    w, h = planes[0].width, planes[0].height
    want = _gray_format_for(target_format)
    sb = format_bits(target_format) // 8
    for p in planes:
        if (p.width, p.height) != (w, h):
            raise UnsupportedError("merge_channels: plane size mismatch")
        if p.pixel_format != want:
            raise UnsupportedError("merge_channels: plane is %s, need %s"
                                   % (p.pixel_format, want))
    # net-zero: charge INSIDE the scope so the output buffer's cortisol
    # is released on exit like every other op.
    with org.scope():
        org.stress(1 + w * h * nch)
        org.charge(output_bytes(w, h, target_format))
        out = bytearray(w * h * nch * sb)
        for c in range(nch):
            g = planes[c].data
            for b in range(sb):
                out[(c * sb + b)::(nch * sb)] = g[b::sb]
        return make_frame(w, h, target_format, out)



def channel_stats(image, homeostasis=None):
    """Per-channel (min,max) over all pixels, keyed by channel letter ('b','g',
    'r','a'). For an Animation, ranges are unioned across frames."""
    homeostasis = armed(homeostasis)   # never a free public op
    return ChannelStats().measure(image, homeostasis)


def count_hidden_pixels(image, homeostasis=None):
    """Count pixels with alpha==0 but non-zero colour -- the fingerprint of data
    smuggled in transparent regions. Summed across animation frames."""
    homeostasis = armed(homeostasis)   # never a free public op
    return HiddenPixels().measure(image, homeostasis)


def system_fonts(refresh=False, homeostasis=None):
    """Every installed face microimg can draw, as FontInfo, sorted by family and
    style. The font folders (font_dirs: MICROIMG_FONT_DIRS, then the OS folders)
    are scanned once and rescanned when one of them changes; refresh=True forces
    it. Files that could not be read are left out (see the manual)."""
    homeostasis = armed(homeostasis)   # never a free public op
    ents = _fontdb.font_index(homeostasis, refresh=bool(refresh))
    homeostasis.stress(1 + len(ents))
    return tuple(sorted((e.info for e in ents),
                        key=lambda i: (i.family.lower(), i.weight, i.italic, i.style,
                                       i.path, i.index)))


def find_font(family, bold=False, italic=False, homeostasis=None):
    """The installed face that Font(family, bold, italic) would use -- a FontInfo,
    or None when the family is not installed. A full or PostScript name
    ("Arial Bold", "Arial-BoldMT") picks that exact face. `synthetic` tells what
    microimg adds when the family lacks the style ('bold', 'italic')."""
    homeostasis = armed(homeostasis)   # never a free public op
    if not isinstance(family, str):
        raise TypeError("family must be a string")
    return _fontdb.find_installed(family, bold, italic, homeostasis)


def resolve_font(font, homeostasis=None):
    """What really draws `font` (a Font or a family name): its FontInfo -- kind
    'builtin' when the built-in family draws it, which is also what happens to a
    system family that is not installed (unless Font(..., strict=True), which
    raises FontNotFound)."""
    homeostasis = armed(homeostasis)   # never a free public op
    return _fontreg.font_info(Font.coerce(font), homeostasis)


def content_bounds(image, background="auto", tolerance=0.0, homeostasis=None):
    """Find the content's rectangle -- everything that is not background -- WITHOUT
    cutting anything. Returns a Rect(x, y, width, height).

    background: "auto" (default) takes the four corner pixels and uses the
      majority colour; if there is no majority (all four differ, or two pairs tie)
      the background is undecided and the answer is None. A corner name
      ("top_left", "top_right", "bottom_left", "bottom_right") uses that corner's
      pixel. A colour tuple gives it explicitly, in BUFFER order and the format's
      own units, like fill_channels (B,G,R[,A] or a 1-tuple for gray; 'max'/'min'
      allowed; an omitted alpha means opaque).
    tolerance: the largest per-channel difference still counted as background,
      as a fraction of the channel range -- 0 (default) is an exact match,
      0.04 is about 10 levels at 8 bit. The same fraction means the same thing
      at 8, 16 and 32-bit float.
    A fully transparent background (alpha 0) compares alpha only: colour stored
    under alpha 0 is invisible, so it never counts as content.
    Every pixel format (8/16-bit, float, gray, with or without alpha).

    Returns Rect (content found), Rect(0, 0, 0, 0) (the image is all background,
    .empty is True) or None (background undecided in "auto" mode). For an
    Animation the frames' rectangles are unioned, so one rect crops every frame."""
    homeostasis = armed(homeostasis)   # never a free public op
    homeostasis.stress(1)              # before even reading the arguments
    return ContentBounds(background, tolerance).measure(image, homeostasis)


def _rect_ints(rect):
    if not isinstance(rect, (tuple, list)) or len(rect) != 4:
        raise TypeError("rect must be a Rect or an (x, y, width, height) tuple, got %r"
                        % (rect,))
    for v in rect:
        if isinstance(v, bool) or not isinstance(v, int):
            raise TypeError("rect values must be integers, got %r" % (rect,))
    return tuple(rect)


def crop(image, rect, limits=DEFAULT, homeostasis=None):
    """Cut the rectangle rect = (x, y, width, height) out of the image -- a Rect
    from content_bounds or one you made. It must lie inside the image (a clear
    error otherwise, nothing is clipped silently). Every frame of an Animation is
    cut by the same rect; timing and metadata are kept. Any pixel format."""
    org = armed(homeostasis, limits)   # never a free public op
    org.stress(1)
    x, y, w, h = _rect_ints(rect)
    org.bit_gate(x)                    # caller numbers -- bits first ...
    org.bit_gate(y)
    org.fear_sides(w, h)               # ... then the sides, before any w*h
    def one(fr):
        W, H, fmt = fr.width, fr.height, fr.pixel_format
        if x < 0 or y < 0 or w <= 0 or h <= 0 or x + w > W or y + h > H:
            raise ValueError("crop: rect (x=%d, y=%d, width=%d, height=%d) does not "
                             "lie inside the %dx%d image" % (x, y, w, h, W, H))
        charge_transform(org, w, h, fmt)          # sweep + output buffer, up front
        bpp = bytes_per_pixel(fmt)
        rb = w * bpp
        src = fr.data
        out = bytearray(rb * h)
        for r in range(h):
            o = ((y + r) * W + x) * bpp
            out[r * rb:(r + 1) * rb] = src[o:o + rb]
        return _reframe(fr, w, h, fmt, out)
    return _map_frames(image, _net_zero(org, one))


def trim(image, background="auto", tolerance=0.0, limits=DEFAULT, homeostasis=None):
    """Cut off uniform margins: content_bounds + crop under ONE organism.
    background and tolerance mean exactly what they mean in content_bounds. When
    there is nothing to cut -- the image is all background, or "auto" found no
    majority among the corners -- the image is returned unchanged; call
    content_bounds first if you need to tell those cases apart."""
    org = armed(homeostasis, limits)   # never a free public op
    r = content_bounds(image, background, tolerance, homeostasis=org)
    if r is None or r.empty:
        return image
    return crop(image, r, limits=limits, homeostasis=org)


def threshold(image, level=None, limits=DEFAULT, homeostasis=None):
    """Binarize by luma: colour -> max where luma>=level else 0 (alpha kept).
    level in [0,1]; None picks an automatic Otsu threshold."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return _effect(image, _threshold_raw, level, limits=limits, org=homeostasis, px_divisor=1024)


def threshold_adaptive(image, radius=8, c=0.0, limits=DEFAULT, homeostasis=None):
    """Local threshold: pixel set where luma >= (window mean - c). Window mean
    via an integral image, O(1) per pixel regardless of radius."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return _effect(image, _threshold_adaptive_raw, radius, c, limits=limits, org=homeostasis, px_divisor=256)


def clone_frame(frame, homeostasis=None):
    """A deep copy of a Frame (fresh pixel buffer). Frames are immutable, so this
    is mostly for explicitness / as a base for in-place edits via Canvas."""
    homeostasis = armed(homeostasis)   # never a free public op
    if not isinstance(frame, Frame):
        raise TypeError("clone_frame expects a Frame")
    homeostasis.stress(1)                    # being asked costs
    homeostasis.charge(len(frame.data))      # cortisol BEFORE the copy
    result = _reframe(frame, frame.width, frame.height, frame.pixel_format,
                      bytearray(frame.data))
    homeostasis.release(len(frame.data))     # net-zero: the clone is handed off; its
    return result                                # live memory is the facade's fact-state


def clone_animation(anim, homeostasis=None):
    """A deep copy of an Animation (every frame's pixels copied)."""
    homeostasis = armed(homeostasis)   # never a free public op
    if not isinstance(anim, Animation):
        raise TypeError("clone_animation expects an Animation")
    return _map_frames(anim, lambda fr: clone_frame(fr, homeostasis=homeostasis))


# ---- plain-tuple bitmap interchange (builtins-only lingua franca) ---------

def to_bitmap(frame, fmt=None, homeostasis=None):
    """Export a Frame to a plain (width, height, format, stride, bytes) tuple --
    builtins only, no microimg types leak. fmt=None keeps the native BGRA-order
    format (zero-copy); pass an RGBA-order name (e.g. 'rgba8') of matching depth
    to emit a channel-swapped copy. Timing/aspect/dpi are dropped."""
    homeostasis = armed(homeostasis)   # never a free public op
    return frame_to_bitmap(frame, fmt, homeostasis=homeostasis)


def from_bitmap(bitmap, limits=DEFAULT, homeostasis=None):
    """Import an untrusted (width, height, format, stride, bytes) tuple into a
    Frame, validating structure/format/stride/length against ``limits``. The
    format string and integer stride may be given in either order. Always copies
    (de-strides + quarantines). Negative stride = bottom-up rows. Pixels are
    square, dpi 96, no timing."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return frame_from_bitmap(bitmap, limits, -1, homeostasis=homeostasis)


def to_bitmaps(image, fmt=None, homeostasis=None):
    """Export a Frame or every frame of an Animation to a list of bitmap tuples."""
    homeostasis = armed(homeostasis)   # never a free public op
    if isinstance(image, Animation):
        return [frame_to_bitmap(fr, fmt, homeostasis=homeostasis) for fr in image.frames]
    if isinstance(image, Frame):
        return [frame_to_bitmap(image, fmt, homeostasis=homeostasis)]
    raise TypeError("to_bitmaps expects a Frame or Animation")


def from_bitmaps(bitmaps, duration_ms=30, loop_count=0, limits=DEFAULT, homeostasis=None):
    """Import a list of bitmap tuples into an Animation, one tuple per frame. Each
    frame is validated like from_bitmap. ``duration_ms`` (default 30) is the
    per-frame duration; ``loop_count`` 0 loops forever. All frames must share the
    same dimensions and (canonical) format."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    seq = list(bitmaps)
    if not seq:
        raise MalformedError("from_bitmaps: empty frame list")
    frames = []
    ref = None
    for i, bm in enumerate(seq):
        fr = frame_from_bitmap(bm, limits, duration_ms, homeostasis=homeostasis)
        key = (fr.width, fr.height, fr.pixel_format)
        if ref is None:
            ref = key
        elif key != ref:
            raise MalformedError(
                "from_bitmaps: frame %d %r differs from %r" % (i, key, ref))
        frames.append(fr)
    return build_animation(frames, loop_count=loop_count, source_format="bitmap")
# --------------------------------------------------------------------------

def _guard(fn, *args, **kwargs):
    try:
        return DecodeResult(True, fn(*args, **kwargs))
    except ImageError as e:
        return DecodeResult(False, None, type(e).__name__, str(e))
    except Exception as e:  # absolute backstop: nothing escapes
        return DecodeResult(False, None, "DecodeError",
                            f"unexpected {type(e).__name__}: {e}")


def try_probe(data, limits=DEFAULT, homeostasis=None):
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return _guard(probe, data, limits, homeostasis=homeostasis)


def try_decode(data, limits=DEFAULT, want_format=None, scale=1, gamma="off",
               homeostasis=None, auto_orient=False):
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return _guard(decode, data, limits, want_format, scale, gamma,
                  homeostasis=homeostasis, auto_orient=auto_orient)


def try_decode_png(data, limits=DEFAULT, want_format=None, homeostasis=None):
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return _guard(decode_png, data, limits, want_format, homeostasis=homeostasis)


def try_encode_png(image, limits=DEFAULT, level=6, homeostasis=None):
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return _guard(encode_png, image, limits, level, homeostasis=homeostasis)


def try_encode_gif(image, limits=DEFAULT, dither=False, matte=None, palette="global",
                   homeostasis=None):
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return _guard(encode_gif, image, limits, dither, matte, palette,
                  homeostasis=homeostasis)


def try_from_bitmap(bitmap, limits=DEFAULT, homeostasis=None):
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return _guard(from_bitmap, bitmap, limits, homeostasis=homeostasis)


def try_from_bitmaps(bitmaps, duration_ms=30, loop_count=0, limits=DEFAULT,
                     homeostasis=None):
    homeostasis = armed(homeostasis, limits)   # never a free public op
    return _guard(from_bitmaps, bitmaps, duration_ms, loop_count, limits,
                  homeostasis=homeostasis)


def try_convert(image, target_format, homeostasis=None):
    homeostasis = armed(homeostasis)   # never a free public op
    return _guard(convert, image, target_format, homeostasis=homeostasis)


def try_downscale(image, max_pixels, max_width=None, max_height=None, *,
                  gamma, bleed, alpha_floor=1, homeostasis=None):
    homeostasis = armed(homeostasis)   # never a free public op
    return _guard(downscale, image, max_pixels, max_width, max_height,
                  gamma=gamma, bleed=bleed, alpha_floor=alpha_floor,
                  homeostasis=homeostasis)


def try_gamma_filter(image, g, homeostasis=None):
    homeostasis = armed(homeostasis)   # never a free public op
    return _guard(gamma_filter, image, g, homeostasis=homeostasis)


def inspect(data, limits=DEFAULT, *, fulldecode, homeostasis=None):
    """Non-throwing structural verdict for a security gate. NEVER raises.

    fulldecode=True attempts a FULL bounded decode (pixels discarded), so "ok"
    means the file actually decodes safely within limits (catches bombs and
    meta/fact mismatches). fulldecode=False is a cheap header-only check.
    Returns a flat report dict (NOT the image model)."""
    homeostasis = armed(homeostasis, limits)   # never a free public op
    base = {
        "ok": False, "format": None, "reason": None, "error_type": None,
        "fulldecode": fulldecode,
        "width": None, "height": None, "bit_depth": None, "channels": None,
        "has_alpha": None, "color_kind": None, "interlaced": None,
        "subtype": None, "native_format": None, "native_output_bytes": None,
        "declared_pixels": None, "trailing_bytes": None,
    }
        # self-arm but this function NEVER raises: catch the burnout and turn
        # it into a verdict. floor-1 + fear the DECLARED input size.
    try:
        homeostasis.stress(1)
        homeostasis.stress(1 + len(data) // 4096)
    except ImageError as e:
        base["reason"] = str(e)
        base["error_type"] = type(e).__name__
        return base
    fmt = sniff(data, homeostasis)
    base["format"] = fmt
    if fmt is None:
        base["reason"] = "unrecognized image format"
        base["error_type"] = "MalformedError"
        return base
    try:
        _, pd = _probe_dict(data, limits, homeostasis)
    except ImageError as e:
        base["reason"] = str(e); base["error_type"] = type(e).__name__
        return base
    except Exception as e:
        base["reason"] = f"unexpected {type(e).__name__}: {e}"
        base["error_type"] = "DecodeError"
        return base
    for k in ("width", "height", "bit_depth", "channels", "has_alpha",
              "color_kind", "interlaced", "subtype", "native_format",
              "native_output_bytes", "declared_pixels", "trailing_bytes"):
        if k in pd:
            base[k] = pd[k]
    if not fulldecode:
        base["ok"] = True
        return base
    verdict = try_decode(data, limits, homeostasis=homeostasis)
    if verdict.ok:
        base["ok"] = True
    else:
        base["ok"] = False
        base["reason"] = verdict.message
        base["error_type"] = verdict.error_type
    return base


# ---- one public name for the organism: ``homeostasis`` ---------------------
# Most public ops take ``homeostasis=``; the raw drawing, filter and text ops grew
# up taking ``org=`` (the name the organism is threaded by inside the library). A
# caller substituting its own organism must find it under ONE name, so every public
# op whose signature has ``org`` but no ``homeostasis`` also accepts
# ``homeostasis=`` (``org=`` keeps working). The set is derived from the signatures,
# not listed by hand: a new public op with ``org`` is covered automatically.
def _accept_homeostasis(fn):
    import inspect as _inspect
    sig = _inspect.signature(fn)
    params = list(sig.parameters.values())
    params.append(_inspect.Parameter("homeostasis", _inspect.Parameter.KEYWORD_ONLY,
                                     default=None))
    names = list(sig.parameters)
    org_pos = names.index("org")

    @functools.wraps(fn)
    def wrapper(*args, homeostasis=None, **kwargs):
        org = kwargs.pop("org", None)
        if org is None and len(args) > org_pos:
            org = args[org_pos]
            args = args[:org_pos] + args[org_pos + 1:]
        if homeostasis is None:
            homeostasis = org
        elif org is None or org is homeostasis:
            pass
        else:
            raise ValueError("pass the organism once: homeostasis= and org= differ")
        return fn(*args, org=armed(homeostasis), **kwargs)   # armed, one organism
    wrapper.__signature__ = sig.replace(parameters=params)
    return wrapper


def _unify_organism_name():
    import inspect as _inspect
    g = globals()
    for name in __all__:
        f = g.get(name)
        if not callable(f) or isinstance(f, type):
            continue
        try:
            ps = _inspect.signature(f).parameters
        except (TypeError, ValueError):
            continue
        if "org" in ps and "homeostasis" not in ps:
            g[name] = _accept_homeostasis(f)


_unify_organism_name()
