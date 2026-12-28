# -*- coding: utf-8 -*-
"""文档提取测试：文本/HTML/Office/PDF/OpenDocument/EPUB/RTF/邮件/ipynb，全用临时生成的小文件。"""
import json
import tempfile
import unittest
import zipfile
from email.message import EmailMessage
from pathlib import Path
from unittest import mock

from handoff import doc_extract
from handoff.doc_extract import MAX_DOC_CHARS, MAX_DOC_FILE_BYTES, extract_document_text


def _write_zip(path: Path, files: dict):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    return path


def _make_pdf(text: str) -> bytes:
    """生成一个最小的单页文本 PDF（Helvetica，仅 ASCII 文本）。"""
    content = f"BT /F1 24 Tf 72 720 Td ({text}) Tj ET".encode("latin-1")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref_pos = len(out)
    out += f"xref\n0 {len(objs) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for off in offsets[1:]:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode()
    return bytes(out)


DOCX_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    <w:p><w:r><w:t>第一段：</w:t></w:r><w:r><w:t>定价方案</w:t></w:r></w:p>
    <w:p><w:r><w:t>A</w:t></w:r><w:r><w:tab/></w:r><w:r><w:t>B</w:t></w:r></w:p>
    <w:p><w:r><w:t>换行</w:t><w:br/><w:t>下一行</w:t></w:r></w:p>
    <w:p><w:r><w:t>  </w:t></w:r></w:p>
  </w:body>
