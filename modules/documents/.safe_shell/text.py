# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Чтение документов из SafeShell. Пути проходят файловую дверь оболочки."""
from safeshell.declaration import Flag, command, host, main
from safeshell.executor import CommandFailure


class _DocumentFiles:
    @host('read')
    async def read(self, access, path):
        try:
            return {'data': access.read(path)}
        except OSError as error:
            return {'error': error.strerror or type(error).__name__}

    @host('write')
    async def write(self, access, destination):
        try:
            access.write(destination['path'], destination['data'])
        except OSError as error:
            return error.strerror or type(error).__name__
        return ''

    async def input_bytes(self, ctx, path):
        if not path or path == '-':
            data = bytes(ctx.data or b'')
            if data:
                return data
            raise CommandFailure(1, 'No input document.\n')
        answer = await ctx.channel.call('read', path)
        if 'error' in answer:
            raise CommandFailure(1, f'{path}: {answer["error"]}\n')
        return bytes(answer['data'])

    async def output_bytes(self, ctx, path, content):
        data = content.encode('utf-8') if isinstance(content, str) else content
        if not path or path == '-':
            ctx.write(data)
            return
        error = await ctx.channel.call('write', {'path': path, 'data': data})
        if error:
            raise CommandFailure(2, f'{path}: {error}\n')


def _open_document(data, lib, *, required=None, registry=None):
    limits = lib.Limits(pdf_media=False)
    try:
        document = lib.open(data, limits=limits, registry=registry)
    except lib.MicroError as error:
        raise CommandFailure(1, f'Cannot open document: {error}\n') from None
    if required is not None and document.format != required:
        raise CommandFailure(1, f'Expected a {required.upper()} document.\n')
    return document


def _page_number(value, default):
    if value is None:
        return default
    if not value.isascii() or not value.isdecimal() or len(value) > 12 or int(value) < 1:
        raise CommandFailure(1, f'Invalid page number: {value}\n')
    return int(value)


def _page_range(count, first, last):
    low, high = _page_number(first, 1), _page_number(last, count)
    if not 1 <= low <= high <= count:
        raise CommandFailure(1, f'Pages {low}–{high} are outside the document ({count} pages).\n')
    return range(low, high + 1)


_RANGE_FLAGS = [
    Flag('-f', param='first', takes_value=True, description='First physical page, from 1'),
    Flag('-l', param='last', takes_value=True, description='Last physical page, inclusive'),
]


@command('pdftotext',
         description='Extract PDF text. pdftotext [-layout] [-f first] [-l last] input.pdf [output.txt|-]. '
                     'With a filename and no destination, writes a .txt next to the input.',
         flags=[*_RANGE_FLAGS, Flag('-layout', param='layout', description='Keep physical column spacing')],
         hint='text/plain')
class PdfToText(_DocumentFiles):
    @main
    async def run(self, ctx, source=None, destination=None, first=None, last=None, layout=False):
        from dataclasses import replace
        import microread

        data = await self.input_bytes(ctx, source)
        document = _open_document(data, microread, required='pdf')
        try:
            document.limits = replace(document.limits, source_numbers=_page_range(document.source_unit_count(), first, last),
                                      source_boundaries=True, pdf_text_layout=layout)
            pages = []
            for block in document.blocks:
                if isinstance(block, microread.SourceUnit):
                    pages.append([])
                elif isinstance(block, microread.TextBlock):
                    pages[-1].append(block.markdown)
        except microread.MicroError as error:
            raise CommandFailure(1, f'Cannot extract PDF text: {error}\n') from None
        if destination is None and source and source != '-':
            destination = source[:-4] + '.txt' if source.casefold().endswith('.pdf') else source + '.txt'
        separator = '\n' if layout else '\n\n'
        text = ''.join(separator.join(parts) + '\n\f' for parts in pages)
        await self.output_bytes(ctx, destination, text)
        return 0


@command('pdfinfo', description='Read the page count, file size and available document metadata: pdfinfo input.pdf.',
         hint='text/plain')
