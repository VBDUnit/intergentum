# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import os, sys, unittest
sys.path.insert(0, '/home/user/fmaos')
from tests.stand.recorder._support import RecorderStandCase
PATH = sys.argv.pop(1); WHO = sys.argv.pop(1); IDX = int(sys.argv.pop(1))
class Read(RecorderStandCase):
    async def test_read(self):
        info = await self.call('recorder_get_trace_info', PATH)
        n = info['frames'] + IDX if IDX < 0 else IDX
        f = await self.call('recorder_get_frame', PATH, n, True, ('type', 'answer', 'recognizer.refused', 'skill_name'))
        for aid, feed in f['feeds'].items():
            if WHO in aid:
                for m in feed:
                    t = (m.get('text') or '')
                    if (m.get('meta') or {}).get('type') == 'tool': continue
                    print('M', m.get('author','')[:30], m.get('meta'), t[:500].replace('\n',' | '))
if __name__ == '__main__':
    unittest.main()
