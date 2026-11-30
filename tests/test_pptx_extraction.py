"""Synthetic PowerPoint attachment fixtures; no real school data."""
import io
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile
from xml.sax.saxutils import escape

import parentmail_watch as watcher
from test_image_ocr import notice_image

MIME = 'application/vnd.openxmlformats-officedocument.presentationml.presentation'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
P = 'http://schemas.openxmlformats.org/presentationml/2006/main'
A = 'http://schemas.openxmlformats.org/drawingml/2006/main'


def relationships(entries):
    items = ''.join(f'<Relationship Id="{i}" Type="{R}/{kind}" Target="{escape(target)}" {mode}/>'
                    for i, kind, target, mode in entries)
    return f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{items}</Relationships>'


def deck(slides, images=(), image_rels=(), *, background='', strict=False):
    output = io.BytesIO()
    def xml(path, value):
        if strict:
            for old, new in ((P, 'presentationml/main'), (A, 'drawingml/main'), (R, 'officeDocument/relationships')):
                value = value.replace(old, 'http://purl.oclc.org/ooxml/' + new)
        archive.writestr(path, value)

    with ZipFile(output, 'w') as archive:
        ids = ''.join(f'<p:sldId id="{256 + i}" r:id="s{i}"/>' for i in range(len(slides)))
        xml('ppt/presentation.xml', f'<p:presentation xmlns:p="{P}" xmlns:r="{R}"><p:sldIdLst>{ids}</p:sldIdLst></p:presentation>')
        entries = []
        for i, (number, shapes) in enumerate(slides):
            path = f'slides/slide{number}.xml'
            entries.append((f's{i}', 'slide', path, ''))
            xml('ppt/' + path, f'<p:sld xmlns:p="{P}" xmlns:a="{A}" xmlns:r="{R}"><p:cSld>{background}<p:spTree>{shapes}</p:spTree></p:cSld></p:sld>')
            if image_rels:
                xml(f'ppt/slides/_rels/slide{number}.xml.rels', relationships(image_rels))
        xml('ppt/_rels/presentation.xml.rels', relationships(entries))
        for path, payload in images:
            archive.writestr(path, payload)
    return output.getvalue()


def shape(*runs):
    body = ''.join(f'<a:r><a:t>{escape(s)}</a:t></a:r>' for s in runs)
    return f'<p:sp><p:txBody><a:p>{body}</a:p></p:txBody></p:sp>'


def picture(rid):
    return f'<p:pic><p:blipFill><a:blip r:embed="{rid}"/></p:blipFill></p:pic>'


