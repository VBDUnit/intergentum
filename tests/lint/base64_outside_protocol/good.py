# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Граница чужого протокола: inline-данные HTTP-API провайдера приходят и уходят в base64."""
import base64


async def send_image_async(ctx, stream, body):
    payload = base64.b64encode(body).decode('ascii')
    return await ctx.kernel_run_act_async('net.stream.write', stream=stream, data=payload)
