# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Send a complete result to the caller. The host resolves all names and selected inputs."""

from safeshell.commands.base import OutputCommand
from safeshell.declaration import Flag, command, main
from safeshell.executor import CommandFailure


@command(
    "publish_result",
    description="Share one complete result. Pipe bytes to publish_result --name report.zip.",
    flags=[
        Flag("--input", param="selected", takes_value=True, description="Selected input, first is 1"),
        Flag("--file", param="path", takes_value=True, description="Read and share a permitted file"),
        Flag("--text", param="text", takes_value=True, description="Share literal text verbatim"),
        Flag("--name", param="name", takes_value=True, description="File name for piped bytes"),
    ],
)
class PublishResult(OutputCommand):
    @main
    async def run(self, ctx, *, selected=None, path=None, text=None, name=None):
        if sum(x is not None for x in (selected, path, text, name)) != 1:
            raise CommandFailure(1, "Choose one of --input N, --file PATH, --text TEXT or --name NAME.\n")
        if not ctx.terminal_output:
            raise CommandFailure(1, "Use publish_result at the end of the pipeline without output redirection.\n")
        stream = ctx.input
        if not stream.complete:
            fault = stream.fault
            raise CommandFailure(1, f"Incomplete input from {fault.command} (exit {fault.code}). No result sent.\n")
        if name is not None:
            if not stream.present:
                raise CommandFailure(1, "No input stream. Use a pipe or redirect a file into publish_result.\n")
            response = await self.transfer(ctx, "start", name=name, size=len(stream.data), hint=stream.hint)
            step = response["window"]
            for offset in range(0, len(stream.data), step):
                await self.transfer(ctx, "piece", offset=offset, data=stream.data[offset:offset + step])
            await self.transfer(ctx, "finish")
        elif stream.present:
            raise CommandFailure(1, "Use --name NAME for piped bytes, or remove the pipe.\n")
        elif selected is not None:
            await self.transfer(ctx, "input", position=self.position(selected))
        elif text is not None:
            await self.transfer(ctx, "text", text=text)
        else:
            response = await self.transfer(ctx, "file", path=path)
            for _ in range(0, response["size"], response["window"]):
                await self.transfer(ctx, "next")
            await self.transfer(ctx, "finish")
        return 0
