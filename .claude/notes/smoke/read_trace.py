# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import os, sys, unittest
sys.path.insert(0, '/home/user/fmaos')
from tests.stand.recorder._support import RecorderStandCase
PATH = sys.argv.pop(1)

class Read(RecorderStandCase):
    async def test_read(self):
        info = await self.call('recorder_get_trace_info', PATH)
        print('FRAMES', info['frames'])
        notes = await self.call('recorder_get_records', PATH, ('notification',), 0, 500)
        for r in notes['records']:
            if r.get('severity', '') not in ('INFO',) :
                print('NOTE', r.get('severity'), r.get('code'), str(r.get('payload', ''))[:300])
        added = await self.call('recorder_get_records', PATH, ('message_added',), 0, 1000)
        print('TOTAL ADDED', added['total'])
        for r in added['records']:
            t = str(r)[:400].replace('\n', ' | ')
            if t.startswith('tool:') or 'Constraint:' in t[:200]:
                continue
            print('MSG', r.get('activity'), r.get('author'), t[:260])

if __name__ == '__main__':
    unittest.main()