class PdfInfo(_DocumentFiles):
    @main
    async def run(self, ctx, source=None):
        import microread

        data = await self.input_bytes(ctx, source)
        document = _open_document(data, microread, required='pdf')
        try:
            info = microread.pdf_metadata(document)
        except microread.MicroError as error:
            raise CommandFailure(1, f'Cannot read PDF metadata: {error}\n') from None
        for key in ('title', 'author', 'subject', 'creator', 'producer'):
            if info.get(key):
                text = ' '.join(info[key].split())
                ctx.write(f'{key.title() + ":":17}{text}\n')
        ctx.write(f'Pages:           {info["pages"]}\n'
                  f'Encrypted:       {"yes" if info["encrypted"] else "no"}\n'
                  f'File size:       {info["file_size"]} bytes\n'
                  f'PDF version:     {info["version"]}\n')
        return 0


@command('markitdown', description='Convert PDF, DOCX, XLSX or PPTX to Markdown. Use -o for a file.',
         flags=[Flag('-o', '--output', param='output', takes_value=True, description='Markdown output file or -')],
         hint='text/markdown')
class MarkItDown(_DocumentFiles):
    @main
    async def run(self, ctx, source=None, output=None):
        import microread

        document = _open_document(await self.input_bytes(ctx, source), microread)
        try:
            text = document.markdown()
        except microread.MicroError as error:
            raise CommandFailure(1, f'Cannot convert document: {error}\n') from None
        await self.output_bytes(ctx, output, text + '\n')
        return 0


@command('pdfunite', description='Merge PDF files in the given order: pdfunite first.pdf second.pdf output.pdf.')
class PdfUnite(_DocumentFiles):
    @main
    async def run(self, ctx, *paths):
        import micropdf

        if len(paths) < 2 or '-' in paths:
            raise CommandFailure(1, 'Give the input PDF files followed by the output filename.\n')
        sources = [(await self.input_bytes(ctx, path), None) for path in paths[:-1]]
        try:
            output = micropdf.merge_pdf(sources)
        except micropdf.MicroError as error:
            raise CommandFailure(1, f'Cannot merge PDF files: {error}\n') from None
        await self.output_bytes(ctx, paths[-1], output)
        return 0


@command('pdfseparate', description='Extract single-page PDFs: pdfseparate [-f first] [-l last] input.pdf page-%d.pdf.',
         flags=_RANGE_FLAGS)
class PdfSeparate(_DocumentFiles):
    @main
    async def run(self, ctx, source=None, pattern=None, first=None, last=None):
        import microread
        import micropdf

        if not pattern or pattern.count('%d') != 1 or pattern.count('%') != 1:
            raise CommandFailure(1, 'The output filename must contain one %d for the source page number.\n')
        data = await self.input_bytes(ctx, source)
        document = _open_document(data, microread, required='pdf')
        try:
            pages = _page_range(document.source_unit_count(), first, last)
            outputs = micropdf.split_pdf(data, [str(number) for number in pages])
        except microread.MicroError as error:
            raise CommandFailure(1, f'Cannot read the PDF page range: {error}\n') from None
        except micropdf.MicroError as error:
            raise CommandFailure(1, f'Cannot separate PDF pages: {error}\n') from None
        written = 0
        for number, output in zip(pages, outputs):
            target = pattern.replace('%d', str(number))
            try:
                await self.output_bytes(ctx, target, output)
            except CommandFailure:
                ctx.write_error(f'Wrote {written} pages before page {number}.\n')
                raise
            written += 1
        return 0


_DPI = Flag('-r', param='dpi', takes_value=True, description='Raster resolution in DPI')
_PNG = Flag('-png', param='png', description='Write PNG')
_SINGLE = Flag('-singlefile', param='single', description='Write the first selected page without a page suffix')


def _raster_payload(raster, png):
    import microimg

    frame = microimg.make_frame(raster.width, raster.height, 'bgra8', raster.bgra)
    return _encode_sample(frame, png, microimg)


def _encode_sample(frame, png, microimg):
    if png:
        return microimg.encode_png(frame)
    bgr = microimg.convert(frame, 'bgr8')
    pixels = bytearray(bgr.data)
    pixels[0::3], pixels[2::3] = pixels[2::3], pixels[0::3]
    return f'P6\n{bgr.width} {bgr.height}\n255\n'.encode('ascii') + pixels


