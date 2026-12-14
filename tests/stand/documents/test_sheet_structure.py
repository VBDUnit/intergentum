# SPDX-License-Identifier: Apache-2.0
"""Structural edits through the effector and the real script interpreter."""
import io
from xml.etree import ElementTree as ET
import zipfile

from tests.stand.documents._support import DocumentsStandCase, XLSX
from tests.stand.documents.test_tools import _positioned_pdf


def sheet(data):
    with zipfile.ZipFile(io.BytesIO(data)) as book:
        return ET.fromstring(book.read('xl/worksheets/sheet1.xml'))


class PackageTests(DocumentsStandCase):
    async def test_sheet_positions_pay_before_expanding_a_merge(self):
        from modules.documents.lib import microviz
        sheet = ('<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                 '<sheetFormatPr defaultRowHeight="15"/><sheetData><row r="2" hidden="1"/>'
                 '<row r="3" ht="30"/></sheetData><mergeCells><mergeCell ref="A1:B2"/>'
                 '<mergeCell ref="A5:XFD1048576"/></mergeCells></worksheet>')
        budget = microviz.Budget(microviz.Limits())
        grid = microviz.parse_sheet_geometry(sheet, budget=budget, dimensions_only=True)
        self.assertEqual(grid.row_y(1048576), 15 * 1048575)
        self.assertEqual(grid.marker("row", 15*12700, budget=budget), (2, 0))
        self.assertEqual(grid.marker("row", 15*12700*1048575+120, budget=budget), (1048575, 120))
        for area, memory in (("XFD1048576", 512 << 20), ("Z1000", 1 << 20)):
            budget = microviz.Budget(microviz.Limits(max_memory=memory))
            tree = microviz.parse(sheet.replace('XFD1048576', area), budget)
            start = budget.memory_live
            with self.assertRaises(microviz.LimitExceededError):
                microviz.parse_sheet_geometry(tree, budget=budget)
            self.assertEqual(budget.memory_live, start)

    async def test_scene_stroke(self):
        from modules.documents.lib import micropdf, microviz
        for lib in (micropdf, microviz):
            images = []
            for limit in (1, 8):
                ink = lib.Stroke(lib.SolidPaint((0, 0, 0)), 6, miter_limit=limit)
                path = lib.Path([[(30, 95), (50, 25), (70, 95)]], stroke=ink, closed=False)
                codec = lib.SceneJsonWriter()
                scene = lib.Scene([lib.ScenePage(100, 100, [path])])
                page = codec.read(codec.write(scene)).pages[0]
                self.assertEqual(page.items[0].stroke.miter_limit, limit)
                self.assertIn('stroke-miterlimit="%d"' % limit, lib.SceneSvgWriter().write(page))
                images.append(lib.SceneRasterizer().render_page(page)[0])
            self.assertGreater(sum(images[1][3::4]), sum(images[0][3::4]))

    async def test_pdf_budget(self):
        from modules.documents.lib import micropdf as pdf
        data = _positioned_pdf()
        for op, args in [(pdf.merge_pdf, ([data, data],)), (pdf.extract_pdf_pages, (data, [0])),
                         (pdf.split_pdf, (data,))]:
            budget = pdf.Budget(pdf.Limits())
            budget.charge(42)
            self.assertTrue(op(*args, budget=budget))
            self.assertEqual(budget.memory_live, 42)
            self.assertGreater(budget.memory_peak, 42)
            for resource in ('_ticks', '_ceil'):
                starving = pdf.Budget(pdf.Limits())
                setattr(starving, resource, 1)
                with self.assertRaises(pdf.LimitExceededError):
                    op(*args, budget=starving)
                self.assertEqual(starving.memory_live, 0)


