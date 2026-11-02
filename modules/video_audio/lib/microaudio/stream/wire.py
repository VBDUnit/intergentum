# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Формат обмена с процессом асинхронного декода: значения Python <-> байты.

Только данные: None, bool, int, float, str, bytes, list, tuple, dict и две записи либы (Limits,
PcmConfig). Разбор не исполняет ничего из входа (в отличие от pickle) и идёт без рекурсии:
кривой кадр даёт AudioError, а не зависание или переполнение стека."""
import struct
from dataclasses import fields
from ..core.common import AudioError, Limits
from .base import PcmConfig

_WIRE_RECORDS = {'Limits': Limits, 'PcmConfig': PcmConfig}

_WIRE_NONE, _WIRE_TRUE, _WIRE_FALSE, _WIRE_INT, _WIRE_FLOAT, _WIRE_STR, _WIRE_BYTES, _WIRE_LIST, _WIRE_TUPLE, _WIRE_DICT, _WIRE_RECORD = b'NTFIDSBLUMR'
_WIRE_LEN = struct.Struct('<I')
_WIRE_DBL = struct.Struct('<d')


def _wire_pack(obj) -> bytes:
    """Значение -> байты. Неподдерживаемый тип -- AudioError (до отправки)."""
    out = bytearray()
    stack = [obj]
    while stack:
        v = stack.pop()
        if v is None:
            out.append(_WIRE_NONE)
        elif v is True:
            out.append(_WIRE_TRUE)
        elif v is False:
            out.append(_WIRE_FALSE)
        elif type(v) is int:
            b = v.to_bytes((v.bit_length() + 8) // 8, 'little', signed=True)
            out.append(_WIRE_INT)
            out += _WIRE_LEN.pack(len(b))
            out += b
        elif type(v) is float:
            out.append(_WIRE_FLOAT)
            out += _WIRE_DBL.pack(v)
        elif type(v) is str:
            b = v.encode('utf-8', 'surrogatepass')
            out.append(_WIRE_STR)
            out += _WIRE_LEN.pack(len(b))
            out += b
        elif isinstance(v, (bytes, bytearray, memoryview)):
            b = bytes(v)
            out.append(_WIRE_BYTES)
            out += _WIRE_LEN.pack(len(b))
            out += b
        elif type(v) in (list, tuple):
            out.append(_WIRE_LIST if type(v) is list else _WIRE_TUPLE)
            out += _WIRE_LEN.pack(len(v))
            stack.extend(reversed(v))
        elif type(v) is dict:
            out.append(_WIRE_DICT)
            out += _WIRE_LEN.pack(len(v))
            items = []
            for k, x in v.items():
                items.append(k)
                items.append(x)
            stack.extend(reversed(items))
        elif type(v).__name__ in _WIRE_RECORDS and type(v) is _WIRE_RECORDS[type(v).__name__]:
            name = type(v).__name__
            d = {f.name: getattr(v, f.name) for f in fields(v)}
            b = name.encode('ascii')
            out.append(_WIRE_RECORD)
            out += _WIRE_LEN.pack(len(b))
            out += b
            stack.append(d)
        else:
            raise AudioError('stream worker: value of type %s cannot be sent' % type(v).__name__)
    return bytes(out)


def _wire_unpack(data):
    """Байты -> значение. Любая несостыковка -- AudioError."""
    mv = memoryview(data)
    n = len(mv)
    pos = 0
    # стек незаконченных контейнеров: [вид, сколько ещё элементов, накопленное]
    stack = []
    result = None
    have = False
    while True:
        if pos >= n:
            raise AudioError('stream worker: truncated message')
        tag = mv[pos]
        pos += 1
        if tag == _WIRE_NONE:
            v = None
        elif tag == _WIRE_TRUE:
            v = True
        elif tag == _WIRE_FALSE:
            v = False
        elif tag == _WIRE_FLOAT:
            if pos + 8 > n:
                raise AudioError('stream worker: truncated message')
            v = _WIRE_DBL.unpack_from(mv, pos)[0]
            pos += 8
        elif tag in (_WIRE_INT, _WIRE_STR, _WIRE_BYTES, _WIRE_RECORD, _WIRE_LIST, _WIRE_TUPLE, _WIRE_DICT):
            if pos + 4 > n:
                raise AudioError('stream worker: truncated message')
            ln = _WIRE_LEN.unpack_from(mv, pos)[0]
            pos += 4
            if tag in (_WIRE_LIST, _WIRE_TUPLE, _WIRE_DICT):
                cnt = ln * 2 if tag == _WIRE_DICT else ln
                if cnt > n - pos:                  # каждый элемент -- хотя бы байт тега
                    raise AudioError('stream worker: malformed message')
                if cnt:
                    stack.append([tag, cnt, []])
                    continue
                v = [] if tag == _WIRE_LIST else (() if tag == _WIRE_TUPLE else {})
            else:
                if pos + ln > n:
                    raise AudioError('stream worker: truncated message')
                raw = bytes(mv[pos:pos + ln])
                pos += ln
                if tag == _WIRE_INT:
                    v = int.from_bytes(raw, 'little', signed=True)
                elif tag == _WIRE_BYTES:
                    v = raw
                else:
                    try:
                        v = raw.decode('utf-8', 'surrogatepass')
                    except UnicodeDecodeError:
                        raise AudioError('stream worker: malformed text in message') from None
                    if tag == _WIRE_RECORD:
                        if v not in _WIRE_RECORDS:
                            raise AudioError('stream worker: unknown record in message')
                        stack.append([_WIRE_RECORD, 1, [v]])
                        continue
        else:
            raise AudioError('stream worker: unknown tag in message')
        # готовое значение -- в ближайший контейнер, закрывая законченные
        while True:
            if not stack:
                result = v
                have = True
                break
            top = stack[-1]
            top[2].append(v)
            top[1] -= 1
            if top[1]:
                break
            stack.pop()
            kind, _, items = top
            if kind == _WIRE_LIST:
                v = items
            elif kind == _WIRE_TUPLE:
                v = tuple(items)
            elif kind == _WIRE_DICT:
                v = {}
                for i in range(0, len(items), 2):
                    k = items[i]
                    if not isinstance(k, (str, int, bool, type(None))):
                        raise AudioError('stream worker: malformed message')
                    v[k] = items[i + 1]
            else:
                name, d = items
                if not isinstance(d, dict):
                    raise AudioError('stream worker: malformed record in message')
                cls = _WIRE_RECORDS[name]
                known = {f.name for f in fields(cls)}
                if not set(d) <= known:
                    raise AudioError('stream worker: malformed record in message')
                try:
                    v = cls(**d)
                except TypeError:
                    raise AudioError('stream worker: malformed record in message') from None
        if have:
            if pos != n:
                raise AudioError('stream worker: trailing bytes in message')
            return result