class _PdfDrawing(_DocumentFiles):
    async def render_pages(self, ctx, source, target, first, last, dpi, png, single):
        import microimg
        import micropdf

        if not target or target == '-':
            raise CommandFailure(1, 'Give an output filename prefix.\n')
        dpi = _page_number(dpi, 150)
        # PDF rendering is budgeted by the library. Reject values beyond the
        # integer raster resolution used by the other render entry points.
        if dpi > 1200:
            raise CommandFailure(1, 'Resolution must be between 1 and 1200 DPI.\n')
        document = await self.open_pdf(ctx, source)
        count = len(document.pages)
        pages = _page_range(count, first, last)
        width = len(str(count))
        suffix = 'png' if png else 'ppm'
        written = 0
        try:
            for number in pages:
                payload = _raster_payload(document.pages[number - 1].render(dpi=dpi), png)
                name = f'{target}.{suffix}' if single else f'{target}-{number:0{width}d}.{suffix}'
                await self.output_bytes(ctx, name, payload)
                written += 1
                if single:
                    break
        except (micropdf.MicroError, microimg.ImageError, CommandFailure) as error:
            raise CommandFailure(2, f'Wrote {written} page files. {error}\n') from None
        return 0

    async def open_pdf(self, ctx, source):
        import micropdf

        data = await self.input_bytes(ctx, source)
        try:
            doc = micropdf.open(data)
            if doc.format != 'pdf':
                raise CommandFailure(1, 'Expected a PDF document.\n')
            return doc
        except micropdf.MicroError as error:
            raise CommandFailure(1, f'Cannot open PDF: {error}\n') from None


@command('pdftoppm', description='Render PDF pages to PPM or PNG. pdftoppm [-png] [-r dpi] input.pdf output-prefix.',
         flags=[*_RANGE_FLAGS, _DPI, _PNG, _SINGLE])
class PdfToPpm(_PdfDrawing):
    @main
    async def run(self, ctx, source=None, target=None, first=None, last=None, dpi=None, png=False, single=False):
        return await self.render_pages(ctx, source, target, first, last, dpi, png, single)


@command('pdftocairo',
         description='Render PDF to PNG or SVG, or copy a PDF page range. SVG accepts one page.',
         flags=[*_RANGE_FLAGS, _DPI, _PNG, _SINGLE,
                Flag('-svg', param='svg', description='Write SVG'),
                Flag('-pdf', param='pdf', description='Write PDF'),
                Flag('--text-to-path', param='curves', description='Use glyph outlines in SVG')])
class PdfToCairo(_PdfDrawing):
    @main
    async def run(self, ctx, source=None, target=None, first=None, last=None, dpi=None, png=False, single=False,
                  svg=False, pdf=False, curves=False):
        import micropdf

        if sum((png, svg, pdf)) != 1 or (curves and not svg) or ((dpi or single) and not png):
            raise CommandFailure(1, 'Choose -png, -svg or -pdf. Use DPI and -singlefile with PNG, glyph paths with SVG.\n')
        if png:
            return await self.render_pages(ctx, source, target, first, last, dpi, True, single)
        document = await self.open_pdf(ctx, source)
        pages = _page_range(len(document.pages), first, last)
        try:
            if svg:
                if len(pages) != 1:
                    raise CommandFailure(1, 'Select one SVG page with -f and -l.\n')
                payload = document.pages[pages.start - 1].svg(glyphs='curves' if curves else 'text')
            else:
                payload = micropdf.extract_pdf_pages(document.bytes, f'{pages.start}-{pages.stop - 1}')
        except micropdf.MicroError as error:
            raise CommandFailure(1, f'Cannot produce output: {error}\n') from None
        await self.output_bytes(ctx, target, payload)
        return 0


@command('pdfimages', description='Save embedded image bodies by physical page. pdfimages [-j|-png] input.pdf prefix.',
         flags=[*_RANGE_FLAGS, _PNG, Flag('-j', param='jpeg', description='Preserve original JPEG bytes')])
