# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Файл, время и окружение — актами менеджера актов."""


async def read_settings_async(ctx, path):
    stamp = await ctx.kernel_run_act_async('sys.time.now')
    home = await ctx.kernel_run_act_async('sys.env.get', name='HOME')
    text = await ctx.kernel_run_act_async('fs.file.read', path=path)
    return text, stamp, home