</w:document>
"""


def _slide(texts):
    body = "".join(f"<a:p><a:r><a:t>{t}</a:t></a:r></a:p>" for t in texts)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        f"<p:cSld><p:spTree>{body}</p:spTree></p:cSld></p:sld>"
    )


def _sheet(rows):
    parts = []
    for cells in rows:
        cs = []
        for cell in cells:
            if isinstance(cell, tuple):
                typ, val = cell
                cs.append(f'<c t="{typ}">{val}</c>')
            else:
                cs.append(f"<c><v>{cell}</v></c>")
        parts.append("<row>" + "".join(cs) + "</row>")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"<sheetData>{''.join(parts)}</sheetData></worksheet>"
    )


class DocExtractTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _file(self, name, data):
        p = self.dir / name
        if isinstance(data, str):
            data = data.encode("utf-8")
        p.write_bytes(data)
        return p

    # ---------------- 纯文本 ----------------
    def test_plain_text_utf8_and_result_fields(self):
        p = self._file("说明.txt", "  第一行\r\n第二行\r\n\r\n\r\n\r\n第三行  \r\n")
        res = extract_document_text(p)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["name"], "说明.txt")
        self.assertEqual(res["suffix"], ".txt")
        self.assertEqual(res["kind"], "text")
        self.assertEqual(res["text"], "第一行\n第二行\n\n第三行")
        self.assertEqual(res["total_chars"], len(res["text"]))
        self.assertFalse(res["truncated"])
        self.assertEqual(res["error"], "")

    def test_text_encodings_and_bom(self):
        cases = [
            ("gb.txt", "中文 GB18030 编码".encode("gb18030"), "中文 GB18030 编码"),
            ("utf16.txt", "UTF-16 文本".encode("utf-16"), "UTF-16 文本"),
            ("bom.txt", b"\xef\xbb\xbf" + "带 BOM 的 UTF-8".encode("utf-8"), "带 BOM 的 UTF-8"),
        ]
        for name, data, expect in cases:
            with self.subTest(name=name):
                res = extract_document_text(self._file(name, data))
                self.assertTrue(res["ok"], res)
                self.assertEqual(res["text"], expect)

    def test_text_variants_and_unknown_text_suffix(self):
        cases = [
            ("读我.md", "# 标题\n- 条目"),
            ("脚本.py", "print('你好')\n"),
            ("数据.csv", "a,b\n1,2\n"),
            ("配置.json", '{"k": "v"}'),
            ("字幕.srt", "1\n00:00:01,000 --> 00:00:02,000\n字幕内容"),
            ("论文.tex", "\\section{引言} Hello"),
            ("未知.xyz", "普通文本内容"),
        ]
        for name, body in cases:
            with self.subTest(name=name):
                res = extract_document_text(self._file(name, body))
                self.assertTrue(res["ok"], res)
                self.assertEqual(res["kind"], "text")
                self.assertIn(body.splitlines()[0], res["text"])

    def test_html_strips_script_style_and_decodes_entities(self):
        html = (
            "<html><head><style>.a{color:red}</style>"
            "<script>var x = 1 < 2;</script></head>"
            "<body><h1>标题 &amp; 摘要</h1><p>第一段&nbsp;内容</p>"
            "<ul><li>项一</li><li>项二</li></ul></body></html>"
        )
        for name in ("页面.html", "页面.xhtml", "图.svg"):
            with self.subTest(name=name):
                res = extract_document_text(self._file(name, html))
                self.assertTrue(res["ok"], res)
                self.assertEqual(res["kind"], "html")
                self.assertIn("标题 & 摘要", res["text"])
                self.assertIn("第一段", res["text"])
                self.assertIn("项一", res["text"])
                self.assertNotIn("color:red", res["text"])
                self.assertNotIn("var x", res["text"])

    def test_clip_truncates_and_reports_total(self):
        body = "字" * 500
        res = extract_document_text(self._file("长文.txt", body), max_chars=200)
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["truncated"])
        self.assertEqual(res["total_chars"], 500)
        self.assertIn("已截断，原文共 500 字", res["text"])
        self.assertLess(len(res["text"]), 260)

    def test_default_limit_is_max_doc_chars(self):
        body = "a" * (MAX_DOC_CHARS + 123)
        res = extract_document_text(self._file("超长.txt", body))
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["truncated"])
        self.assertEqual(res["total_chars"], MAX_DOC_CHARS + 123)
        self.assertIn(f"原文共 {MAX_DOC_CHARS + 123} 字", res["text"])

    # ---------------- Office ----------------
    def test_docx_and_variants(self):
        for suffix in (".docx", ".docm", ".dotx", ".dotm"):
            with self.subTest(suffix=suffix):
                p = _write_zip(self._file("方案" + suffix, b""), {"word/document.xml": DOCX_XML})
                res = extract_document_text(p)
                self.assertTrue(res["ok"], res)
                self.assertEqual(res["kind"], "docx")
                self.assertEqual(res["text"], "第一段：定价方案\nA\tB\n换行\n下一行")

    def test_pptx_and_variants(self):
        for suffix in (".pptx", ".pptm", ".ppsx"):
            with self.subTest(suffix=suffix):
                p = _write_zip(
                    self._file("演示" + suffix, b""),
                    {
                        "ppt/slides/slide10.xml": _slide(["第十页"]),
                        "ppt/slides/slide2.xml": _slide(["第二页", "要点"]),
                        "ppt/slides/slide1.xml": _slide(["封面"]),
                        "ppt/slides/slide3.xml": _slide(["  "]),
                    },
                )
                res = extract_document_text(p)
                self.assertTrue(res["ok"], res)
                self.assertEqual(res["kind"], "pptx")
                self.assertEqual(res["text"], "【幻灯片 1】\n封面\n\n【幻灯片 2】\n第二页\n要点\n\n【幻灯片 10】\n第十页")
                self.assertNotIn("幻灯片 3", res["text"])

    def test_xlsx_shared_strings_inline_and_numbers(self):
        shared = (
            '<?xml version="1.0"?><sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            "<si><t>套餐</t></si><si><t>价格</t></si><si><t>基础版</t></si></sst>"
        )
        wb = (
            '<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheets><sheet name="定价" sheetId="1"/><sheet name="备注" sheetId="2"/></sheets></workbook>'
        )
        p = _write_zip(
            self._file("表格.xlsx", b""),
            {
                "xl/workbook.xml": wb,
                "xl/sharedStrings.xml": shared,
                "xl/worksheets/sheet1.xml": _sheet(
                    [[("s", "<v>0</v>"), ("s", "<v>1</v>")], [("s", "<v>2</v>"), "99"], ["", ""]]
                ),
                "xl/worksheets/sheet2.xml": _sheet(
                    [[("inlineStr", "<is><t>直接写入</t></is>"), ("inlineStr", "<is><t>备注</t></is>")]]
                ),
            },
        )
        res = extract_document_text(p)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["kind"], "xlsx")
        self.assertEqual(res["text"], "【定价】\n套餐\t价格\n基础版\t99\n\n【备注】\n直接写入\t备注")

    def test_invalid_xls_reports_error(self):
        res = extract_document_text(self._file("坏表格.xls", b"not an xls file"))
        self.assertFalse(res["ok"])
        self.assertIn(".xls", res["error"])

    def test_broken_office_files_give_clear_errors(self):
        bad = self._file("坏.docx", b"not a zip at all")
        res = extract_document_text(bad)
        self.assertFalse(res["ok"])
        self.assertIn("Office", res["error"])
        missing = _write_zip(self._file("缺正文.docx", b""), {"a.txt": "x"})
        res2 = extract_document_text(missing)
        self.assertFalse(res2["ok"])
        self.assertIn("word/document.xml", res2["error"])
        empty_pptx = _write_zip(self._file("空.pptx", b""), {"a.txt": "x"})
        self.assertIn("没有找到幻灯片", extract_document_text(empty_pptx)["error"])
        empty_xlsx = _write_zip(self._file("空.xlsx", b""), {"a.txt": "x"})
        self.assertIn("没有找到工作表", extract_document_text(empty_xlsx)["error"])

    # ---------------- PDF ----------------
    def test_pdf_text_extraction(self):
        p = self._file("报告.pdf", _make_pdf("Hello PDF report 2026"))
        res = extract_document_text(p)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["kind"], "pdf")
        self.assertIn("Hello PDF report 2026", res["text"])

    def test_invalid_pdf_reports_error(self):
        res = extract_document_text(self._file("坏.pdf", b"%PDF-1.4 broken"))
        self.assertFalse(res["ok"])
        self.assertIn("PDF", res["error"])

    # ---------------- OpenDocument / EPUB ----------------
    def _odf(self, suffix, body_xml):
        ns = (
            'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
            'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
            'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
            'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"'
        )
        xml = f'<?xml version="1.0" encoding="UTF-8"?><office:document-content {ns}><office:body>{body_xml}</office:body></office:document-content>'
        return _write_zip(self._file("文档" + suffix, b""), {"content.xml": xml, "mimetype": "application/octet-stream"})

    def test_odt_paragraphs_and_table(self):
        body = (
            "<office:text><text:h>标题</text:h>"
            "<text:p>第一段<text:span>加粗</text:span></text:p>"
            '<table:table table:name="表一"><table:table-row>'
            "<table:table-cell><text:p>A1</text:p></table:table-cell>"
            "<table:table-cell><text:p>B1</text:p></table:table-cell>"
            "</table:table-row></table:table></office:text>"
        )
        res = extract_document_text(self._odf(".odt", body))
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["kind"], "odf")
        self.assertEqual(res["text"], "标题\n第一段加粗\nA1\tB1")

    def test_ods_has_sheet_names_and_odp_slides(self):
        table_body = (
            '<table:table table:name="定价表"><table:table-row>'
            "<table:table-cell><text:p>套餐</text:p></table:table-cell>"
            "<table:table-cell><text:p>价格</text:p></table:table-cell></table:table-row>"
            "<table:table-row><table:table-cell><text:p>基础版</text:p></table:table-cell>"
            "<table:table-cell><text:p>99</text:p></table:table-cell></table:table-row></table:table>"
        )
        res = extract_document_text(self._odf(".ods", table_body))
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["text"], "【定价表】\n套餐\t价格\n基础版\t99")
        slide_body = '<draw:page draw:name="第1页"><text:p>封面标题</text:p><text:p>副标题</text:p></draw:page>'
        res2 = extract_document_text(self._odf(".odp", slide_body))
        self.assertTrue(res2["ok"], res2)
        self.assertEqual(res2["text"], "封面标题\n副标题")

    def test_odf_missing_content_error(self):
        p = _write_zip(self._file("坏.odt", b""), {"a.txt": "x"})
        res = extract_document_text(p)
        self.assertFalse(res["ok"])
        self.assertIn("content.xml", res["error"])

    def test_epub_extracts_chapters_and_skips_toc(self):
        p = _write_zip(
            self._file("书.epub", b""),
            {
                "mimetype": "application/epub+zip",
                "OEBPS/Text/toc.xhtml": "<html><body><a href='ch1.xhtml'>目录项</a></body></html>",
                "OEBPS/Text/ch1.xhtml": "<html><body><h1>第一章</h1><p>正文&amp;内容</p><script>x=1</script></body></html>",
                "OEBPS/Text/ch2.html": "<html><body><p>第二章内容</p></body></html>",
            },
        )
        res = extract_document_text(p)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["kind"], "epub")
        self.assertIn("第一章", res["text"])
        self.assertIn("正文&内容", res["text"])
        self.assertIn("第二章内容", res["text"])
        self.assertNotIn("目录项", res["text"])
        self.assertNotIn("x=1", res["text"])

    # ---------------- RTF / 邮件 / ipynb ----------------
    def test_rtf_strips_control_words_and_decodes_text_and_unicode(self):
        rtf = (
            r"{\rtf1\ansi\ansicpg1252\deff0{\fonttbl{\f0 Arial;}}{\*\generator test;}"
            r"\f0\fs24 Hello \b Bold\b0\par Second line\par \u20013?\u25991?\par}"
        )
        res = extract_document_text(self._file("富文本.rtf", rtf))
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["kind"], "rtf")
        self.assertIn("Hello Bold", res["text"])
        self.assertIn("Second line", res["text"])
        self.assertIn("中文", res["text"])
        self.assertNotIn("Arial", res["text"])
        self.assertNotIn("generator", res["text"])

    def test_rtf_gbk_hex_bytes(self):
        rtf = r"{\rtf1\ansi\ansicpg936\f0 \'c4\'e3\'ba\'c3\'ca\'c0\'bd\'e7\par}"
        res = extract_document_text(self._file("gbk.rtf", rtf.encode("latin-1")))
        self.assertTrue(res["ok"], res)
        self.assertIn("你好世界", res["text"])

    def test_eml_extracts_headers_body_and_attachment_names(self):
        msg = EmailMessage()
        msg["Subject"] = "测试邮件"
        msg["From"] = "a@example.com"
        msg["To"] = "b@example.com"
        msg.set_content("这是邮件正文\n第二行")
        msg.add_alternative("<html><body><p>HTML 正文</p><script>x=1</script></body></html>", subtype="html")
        msg.add_attachment(b"%PDF-1.4", maintype="application", subtype="pdf", filename="附件.pdf")
        res = extract_document_text(self._file("邮件.eml", msg.as_bytes()))
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["kind"], "email")
        self.assertIn("主题：测试邮件", res["text"])
        self.assertIn("这是邮件正文", res["text"])
        self.assertIn("附件列表：附件.pdf", res["text"])

    def test_ipynb_extracts_cell_source(self):
        nb = {
            "cells": [
                {"cell_type": "markdown", "source": ["# 标题\n", "说明文字"]},
                {"cell_type": "code", "source": "print('hello')\n"},
                {"cell_type": "code", "source": []},
            ],
            "metadata": {},
            "nbformat": 4,
        }
        res = extract_document_text(self._file("笔记.ipynb", json.dumps(nb, ensure_ascii=False)))
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["kind"], "ipynb")
        self.assertIn("【Markdown】\n# 标题\n说明文字", res["text"])
        self.assertIn("【代码】\nprint('hello')", res["text"])

    # ---------------- 失败与边界 ----------------
    def test_unsupported_binary_suffixes_have_chinese_hints(self):
        for suffix in (".doc", ".ppt", ".wps", ".et", ".dps", ".msg", ".pages", ".numbers", ".key"):
            with self.subTest(suffix=suffix):
                p = self._file("旧文件" + suffix, b"\xd0\xcf\x11\xe0 binary")
                res = extract_document_text(p)
                self.assertFalse(res["ok"])
                self.assertEqual(res["suffix"], suffix)
                self.assertIn("暂不支持", res["error"])
                self.assertTrue(res["error"].startswith("暂不支持"))

    def test_binary_text_file_rejected(self):
        res = extract_document_text(self._file("二进制.txt", b"\x00\x01\x02\x03abc"))
        self.assertFalse(res["ok"])
        self.assertIn("二进制", res["error"])

    def test_unknown_binary_suffix_rejected(self):
        res = extract_document_text(self._file("程序.bin", b"\x00\x01\x02\x03" * 32))
        self.assertFalse(res["ok"])
        self.assertIn("暂不支持", res["error"])

    def test_missing_directory_empty_and_empty_content(self):
        res = extract_document_text(self.dir / "不存在.txt")
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "文件不存在")
        res2 = extract_document_text(self.dir)
        self.assertFalse(res2["ok"])
        self.assertIn("不是文件", res2["error"])
        res3 = extract_document_text(self._file("空.txt", b""))
        self.assertFalse(res3["ok"])
        self.assertIn("没有可读取的文字", res3["error"])
        res4 = extract_document_text(self._file("空白.txt", "   \n\t \n"))
        self.assertFalse(res4["ok"])
        self.assertIn("没有可读取的文字", res4["error"])

    def test_too_large_file_rejected(self):
        p = self._file("大文件.txt", b"abc")
        with mock.patch.object(doc_extract, "MAX_DOC_FILE_BYTES", 2):
            res = extract_document_text(p)
        self.assertFalse(res["ok"])
        self.assertIn("文件太大", res["error"])
        self.assertGreaterEqual(MAX_DOC_FILE_BYTES, 1024 * 1024)

    def test_never_raises_on_weird_input(self):
        for weird in (None, "", 12345):
            res = extract_document_text(weird)
            self.assertFalse(res["ok"])
            self.assertTrue(res["error"])

    # ---- 阶段 2：解压上限 / PDF 页数上限 / 单页异常隔离 / 取消 ----
    def test_zip_reader_total_and_entry_limits(self):
        z = _write_zip(self.dir / "包.zip", {"a.bin": b"a" * 600, "b.bin": b"b" * 600, "c.bin": b"c" * 100})
        with zipfile.ZipFile(z) as zf:
            r = doc_extract._ZipReader(zf, max_total=1000, max_entry=600)
            self.assertEqual(len(r.read("a.bin")), 600)
            with self.assertRaises(doc_extract.ExtractionLimitError) as cm:
                r.read("b.bin")
            self.assertIn("总上限", str(cm.exception))
            self.assertEqual(r.total, 600, "超限的那次读取不应计入已读总量")
            r2 = doc_extract._ZipReader(zf, max_total=5000, max_entry=599)
            with self.assertRaises(doc_extract.ExtractionLimitError) as cm2:
                r2.read("a.bin")
            self.assertIn("太大", str(cm2.exception))
            with self.assertRaises(KeyError):
                r2.read("不存在.bin")

    def test_office_zip_total_and_entry_limits_produce_error_not_crash(self):
        # 共享字符串 + 工作表都要读；把上限调小后应返回明确错误（ok=False），不会把大内容读出来
        xlsx = _write_zip(self.dir / "表.xlsx", {
            "xl/sharedStrings.xml": '<sst><si><t>' + "长" * 400 + "</t></si></sst>",
            "xl/workbook.xml": '<workbook><sheets><sheet name="表1"/></sheets></workbook>',
            "xl/worksheets/sheet1.xml": '<worksheet><sheetData><row><c t="s"><v>0</v></c></row></sheetData></worksheet>',
        })
        with mock.patch.object(doc_extract, "MAX_ZIP_ENTRY_BYTES", 100):
            res = extract_document_text(xlsx)
        self.assertFalse(res["ok"])
        self.assertIn("上限", res["error"])
        with mock.patch.object(doc_extract, "MAX_ZIP_TOTAL_BYTES", 260):
            res2 = extract_document_text(xlsx)
        self.assertFalse(res2["ok"])
        self.assertIn("上限", res2["error"])
        # 默认上限正常提取
        res3 = extract_document_text(xlsx)
        self.assertTrue(res3["ok"], res3)
        self.assertIn("长" * 400, res3["text"])

    def test_pdf_page_limit_reads_only_first_pages_and_notes_total(self):
        class _Page:
            def __init__(self, i):
                self.i = i

            def extract_text(self):
                if self.i == 1:
                    raise RuntimeError("第 2 页损坏")
                return f"第{self.i + 1}页内容"

        class _Pages:
            def __init__(self, n):
                self.n = n

            def __len__(self):
                return self.n

            def __getitem__(self, i):
                if i >= self.n:
                    raise IndexError(i)
                return _Page(i)

        class _Reader:
            is_encrypted = False

            def __init__(self, _path):
                self.pages = _Pages(12)

        path = self._file("多页.pdf", b"%PDF-1.4 stub")
        fake = mock.Mock(PdfReader=_Reader)
        with mock.patch.object(doc_extract, "_pypdf", fake), \
                mock.patch.object(doc_extract, "MAX_PDF_PAGES", 4):
            res = extract_document_text(path)
        self.assertTrue(res["ok"], res)
        self.assertIn("第1页内容", res["text"])
        self.assertIn("第3页内容", res["text"])  # 损坏页被跳过，后面的页仍提取
        self.assertIn("第4页内容", res["text"])
        self.assertNotIn("第5页内容", res["text"])
        self.assertIn("PDF 共 12 页，只提取了前 4 页", res["text"])
        self.assertEqual(doc_extract.MAX_PDF_PAGES, 200, "常量默认值保持 200 页")

    def test_extract_cancel_before_and_during_pdf(self):
        p = self._file("取消.txt", "内容")
        res = extract_document_text(p, cancel=lambda: True)
        self.assertFalse(res["ok"])
        self.assertTrue(res["cancelled"])
        self.assertEqual(res["error"], "已取消")

        # PDF 提取到第 2 页时取消：立刻停下并返回 cancelled，不抛异常
        calls = {"n": 0}

        class _Page:
            def extract_text(self):
                calls["n"] += 1
                return f"页{calls['n']}"

        class _Pages:
            def __len__(self):
                return 10

            def __getitem__(self, i):
                return _Page()

        class _Reader:
            is_encrypted = False

            def __init__(self, _path):
                self.pages = _Pages()

        pdf = self._file("取消.pdf", b"%PDF-1.4 stub")
        cancel_calls = {"n": 0}

        def cancel_after_first_page():
            cancel_calls["n"] += 1
            return calls["n"] >= 1

        with mock.patch.object(doc_extract, "_pypdf", mock.Mock(PdfReader=_Reader)):
            res2 = extract_document_text(pdf, cancel=cancel_after_first_page)
        self.assertFalse(res2["ok"])
        self.assertTrue(res2["cancelled"])
        self.assertLessEqual(calls["n"], 2, "取消后不应继续提取后面的页")


    def test_legacy_binary_doc_extracts_readable_text(self):
        # 旧版 .doc/.wps 里正文常见 UTF-16LE：能抠出中文片段，并标注是尽力提取
        payload = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + "会议纪要：讨论年度预算与分工".encode("utf-16-le")
        p = self._file("旧纪要.doc", payload)
        res = extract_document_text(p)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["kind"], "legacy")
        self.assertIn("会议纪要", res["text"])
        self.assertIn("旧版二进制格式", res["text"])
        # .et/.dps 等同样处理
        p2 = self._file("旧表格.et", "季度销售额统计表".encode("utf-16-le") * 2)
        res2 = extract_document_text(p2)
        self.assertTrue(res2["ok"], res2)
        self.assertIn("季度销售额", res2["text"])
        # 没有可读文字的旧文件：中文提示另存
        p3 = self._file("空的.ppt", b"\xd0\xcf\x11\xe0\x00\x00\x01\x02")
        res3 = extract_document_text(p3)
        self.assertFalse(res3["ok"])
        self.assertTrue(res3["error"].startswith("暂不支持"))
        self.assertIn(".ppt", res3["error"])

    def test_image_ocr_is_optional_and_explains_when_unavailable(self):
        p = self._file("扫描件.png", b"\x89PNG\r\n\x1a\n" + b"\x00\x01\x02\x03" * 8)
        res = extract_document_text(p)
        self.assertEqual(res["suffix"], ".png")
        self.assertEqual(res["kind"], "image")
        if not res["ok"]:
            self.assertIn("OCR", res["error"])
        # 模拟 OCR 成功：返回文字
        with mock.patch.object(doc_extract, "_extract_image_ocr", return_value="识别出的文字内容"):
            res2 = extract_document_text(p)
        self.assertTrue(res2["ok"])
        self.assertEqual(res2["text"], "识别出的文字内容")
        # 模拟未装 OCR 组件的中文提示
        with mock.patch.object(doc_extract, "_extract_image_ocr",
                               side_effect=ValueError("未启用 OCR（缺少可选组件 Pillow）：图片原件已保存")):
            res3 = extract_document_text(p)
        self.assertFalse(res3["ok"])
        self.assertIn("未启用 OCR", res3["error"])


if __name__ == "__main__":
    unittest.main()
