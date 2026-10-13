# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import asyncio, os
from kernel.serialization.structural import BODY_FILE_REF, KernelUnpackContext, ForeignFileChangedError
from kernel.transport import TransportClosedError, TransportChannel
from tests.contract.kernel.transport_075._support import (TransportAsyncContractCase, memory_channel_pair, modes,
                                                          payload, QUANTUM, as_module)
from sync.errors import WaitExhaustedError


class Probe(TransportAsyncContractCase):
    async def test_trn01_two_deferred_units_in_one_portion(self):
        kernel = self.make_transport_kernel()
        p1 = self.link_file('l1.bin', seed=1); p2 = self.link_file('l2.bin', seed=2)
        c1 = await self.link_chunk(kernel, p1); c2 = await self.link_chunk(kernel, p2)
        proto = self.native_protocol(kernel, foreign_file_body=BODY_FILE_REF)
        with as_module('tester'):
            d1, h1 = await proto.encode_object_async({'c': c1})
            d2, h2 = await proto.encode_object_async({'c': c2})
            units = proto.decoder().feed(d1 + d2)
            vals = [await u.resolve_async() for u in units]
        print('\nTRN-01 paths:', [v['c'].body_location_atomic().path for v in vals], 'pending:', [u.is_pending for u in units])
        print('TRN-01 bodies retained in protocol context:', len(proto.unpack_context._bodies))
        for h in h1 + h2: h.release()

    async def test_trn02_reader_dies_on_oserror(self):
        class Bad(TransportChannel):
            is_open = True
            async def push_bytes_async(self, data): pass
            async def pop_bytes_async(self): raise OSError(9, 'EBADF')
            async def close_write_async(self): pass
            async def close_async(self): pass
        link = self.transceiver(Bad(), self.native_protocol(None, detached=True))
        await asyncio.sleep(QUANTUM * 3)
        print('\nTRN-02 reader done:', link._reader.done() if hasattr(link._reader, 'done') else link._reader, 'closed:', link.is_closed)
        try:
            await asyncio.wait_for(link.pop_object_async(), 0.3)
            print('TRN-02 pop returned')
        except asyncio.TimeoutError:
            print('TRN-02 pop hangs (timeout 0.3s)')

    async def test_trn03_holds_leak_on_failed_write(self):
        kernel = self.make_transport_kernel()
        p1 = self.link_file('h.bin', seed=3)
        c1 = await self.link_chunk(kernel, p1)
        left, right = memory_channel_pair()
        link = self.transceiver(left, self.native_protocol(kernel, foreign_file_body=BODY_FILE_REF), kernel=kernel)
        await left.close_write_async()
        with as_module('tester'):
            try:
                await link.send_object_async({'c': c1})
            except TransportClosedError as e:
                print('\nTRN-03 send failed:', type(e).__name__)
        print('TRN-03 held after failure:', self.swap_state(kernel).held)

    async def test_ser03_small_foreign_file_tampered(self):
        kernel = self.make_transport_kernel()
        p = self.link_file('small.bin', seed=4, size=500)
        with as_module('tester'):
            c = await self.link_chunk(kernel, p)
        loc = c.body_location_atomic()
        print('\nSER-03 sender placement:', loc.placement)
        # emulate reference from a sender with a larger in-memory threshold: build a FileReference directly
        from kernel.serialization.structural.kinds import FileReference, FILE_FOREIGN
        st = os.stat(p)
        ref = FileReference(FILE_FOREIGN, p, st.st_size, st.st_mtime_ns, None, None)
        self.tamper(p, b'\xff' * 0)
        with open(p, 'r+b') as f: f.write(b'\xff\xff\xff\xff')
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 10_000_000))
        ctx = KernelUnpackContext(kernel)
        with as_module('tester'):
            try:
                ch = await ctx.make_binary_from_file_async(ref, None, 'bin', None, 'x.bin')
                print('SER-03 accepted, placement', ch.body_location_atomic().placement, 'head', bytes(await ch.read_async(0, 4)))
            except ForeignFileChangedError as e:
                print('SER-03 refused', e)

    async def test_trn04_wait_exhausted_on_close(self):
        class Slow(TransportChannel):
            is_open = True
            async def push_bytes_async(self, data): await asyncio.sleep(0.3)
            async def pop_bytes_async(self):
                await asyncio.sleep(QUANTUM); return b''
            async def close_write_async(self): pass
            async def close_async(self): pass
        link = self.transceiver(Slow(), self.native_protocol(None, detached=True))
        t1 = asyncio.ensure_future(link.send_object_async(1))
        await asyncio.sleep(0.01)
        t2 = asyncio.ensure_future(link.send_object_async(2))
        await asyncio.sleep(0.01)
        await link.close_async()
        r = await asyncio.gather(t1, t2, return_exceptions=True)
        print('\nTRN-04', [type(x).__name__ for x in r])
