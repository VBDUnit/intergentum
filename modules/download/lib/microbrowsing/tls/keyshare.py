# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Ключи обмена: X25519MLKEM768 (draft-ietf-tls-ecdhe-mlkem), X25519, secp256r1, secp384r1."""

from ..crypto.ec import P256, P384, ecdh_keypair, ecdh_shared
from ..crypto.errors import InvalidKey
from ..crypto.mlkem import CT_LEN, MLKEM768
from ..crypto.x25519 import x25519, x25519_public
from ..errors import ProtocolError
from .constants import (ALERT_ILLEGAL_PARAMETER, GROUP_SECP256R1, GROUP_SECP384R1, GROUP_X25519,
                        GROUP_X25519MLKEM768)

__all__ = ['KeyShare', 'SUPPORTED_GROUPS']

SUPPORTED_GROUPS = (GROUP_X25519MLKEM768, GROUP_X25519, GROUP_SECP256R1, GROUP_SECP384R1)


class KeyShare:
    """Свежий ключ одной группы на одно соединение."""

    __slots__ = ('group', 'public', '_priv', '_kem')

    def __init__(self, group: int, random_bytes):
        self.group = group
        self._kem = None
        if group == GROUP_X25519MLKEM768:
            self._kem = MLKEM768(random_bytes(64))
            self._priv = random_bytes(32)
            self.public = self._kem.ek + x25519_public(self._priv)  # ML-KEM первым, X25519 вторым
        elif group == GROUP_X25519:
            self._priv = random_bytes(32)
            self.public = x25519_public(self._priv)
        elif group in (GROUP_SECP256R1, GROUP_SECP384R1):
            curve = P256 if group == GROUP_SECP256R1 else P384
            self._priv, self.public = ecdh_keypair(curve, random_bytes)
        else:
            raise ValueError(f'группа 0x{group:04x} не поддержана')

    def shared(self, server_share: bytes) -> bytes:
        """Общий секрет с долей сервера; негодная доля — ProtocolError(illegal_parameter)."""
        try:
            if self.group == GROUP_X25519MLKEM768:
                if len(server_share) != CT_LEN + 32:
                    raise InvalidKey(f'доля X25519MLKEM768 сервера {len(server_share)} байт вместо {CT_LEN + 32}')
                ss_kem = self._kem.decaps(server_share[:CT_LEN])
                ss_x = x25519(self._priv, server_share[CT_LEN:])
                return ss_kem + ss_x
            if self.group == GROUP_X25519:
                if len(server_share) != 32:
                    raise InvalidKey('доля X25519 сервера не 32 байта')
                return x25519(self._priv, server_share)
            curve = P256 if self.group == GROUP_SECP256R1 else P384
            return ecdh_shared(curve, self._priv, server_share)
        except InvalidKey as e:
            raise ProtocolError(f'негодная доля ключа сервера: {e}', alert=ALERT_ILLEGAL_PARAMETER) from None