class SheetStand(DocumentsStandCase):
    async def test_real_row_commands(self):
        data = self.engine.create('<workbook><sheet name="Data"><md>| 1 |\n| 2 |\n| 3 |</md></sheet></workbook>',
                                  to='xlsx', markup='html')
        for action, expected in [('row', 'A2'), ('clear-row', 'A3')]:
            with self.subTest(action=action):
                source = (self.chunk(data, XLSX, 'xlsx'),)
                at = 'Data!' + action + ':2'
                out = await self.answer('edit_document', file_path=source, at=at)
                self.assertIn(XLSX, [c.type_hint for c in out], getattr(out[0], 'text', ''))
                xml = sheet(await self.body(next(c for c in out if c.type_hint == XLSX)))
                self.assertEqual(xml.findtext('.//{*}c[@r="%s"]/{*}v' % expected), '3')
                self.assertEqual(xml.find('{*}dimension').get('ref'), 'A1:' + expected)
                if action == 'clear-row':
                    self.assertIsNone(xml.find('.//{*}c[@r="A2"]/{*}v'))
                text = await self.text('edit_document', file_path=source, at=at, content='unexpected')
                self.assertIn('content', text)

    def _book(self):
        return self.engine.create('<workbook><sheet name="Data"><table><tr><td>1</td></tr>'
                                  '<tr><td>2</td></tr><tr><td>3</td></tr></table></sheet></workbook>',
                                  to='xlsx', markup='html')

    async def test_part_owner_tracks_tree_identity_and_node_lifetime(self):
        from modules.documents.lib import microooxml as lib
        doc = lib.open(self._book()).edit
        pkg = doc._pkg
        part = doc._sheet_part("Data")
        main = pkg.main_document()
        workbook = pkg.current_tree(main)
        tree = pkg.current_tree(part)
        cell = next(tree.iter_ns(lib.NS['x'], 'c'))

        def lookup_cost():
            before = doc._budget.ticks_left
            self.assertEqual(pkg.part_of(cell), part)
            return before - doc._budget.ticks_left

        cost = lookup_cost()
        self.assertGreater(cost, 0)
        for i in range(64):
            name = 'extra/sample%d.xml' % i
            pkg.set_part(name, b'<root/>', 'application/xml')
            pkg.current_tree(name)
        self.assertEqual(lookup_cost(), cost)
        parent, index = cell.detach()
        with self.assertRaises(lib.MalformedError):
            pkg.part_of(cell)
        cell.parent = parent
        parent.children.insert(index, cell)
        pkg.set_tree(part, tree)
        self.assertEqual(pkg.part_of(cell), part)
        before = pkg.parts[main]
        with self.assertRaisesRegex(lib.MalformedError, "two package parts"):
            pkg.set_tree(main, tree)
        self.assertEqual(pkg.parts[main], before)
        self.assertIs(pkg.current_tree(main), workbook)
        replacement = pkg.xml_tree(part)
        pkg.set_tree(part, replacement)
        self.assertEqual(pkg.part_of(replacement.first_element()), part)
        with self.assertRaises(lib.MalformedError):
            pkg.part_of(cell)
        pkg.set_part(part, pkg.parts[part])
        with self.assertRaises(lib.MalformedError):
            pkg.part_of(replacement)
        extra = pkg.current_tree(name)
        pkg.remove_part(name)
        with self.assertRaises(lib.MalformedError):
            pkg.part_of(extra)
        self.assertEqual(pkg.part_of(workbook.first_element()), main)

    async def test_drawing_markers_and_move_footprint(self):
        from modules.documents.lib import microooxml as lib
        def drawing(anchor):
            doc = lib.open(self._book()).edit
            pkg = doc._pkg
            part = doc._sheet_part("Data")
            ws = pkg.current_tree(part).first_element()
            fragment = pkg.new_fragment()
            target, kind, role = lib.part_spec('xlsx.drawing')
            fragment.add_part(target, kind, '<wsDr xmlns="%s">%s</wsDr>' % (lib.NS['xdr'], anchor))
            rid = fragment.link_part(part, role, target)
            pkg.attach_fragment(fragment)
            ws.children.append(lib._sml_node(ws, 'drawing', [('xmlns:r',lib.NS['r']), ('r:id',rid)]))
            return doc

        start = '<from><col>1</col><row>1</row></from>'
        end = '<to><col>3</col><row>3</row></to>'
        one = '<oneCellAnchor>' + start + '</oneCellAnchor>'
        two = '<twoCellAnchor>' + start + end + '</twoCellAnchor>'
        for anchor, first_safe in [(one, 3), (two, 5), ('<absoluteAnchor/>', 1)]:
            for axis in (0, 1):
                with self.subTest(anchor=anchor, axis=axis):
                    doc = drawing(anchor)
                    doc.shift_sheet("Data", axis, first_safe, 1, delete=False)
                    if first_safe > 1:
                        with self.assertRaisesRegex(lib.UnsupportedError, 'drawing'):
                            doc.shift_sheet("Data", axis, first_safe-1, 1, delete=True)
        for bad in [one.replace(start, start + start), one.replace('<row>', '<row>1</row><row>'),
                    two.replace(end, ''), one.replace('>1<', '>1048576<'), '<unknown/>']:
            with self.subTest(bad=bad), self.assertRaisesRegex(lib.UnsupportedError, 'drawing'):
                drawing(bad).delete_row('Data', 6)
        for offset in (1, 2, 3):
            with self.assertRaisesRegex(lib.UnsupportedError, 'drawing'):
                drawing(two).move_range('Data', (1, 1, 1, 1), offset, offset)
        drawing(two).move_range('Data', (1, 1, 1, 1), 4, 4)

    async def test_removal_is_indivisible_at_every_resource_checkpoint(self):
        from modules.documents.lib import microooxml as lib

        class Interrupted(BaseException):
            pass

        class Meter(lib.Budget):
            point = 0
            limit = None

            def checkpoint(self):
                self.point += 1
                if self.point == self.limit:
                    raise Interrupted()

            def stress(self, n):
                self.checkpoint()
                super().stress(n)

            def charge(self, n):
                self.checkpoint()
                super().charge(n)

        def run(stop=None):
            budget = Meter(lib.Limits())
            package = lib.OpenPackage(budget)
            fragment = package.new_fragment()
            for name in ('book', 'sheet', 'drawing', 'chart', 'shared'):
                fragment.add_part(name, 'application/xml', b'<root/>')
            rid = fragment.link_part('book', 'worksheet', 'sheet')
            fragment.link_part('sheet', 'drawing', 'drawing')
            fragment.link_part('drawing', 'chart', 'chart')
            fragment.link_part('drawing', 'image', 'shared')
            fragment.link_part('book', 'image', 'shared')
            package.attach_fragment(fragment)
            node = package.current_tree('chart')
            original = package.to_bytes()
            baseline = budget.memory_live
            budget.point, budget.limit = 0, stop
            try:
                plan = package.owned_parts('sheet', ('book', rid), {'drawing', 'chart', 'image'})
                package.remove_parts(plan)
            except Interrupted:
                budget.limit = None
                self.assertEqual(budget.memory_live, baseline)
                self.assertEqual(package.part_of(node), 'chart')
                self.assertEqual(package.to_bytes(), original)
            else:
                self.assertIsNone(stop)
                points = budget.point
                self.assertEqual(package.part_names(), ['book', 'shared'])
                self.assertEqual(package.related_part('book', 'image'), 'shared')
                with self.assertRaises(lib.MalformedError):
                    package.part_of(node)
                return points

        count = run()
        self.assertGreater(count, 0)
        for point in range(1, count+1):
            with self.subTest(point=point):
                run(point)

    async def test_structural_dependencies_and_rollback(self):
        from modules.documents.lib import microooxml as lib
        cases = [('autoFilter', 'ref'), ('mergeCell', 'ref'), ('dataValidation', 'sqref'),
                 ('conditionalFormatting', 'sqref'), ('hyperlink', 'ref'), ('drawing', None),
                 ('tablePart', None)]
        for tag, key in cases:
            with self.subTest(tag=tag):
                doc = lib.open(self._book()).edit
                doc.set_cell('Data', 'B1', 42)
                tree = doc._tree(doc._sheet_part('Data'))
                ws = tree.first_element()
                node = lib._sml_node(ws, tag, [(key, 'A1:A3')] if key else [])
                ws.children.append(node)
                before = lib.to_bytes(tree)
                with self.assertRaisesRegex(lib.UnsupportedError, tag):
                    doc.delete_row('Data', 2)
                self.assertEqual(lib.to_bytes(tree), before)
                self.assertEqual(doc.get_cell('Data', 'B1'), 42)
                if key:
                    node.set(key, 'A1')
                    doc.delete_row('Data', 2)
                    self.assertEqual(doc.get_cell('Data', 'A2'), 3)

    async def test_sheet_identity_checks_unresolved_references_before_publication(self):
        from modules.documents.lib import microooxml as lib
        raw = self.engine.create('<workbook><sheet name="Data"><md>| 1 |</md></sheet>'
                                 '<sheet name="Report"><md>| =SUM(1,2) |</md></sheet></workbook>',
                                 to='xlsx', markup='html', formulas=True)
        for formula, blocked in [('INDIRECT(B1)', True), ('NamedRange', True),
                                 ('Data!A1', True), ('SUM(A1:A2)', False), ('"Data!A1"', False)]:
            with self.subTest(formula=formula):
                doc = lib.open(raw).edit
                pkg = doc._pkg
                main = pkg.main_document()
                part = doc._sheet_part("Report")
                cell = next(pkg.current_tree(part).iter_ns(lib.NS['x'], 'f'))
                cell.children[0].text = formula
                link = next(rid for rid, target in doc._workbook_parts('worksheet').items()
                            if target == doc._sheet_part("Data"))
                before = pkg.to_bytes()
                if blocked:
                    with self.assertRaisesRegex(lib.UnsupportedError, 'Report'):
                        doc.check_sheet_rename("Data", "Changed")
                    with self.assertRaisesRegex(lib.UnsupportedError, 'Report'):
                        doc.remove_sheet_parts("Data", (main, link))
                    self.assertEqual(pkg.to_bytes(), before)
                else:
                    doc.check_sheet_rename("Data", "Changed")

    async def test_sheet_ranges_and_literal_dependencies(self):
        from modules.documents.lib import microooxml as lib
        for expression, blocked in [('SUM($A$1:$A$2)', True), ('SUM($A1:A1)', False),
                                    ('INDIRECT("A1")', True), ('UnknownName', True),
                                    ('SUM(Data:Next!B2)', True), ('"Data!A3"', False),
                                    ('SUM(Data!$A$2)', True), ('1.6E-3', False)]:
            with self.subTest(expression=expression):
                doc = lib.open(self._book()).edit
                root = doc._tree(doc._pkg.main_document()).first_element()
                names = lib._sml_node(root, 'definedNames')
                names.children.append(lib._sml_value_node(names, 'definedName', expression,
                                                            [('name', '_xlnm.Print_Area')]))
                root.children.append(names)
                if blocked:
                    with self.assertRaisesRegex(lib.UnsupportedError, 'Print_Area'):
                        doc.delete_row('Data', 2)
                else:
                    doc.delete_row('Data', 2)
                self.assertEqual(doc.get_cell('Data', 'A2'), 2 if blocked else 3)

    async def test_sheet_shift_keeps_cached_results_and_styled_clear(self):
        from modules.documents.lib import microooxml as lib
        html = ('<workbook><sheet name="Source data"><table><tr><td>1</td></tr>'
                '<tr><td style="color:#dd0000">2</td></tr><tr><td>3</td></tr></table></sheet>'
                '<sheet name="Totals"><md>| =SUM(1,2) |</md></sheet></workbook>')
        data = self.engine.create(html, to='xlsx', markup='html', formulas=True)
        for ref, blocked in [('A2', True), ('A1', False)]:
            with self.subTest(ref=ref):
                formula = "SUM('Source data'!$" + ref + ")"
                cached = io.BytesIO()
                with zipfile.ZipFile(io.BytesIO(data)) as book, zipfile.ZipFile(cached, 'w') as out:
                    for part in book.namelist():
                        blob = book.read(part)
                        if part == 'xl/worksheets/sheet2.xml':
                            blob = blob.replace(b'<f>SUM(1,2)</f>',
                                                ('<f>' + formula + '</f><v>' + ref[1] + '</v>').encode())
                        out.writestr(part, blob)
                doc = lib.open(cached.getvalue()).edit
                if blocked:
                    with self.assertRaisesRegex(lib.UnsupportedError, 'Totals!A1'):
                        doc.delete_row('Source data', 2)
                else:
                    doc.delete_row('Source data', 2)
                saved = doc.save()
                self.assertEqual(lib.open(saved).edit.get_cell('Source data', 'A2'), 2 if blocked else 3)
                with zipfile.ZipFile(io.BytesIO(saved)) as result:
                    cell = ET.fromstring(result.read('xl/worksheets/sheet2.xml')).find('.//{*}c')
                    self.assertEqual(cell.findtext('{*}f'), formula)
                    self.assertEqual(cell.findtext('{*}v'), ref[1])
        style = sheet(data).find('.//{*}c[@r="A2"]').get('s')
        self.assertIsNotNone(style)
        doc = lib.open(data).edit
        doc.clear_row('Source data', 2)
        cleared = doc.save()
        self.assertEqual(sheet(cleared).find('.//{*}c[@r="A2"]').get('s'), style)
        self.assertIsNone(lib.open(cleared).edit.get_cell('Source data', 'A2'))
        self.assertEqual(lib.open(cleared).edit.get_cell('Source data', 'A3'), 3)
        with zipfile.ZipFile(io.BytesIO(data)) as old, zipfile.ZipFile(io.BytesIO(cleared)) as result:
            self.assertEqual(result.read('xl/styles.xml'), old.read('xl/styles.xml'))

    async def test_compressed_dimensions_and_row_metadata(self):
        from modules.documents.lib import microooxml as lib
        doc = lib.open(self._book()).edit
        ws = doc._tree(doc._sheet_part('Data')).first_element()
        cols = lib._sml_node(ws, 'cols')
        ws.children.insert(ws.children.index(ws.first_ns(lib._S, 'sheetData')), cols)
        col = lib._sml_node(cols, 'col', [('min', '2'), ('max', '7'), ('hidden', '1'), ('width', '32')])
        cols.children.append(col)
        row = list(ws.iter_ns(lib._S, 'row'))[2]
        row.set('ht', '38')
        row.set('hidden', '1')
        doc.shift_sheet('Data', 1, 4, 2, delete=True)
        doc.shift_sheet('Data', 1, 2, 1, delete=False)
        doc.delete_row('Data', 2)
        doc.clear_row('Data', 2)
        result = sheet(doc.save())
        self.assertEqual(result.find('.//{*}col').attrib,
                         {'min': '3', 'max': '6', 'hidden': '1', 'width': '32'})
        last = result.find('.//{*}row[@r="2"]')
        self.assertEqual((last.get('ht'), last.get('hidden')), ('38', '1'))
        self.assertIsNone(last.find('.//{*}v'))

    async def test_plan_releases_reservations_before_failure_and_success(self):
        from modules.documents.lib import microooxml as lib
        for resource in ('_ticks', '_ceil'):
            doc = lib.open(self._book()).edit
            doc.set_cell('Data', 'B1', 20)
            part = doc._sheet_part('Data')
            tree = doc._tree(part)
            before = lib.to_bytes(tree)
            budget = doc._budget
            initial = budget.memory_live
            setattr(budget, resource, 20 if resource == '_ticks' else initial + 300)
            with self.assertRaises(lib.LimitExceededError):
                doc.delete_row('Data', 1)
            self.assertEqual(lib.to_bytes(tree), before)
            self.assertEqual(budget.memory_live, initial)
        doc = lib.open(self._book()).edit
        doc.get_cell('Data', 'A1')
        initial = doc._budget.memory_live
        doc.delete_row('Data', 1)
        self.assertEqual(doc._budget.memory_live, initial)


