# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import sys, array, os, tempfile
sys.path.insert(0, '/home/user/intergentum')
from kernel.serialization import kernel_serialize_non_atomic, kernel_deserialize_non_atomic
from kernel.serialization.structural import PackContext, PackModes, DetachedUnpackContext, RECIPIENT_PROCESS_WITHOUT_KERNEL
def rt(v):
    c = PackContext(PackModes(recipient=RECIPIENT_PROCESS_WITHOUT_KERNEL))
    p = c.pack_value_non_atomic(v); c.finish_non_atomic()
    try:
        (b,), _ = kernel_deserialize_non_atomic(kernel_serialize_non_atomic((p,)))
        return DetachedUnpackContext().unpack_value_non_atomic(b)
    except Exception as e:
        return f'ERR {type(e).__name__}: {e}'
k = ('a', 1)
print('SER-01 {k:k}', rt({k: k}))
print('SER-01 {():1,e:()}', rt({(): 1, 'e': ()}))
print('SER-01 [{k},k]', rt([{k}, k]))
print('SER-01 single tuple key', rt({k: 1}))
# SER-04
for n in (10, 20000):
    mv = memoryview(array.array('i', range(n)))
    try:
        (b,), _ = kernel_deserialize_non_atomic(kernel_serialize_non_atomic((mv,)))
        print('SER-04', n, len(b), mv.nbytes)
    except Exception as e:
        print('SER-04', n, 'ERR', type(e).__name__, e)
# SER-02 text decoder without kernel
from kernel.transport import TextTransportProtocol
try:
    print('SER-02 text', TextTransportProtocol(unpack_context=DetachedUnpackContext()).decoder().feed(b'hello\r\n'))
except Exception as e:
    print('SER-02 text ERR', type(e).__name__, e)
# message without id
from kernel.entities.message import Message
try:
    Message([], author=None, identifier=None, time=None); print('SER-02 Message ok')
except Exception as e:
    print('SER-02 Message ERR', type(e).__name__, e)
# Detached chunk from file without id
from kernel.entities.chunks import DetachedBinaryChunk
from kernel.serialization.structural.detached import FileBody
from kernel.serialization.structural.kinds import FileReference, FILE_FOREIGN
d = tempfile.mkdtemp(); p = os.path.join(d, 'f.bin'); open(p, 'wb').write(b'x'*100); st = os.stat(p)
ref = FileReference(FILE_FOREIGN, p, 100, st.st_mtime_ns, None, None)
ch = DetachedBinaryChunk(FileBody(ref, sync_reads=True), type_hint=None, extension='bin', identifier=None)
try:
    print('SER-02 read', bytes(ch.try_read_atomic(0, 10)))
except Exception as e:
    print('SER-02 read ERR', type(e).__name__, e)
try:
    print('SER-02 repr', repr(ch))
except Exception as e:
    print('SER-02 repr ERR', type(e).__name__, e)
