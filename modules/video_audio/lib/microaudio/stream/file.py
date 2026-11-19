# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Файл окнами и звук кусками: open_file(source) -> AudioFile.

Источник читается окнами (stream/source.py): шапка, оглавление, кадры по ходу декода -- файл в память
не поднимается. Выход -- блоки PCM заданного размера (AudioBlock), а не Sound целиком. Перемотка --
где формат позволяет. Конкатенация блоков без перемотки совпадает с decode(bytes) бит в бит: путь тот же
(контейнер -> пакеты -> потоковый декодер кодека; FLAC и WAV -- те же функции кадра и среза).

Форматы и перемотка:
  WAV        -- точно, по смещению;
  FLAC       -- точно; по SEEKTABLE -- быстро, без неё -- декод от начала с отбросом;
  MP3        -- точно по номеру кадра (оглавление кадров строится сканом заголовков, без декода),
                с разогревом резервуара; settled -- признак полного совпадения с непрерывным декодом;
  AAC (ADTS) -- так же, по номеру кадра; для SBR/PS -- в пределах settled;
  Ogg Opus   -- по granule страниц с разогревом 80 мс (RFC 7845 §4.6); позиция точная, выход приближён
                (Opus не обещает бит в бит после разрыва): settled=False до перемотки в начало.
