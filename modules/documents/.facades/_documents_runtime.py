# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Shared resource accounting for the three Documents script facades."""

from contextlib import contextmanager

try:
    from typhon_heavy import facade_kit as kit
except ImportError:
    import facade_kit as kit

try:
    import microimg
except ModuleNotFoundError as error:
    if error.name != "microimg":
        raise
    microimg = None
else:
    # Never fall back to probing the host's fonts from a script worker.
    microimg.set_system_fonts(False)


def units(value):
    """Round fractional library costs up to a whole unit for the script host."""
    if type(value) is int:
        return value
    value = float(value)
    if value != value or value > 1e18:
        return 10 ** 18
    return int(-(-value // 1)) if value > 0 else 0


@contextmanager
def temporary(host, size):
    """A rejected charge never becomes a debt to release."""
    host.charge(size)
    try:
        yield
    finally:
        host.release(size)


def read_stream(milieu, stream):
    """Tokens pay for each chunk at read time. Regular Python files do not."""
    host = milieu.organism
    token = isinstance(stream, kit.ScriptFileToken)
    chunks = []
    held = 0
    try:
        while True:
            chunk = kit.script_file_read(stream, 1 << 20)  # bound each read to one MiB
            if not chunk:
                break
            if not token:
                host.charge(len(chunk))
            held += len(chunk)
            host.stress_magnitude(held, 32)
            chunks.append(chunk)
        host.stress(held)
        if len(chunks) == 1:
            return chunks[0]
        if not chunks:
            return b""
        with temporary(host, held):
            return b"".join(chunks)
    finally:
        if held:
            host.release(held)


if microimg is None:
    ImageBudget = None
else:
    class ImageBudget(microimg.Homeostasis):
        """One host for a complete raster operation, including nested scopes."""

        def __init__(self, host):
            self._host = host
            self._held = 0
            self._refusal = None
            super().__init__(microimg.Limits())

        def __enter__(self):
            return self

        def __exit__(self, kind, error, traceback):
            # A decoder may translate arbitrary exceptions to ImageError. Resource
            # exhaustion belongs to the host and must reach it unchanged.
            if self._held:
                self.cortisol = 0
            if self._refusal is not None:
                refusal, self._refusal = self._refusal, None
                raise refusal from None

        def _request(self, operation, amount):
            if self._refusal is not None:
                raise microimg.LimitExceededError("script budget exhausted")
            try:
                operation(amount)
            except Exception as refusal:
                self._refusal = refusal
                raise microimg.LimitExceededError("script budget exhausted") from refusal

        def stress(self, n=1):
            super().stress(n)
            self._request(self._host.stress, units(n))

        @property
        def cortisol(self):
            return self._held

        @cortisol.setter
        def cortisol(self, value):
            delta = value - self._held
            if delta > 0:
                self._request(self._host.charge, delta)
            elif delta < 0:
                self._host.release(-delta)
            self._held = value