class PowerPointAttachmentTests(unittest.TestCase):
    def test_native_text_does_not_decode_literal_html_entities_twice(self):
        data = deck([(1, shape('Write &#49; exactly'))])
        raw, method = watcher.extract_attachment_text(data, 'notice.pptx', MIME)
        self.assertEqual(method, 'pptx-ooxml')
        self.assertIn('Write &#49; exactly', raw)

    def test_known_compatibility_choice_supersedes_fallback(self):
        shape_xml = ('<mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006">'
                     '<mc:Choice Requires="a">' + shape('Read this') + '</mc:Choice>'
                     '<mc:Fallback>' + shape('Not this') + '</mc:Fallback></mc:AlternateContent>')
        raw, method = watcher.extract_attachment_text(deck([(1, shape_xml)]), 'notice.pptx', MIME)
        self.assertEqual(method, 'pptx-ooxml')
        self.assertIn('Read this', raw)
        self.assertNotIn('Not this', raw)

    @unittest.skipUnless(shutil.which('tesseract'), 'Tesseract required for image OCR')
    def test_unknown_compatibility_choice_uses_raster_fallback(self):
        shape_xml = ('<mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
                     'xmlns:x="urn:synthetic:unsupported">'
                     '<mc:Choice Requires="x"><x:unsupported/></mc:Choice>'
                     '<mc:Fallback>' + picture('pic') + '</mc:Fallback></mc:AlternateContent>')
        data = deck([(1, shape_xml)], [('ppt/media/notice.png', notice_image('PNG', 'LIBRARY CLOSED'))],
                    [('pic', 'image', '../media/notice.png', '')])
        raw, method = watcher.extract_attachment_text(data, 'notice.pptx', MIME)
        self.assertEqual(method, 'pptx-ooxml+ocr')
        self.assertIn('LIBRARY CLOSED', raw)

    def test_strict_ooxml_native_text_is_recognized(self):
        data = deck([(1, shape('Book at reception'))], strict=True)
        raw, method = watcher.extract_attachment_text(data, 'strict.pptx', MIME)
        self.assertEqual(method, 'pptx-ooxml')
        self.assertIn('Book at reception', raw)

    def test_deep_group_tree_does_not_lose_slide_text(self):
        data = deck([(1, '<p:grpSp>' * 1500 + shape('Book at reception') + '</p:grpSp>' * 1500)])
        raw, method = watcher.extract_attachment_text(data, 'group.pptx', MIME)
        self.assertEqual(method, 'pptx-ooxml')
        self.assertIn('Book at reception', raw)

    @unittest.skipUnless(shutil.which('tesseract'), 'Tesseract required for image OCR')
    def test_slide_background_is_ocrd(self):
        bg = '<p:bg><p:bgPr><a:blipFill><a:blip r:embed="pic"/></a:blipFill></p:bgPr></p:bg>'
        data = deck([(1, '')], [('ppt/media/notice.png', notice_image('PNG', 'LIBRARY CLOSED'))],
                    [('pic', 'image', '../media/notice.png', '')], background=bg, strict=True)
        raw, method = watcher.extract_attachment_text(data, 'background.pptx', MIME)
        self.assertEqual(method, 'pptx-ooxml+ocr')
        self.assertIn('LIBRARY CLOSED', raw)

    def test_native_text_joins_runs_and_follows_presentation_order_via_mime(self):
        data = deck([(8, shape('Friday 21', 'st', ' at 9am')), (2, shape('Book at reception'))])
        raw, method = watcher.extract_attachment_text(data, 'notice.bin', MIME)
        self.assertEqual(method, 'pptx-ooxml')
        self.assertLess(raw.index('Friday 21st at 9am'), raw.index('Book at reception'))

    @unittest.skipUnless(shutil.which('tesseract'), 'Tesseract required for image OCR')
    def test_raster_poster_ocr_uses_extension_and_ignores_orphan_media(self):
        data = deck([(1, picture('pic'))],
                    [('ppt/media/notice.png', notice_image('PNG', 'LIBRARY CLOSED')),
                     ('ppt/media/orphan.png', notice_image('PNG', 'NOT ON SLIDE'))],
                    [('pic', 'image', '../media/notice.png', '')])
        raw, method = watcher.extract_attachment_text(data, 'poster.PPTX', 'application/octet-stream')
        self.assertEqual(method, 'pptx-ooxml+ocr')
        self.assertIn('LIBRARY CLOSED', raw)
        self.assertNotIn('NOT ON SLIDE', raw)

    def test_unavailable_and_external_images_do_not_erase_native_text(self):
        data = deck([(1, shape('Book at reception') + picture('ext') + picture('emf'))],
                    [('ppt/media/preview.emf', b'unsupported')],
                    [('ext', 'image', 'https://example.invalid/image.png', 'TargetMode="External"'),
                     ('emf', 'image', '../media/preview.emf', '')])
        raw, method = watcher.extract_attachment_text(data, 'poster.pptx', MIME)
        self.assertEqual(method, 'pptx-ooxml+ocr-incomplete')
        self.assertIn('Book at reception', raw)
        self.assertIn('check original attachment', raw)

    def test_corrupt_pptx_fails_without_raising(self):
        self.assertEqual(watcher.extract_attachment_text(b'broken', 'notice.pptx', MIME),
                         ('', 'unavailable_or_failed'))

    def test_blank_slide_does_not_report_a_header_as_extracted_text(self):
        self.assertEqual(watcher.extract_attachment_text(deck([(1, '')]), 'notice.pptx', MIME),
                         ('', 'pptx-ooxml'))

    def test_slide_xml_dtd_is_rejected_without_erasing_other_slides(self):
        hostile = f'<p:sld xmlns:p="{P}" xmlns:a="{A}"><p:cSld><p:spTree>{shape("&entity;")}</p:spTree></p:cSld></p:sld>'
        hostile = b'<!DOCTYPE p:sld [<!ENTITY entity "DOCTYPE TEXT">]>' + hostile.replace('&amp;entity;', '&entity;').encode()
        original = deck([(1, shape('Unused')), (2, shape('Book at reception'))])
        output = io.BytesIO()
        with ZipFile(io.BytesIO(original)) as source, ZipFile(output, 'w') as archive:
            for path in source.namelist():
                archive.writestr(path, hostile if path == 'ppt/slides/slide1.xml' else source.read(path))
        raw, method = watcher.extract_attachment_text(output.getvalue(), 'notice.pptx', MIME)
        self.assertEqual(method, 'pptx-ooxml+ocr-incomplete')
        self.assertNotIn('DOCTYPE TEXT', raw)
        self.assertIn('Book at reception', raw)

    def test_new_deck_is_indexed_and_reported_only_once(self):
        old, new = {'id': 'synthetic-old', 'subject': 'Baseline'}, {'id': 'synthetic-new', 'subject': 'New notice'}
        data = deck([(1, shape('Book at reception'))])
        attachment = {'message_id': new['id'], 'filename': 'notice.pptx', 'mime_type': MIME,
                      'url': 'https://parents.parentmail.co.uk/download/synthetic-presentation', 'bytes': data}
        responses = [{'data': [old, new]}]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.object(watcher, 'DB', root / 'messages.sqlite3'), patch.object(watcher, 'ATTACHMENTS', root / 'attachments'):
                self.assertEqual(watcher.persist([{'data': [old]}]), 'SILENT')
                payload = watcher.persist(responses, [attachment])
                self.assertIn('Book at reception', payload)
                with closing(sqlite3.connect(watcher.DB)) as connection:
                    path, indexed, method = connection.execute(
                        'SELECT a.local_path,t.extracted_text,t.extraction_method '
                        'FROM attachments a JOIN attachment_text t USING(attachment_id)'
                    ).fetchone()
                self.assertEqual(Path(path).read_bytes(), data)
                self.assertIn('Book at reception', indexed)
                self.assertEqual(method, 'pptx-ooxml')
                self.assertEqual(watcher.persist(responses, [attachment]), 'SILENT')