class PdfImages(_DocumentFiles):
    @main
    async def run(self, ctx, source=None, target=None, first=None, last=None, png=False, jpeg=False):
        from contextlib import closing
        from dataclasses import replace
        import microimg
        import microread

        if not target or target == '-' or (png and jpeg):
            raise CommandFailure(1, 'Give an output filename prefix and at most one of -j or -png.\n')
        document = _open_document(await self.input_bytes(ctx, source), microread, required='pdf')
        document.limits = replace(document.limits, source_numbers=_page_range(document.source_unit_count(), first, last),
                                  pdf_media=True, pdf_image_bitmaps=True)
        written = 0
        try:
            with closing(document.iter_blocks()) as blocks:
                for block in blocks:
                    if not isinstance(block, microread.ImageBlock):
                        continue
                    if jpeg and block.format_hint == 'image/jpeg':
                        data, extension = block.data, 'jpg'
                    else:
                        frame = self._frame(block, microimg)
                        data, extension = _encode_sample(frame, png, microimg), 'png' if png else 'ppm'
                    await self.output_bytes(ctx, f'{target}-{written:03d}.{extension}', data)
                    written += 1
        except (microread.MicroError, microimg.ImageError, CommandFailure) as error:
            raise CommandFailure(2, f'Wrote {written} image files. {error}\n') from None
        return 0


    def _frame(self, block, microimg):
        if block.format_hint == 'raw-bgra':
            return microimg.make_frame(block.details['width'], block.details['height'], 'bgra8', block.data)
        return microimg.decode(block.data)

_OFFICE_FORMATS = ('docx', 'pptx', 'xlsx')
_TEXT_FORMATS = ('markdown', 'html')
_FORMAT_ALIASES = {'md': 'markdown', 'htm': 'html'}


def _format_name(explicit, path, default=None):
    name = explicit or (path.rpartition('.')[2] if path and '.' in path else '') or default
    return _FORMAT_ALIASES.get(name.casefold(), name.casefold()) if name else None


@command('pandoc',
         description='Convert UTF-8 Markdown or HTML to DOCX/PDF, HTML to PPTX/XLSX, '
                     'or a document to logical Markdown/HTML (Word body). Choose input and output with -f and -t. '
                     'Use --standard for a named GOST profile.',
         flags=[Flag('-f', '--from', param='source_format', takes_value=True, description='Input format'),
                Flag('-t', '--to', param='target_format', takes_value=True, description='Output format'),
                Flag('-o', '--output', param='target', takes_value=True, description='Output filename or -'),
                Flag('--standard', param='standard', takes_value=True, description='GOST profile for DOCX or PDF')])
class Pandoc(_DocumentFiles):
    @main
    async def run(self, ctx, source=None, source_format=None, target_format=None, target=None, standard=None):
        import microooxml
        import micropdf
        import microread

        input_format = _format_name(source_format, source, 'markdown')
        output_format = _format_name(target_format, target, 'html')
        standard = standard.casefold() if standard else None
        if standard and standard not in micropdf.PROFILES:
            raise CommandFailure(1, 'Choose a --standard from ' + ', '.join(micropdf.PROFILES) + '.\n')
        if standard and output_format not in ('docx', 'pdf'):
            raise CommandFailure(1, '--standard applies to DOCX and PDF output.\n')
        data = await self.input_bytes(ctx, source)
        warnings = []
        try:
            if input_format in _TEXT_FORMATS:
                text = data.decode('utf-8-sig')
            elif input_format in (*_OFFICE_FORMATS, 'pdf'):
                registry = type(microread.REGISTRY)()
                registry.merge(microread.REGISTRY)
                registry.merge(microooxml.REGISTRY)
                document = _open_document(data, microread, required=input_format, registry=registry)
                input_format = 'html' if output_format == 'html' else 'markdown'
                text = document.html() if input_format == 'html' else document.markdown()
            else:
                raise CommandFailure(1, f'Unsupported input format: {input_format}.\n')
            if output_format == 'markdown' and input_format == 'markdown':
                payload = text
            elif output_format == 'html' and input_format == 'markdown':
                payload = microooxml.REGISTRY.need('markup', 'markdown').to_html(text, None, microooxml.Budget(microooxml.DEFAULT))
            elif output_format == 'html' and input_format == 'html':
                payload = text
            elif output_format in ('docx', 'pdf') or (output_format in ('pptx', 'xlsx') and input_format == 'html'):
                library = micropdf if output_format == 'pdf' else microooxml
                created = library.create(output_format, profile=standard, require_complete=True,
                                         formulas=False if output_format == 'xlsx' else None, **{input_format: text})
                payload = created.bytes
                warnings = created.warnings
            else:
                raise CommandFailure(1, f'Cannot convert {input_format} to {output_format} with these flags.\n')
        except (UnicodeError, microread.MicroError, micropdf.MicroError, microooxml.MicroError) as error:
            raise CommandFailure(1, f'Cannot convert document: {error}\n') from None
        await self.output_bytes(ctx, target, payload)
        for warning in warnings:
            ctx.write_error(str(warning) + '\n')
        return 0


