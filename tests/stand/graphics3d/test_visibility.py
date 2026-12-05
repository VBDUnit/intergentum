# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Server visibility regressions. Real cameras, light payloads and process budget."""
import math
from tests.stand.graphics3d._support import Graphics3dStandCase


class CoverageTest(Graphics3dStandCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        from modules.graphics3d.lib.micro3d_masks import visibility
        self.m = self.m3d
        self.v = visibility
        self.scene = self.m3d.Scene()

    def test_round_and_rectangular_apertures_at_two_depths(self):
        for perspective in (False, True):
            with self.subTest(perspective=perspective):
                lamp = (self.m.SpotLight(cone_outer=math.pi/4) if perspective else
                        self.m.DirectionalLight(beam_radius=1))
                node = self.scene.add_light(lamp)
                view, proj, near, far, _, _ = self.v.light_volume(node)
                for depth in (1, 4):
                    width = depth if perspective else 1
                    p = (.85*width, .85*width, -depth)
                    args = ((p, p), view, proj, near, far)
                    self.assertIn(self.v.projected_box(*args, 'rectangle')[0], self.v.INSIDE)
                    self.assertNotIn(self.v.projected_box(*args, 'circle')[0], self.v.INSIDE)
                    # Partially intersecting bounds with centre beyond the circular aperture.
                    box = ((-.04, .98*width, -depth), (.04, 2*width, -depth))
                    self.assertIn(self.v.projected_box(box, view, proj, near, far, 'circle')[0], self.v.INSIDE)
                p = (0, 0, 4)
                self.assertEqual(self.v.projected_box((p,p), view, proj, near, far, 'circle')[0] in self.v.INSIDE,
                                 not perspective)

    def test_panel_grazing_crossing_and_wide_spot(self):
        for shape in ('rect', 'disk'):
            lamp = self.scene.add_light(self.m.AreaLight(shape=shape))
            volume = self.v.light_volume(lamp)
            for low, high, state in ((0, 1, 'touches emitting plane'), (.001, 1, 'behind emitting plane'),
                                     (-.001, 1, 'in frame'), (-2, -1, 'in frame')):
                box = ((-1, -1, low), (1, 1, high))
                self.assertEqual(self.v.projected_box(box, *volume)[0], state)
        for lamp in (self.m.PointLight(), self.m.AreaLight(two_sided=True),
                     self.m.AreaLight(shape='sphere'), self.m.DirectionalLight(), self.m.SkyLight()):
            self.assertIsNone(self.v.light_volume(self.scene.add_light(lamp)))
        wide = self.v.light_volume(self.scene.add_light(self.m.SpotLight(cone_outer=2)))
        self.assertIn(self.v.projected_box(((2, 0, .1), (3, 0, .1)), *wide)[0], self.v.INSIDE)
        self.assertNotIn(self.v.projected_box(((0, 0, 2), (.1, .1, 3)), *wide)[0], self.v.INSIDE)

    def test_linked_sources_and_parent_pose(self):
        scene = self.scene
        back = scene.add_box(name='near', translation=(0, 0, -4))
        scene.add_box(name='far', translation=(0, 0, 4))
        group = scene.group([back], name='selected')
        mount = scene.group([], name='mount')
        scene.set_transform(mount, rotation=self.m.Quat.from_axis_angle(self.m.Vec3(0, 1, 0), math.pi))
        scene.add_light(self.m.SpotLight(include=[group]), parent=mount, name='spot')
        scene.add_light(self.m.SpotLight(exclude=[group]), parent=mount, name='other')
        scene.add_light(self.m.SpotLight(enabled=False), name='disabled')
        with scene._process() as h:
            report = ' '.join(self.v.LightCoverage(scene, h).warnings(self.v.geometry_boxes(scene)))
        self.assertIn('spot:', report)
        self.assertNotIn('other:', report)
        self.assertNotIn('disabled', report)

    def test_camera_and_light_counts_deduplication_and_settings(self):
        from modules.graphics3d.effectors.scene import check_shots
        from kernel.multimodal import EffectorInputError
        s = self.scene
        s.add_box(name='item', translation=(0, 0, -4))
        lamp = s.add_light(self.m.AreaLight(), name='panel')
        shots = [('camera', s.add_camera(self.m.PerspectiveCamera(), name=name)) for name in ('Left', 'Right')]
        p = dict(width=120, height=80)
        def report(**options):
            return ' '.join(check_shots(s, {**p, **options}, shots, 'frames'))
        self.assertEqual(report(), '')
        s.set_transform(lamp, translation=(0, 0, -8))
        self.assertEqual(report().count('panel:'), 1)
        for override in ({'light_coverage_warnings': False}, {'markup': True}, {'engine': 'WORKBENCH'}):
            self.assertEqual(report(**override), '')
        s.add_box(name='outside', translation=(0,0,4))
        self.assertIn('Only item may be in frame', report())
        for _, camera in shots:
            s.set_transform(camera, translation=(0, 0, -20))
        with self.assertRaisesRegex(EffectorInputError, 'stopped before sampling'):
            report()
        self.assertIn('2/2 objects outside frame', report(reject_empty_frame=False))

    def test_only_floor_unknown_lenses_and_ordinary_partial_framing(self):
        from modules.graphics3d.effectors.scene import check_shots
        s = self.scene
        camera = s.add_camera(self.m.PerspectiveCamera(), name='Hero', translation=(0, 2, 0))
        plane = s.add_plane(width=50, depth=50, name='Stage')
        s.add_box(name='offscreen', translation=(15, 2, 10))
        def report(node):
            return ' '.join(check_shots(s, dict(width=120, height=80), [('camera', node)], 'frames'))
        self.assertIn('possibly the floor', report(camera))
        self.assertEqual(report(s.add_camera(self.m.PanoramaCamera(), name='Pano')), '')
        s.add_box(name='subject', translation=(0, 2, -4))
        self.assertEqual(report(camera), '')
        with s._process() as budget:
            scan = self.v.LightCoverage(s, budget)
            self.assertEqual(scan.warnings([(plane, None)]), [])

    def test_one_of_many_and_incomplete_scan(self):
        s = self.scene
        s.add_box(name='actor', translation=(0, 0, -4))
        s.add_box(name='background', translation=(10, 0, -4))
        s.add_light(self.m.SpotLight(), name='accent')
        with s._process() as h:
            boxes = self.v.geometry_boxes(s)
            scan = self.v.LightCoverage(s, h)
            self.assertIn('only actor of 2', ' '.join(scan.warnings(boxes)))
            scan.remaining = 1
            self.assertEqual(len(notes := scan.warnings(boxes)), 1)
            self.assertIn('incomplete', notes[0])
