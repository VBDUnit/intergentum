# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Конверт чужого протокола: JSON-RPC пишем не мы, его требует клиент (границa названа каноном)."""
import json

from kernel.lib.serialization_078 import serialize


def build_response_non_atomic(request_id, result):
    envelope = json.dumps({'jsonrpc': '2.0', 'id': request_id, 'result': result})
    return envelope, serialize(result)