_OFFICE_FLAGS = [
    Flag('--headless', param='headless', description='Run without an interactive window'),
    Flag('--convert-to', param='target_format', takes_value=True, description='Output format: pdf'),
    Flag('--outdir', param='directory', takes_value=True, description='Output directory'),
]


class _OfficeToPdf(_DocumentFiles):
    async def convert(self, ctx, paths, headless, target_format, directory):
        import microviz

        if not headless or target_format != 'pdf' or not paths or '-' in paths:
            raise CommandFailure(1, 'Use --headless --convert-to pdf with DOCX, PPTX or XLSX filenames.\n')
        written = 0
        for source in paths:
            try:
                data = await self.input_bytes(ctx, source)
                document = microviz.open(data)
                if document.format not in _OFFICE_FORMATS:
                    raise CommandFailure(1, f'{source}: expected DOCX, PPTX or XLSX.\n')
                view = microviz.REGISTRY.need('view', document.format)
                result = view.pdf(document)
                stem = source.replace('\\', '/').rsplit('/', 1)[-1].rsplit('.', 1)[0]
                path = f'{directory.rstrip("/")}/{stem}.pdf' if directory else f'{stem}.pdf'
                await self.output_bytes(ctx, path, result)
                for warning in document.warnings:
                    ctx.write_error(f'{source}: {warning}\n')
                written += 1
            except (microviz.MicroError, CommandFailure) as error:
                raise CommandFailure(2, f'Wrote {written} PDF files. {error}\n') from None
        return 0


@command('libreoffice', description='Convert DOCX, PPTX and XLSX to PDF with --headless --convert-to pdf.',
         flags=_OFFICE_FLAGS)
class LibreOffice(_OfficeToPdf):
    @main
    async def run(self, ctx, *paths, headless=False, target_format=None, directory=None):
        return await self.convert(ctx, paths, headless, target_format, directory)


@command('soffice', description='Convert DOCX, PPTX and XLSX to PDF with --headless --convert-to pdf.',
         flags=_OFFICE_FLAGS)
class Soffice(_OfficeToPdf):
    @main
    async def run(self, ctx, *paths, headless=False, target_format=None, directory=None):
        return await self.convert(ctx, paths, headless, target_format, directory)


@command('qpdf',
         description='Merge with --empty --pages, select with input.pdf --pages . RANGE -- output.pdf, '
                     'or split into page files with --split-pages=1 and an output pattern containing %d.',
         flags=[Flag('--empty', param='empty', description='Start the merge with an empty document'),
                Flag('--pages', param='pages', description='Select source files or a range'),
                Flag('--split-pages', param='split', takes_value=True, description='Pages per output file: 1')])
class Qpdf(_DocumentFiles):
    @main
    async def run(self, ctx, *paths, empty=False, pages=False, split=None):
        import micropdf

        if split == '1' and not (pages or empty) and len(paths) == 2:
            return await PdfSeparate().run(ctx, *paths)
        if empty and pages and split is None and len(paths) >= 2:
            return await PdfUnite().run(ctx, *paths)
        if pages and not empty and split is None and len(paths) == 4 and paths[1] == '.':
            source, _, pages_spec, target = paths
            data = await self.input_bytes(ctx, source)
            try:
                result = micropdf.extract_pdf_pages(data, pages_spec)
            except micropdf.MicroError as error:
                raise CommandFailure(1, f'Cannot select PDF pages: {error}\n') from None
            await self.output_bytes(ctx, target, result)
            return 0
        raise CommandFailure(1, 'Use --help for the supported merge, range and single-page forms.\n')