class ResourceStand(DocumentsStandCase):
    async def test_qr_refusal_does_not_release_the_callers_memory(self):
        from modules.documents.lib import microqrdetect as qr
        for extra in (0, 5000):
            organism = qr.BuiltinOrganism()
            organism.charge(42)
            organism.ceiling = 42 + extra
            with self.assertRaises(qr.Overload):
                qr.read_all(bytes(64 * 64 * 3), 64, 64, 'bgr8', homeostasis=organism)
            self.assertEqual(organism.cortisol, 42)

    async def test_cancelled_descent_restores_the_parent_depth(self):
        from modules.documents.lib import microimg, microplotlib

        class Interrupted(BaseException):
            pass

        def stop():
            raise Interrupted()

        image = microimg.Homeostasis(microimg.Limits())
        session = microplotlib.Session()
        self.addCleanup(session.end)
        for obj, check in ((image, '_charge_nesting'), (session.organism, '_charge_depth')):
            with self.subTest(kind=type(obj).__name__), obj.descend():
                parent = obj._depth
                from unittest.mock import patch
                with patch.object(type(obj), check, lambda self: stop()):
                    with self.assertRaises(Interrupted), obj.descend():
                        self.fail('nested action started without paying')
                self.assertEqual(obj._depth, parent)
            self.assertEqual(obj._depth, 0)

    async def test_cancelled_series_result_preserves_the_previous_graph(self):
        from modules.documents.lib import microplotlib

        class Interrupted(BaseException):
            pass

        session = microplotlib.Session()
        self.addCleanup(session.end)
        figure, axes = session.subplots()
        line, = axes.plot(['A', 'B'], [1, 2])
        original = figure.to_svg()
        held = session.organism.cortisol
        with self.assertRaises(Interrupted), axes._series_change():
            axes.plot(['B', 'C'], [2, 3], unknown_option=True)
            axes.text(1, 2, 'Temporary')
            raise Interrupted()
        self.assertEqual(session.organism.cortisol, held)
        self.assertEqual(axes.artists, [line])
        self.assertEqual(axes.categories, {'x': {'A': 0, 'B': 1}})
        self.assertFalse(figure.warnings)
        self.assertEqual(figure.to_svg(), original)

    async def test_plot_plain_results_release_construction_memory(self):
        from modules.documents.lib import microplotlib as plot

        session = plot.Session()
        self.addCleanup(session.end)
        org = session.organism
        baseline = org.cortisol
        for _ in range(3):
            self.assertEqual(session.linspace(1, 3, 3), [1, 2, 3])
            self.assertEqual(session.arange(1, 4), [1, 2, 3])
            self.assertEqual(plot.linspace(1, 3, 3, organism=org), [1, 2, 3])
            self.assertEqual(plot.arange(1, 4, organism=org), [1, 2, 3])
            self.assertGreater(plot.math_metrics("x+1", organism=org)[0], 0)
            self.assertIn("<svg", plot.math_to_svg("x+1", organism=org))
            self.assertEqual(org.cortisol, baseline)
        self.assertGreater(org.cortisol_peak, baseline)

    async def test_plot_hue_and_legend_belong_to_the_figure(self):
        from modules.documents.lib import microplotlib as plot

        session = plot.Session()
        self.addCleanup(session.end)
        org = session.organism
        initial = org.cortisol
        fig, ax = session.subplots()
        ax.plot([1, 2], [1, 3])
        ax.legend("upper right")
        held = org.cortisol
        original = fig.to_svg()
        for _ in range(3):
            ax.legend("upper right")
            for method in (session.sns.lineplot, session.sns.scatterplot):
                with self.assertRaises(plot.InputError):
                    method(x=[1, 2], y=[3, 4], hue=['wrong length'], ax=ax)
            self.assertEqual(org.cortisol, held)
            self.assertEqual(fig.to_svg(), original)
        session.sns.scatterplot(x=[1, 2], y=[3, 4], hue=['red', 'blue'], ax=ax)
        self.assertEqual(len(ax.artists), 3)
        fig.close()
        self.assertEqual(org.cortisol, initial)

    async def test_plot_interrupted_group_does_not_publish_partial_series(self):
        from unittest.mock import patch
        from modules.documents.lib import microplotlib as plot

        class Interrupted(BaseException):
            pass

        session = plot.Session()
        self.addCleanup(session.end)
        fig, ax = session.subplots()
        line, = ax.plot([1, 2], [1, 3])
        original = fig.to_svg()
        held = session.organism.cortisol
        old_grid = ax.grid_on
        with patch.object(type(ax), 'legend', side_effect=Interrupted):
            with self.assertRaises(Interrupted):
                session.sns.lineplot(x=[1, 2], y=[2, 3], hue=['red', 'blue'], ax=ax)
        self.assertEqual(ax.artists, [line])
        self.assertEqual(ax.grid_on, old_grid)
        self.assertFalse(ax.legend_on)
        self.assertEqual(session.organism.cortisol, held)
        self.assertEqual(fig.to_svg(), original)

    async def test_decoders_cannot_turn_host_refusal_into_a_missing_image(self):
        from unittest.mock import patch
        from modules.documents.lib import microimg as image, microviz as viz

        class Refused(Exception):
            pass

        refusal = Refused()

        class Budget(viz.Budget):
            def charge(self, n):
                if n == 321:
                    raise refusal
                super().charge(n)

        def decoder(data, *, homeostasis, **options):
            homeostasis.charge(42)
            try:
                homeostasis.alloc_bytes(321)
            except Refused as exc:
                if data == b'tolerant':
                    return None
                raise image.DecodeError("could not decode") from exc

        budget = Budget(viz.Limits())
        org = viz.RenderOrg(budget)
        budget.charge(89)
        with patch.object(viz, 'optional_module', return_value=image):
            for kind, name in [('png', 'decode'), ('svg', 'render_svg')]:
                for source in [b'tolerant', b'<svg width="8" height="8"/>']:
                    with self.subTest(kind=kind, source=source), patch.object(image, name, decoder):
                        with self.assertRaises(Refused) as failure:
                            viz._decode_any(kind, source, org)
                        self.assertIs(failure.exception, refusal)
                        self.assertEqual(budget.memory_live, 89)
            self.assertIsNone(viz._decode_any('png', b'not an image', org))
            self.assertEqual(budget.memory_live, 89)
