# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import sys, tempfile, os
sys.path.insert(0, '/home/user/intergentum')
from kernel.acts.builtin.fs import binary_scan_signature
d = tempfile.mkdtemp()
p = os.path.join(d, 'f.bin')
with open(p, 'wb') as f: f.write(b'..AB....AB..')
print('forward:', binary_scan_signature(p, b'AB', 5))
print('backward default start:', binary_scan_signature(p, b'AB', 5, False))
print('backward start=len:', binary_scan_signature(p, b'AB', 5, False, 12))
