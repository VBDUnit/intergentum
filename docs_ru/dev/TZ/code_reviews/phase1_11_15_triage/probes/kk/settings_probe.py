# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import sys, subprocess, re
sys.path.insert(0, '/home/user/intergentum')
import kernel.settings as s
names = {}
for k, v in vars(s).items():
    if k.endswith('_SETTING_SPECS') and isinstance(v, dict) and k != 'EXTRA_SETTING_SPECS':
        for n in v: names[n] = k
canon = subprocess.run(['grep', '-rhoE', r'[a-z_][a-z0-9_]+', '/home/user/intergentum/docs_ru/canon'], capture_output=True, text=True).stdout.split()
cs = set(canon)
for n, grp in sorted(names.items(), key=lambda x: (x[1], x[0])):
    if n not in cs:
        print(grp, n)
