# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
from kernel.entities.chunks import TextChunk
from kernel.multimodal import END_OF_STREAM, EffectorSession


class Frames(EffectorSession):
    def open(self, input=None):
        self.count = int(input.text)
        self.position = 0

    def setup(self, parameters):
        pass

    def next(self):
        if self.position >= self.count:
            return END_OF_STREAM
        self.position += 1
        return TextChunk(f'кадр {self.position - 1}', type_hint='text/plain')


class Empty(EffectorSession):
    def open(self, input=None):
        pass

    def setup(self, parameters):
        pass

    def next(self):
        return END_OF_STREAM


class Same(EffectorSession):
    def open(self, input=None):
        self.item = input
        self.done = False

    def setup(self, parameters):
        pass

    def next(self):
        if self.done:
            return END_OF_STREAM
        self.done = True
        return TextChunk(self.item.text, type_hint='text/plain')
