# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""microvideo: текстовые субтитры — SRT, ASS/SSA, WebVTT (MKV), tx3g (MP4).

Декодер субтитров превращает пакет контейнера в реплику (Cue): начало, конец,
сырой текст (с разметкой формата) и текст без разметки. Отрисовку стилей ASS не
делаем: только текст.

Защита: каждая реплика — операция (пол-в-единицу, упорство — флуд
реплик топится); байты текста — атомы пачкой; длина текста реплики — из
контейнера, недоверенная: обрезка разметки — один линейный проход, без
вложенных повторов.
"""
import re

from .mv_part import register_decoder
from .mv_types import Cue, MalformedError
from .mv_video import Decoder

_TAG_HTML = re.compile(r"</?[a-zA-Z][^<>]{0,256}>")
_TAG_VTT = re.compile(r"</?(?:c|i|b|u|v|lang|ruby|rt)(?:[.\s][^<>]{0,256})?>|<\d{1,2}:\d{2}(?::\d{2})?\.\d{3}>")
_ASS_OVERRIDE = re.compile(r"\{[^{}]{0,1024}\}")
_ENTITIES = (("&lt;", "<"), ("&gt;", ">"), ("&nbsp;", "\u00a0"), ("&lrm;", ""), ("&rlm;", ""),
             ("&amp;", "&"))
_MAX_TEXT = 1 << 20          # текст одной реплики больше мегабайта — битый файл, не реплика


class TextSubtitleDecoder(Decoder):
    """Общее для текстовых субтитров: пакет -> реплика; текст без разметки."""

    def cue(self, packet):
        """Одна реплика из пакета (или None — пустой пакет, например «стереть»)."""
        self._call("subtitle-cue")
        data = bytes(packet.data)
        if len(data) > _MAX_TEXT:
            raise MalformedError("subtitles: cue of %d bytes" % len(data))
        self.being.tax(len(data), self.limits.byte_tax, "subtitle-bytes")
        raw = self._text(data)
        if raw is None or not raw.strip():
            return None
        start = packet.pts
        end = start + packet.duration if packet.duration is not None else None
        return Cue(start, end, raw=raw, plain=self._plain(raw))

    def _text(self, data):
        return data.decode("utf-8", "replace").rstrip("\x00")

    def _plain(self, raw):
        return raw

    def decode_gop(self, packets):
        return [c for c in (self.cue(p) for p in packets) if c is not None]


@register_decoder
class SrtDecoder(TextSubtitleDecoder):
    """SubRip в MKV: текст реплики; разметка — теги вида <i>, <b>, <font ...>."""
    codecs = ("srt",)

    def _plain(self, raw):
        return _TAG_HTML.sub("", raw).replace("\r\n", "\n").strip()


@register_decoder
class AssDecoder(TextSubtitleDecoder):
    """ASS/SSA в MKV: 'ReadOrder,Layer,Style,Name,MarginL,MarginR,MarginV,Effect,Text'
    — текст после ВОСЬМОЙ запятой (запятые внутри текста остаются). Без
    разметки: без {\\...}, \\N и \\n — перенос, \\h — неразрывный пробел."""
    codecs = ("ass",)

    def _text(self, data):
        s = data.decode("utf-8", "replace").rstrip("\x00")
        parts = s.split(",", 8)
        if len(parts) < 9:
            raise MalformedError("ASS: cue has %d fields instead of 9" % len(parts))
        return parts[8]

    def _plain(self, raw):
        t = _ASS_OVERRIDE.sub("", raw)
        return t.replace("\\N", "\n").replace("\\n", "\n").replace("\\h", "\u00a0").strip()


@register_decoder
class WebVttDecoder(TextSubtitleDecoder):
    """WebVTT в MKV: текст реплики; разметка — <c.класс>, <i>, <v Имя>, метки
    времени <00:00:01.000>; сущности &amp; &lt; &gt; &nbsp;."""
    codecs = ("webvtt",)

    def _text(self, data):
        s = data.decode("utf-8", "replace").rstrip("\x00")
        # ffmpeg кладёт в блок «идентификатор\nнастройки\nтекст»; начало с пустой
        # строки — однозначно этот заголовок (пустой идентификатор). Спецификация
        # D_WEBVTT держит их в BlockAdditions — тогда в блоке только текст.
        if s.startswith("\n"):
            parts = s.split("\n", 2)
            s = parts[2] if len(parts) == 3 else ""
        return s

    def _plain(self, raw):
        t = _TAG_VTT.sub("", raw)
        for a, b in _ENTITIES:
            t = t.replace(a, b)
        return t.strip()


@register_decoder
class Tx3gDecoder(TextSubtitleDecoder):
    """3GPP Timed Text (mov_text) в MP4: 16-битная длина + текст (UTF-8 или UTF-16
    с BOM) + необязательные боксы стилей. Длина — недоверенная: обязана влезть."""
    codecs = ("tx3g",)

    def _text(self, data):
        if len(data) < 2:
            return None
        n = int.from_bytes(data[:2], "big")
        if 2 + n > len(data):
            raise MalformedError("tx3g: text length %d past the sample end (%d bytes)" % (n, len(data)))
        body = data[2:2 + n]
        if body[:2] in (b"\xfe\xff", b"\xff\xfe"):
            return body.decode("utf-16", "replace")
        return body.decode("utf-8", "replace")


# картиночные субтитры — место в модели, честное «не поддержано» (первая версия)
@register_decoder
class BitmapSubtitleDecoder(Decoder):
    codecs = ("pgs", "vobsub", "dvbsub")

    @classmethod
    def supports(cls, track):
        return False, "bitmap subtitles (%s) are not supported" % track.codec
