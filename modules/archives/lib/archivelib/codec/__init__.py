# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""archivelib.codec — потоковые фильтры: инфляция, сжатие для записи, base-кодировки."""

from .pipeline import Filter, Passthrough, Pipeline
from .deflate import make_deflator, StoreDeflator, DeflateDeflator
from .baseN import (
    b64encode, b64decode, standard_b64encode, standard_b64decode, urlsafe_b64encode, urlsafe_b64decode, b32encode, b32decode, b32hexencode, b32hexdecode, b16encode, b16decode, b85encode, b85decode, a85encode, a85decode, encodebytes, decodebytes, hexlify, unhexlify, a2b_base64, b2a_base64, DecodeError,
)
from .baseN_stream import (
    B64Encoder, B32Encoder, B16Encoder, B85Encoder, A85Encoder, B64Decoder, B32Decoder, B16Decoder, B85Decoder, A85Decoder, make_base_filter,
)
from .inflate import (
    GzipInflate, DeflateInflate, Bzip2Inflate, XzInflate, ZipLzmaInflate, make_inflate,
)

__all__ = [
    "B64Encoder", "B32Encoder", "B16Encoder", "B85Encoder", "A85Encoder", "B64Decoder", "B32Decoder", "B16Decoder", "B85Decoder", "A85Decoder", "make_base_filter",
    "b64encode", "b64decode", "standard_b64encode", "standard_b64decode", "urlsafe_b64encode", "urlsafe_b64decode", "b32encode", "b32decode", "b32hexencode", "b32hexdecode", "b16encode", "b16decode", "b85encode", "b85decode", "a85encode", "a85decode", "encodebytes", "decodebytes", "hexlify", "unhexlify", "a2b_base64", "b2a_base64", "DecodeError",
    "Filter", "Passthrough", "Pipeline",
    "GzipInflate", "DeflateInflate", "Bzip2Inflate", "XzInflate", "ZipLzmaInflate", "make_inflate",
    "make_deflator", "StoreDeflator", "DeflateDeflator",
]
