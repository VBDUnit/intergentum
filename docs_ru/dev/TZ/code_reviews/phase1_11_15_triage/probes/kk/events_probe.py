# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import re, subprocess, os
root='/home/user/intergentum'
src=subprocess.run(['grep','-rhoE',r"declare_event_kind\(\s*'[a-z_]+'",root+'/kernel','--include=*.py'],capture_output=True,text=True).stdout
names=sorted(set(re.findall(r"'([a-z_]+)'",src)))
canon=set(subprocess.run(['grep','-rhoE',r'[a-z_]+',root+'/docs_ru/canon'],capture_output=True,text=True).stdout.split())
cat=set(re.findall(r'[a-z_]+',open(root+'/docs_ru/dev/events_catalog_scopes.md',encoding='utf-8').read()))
print('declared',len(names))
for n in names:
    c = n in canon; k = n in cat
    if not (c and k): print(n, 'canon' if c else '-', 'catalog' if k else '-')
