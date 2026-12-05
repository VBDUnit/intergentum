# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import re, subprocess, os
root='/home/user/intergentum'
names={}
for dp,_,fs in os.walk(root+'/kernel'):
    for f in fs:
        if f.endswith('.py'):
            p=os.path.join(dp,f); t=open(p,encoding='utf-8').read()
            for m in re.finditer(r"declare_event_kind\(\s*'([a-z_]+)'",t):
                names[m.group(1)]=os.path.relpath(p,root)+':'+str(t[:m.start()].count('\n')+1)
canon=set(subprocess.run(['grep','-rhoE',r'[a-z_]+',root+'/docs_ru/canon'],capture_output=True,text=True).stdout.split())
cat=set(re.findall(r'[a-z_]+',open(root+'/docs_ru/dev/events_catalog_scopes.md',encoding='utf-8').read()))
print('declared',len(names))
for n,w in sorted(names.items()):
    c = n in canon; k = n in cat
    if not (c and k): print(n, w, 'canon' if c else 'NO-canon', 'catalog' if k else 'NO-catalog')
