# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Эталоны для тестов фронтенда: блоки 078 читателем ядра → JSON для сверки JS-читателя (tests/frontend/codec078).
argv: корень репозитория, каталог вывода, файлы .bin. Ошибка чтения — {"error": тип}. Оснастка разработки.

Из корня репозитория:
    python3 -I tools/frontend_ref078/dump.py . tests/frontend/snapshot_refs tests/golden/snapshots/*.bin
    python3 -I tools/frontend_ref078/dump.py . tests/frontend/vectors tests/frontend/vectors/*.bin
Golden-кадры поменялись (правка канона) — эталоны снимаются заново этой же командой."""
import sys, os, datetime, decimal, fractions, json
root, out_dir = sys.argv[1], sys.argv[2]
sys.path.insert(0, root)
from kernel.serialization.reader import kernel_deserialize_non_atomic
from kernel.serialization.record import Record

def conv(v):
    if isinstance(v, Record): return {'L': v.label, 'F': [conv(x) for x in v.fields]}
    if isinstance(v, (tuple, list)): return [conv(x) for x in v]
    if isinstance(v, (set, frozenset)): return {'set': sorted([conv(x) for x in v], key=lambda x: json.dumps(x, sort_keys=True))}
    if isinstance(v, dict): return {'map': [[conv(k), conv(x)] for k, x in v.items()]}
    if isinstance(v, (bytes, memoryview)): return {'bytes': bytes(v).hex()}
    if isinstance(v, datetime.datetime):
        aware = v.tzinfo is not None
        epoch = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc) if aware else datetime.datetime(1970, 1, 1)
        d = v - epoch
        return {'dt': str((d.days * 86400 + d.seconds) * 1000000 + d.microseconds), 'aware': aware}
    if isinstance(v, datetime.timedelta): return {'ts': str((v.days * 86400 + v.seconds) * 1000000 + v.microseconds)}
    if isinstance(v, decimal.Decimal): return {'dec': str(v)}
    if isinstance(v, fractions.Fraction): return {'frac': [str(v.numerator), str(v.denominator)]}
    if isinstance(v, bool) or v is None or isinstance(v, str): return v
    if isinstance(v, int): return v if abs(v) <= 2**53 - 1 else {'big': str(v)}
    if isinstance(v, float): return {'f': repr(v)}
    return {'?': repr(v)}

for f in sys.argv[3:]:
    data = open(f, 'rb').read()
    try:
        vals, end = kernel_deserialize_non_atomic(data)
        res = {'end': end, 'len': len(data), 'values': [conv(v) for v in vals]}
    except Exception as e:  # эталон фиксирует сам факт отказа и класс ошибки
        res = {'error': type(e).__name__, 'detail': str(e)}
    name = os.path.basename(f)
    with open(os.path.join(out_dir, name + '.ref.json'), 'w') as o:
        json.dump(res, o, ensure_ascii=False)
    print(name, res.get('error') or f"{len(res['values'])} значений")
