#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Crude formal checker for module architecture docs vs REGLAMENT.
Greps for required sections and markers. Output in English (for Claude's convenience).
THIS IS NOT A GUARANTEE OF CORRECTNESS — see disclaimer at the end of output.
"""
import re, sys, glob, os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS_DIR = os.path.join(ROOT, 'docs_ru', 'canon', 'architecture', 'modules')

REQUIRED_SECTIONS = [
    (r'^## 1\. Имя модуля', 'S1 module name'),
    (r'^## 2\. Назначение', 'S2 purpose'),
    (r'^## 3\. Критичность', 'S3 criticality'),
    (r'^## 4\. Восемь главных функций', 'S4 eight functions (header)'),
    (r'^## 5\. Эмерджентные', 'S5 emergent'),
    (r'^## 6\. Мультимодальный', 'S6 multimodal'),
    (r'^## 7\. Тулы', 'S7 tools'),
    (r'^## 8\. Публичные функции', 'S8 public functions'),
    (r'^## 8а\. Публичные события', 'S8a public events'),
    (r'^## 8б\. Поведение на глобальной паузе', 'S8b pause behavior'),
    (r'^## 9\. Эффекторы', 'S9 effectors'),
    (r'^## 10\. Акты', 'S10 external acts'),
    (r'^## 11\. Утверждения', 'S11 rule assertions'),
    (r'^## 12\. Затенения', 'S12 shadowing'),
    (r'^## 13\. Настройки', 'S13 settings'),
    (r'^## 14\. Глобальные переменные', 'S14 globals'),
    (r'^## 14а\. Оповещения ядра', 'S14a notifications'),
    (r'^## 15\. Meta-ключи', 'S15 meta keys'),
    (r'^## 16\. События', 'S16 events'),
    (r'^## 17\. Ссылки', 'S17 links'),
    (r'^## 18\. TODO', 'S18 todo'),
]

EIGHT_FN_MARKERS = [
    (r'`init\(ctx\)`', 'init(ctx)'),
    (r'`unload\(ctx\)`', 'unload(ctx)'),
    (r'`get_i_state`', 'get_i_state'),
    (r'`get_p_state`', 'get_p_state'),
    (r'`restore_state`', 'restore_state'),
    (r'[Пп]ер-туловая тройка', 'per-tool triple mention'),
]

def check(path):
    t = open(path, encoding='utf-8').read()
    issues = []
    for pat, label in REQUIRED_SECTIONS:
        if not re.search(pat, t, re.M):
            issues.append('missing section: ' + label)
    for pat, label in EIGHT_FN_MARKERS:
        if not re.search(pat, t):
            issues.append('S4 marker absent: ' + label)
    # tools present? then snapshot contract required somewhere
    m = re.search(r'^## 7\. Тулы\n+(.{0,200})', t, re.M | re.S)
    if m and not re.search(r'[Нн]е регистрирует', m.group(1)):
        if 'Снапшот-контракт' not in t:
            issues.append('S7 has tools but no "Снапшот-контракт" block found')
    # 14a should have redaction line
    m = re.search(r'^## 14а\..*?(?=^## |\Z)', t, re.M | re.S)
    if m and 'Redaction' not in m.group(0) and 'redaction' not in m.group(0):
        if 'Оповещений нет' not in m.group(0):  # "no notifications" => redaction not applicable
            issues.append('S14a present but no Redaction line')
    # leftover mech-block from v26.51 mass edit (should be all gone)
    if 'внесение реформ — контракт ВОСЬМИ функций' in t:
        issues.append('stale v26.51/52 mech-block still present (should be dismantled)')
    return issues

def main():
    files = sorted(glob.glob(os.path.join(DOCS_DIR, 'architecture_module_*.md')))
    ok, bad = [], []
    for f in files:
        issues = check(f)
        name = os.path.basename(f)
        if issues:
            bad.append((name, issues))
        else:
            ok.append(name)
    print('=== MODULE DOC FORMAL CHECK ===')
    print('OK (%d):' % len(ok))
    for n in ok:
        print('  [OK] ' + n)
    if bad:
        print('ISSUES (%d):' % len(bad))
        for n, iss in bad:
            print('  [!!] ' + n)
            for i in iss:
                print('       - ' + i)
    print()
    print('DISCLAIMER: This output is NOT a guarantee that module architectures')
    print('are correct. The script checks only simple formalities (section presence,')
    print('marker strings). Content quality, contradictions, and design sanity')
    print('require full human/Claude reading per REGLAMENT.')
    return 1 if bad else 0

# === v26.53-y: extra corpus checks (Opus review #19) ===
import re as _re, os as _os, glob as _glob
POSTFIX_RE = _re.compile(r"kernel_[a-z0-9_]+?\(")
GOOD_POST = ("_atomic(", "_non_atomic(", "_async(", "_long_atomic(")
FILEREF_RE = _re.compile(r"\b(?:architecture|concept)_[0-9]{3}[a-z_]*\.md")
def extra_corpus_checks(root="architecture"):
    bad_post, bad_ref = [], []
    for f in _glob.glob(_os.path.join(root, "**", "*.md"), recursive=True):
        if _os.sep + "archive" + _os.sep in f or _os.sep + "workdocs" + _os.sep in f: continue  # летописи/черновики — история, не канон
        txt = open(f, encoding="utf-8").read()
        for m in POSTFIX_RE.finditer(txt):
            name = m.group(0)
            if not name.endswith(GOOD_POST):
                bad_post.append(f"{_os.path.basename(f)}: {name[:-1]}")
        for m in FILEREF_RE.finditer(txt):
            ref = m.group(0)
            if not (_glob.glob(_os.path.join(ROOT, "docs_ru", "canon", "**", ref), recursive=True)):
                bad_ref.append(f"{_os.path.basename(f)}: {ref}")
    if bad_post:
        print("[extra] kernel_* calls without class postfix:")
        for x in sorted(set(bad_post))[:20]: print("   -", x)
    if bad_ref:
        print("[extra] references to non-existent doc files:")
        for x in sorted(set(bad_ref))[:20]: print("   -", x)
    if not bad_post and not bad_ref:
        print("[extra] postfix + file-reference checks: clean")
    # TODO (cheap, next iteration): meta keys vs concept_120 registry; act/assertion names vs 041/042 catalogs; get_p_state purity statement presence.
try:
    extra_corpus_checks()
except Exception as _e:
    print("[extra] checks failed:", _e)

if __name__ == '__main__':
    try:
        extra_corpus_checks()  # v26.53-y
    except Exception as _e:
        print("[extra] failed:", _e)
    sys.exit(main())


