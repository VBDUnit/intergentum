#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Карта мета-ключей: реестр 120 vs фактические упоминания в корпусе.
Выводит: ключи 120 (область/статус), упоминания по докам, НЕУЧТЁННЫЕ в 120."""
import re, glob, collections, sys
reg = open('concept/concept/concept_120_meta_keys_registry.md', encoding='utf-8').read()
reg_keys = {}
for m in re.finditer(r'^\|\s*`([a-z_]+(?:\.[a-z_]+)?)`\s*\|(.+)$', reg, re.M):
    cells = [c.strip() for c in m.group(2).split('|')]
    reg_keys[m.group(1)] = cells
corpus = {}
skip = re.compile(r'^(kernel_|ctx\.|os\.|sys\.|platform\.|asyncio|self\.|np\.|json\.|main\.py|pyproject)')
key_pat = re.compile(r'`([a-z][a-z0-9_]*\.[a-z][a-z0-9_]*)`')
for f in glob.glob('architecture/**/*.md', recursive=True):
    if '/workdocs/' in f or 'appendix' in f: continue
    t = open(f, encoding='utf-8').read()
    for m in key_pat.finditer(t):
        k = m.group(1)
        if skip.match(k) or k.endswith('.py') or k.endswith('.md') or k.endswith('.toml'): continue
        corpus.setdefault(k, set()).add(f.split('/')[-1].replace('architecture_module_','').replace('architecture_','').replace('.md',''))
unreg = {k:v for k,v in corpus.items() if k not in reg_keys and not any(k.startswith(p+'.') for p in ('project','tool'))}
print(f"# 120: {len(reg_keys)} ключей; корпус: {len(corpus)} кандидатов вида module.key; НЕУЧТЁННЫХ: {len(unreg)}")
print("\n## НЕУЧТЁННЫЕ в 120 (упоминаются в доках):")
for k in sorted(unreg): print(f"  {k}  <- {', '.join(sorted(unreg[k])[:5])}")
print("\n## Ключи 120 со статусом 'предл.' или ⚠:")
for k, cells in reg_keys.items():
    row = ' | '.join(cells)
    if 'предл' in row or '⚠' in row: print(f"  {k}: {row[:220]}")