ВЕГЕТАТИВКА: touch на открытие и каждую публичную операцию; окно источника и буферы -- кортизол
(снимается в close); каждый пакет оплачивает потоковый декодер; блоки, отданные наружу, -- не наш
живой объём (заряд до выделения, снятие после передачи).
"""
import array
import struct
from ..core.common import (ArgumentError, DEFAULT, AudioInfo, DecodeError, MalformedError, Sound, Track,
                           UnsupportedError, beast, bytes_per_sample)
from ..core.pcm import (_flac__wav_roles, _wav__roles)
from ..registry import (CODECS, CONTAINERS)
from .base import (_stream_pack)
from .source import (_Win, _src_close, _src_is_bytes, _src_open)
from ..codecs.wav import (_wav_WAVE_FORMAT_FLOAT, _wav__fmt_tag, _wav__parse_fmt)
from ..codecs.flac.bitstream import (_flac__BitReader, _flac__FLAC_MARKER, _flac__RANGE, _flac__bits_to_format,
                                     _flac__decode_frame, _flac__parse_metadata)
from ..codecs.mp3.decoder import (_mp3__find_sync, _mp3__is_info_only_frame, _mp3__parse_header,
                                  _mp3__read_vbr_header)
from ..codecs.aac.decoder import (_aac__ADTS_HEADER, _aac__parse_adts_header, _aac__peek_first_frame_sbr,
                                  _aac_adts_to_config, _aac_sniff)
from ..codecs.opus.header import (_opus_parse_head)
from ..containers.ogg_pages import (_ogg_crc, _ogg_opus_info)

_FILE_SCAN_CHUNK = 1 << 16
_FILE_DEFAULT_BLOCK = 4096
_OPUS_SEEK_PREROLL = 3840            # 80 мс при 48 кГц (RFC 7845 §4.6)


# ==========================================================================
# Публичные объекты
# ==========================================================================
class AudioBlock:
    """Кусок звука из файла. tracks -- по Track на канал (тот же sample_format и channel_role, что у
    decode()); start_sample -- позиция первого отсчёта блока в файле; settled -- выход совпадает с
    непрерывным декодом (после перемотки MP3/AAC/Opus -- не сразу); format_changed -- с этого блока
    сменилось число каналов (HE-AAC v2 открывает стерео не с первого кадра)."""
    __slots__ = ('tracks', 'start_sample', 'sample_count', 'sample_rate', 'sample_format', 'channels',
                 'channel_roles', 'settled', 'format_changed')

    def to_sound(self):
        return Sound(tracks=list(self.tracks))


class FileInfo:
    """Свойства открытого файла без полного прохода.
    format, codec, sample_rate, channels, channel_roles, sample_format -- как у decode();
    duration_samples -- длина в отсчётах на канал, если известна дёшево (WAV, FLAC со STREAMINFO,
        MP3 с Xing/VBRI, Ogg по последней странице), иначе None (полная -- AudioFile.probe());
    seekable -- перемотка поддержана; seek_note -- как она устроена для этого формата."""
    __slots__ = ('format', 'codec', 'sample_rate', 'channels', 'channel_roles', 'sample_format',
                 'duration_samples', 'seekable', 'seek_note')

    def __repr__(self):
        return ('FileInfo(format=%r, codec=%r, sample_rate=%d, channels=%d, sample_format=%r, duration_samples=%r, '
                'seekable=%r)' % (self.format, self.codec, self.sample_rate, self.channels, self.sample_format,
                                  self.duration_samples, self.seekable))


# ==========================================================================
# Форматы
# ==========================================================================
class _FmtBase:
    """Формат файла: шапка, куски PCM по порядку, перемотка. next_chunk() ->
    (список bytes по каналам, ns, частота, роли, concealed, settled) или None в конце."""
    name = '?'
    codec = '?'
    seek_note = ''

    def __init__(self, win, h, limits):
        self.win = win
        self.h = h
        self.limits = limits
        self.sample_rate = 0
        self.channels = 0
        self.roles = []
        self.sample_format = 's16'

    def duration(self):
        return None

    def finish_check(self):
        pass

    def close(self):
        pass


# --------------------------------------------------------------------------- WAV
def _wav_walk(win, h):
    """Обход чанков RIFF окнами -- то же, что _wav__parse_header над байтами целиком."""
    size = win.size
    head = win.get(0, 12)
    if len(head) < 12 or head[0:4] != b'RIFF' or head[8:12] != b'WAVE':
        raise MalformedError('not a RIFF/WAVE container')
    riff_size = struct.unpack_from('<I', head, 4)[0]
    container_end = min(8 + riff_size, size)
    fmt = None
    data_off = None
    data_decl = None
    last_chunk_end = 12
    off = 12
    while off + 8 <= container_end:
        h.stress(1)
        ch = win.get(off, 8)
        cid = ch[0:4]
        csize = struct.unpack_from('<I', ch, 4)[0]
        body = off + 8
        if body + csize > size:
            if cid == b'data':
                data_off, data_decl = body, csize
                last_chunk_end = size
                break
            raise MalformedError(f'chunk {cid!r} overruns input')
        if cid == b'fmt ':
            h.fear_value(csize, 1 << 16, 64, 'wav.fmt')
            fmt = _wav__parse_fmt(win.get(body, csize), 0, csize)
        elif cid == b'data':
            data_off, data_decl = body, csize
            last_chunk_end = body + csize
            if fmt is not None:
                break
        off = body + csize + (csize & 1)
        last_chunk_end = max(last_chunk_end, body + csize)
    if fmt is None:
        raise MalformedError('no fmt chunk')
    if data_off is None:
        raise MalformedError('no data chunk')
    return fmt, data_off, data_decl, last_chunk_end, container_end


class _WavFile(_FmtBase):
    name = codec = 'wav'
    seek_note = 'WAV: exact, by byte offset.'

    def __init__(self, win, h, limits):
        super().__init__(win, h, limits)
        fmt, data_off, data_decl, last_end, container_end = _wav_walk(win, h)
        self._hdr = (fmt, data_off, data_decl, last_end, container_end)
        ch = fmt['channels']
        tag = _wav__fmt_tag(fmt['audio_format'], fmt['bits'])
        bps = bytes_per_sample(tag)
        if ch < 1 or ch * bps <= 0:
            raise MalformedError('bad block align')
        self.channels = ch
        self.sample_rate = fmt['sample_rate']
        self.sample_format = tag
        self.roles = list(_wav__roles(ch))
        self._bps = bps
        self._frame = ch * bps
        self._off = data_off
        self._total = data_decl // self._frame
        h.require_shape(ch, self.sample_rate, self._total, tag)
        available = win.size - data_off
        if data_decl > available:
            raise MalformedError(f'data chunk truncated: declared {data_decl}, available {available}')
        self._pos = 0

    def duration(self):
        return self._total

    def probe(self):
        fmt, data_off, data_decl, last_end, container_end = self._hdr
        dur = self._total / self.sample_rate * 1000.0 if self.sample_rate > 0 else 0.0
        sub = 'wav-float' if fmt['audio_format'] == _wav_WAVE_FORMAT_FLOAT else 'wav-pcm'
        return AudioInfo(format='wav', track_count=self.channels, sample_rate=self.sample_rate,
                         sample_format=self.sample_format, duration_ms=dur, declared_samples=self._total,
                         native_output_bytes=self.channels * self._total * self._bps, subtype=sub,
                         trailing_bytes=max(0, self.win.size - last_end))

    def next_chunk(self, want):
        left = self._total - self._pos
        if left <= 0:
            return None
        n = min(left, max(1, want))
        fr = self._frame
        raw = self.win.get(self._off + self._pos * fr, n * fr)
        if len(raw) < n * fr:
            raise MalformedError('WAV: source shorter than declared data')
        self.h.stress(n + self.channels, 'wav.chunk')
        bps = self._bps
        outs = []
        for c in range(self.channels):
            b = bytearray(n * bps)
            base = c * bps
            for k in range(bps):
                b[k::bps] = raw[base + k:n * fr:fr]
            outs.append(b)
        self._pos += n
        return outs, n, self.sample_rate, self.roles, False, True

    def seek(self, s):
        self._pos = min(s, self._total)
        return 0


# --------------------------------------------------------------------------- FLAC
class _FlacFile(_FmtBase):
    name = codec = 'flac'

    def __init__(self, win, h, limits):
        super().__init__(win, h, limits)
        size = win.size
        if win.get(0, 4) != _flac__FLAC_MARKER:
            raise MalformedError('not a FLAC stream')
        off = 4
        si_body = None
        seek_body = None
        while True:
            h.stress(1)
            h.grind('flac.meta')
            hb = win.get(off, 4)
            if len(hb) < 4:
                raise MalformedError('FLAC: truncated metadata header')
            last = hb[0] & 128 != 0
            btype = hb[0] & 127
            bsize = hb[1] << 16 | hb[2] << 8 | hb[3]
            body = off + 4
            if body + bsize > size:
                raise MalformedError('FLAC: metadata block overruns input')
            if btype == 0:
                if bsize < 34:
                    raise MalformedError('FLAC: streaminfo too small')
                si_body = win.get(body, 34)
            elif btype == 3:
                h.fear_value(bsize, 1 << 22, 1024, 'flac.seektable')
                seek_body = win.get(body, bsize - bsize % 18)
            elif btype == 127:
                raise MalformedError('FLAC: forbidden metadata type 127')
            off = body + bsize
            if last:
                break
        if si_body is None:
            raise MalformedError('FLAC: no streaminfo block')
        si, _o = _flac__parse_metadata(h, _flac__FLAC_MARKER + bytes([128, 0, 0, 34]) + si_body)
        self.si = si
        self._audio_off = off
        self.channels = si['channels']
        self.sample_rate = si['sample_rate']
        self._bits = si['bits']
        self.sample_format = _flac__bits_to_format(si['bits'])
        self.roles = list(_flac__wav_roles(self.channels))
        self._total = si['total_samples']
        h.require_shape(self.channels, self.sample_rate if self.sample_rate > 0 else 1, self._total, self.sample_format)
        mb = si['max_block'] or 65535
        self._bound = max(si.get('max_frame', 0) or 0, mb * self.channels * (self._bits + 2) // 8 + 1024) + 64
        h.charge(2 * self._bound, 'flac.window')
        self._charged = 2 * self._bound
        self._points = []
        if seek_body:
            for k in range(0, len(seek_body), 18):
                smp, boff, _ns = struct.unpack_from('>QQH', seek_body, k)
                if smp != 0xFFFFFFFFFFFFFFFF:
                    self._points.append((smp, boff))
            self._points.sort()
        self.seek_note = ('FLAC: exact; by SEEKTABLE.' if self._points
                          else 'FLAC: exact; no SEEKTABLE -- decodes from the start and drops samples (slow).')
        self._restart()

    def _restart(self, pos=None, produced=0):
        self._fpos = self._audio_off if pos is None else pos
        self._buf = b''
        self._bpos = 0
        self._produced = produced
        self._done = False

    def duration(self):
        return self._total if self._total > 0 else None

    def probe(self):
        fmt = self.sample_format
        total = self._total
        rate = self.sample_rate
        return AudioInfo(format='flac', track_count=self.channels, sample_rate=rate, sample_format=fmt,
                         duration_ms=total / rate * 1000.0 if rate > 0 else 0.0, declared_samples=total,
                         native_output_bytes=self.channels * total * bytes_per_sample(fmt), subtype='flac',
                         trailing_bytes=0)

    def _ensure(self):
        """В буфере -- не меньше границы кадра (или всё до конца файла)."""
        left = len(self._buf) - self._bpos
        end = self.win.size
        if left >= self._bound or self._fpos >= end:
            return
        need = self._bound * 2 - left
        more = self.win.get(self._fpos, need) if need <= self.win.cap else self.win._read(self._fpos, need)
        self._buf = self._buf[self._bpos:] + more
        self._bpos = 0
        self._fpos += len(more)

    def next_chunk(self, want):
        h = self.h
        total = self._total
        known = total > 0
        if self._done:
            return None
        if known and self._produced >= total:
            self._done = True
            return None
        self._ensure()
        if self._bpos >= len(self._buf):
            self._done = True
            return None
        h.stress(1)
        h.grind('flac.frames')
        br = _flac__BitReader(self._buf, h, self._bpos)
        with h.scope():
            bsz, chans = _flac__decode_frame(br, self.si, self.channels, self._bits, h)
            if known and self._produced + bsz > total:
                raise MalformedError('FLAC: decoded samples exceed declared total')
            lo, hi = _flac__RANGE[self.sample_format]
            for c in chans:
                for v in c:
                    if v < lo or v > hi:
                        raise MalformedError('FLAC: decoded sample out of range for bit depth')
            bps = bytes_per_sample(self.sample_format)
            outs = []
            for c in range(self.channels):
                b = bytearray(bsz * bps)
                if bsz:
                    _stream_pack('i', self.sample_format, chans[c], b, 0)
                outs.append(b)
        self._bpos = br.byte_pos()
        if self._bpos >= len(self._buf) and self._fpos >= self.win.size:
            pass
        self._produced += bsz
        return outs, bsz, self.sample_rate, self.roles, False, True

    def finish_check(self):
        if self._total > 0 and self._produced != self._total:
            raise DecodeError(f'FLAC: produced {self._produced} != declared {self._total} samples')

    def seek(self, s):
        pt = None
        for smp, boff in self._points:
            if smp <= s:
                pt = (smp, boff)
            else:
                break
        if pt is not None:
            self._restart(self._audio_off + pt[1], pt[0])
            return s - pt[0]
        if s >= self._produced and not self._done:
            return s - self._produced                  # вперёд -- декодом от текущего места
        self._restart()
        return s

    def close(self):
        if self._charged:
            self.h.release(self._charged)
            self._charged = 0


# --------------------------------------------------------------------------- пакетные (MP3, AAC)
class _PacketFile(_FmtBase):
    """Общая часть форматов «кадры -> потоковый декодер кодека». Наследник даёт _scan_next(cursor) ->
    (смещение, длина кадра, тело пакета (смещение, длина), следующий курсор) или None."""

    def _init_packets(self, first_cursor, config):
        self._first_cursor = first_cursor
        self._cursor = first_cursor
        self._k = 0
        self._index = array.array('q')                # смещение курсора пакета k
        self._scan_cursor = first_cursor
        self._scan_end = False
        self._done = False
        self._ok = 0
        self.dec = CODECS.get(self.codec).open_stream(config, self.h, self.limits, 'conceal')
        self.spp = None
        self._idx_charged = 0

    def _scan_to(self, k):
        """Оглавление пакетов до k включительно (только заголовки, без декода)."""
        while len(self._index) <= k and not self._scan_end:
            r = self._scan_next(self._scan_cursor)
            if r is None:
                self._scan_end = True
                break
            self._index.append(self._scan_cursor)
            self._scan_cursor = r[3]
            if len(self._index) % 4096 == 0:
                self.h.charge(4096 * 8, 'file.index')
                self._idx_charged += 4096 * 8

    def next_packet(self):
        if self._done:
            return None
        r = self._scan_next(self._cursor)
        at_end = self._k == len(self._index)
        if r is None:
            self._done = True
            if at_end:
                self._scan_end = True
            return None
        if at_end:
            self._index.append(self._cursor)
            self._scan_cursor = r[3]
            if len(self._index) % 4096 == 0:
                self.h.charge(4096 * 8, 'file.index')
                self._idx_charged += 4096 * 8
        boff, blen = r[2]
        pkt = self.win.get(boff, blen)
        self._cursor = r[3]
        self._k += 1
        return pkt

    def next_chunk(self, want):
        while True:
            pkt = self.next_packet()
            if pkt is None:
                return None
            ck = self.dec.decode(pkt)
            if not ck.concealed:
                self._ok += 1
            if self.spp is None and ck.sample_count:
                self.spp = ck.sample_count
            return ([t.samples for t in ck.tracks], ck.sample_count, ck.sample_rate, ck.channel_roles,
                    ck.concealed, ck.settled)

    def seek(self, s):
        spp = self.spp or self.dec.max_packet_samples
        k = s // spp
        start = max(0, k - max(0, self.dec.preroll_packets))
        self._scan_to(start)
        if start >= len(self._index):
            self._done = True
            return 0
        self._cursor = self._index[start]
        self._k = start
        self._done = False
        self.dec.reset(start)
        return s - start * spp

    def close(self):
        self.dec.close()
        self.h.release(self._idx_charged)
        self._idx_charged = 0


class _Mp3File(_PacketFile):
    name = codec = 'mp3'
    seek_note = 'MP3: exact by frame number (frame index from a header scan), with bit-reservoir pre-roll.'

    def __init__(self, win, h, limits):
        super().__init__(win, h, limits)
        size = win.size
        head = win.get(0, 10)
        start = 0
        if len(head) >= 10 and head[0:3] == b'ID3':
            start = 10 + ((head[6] & 127) << 21 | (head[7] & 127) << 14 | (head[8] & 127) << 7 | head[9] & 127)
        pos, hd0 = self._find(start, size)
        if hd0 is None:
            raise MalformedError('MP3: no valid frame found')
        fb = win.get(pos, 4 + 36 + 64)
        self._first_pos = pos
        self._hd0 = hd0
        self._vbr = _mp3__read_vbr_header(fb, 0, hd0) if len(fb) >= 8 else (None, False)
        first = pos + hd0.frame_len if _mp3__is_info_only_frame(fb, 0, hd0) else pos
        self.sample_rate = hd0.sample_rate
        self.channels = hd0.channels
        self.roles = ['mono'] if hd0.channels == 1 else ['left', 'right']
        self.spf = hd0.samples
        self._init_packets(first, None)
        self.spp = hd0.samples

    def _find(self, off, end):
        """_mp3__find_sync окнами: первый валидный заголовок в [off, end-4]."""
        win = self.win
        pos = off
        while pos <= end - 4:
            b = win.get(pos, min(_FILE_SCAN_CHUNK, end - pos))
            if len(b) < 4:
                break
            r, hd = _mp3__find_sync(b, 0, self.h, len(b))
            if hd is not None:
                return pos + r, hd
            pos += len(b) - 3
        return None, None

    def _scan_next(self, p):
        size = self.win.size
        if p + 4 > size:
            return None
        self.h.grind('mp3.scan')
        try:
            hd = _mp3__parse_header(self.win.get(p, 4), 0)
        except MalformedError:
            np_, hd = self._find(p + 1, size)
            if hd is None:
                return None
            p = np_
        if hd.frame_len < 4 or p + hd.frame_len > size:
            return None
        return p, hd.frame_len, (p, hd.frame_len), p + hd.frame_len

    def duration(self):
        frames = self._vbr[0]
        return frames * self.spf if frames is not None else None

    def probe(self):
        h = self.h
        hd = self._hd0
        frames, is_vbr = self._vbr
        if frames is not None:
            declared = frames * hd.samples
            sub = 'mp3-vbr' if is_vbr else 'mp3-cbr'
        else:
            count, vbr = self._count(self._first_pos)
            declared = count * hd.samples
            sub = 'mp3-vbr' if vbr else 'mp3-cbr'
        rate = hd.sample_rate
        h.require_shape(hd.channels, rate, declared, 's16')
        return AudioInfo(format='mp3', track_count=hd.channels, sample_rate=rate, sample_format='s16',
                         duration_ms=declared / rate * 1000.0 if rate > 0 else 0.0, declared_samples=declared,
                         native_output_bytes=hd.channels * declared * 2, subtype=sub, trailing_bytes=0)

    def _count(self, pos):
        """_mp3__count_frames окнами."""
        h = self.h
        size = self.win.size
        count = 0
        first_br = None
        vbr = False
        while pos + 4 <= size:
            h.stress(1)
            h.grind('mp3.scan')
            try:
                hd = _mp3__parse_header(self.win.get(pos, 4), 0)
            except MalformedError:
                np_, hd = self._find(pos + 1, size)
                if hd is None:
                    break
                pos = np_
            if first_br is None:
                first_br = hd.bitrate
            elif hd.bitrate != first_br:
                vbr = True
            count += 1
            if hd.frame_len < 4:
                break
            pos += hd.frame_len
        return count, vbr


class _AdtsFile(_PacketFile):
    name = 'aac'
    codec = 'aac'
    seek_note = 'AAC (ADTS): by frame number (frame index from a header scan), with pre-roll; exact for AAC-LC, ' \
                'within settled for SBR/PS.'

    def __init__(self, win, h, limits):
        super().__init__(win, h, limits)
        b = win.get(0, 16)
        if _aac_sniff(b) is None:
            raise MalformedError('AAC: no ADTS frames')
        hdr = _aac__parse_adts_header(b, 0)
        self._hdr = hdr
        self.sample_rate = hdr['sample_rate']
        self.channels = hdr['channels']
        self.roles = ['mono'] if self.channels == 1 else (['left', 'right'] if self.channels == 2 else
                                                          ['ch%d' % i for i in range(self.channels)])
        self._init_packets(0, _aac_adts_to_config(hdr))

    def _scan_next(self, pos):
        size = self.win.size
        if pos + _aac__ADTS_HEADER > size:
            return None
        try:
            fh = _aac__parse_adts_header(self.win.get(pos, 16), 0)
        except (MalformedError, UnsupportedError):
            return None
        end = pos + fh['frame_length']
        if end > size:
            return None
        return pos, fh['frame_length'], (pos + fh['header_len'], fh['frame_length'] - fh['header_len']), end

    def probe(self):
        h = self.h
        hdr = self._hdr
        frames = self._count()
        spc = frames * 1024
        rate = hdr['sample_rate']
        ch = hdr['channels']
        first = self.win.get(0, max(16, min(hdr['frame_length'], 1 << 16)))
        sbr = _aac__peek_first_frame_sbr(first, _aac_adts_to_config(hdr), h)
        return AudioInfo(format='aac', track_count=ch, sample_rate=rate, sample_format='s16',
                         duration_ms=spc / rate * 1000.0 if rate else 0.0, declared_samples=spc,
                         native_output_bytes=spc * ch * 2, subtype='aac-he-core' if sbr else 'aac-lc')

    def _count(self):
        """_aac__scan_adts_frames окнами."""
        pos = 0
        size = self.win.size
        frames = 0
        while pos + _aac__ADTS_HEADER <= size:
            b = self.win.get(pos, 6)
            if b[0] != 255 or b[1] & 240 != 240:
                break
            flen = (b[3] & 3) << 11 | b[4] << 3 | b[5] >> 5 & 7
            if flen < _aac__ADTS_HEADER:
                break
            frames += 1
            pos += flen
            self.h.grind('aac.scan')
        return frames


# --------------------------------------------------------------------------- Ogg Opus
class _OggPager:
    """Страницы Ogg окнами с проверкой CRC -- как _ogg_pages над байтами; сборка пакетов -- как
    _ogg_packets (продолжение без начала или с пропуском номера страницы отбрасывается)."""

    def __init__(self, win, h, pos=0):
        self.win = win
        self.h = h
        self.pos = pos
        self.partial = {}

    def _page(self):
        win = self.win
        h = self.h
        n = win.size
        pos = self.pos
        while pos + 27 <= n:
            h.grind('ogg.page')
            hd = win.get(pos, 27)
            if hd[0:4] != b'OggS':
                nxt = -1
                p = pos + 1
                while p < n:
                    b = win.get(p, _FILE_SCAN_CHUNK)
                    i = b.find(b'OggS')
                    if i >= 0:
                        nxt = p + i
                        break
                    if len(b) < 4:
                        break
                    p += len(b) - 3
                if nxt < 0:
                    self.pos = n
                    return None
                pos = nxt
                continue
            if hd[4] != 0:
                pos += 1
                continue
            nseg = hd[26]
            hl = 27 + nseg
            if pos + hl > n:
                self.pos = n
                return None
            segs = win.get(pos + 27, nseg)
            bl = sum(segs)
            if pos + hl + bl > n:
                self.pos = n
                return None
            h.stress(hl + bl, 'ogg.page')
            page = bytearray(win.get(pos, hl + bl))
            want = struct.unpack_from('<I', page, 22)[0]
            page[22:26] = b'\0\0\0\0'
            if _ogg_crc(page) != want:
                pos += 1
                continue
            flags = hd[5]
            granule, serial, seq = struct.unpack_from('<qII', hd, 6)
            body = bytes(page[hl:])
            self.pos = pos + hl + bl
            return flags, granule, serial, seq, bytes(segs), body
        self.pos = n
        return None

    def packets(self):
        """(serial, байты, granule или None, eos, bos) по порядку."""
        while True:
            pg = self._page()
            if pg is None:
                return
            flags, granule, s, seq, segments, body = pg
            cont = flags & 1
            buf, exp = self.partial.get(s, (None, None))
            if cont and (buf is None or exp != seq):
                buf = None
                skip_first = True
            else:
                skip_first = False
            if not cont and buf is not None:
                buf = None
            ends = [i for i, v in enumerate(segments) if v < 255]
            last_end = ends[-1] if ends else -1
            off = 0
            cur = buf if buf is not None else bytearray()
            dropping = skip_first
            for i, v in enumerate(segments):
                if not dropping:
                    cur += body[off:off + v]
                off += v
                if v < 255:
                    if not dropping:
                        yield s, bytes(cur), (granule if i == last_end else None), bool(flags & 4) and i == last_end, bool(flags & 2)
                    cur = bytearray()
                    dropping = False
            self.partial[s] = ((cur if (segments and segments[-1] == 255 and not dropping) else None), (seq + 1) & 0xFFFFFFFF)


class _OggOpusFile(_FmtBase):
    name = 'ogg'
    codec = 'opus'
    seek_note = ('Ogg Opus: by page granule positions with 80 ms pre-roll (RFC 7845); the position is exact, the '
                 'output after a seek is close to, not bit-exact with, a continuous decode (settled=False).')

    def __init__(self, win, h, limits):
        super().__init__(win, h, limits)
        self._pager = _OggPager(win, h)
        self._it = self._pager.packets()
        serial = None
        head = None
        for s, pkt, gran, eos, bos in self._it:
            if pkt[:8] == b'OpusHead':
                serial = s
                head = _opus_parse_head(pkt)
                break
        if head is None:
            raise UnsupportedError('Ogg: no Opus stream (Vorbis / FLAC in Ogg not supported yet)')
        self.serial = serial
        self.head = head
        self._audio_page = self._pager.pos            # после страницы OpusHead
        self._tags_seen = False
        self._eos = False
        self.sample_rate = 48000
        self.channels = head.channels
        self.dec = CODECS.get('opus').open_stream(head, h, limits, 'conceal')
        self.roles = list(self.dec.channel_roles)
        self._ok = 0
        self._dpos = 0                                # индекс декодированного отсчёта (до pre_skip)
        self._last = self._last_granule()
        self._index = None
        self._approx = False                          # после перемотки по страницам выход приближён
        self._idx_charged = 0
        self.max_packet = self.dec.max_packet_samples

    def _last_granule(self):
        """granule последней страницы нашего потока -- конец звука (RFC 7845 §4.4). Хвост окнами
        назад, страница проверяется по CRC."""
        win = self.win
        n = win.size
        step = 1 << 16
        end = n
        while end > self._audio_page:
            a = max(self._audio_page, end - step)
            b = win.get(a, end - a + 27)
            i = len(b)
            while True:
                i = b.rfind(b'OggS', 0, i)
                if i < 0:
                    break
                p = a + i
                g = self._page_at(p)
                if g is not None and g[2] == self.serial and g[1] >= 0 and g[3]:
                    return g[1]
            end = a
        return None

    def _page_at(self, p):
        """(flags, granule, serial, есть_конец_пакета) валидной страницы на p или None."""
        win = self.win
        hd = win.get(p, 27)
        if len(hd) < 27 or hd[0:4] != b'OggS' or hd[4] != 0:
            return None
        nseg = hd[26]
        segs = win.get(p + 27, nseg)
        if len(segs) < nseg:
            return None
        bl = sum(segs)
        page = bytearray(win.get(p, 27 + nseg + bl))
        if len(page) < 27 + nseg + bl:
            return None
        want = struct.unpack_from('<I', page, 22)[0]
        page[22:26] = b'\0\0\0\0'
        self.h.stress(len(page), 'ogg.page')
        if _ogg_crc(page) != want:
            return None
        granule, serial = struct.unpack_from('<qI', hd, 6)
        return hd[5], granule, serial, any(v < 255 for v in segs)

    def duration(self):
        return max(0, self._last - self.head.pre_skip) if self._last is not None else None

    def probe(self):
        last = None
        pg = _OggPager(self.win, self.h, self._audio_page)
        for s, pkt, gran, eos, bos in pg.packets():
            if s != self.serial:
                continue
            if gran is not None and gran >= 0:
                last = gran
            if eos:
                break
        head = self.head
        return _ogg_opus_info(head, last)

    def next_chunk(self, want):
        while True:
            if self._eos:
                return None
            got = None
            for s, pkt, gran, eos, bos in self._it:
                if s != self.serial:
                    continue
                if not self._tags_seen:
                    self._tags_seen = True
                    if pkt[:8] == b'OpusTags':
                        if eos:
                            self._eos = True
                            return None
                        continue
                got = pkt
                if eos:
                    self._eos = True
                break
            if got is None:
                self._eos = True
                return None
            ck = self.dec.decode(got)
            if not ck.concealed:
                self._ok += 1
            ns = ck.sample_count
            a = self._dpos
            b = a + ns
            self._dpos = b
            lo = self.head.pre_skip
            hi = self._last if self._last is not None else None
            k0 = max(a, lo)
            k1 = b if hi is None else min(b, hi)
            bps = bytes_per_sample(ck.sample_format)
            if k1 <= k0:
                chans = [bytearray() for _ in ck.tracks]
                n = 0
            else:
                chans = [t.samples[(k0 - a) * bps:(k1 - a) * bps] for t in ck.tracks]
                n = k1 - k0
            return chans, n, ck.sample_rate, ck.channel_roles, ck.concealed, ck.settled and not self._approx

    def _build_index(self):
        """Страницы нашего потока: (смещение, granule, продолжение). Только заголовки, без CRC."""
        win = self.win
        n = win.size
        pos = self._audio_page
        idx = []
        while pos + 27 <= n:
            self.h.grind('ogg.index')
            hd = win.get(pos, 27)
            if hd[0:4] != b'OggS':
                break
            nseg = hd[26]
            segs = win.get(pos + 27, nseg)
            granule, serial = struct.unpack_from('<qI', hd, 6)
            if serial == self.serial:
                idx.append((pos, granule, hd[5] & 1))
            pos += 27 + nseg + sum(segs)
        self.h.charge(len(idx) * 24, 'ogg.index')
        self._idx_charged = len(idx) * 24
        return idx

    def seek(self, s):
        pre = self.head.pre_skip
        d = s + pre
        if self._index is None:
            self._index = self._build_index()
        idx = self._index
        best = None
        prev_g = 0
        for i, (off, g, cont) in enumerate(idx):
            if not cont and i > 0 and prev_g <= d - _OPUS_SEEK_PREROLL and prev_g > 0:
                best = (off, prev_g)
            if g >= 0:
                if g > d:
                    break
                prev_g = g
        if best is None:
            self._pager = _OggPager(self.win, self.h, self._audio_page)
            self._it = self._pager.packets()
            self._tags_seen = False
            self._eos = False
            self._dpos = 0
            self._approx = False
            self.dec.reset(0)
            return s
        self._pager = _OggPager(self.win, self.h, best[0])
        self._it = self._pager.packets()
        self._tags_seen = True
        self._eos = False
        self._dpos = best[1]
        self._approx = True
        self.dec.reset()
        return d - max(best[1], pre)

    def close(self):
        self.dec.close()
        self.h.release(self._idx_charged)
        self._idx_charged = 0


_FILE_FORMATS = {'wav': _WavFile, 'flac': _FlacFile, 'mp3': _Mp3File, 'aac': _AdtsFile, 'ogg': _OggOpusFile}


def _win_sniff(win):
    """sniff по окнам: те же проверки контейнеров по порядку реестра."""
    head = win.get(0, 1 << 16)
    for ct in CONTAINERS:
        try:
            if ct.name == 'mp3':
                if _win_sniff_mp3(win, head):
                    return 'mp3'
                continue
            if ct.sniff(head):
                return ct.name
        except (MalformedError, UnsupportedError):
            continue
    return None


def _win_sniff_mp3(win, head):
    off = 0
    if len(head) >= 10 and head[0:3] == b'ID3':
        off = 10 + ((head[6] & 127) << 21 | (head[7] & 127) << 14 | (head[8] & 127) << 7 | head[9] & 127)
    b = win.get(off, 4)
    if len(b) >= 2 and b[0] == 255 and (b[1] & 224 == 224):
        try:
            _mp3__parse_header(b, 0)
            return True
        except MalformedError:
            return False
    return head[:3] == b'ID3'


# ==========================================================================
# Читатель
# ==========================================================================
class AudioFile:
    """Открытый звуковой файл: куски PCM по порядку и перемотка. Создаётся open_file()."""

    def __init__(self, source, block_samples=_FILE_DEFAULT_BLOCK, limits=DEFAULT, state=None):
        if not isinstance(block_samples, int) or isinstance(block_samples, bool) or block_samples < 1:
            raise ArgumentError('block_samples must be int >= 1')
        h = beast(state, limits)
        h.touch('file.open')
        h.fear_bits(block_samples, 24, 'file.block')
        h.fear_value(block_samples, 1 << 20, 1024, 'file.block')
        self._h = h
        self._limits = limits
        self._block = block_samples
        self._closed = False
        self._src, self._owned = _src_open(source)
        self._win = None
        self._fmt = None
        try:
            self._win = _Win(self._src, h)
            name = _win_sniff(self._win)
            if name is None:
                raise MalformedError('unrecognized audio format')
            self._fmt = _FILE_FORMATS[name](self._win, h, limits)
            self._reset_buffers(0)
            self._ch = 0
            self._rate = 0
            self._roles = []
            self._emitted = False
            self._changed = False
            self._prefetch()
        except BaseException:
            self._release()
            raise

    # --- буфер выхода
    def _reset_buffers(self, pos):
        self._bufs = None
        self._bn = 0
        self._bstart = pos
        self._discard = 0
        self._eof = False
        self._unsettled_to = 0
        self._seeked = False

    def _pull(self):
        """Ещё один кусок формата в буфер. False -- конец."""
        f = self._fmt
        r = f.next_chunk(self._block)
        if r is None:
            self._eof = True
            return False
        chans, ns, rate, roles, concealed, settled = r
        if ns == 0 and self._bufs is None and not self._emitted and self._ch == 0:
            return True
        if self._ch == 0:
            self._ch = len(chans)
            self._rate = rate
            self._roles = list(roles)
            self._bufs = [bytearray() for _ in range(self._ch)]
        elif len(chans) != self._ch or rate != self._rate:
            if rate != self._rate:
                raise UnsupportedError('%s: sample rate changed mid-file (%d -> %d)' % (f.name, self._rate, rate))
            if len(chans) == 2 and self._ch == 1:
                if self._bufs is None:
                    self._bufs = [bytearray()]
                self._bufs.append(bytearray(self._bufs[0]))
                self._ch = 2
                self._roles = list(roles)
                if self._emitted:
                    self._changed = True
            else:
                raise UnsupportedError('%s: channel count changed mid-file' % f.name)
        if ns == 0:
            return True
        bps = bytes_per_sample(f.sample_format)
        skip = 0
        if self._discard:
            skip = min(self._discard, ns)
            self._discard -= skip
        if skip >= ns:
            return True
        if self._bufs is None:
            self._bufs = [bytearray() for _ in range(self._ch)]
        add = (ns - skip) * bps
        self._h.charge(add * self._ch, 'file.buffer')
        for c in range(self._ch):
            src = chans[c] if c < len(chans) else chans[0]
            self._bufs[c] += src[skip * bps:]
        self._bn += ns - skip
        if not settled:
            self._unsettled_to = self._bstart + self._bn
        return True

    def _prefetch(self):
        """Первый непустой кусок: частота и каналы -- по факту декода (неявный SBR/PS)."""
        while self._bn == 0 and not self._eof:
            self._pull()
        f = self._fmt
        if self._ch == 0:
            self._ch = f.channels
            self._rate = f.sample_rate
            self._roles = list(f.roles)

    def read(self):
        """Следующий блок (AudioBlock) или None в конце файла."""
        if self._closed:
            raise ArgumentError('audio file is closed')
        h = self._h
        h.stress(1, 'file.read')
        want = self._block
        while self._bn < want and not self._eof:
            self._pull()
        if self._bn == 0:
            self._end_checks()
            return None
        n = min(want, self._bn)
        f = self._fmt
        bps = bytes_per_sample(f.sample_format)
        nb = n * bps
        blk = AudioBlock()
        tracks = []
        for c in range(self._ch):
            buf = self._bufs[c]
            tracks.append(Track(bytearray(buf[:nb]), self._rate, f.sample_format, self._roles[c]))
            del buf[:nb]
        h.release(nb * self._ch)                       # блок отдан наружу -- не наш живой объём
        blk.tracks = tracks
        blk.start_sample = self._bstart
        blk.sample_count = n
        blk.sample_rate = self._rate
        blk.sample_format = f.sample_format
        blk.channels = self._ch
        blk.channel_roles = list(self._roles)
        blk.settled = self._bstart >= self._unsettled_to
        blk.format_changed = self._changed
        self._changed = False
        self._emitted = True
        self._bstart += n
        self._bn -= n
        return blk

    def _end_checks(self):
        f = self._fmt
        if isinstance(f, (_PacketFile, _OggOpusFile)) and not self._seeked and (f._ok == 0 or self._ch == 0):
            raise MalformedError('%s: no decodable frames' % f.name)
        f.finish_check()

    def __iter__(self):
        while True:
            b = self.read()
            if b is None:
                return
            yield b

    def iter_window(self, start_sample=0, end_sample=None, *, max_preroll_samples=None):
        """Блоки точного полуоткрытого интервала в отсчётах файла.

        Если после seek декодер не установился, начать с нуля. При указанном
        max_preroll_samples такой проход допустим только в пределах этого бюджета.
        """
        if type(start_sample) is not int or start_sample < 0:
            raise ArgumentError('start_sample must be int >= 0')
        if end_sample is not None and (type(end_sample) is not int or end_sample < start_sample):
            raise ArgumentError('end_sample must be an integer at or after start_sample')
        if max_preroll_samples is not None and (type(max_preroll_samples) is not int or max_preroll_samples < 0):
            raise ArgumentError('max_preroll_samples must be int >= 0')
        if start_sample == end_sample:
            return
        if self.position != start_sample or start_sample != 0:
            self.seek(sample=start_sample)
        rewound = False
        emitted = False
        while end_sample is None or self.position < end_sample:
            block = self.read()
            if block is None:
                return
            lo = max(start_sample, block.start_sample)
            hi = block.start_sample + block.sample_count
            if end_sample is not None:
                hi = min(hi, end_sample)
            if hi <= lo:
                continue
            if not block.settled:
                if rewound or emitted or (max_preroll_samples is not None and start_sample > max_preroll_samples):
                    raise UnsupportedError('exact audio window exceeds the decoder preroll budget')
                self.seek(sample=0)
                rewound = True
                continue
            if lo != block.start_sample or hi != block.start_sample + block.sample_count:
                width = bytes_per_sample(block.sample_format)
                for track in block.tracks:
                    del track.samples[(hi - block.start_sample) * width:]
                    del track.samples[:(lo - block.start_sample) * width]
                block.start_sample, block.sample_count = lo, hi - lo
            emitted = True
            yield block

    def read_window(self, start_sample=0, end_sample=None, *, max_preroll_samples=None, on_block=None):
        """Собрать интервал iter_window в Sound с началом шкалы исходного файла.

        on_block получает конец готового блока в отсчётах файла.
        """
        duration = self._fmt.duration()
        blocks = self.iter_window(start_sample, end_sample, max_preroll_samples=max_preroll_samples)
        sound = self._collect(blocks, on_block)
        sound.extra.update(time_origin_ms=start_sample * 1000.0 / self._rate,
                           source_duration_ms=None if duration is None else duration * 1000.0 / self._rate)
        return sound

    def _collect(self, blocks, on_block=None):
        outs = None
        charged = 0
        try:
            for block in blocks:
                if outs is None:
                    outs = [bytearray() for _ in range(block.channels)]
                elif block.channels == 2 and len(outs) == 1:
                    size = len(outs[0])
                    self._h.charge(size, 'decode.channel_expansion')
                    charged += size
                    outs.append(bytearray(outs[0]))
                size = sum(len(track.samples) for track in block.tracks)
                self._h.charge(size, 'decode.output')
                charged += size
                for out, track in zip(outs, block.tracks):
                    out.extend(track.samples)
                if on_block is not None:
                    on_block(block.start_sample + block.sample_count)
        except BaseException:
            self._h.release(charged)
            raise
        if outs is None:
            outs = [bytearray() for _ in range(self._ch)]
        return Sound(tracks=[Track(data, self._rate, self._fmt.sample_format, role)
                             for data, role in zip(outs, self._roles)], source_format=self._fmt.name)

    def seek(self, ms=None, *, sample=None):
        """Перемотка к времени (мс) или к отсчёту; -> позиция в отсчётах (точно та, с которой пойдёт
        следующий блок; за концом файла -- блоков больше не будет)."""
        if self._closed:
            raise ArgumentError('audio file is closed')
        h = self._h
        h.touch('file.seek')
        if (ms is None) == (sample is None):
            raise ArgumentError('give ms or sample, not both')
        if ms is not None:
            if not isinstance(ms, (int, float)) or isinstance(ms, bool) or ms != ms or ms in (float('inf'), float('-inf')):
                raise ArgumentError('ms must be a finite number')
            if ms < 0:
                raise ArgumentError('ms must be >= 0')
            s = int(round(ms / 1000.0 * self._rate)) if self._rate else 0
        else:
            if not isinstance(sample, int) or isinstance(sample, bool) or sample < 0:
                raise ArgumentError('sample must be int >= 0')
            h.fear_bits(sample, 48, 'file.seek')
            s = sample
        if self._bufs is not None:
            h.release(self._bn * bytes_per_sample(self._fmt.sample_format) * self._ch)
            for b in self._bufs:
                del b[:]
        self._bn = 0
        self._eof = False
        disc = self._fmt.seek(s)
        self._bstart = s
        self._discard = disc
        self._unsettled_to = 0
        self._seeked = True
        return s

    @property
    def position(self):
        """Отсчёт, с которого начнётся следующий блок."""
        return self._bstart

    @property
    def info(self):
        f = self._fmt
        fi = FileInfo()
        fi.format = f.name
        fi.codec = f.codec
        fi.sample_rate = self._rate or f.sample_rate
        fi.channels = self._ch or f.channels
        fi.channel_roles = list(self._roles or f.roles)
        fi.sample_format = f.sample_format
        fi.duration_samples = f.duration()
        fi.seekable = True
        fi.seek_note = f.seek_note
        return fi

    def probe(self):
        """Те же метаданные, что probe(bytes) (может пройти файл окнами целиком: MP3 без Xing, AAC, Ogg)."""
        self._h.touch('file.probe')
        return self._fmt.probe()

    def _release(self):
        if self._fmt is not None:
            self._fmt.close()
        if self._win is not None:
            self._win.close()
        _src_close(self._src, self._owned)

    def close(self):
        if not self._closed:
            self._closed = True
            if self._bufs is not None:
                self._h.release(self._bn * bytes_per_sample(self._fmt.sample_format) * self._ch)
                self._bufs = None
            self._release()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()
        return False


def open_file(source, *, block_samples=_FILE_DEFAULT_BLOCK, limits=DEFAULT, state=None):
    """Открыть звуковой файл для чтения кусками.

    source: bytes / bytearray / memoryview; объект с .size и .read(offset, n); или путь (str /
        os.PathLike) -- его открывает дверь хоста file_open.
    block_samples: отсчётов на канал в блоке (последний -- короче).
    -> AudioFile: read() -> AudioBlock | None, итерация, seek(ms | sample=) -> позиция, position, info,
       probe(), close() (или with).
    Исключения: MalformedError (не наш формат, битый файл), UnsupportedError (формат распознан, слой не
    поддержан; путь без двери file_open), ArgumentError, LimitExceededError."""
    return AudioFile(source, block_samples, limits, state)


def _file_decode(source, limits=DEFAULT, state=None):
    """decode() для источника не-байтов: окнами, результат -- Sound (как decode(bytes))."""
    with AudioFile(source, 1 << 16, limits, state) as f:
        return f._collect(f)


def _file_probe(source, limits=DEFAULT, state=None):
    with AudioFile(source, 1024, limits, state) as f:
        return f.probe()


def _file_sniff(source):
    try:
        src, owned = _src_open(source)
    except (ArgumentError, UnsupportedError):
        return None
    h = beast(None, DEFAULT)
    win = _Win(src, h)
    try:
        return _win_sniff(win)
    except MalformedError:
        return None
    finally:
        win.close()
        _src_close(src, owned)
