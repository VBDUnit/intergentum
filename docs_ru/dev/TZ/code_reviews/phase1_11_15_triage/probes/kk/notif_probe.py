# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import ast, os, re, subprocess, sys
root='/home/user/intergentum'
pat=re.compile(r'^[a-z_]+\.[a-z_]+$')
found={}
for base in ('kernel','launch','modules/bootstrap','sync'):
    for dp,_,fs in os.walk(os.path.join(root,base)):
        for f in fs:
            if not f.endswith('.py'): continue
            p=os.path.join(dp,f)
            src=open(p,encoding='utf-8').read()
            t=ast.parse(src)
            for node in ast.walk(t):
                if isinstance(node, ast.Call):
                    args=list(node.args)
                    for i,a in enumerate(args):
                        if isinstance(a,(ast.Name,ast.Attribute)):
                            nm = a.id if isinstance(a,ast.Name) else a.attr
                            if nm.startswith('SEVERITY_') and i+1<len(args):
                                b=args[i+1]
                                if isinstance(b,ast.Constant) and isinstance(b.value,str) and pat.match(b.value):
                                    found.setdefault(b.value,set()).add(f'{os.path.relpath(p,root)}:{b.lineno}')
                                elif isinstance(b,(ast.Name,ast.Attribute)):
                                    found.setdefault('<const>'+ast.unparse(b),set()).add(f'{os.path.relpath(p,root)}:{b.lineno}')
canon=subprocess.run(['grep','-rhoE',r'[a-z_]+\.[a-z_]+','/home/user/intergentum/docs_ru/canon'],capture_output=True,text=True).stdout.split()
cs=set(canon)
for k in sorted(found):
    if k.startswith('<const>') or k not in cs:
        print(k, sorted(found[k])[:3])
