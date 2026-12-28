# -*- coding: utf-8 -*-
"""把拖入/选择的文件提取成纯文本（供 GUI 把内容放进任务说明；原件另存到任务文件夹的 attachments/）。

支持格式：
- Office：Word .docx/.docm/.dotx/.dotm、PowerPoint .pptx/.pptm/.potx/.potm/.ppsx/.ppsm、
  Excel .xlsx/.xlsm/.xltx/.xltm、旧版 Excel .xls（内置 xlrd）
- PDF（内置 pypdf）
- OpenDocument：.odt/.ods/.odp/.ott/.ots/.otp；电子书 .epub
- 富文本 .rtf；邮件 .eml/.mht/.mhtml；Jupyter .ipynb
- HTML/SVG (.html/.htm/.xhtml/.svg) 去脚本样式
- 旧版二进制 .doc/.wps/.ppt/.dps/.et：尽力提取可读文字（UTF-16LE 文本片段 + ASCII 片段），提取不到再提示另存（原件始终保留）
- 图片 .png/.jpg/.jpeg/.bmp/.gif/.tif/.tiff/.webp：可选 OCR（装了 Pillow + pytesseract + Tesseract 才启用；HANDOFF_OCR_LANG 可设语言，默认 chi_sim+eng）
- 纯文本 / Markdown / CSV / JSON / YAML / 代码等（自动识别 UTF-8 / GB18030 / UTF-16 等编码）
读不了的二进制格式会在说明里保留原件路径（原件已保存，可让工具直接读取）。
单个文档最多提取 MAX_DOC_CHARS 字（超出截断并标注原文总字数）。
"""
from __future__ import annotations

import email
import json
import os
import re
import sys
import threading
import zipfile
import xml.etree.ElementTree as ET
from email import policy
from html.parser import HTMLParser
from pathlib import Path

# 内置依赖（pypdf / xlrd）放在 handoff/_vendor，直接用不需要 pip 安装
_VENDOR = Path(__file__).resolve().parent / "_vendor"
if _VENDOR.is_dir() and str(_VENDOR) not in sys.path:
    sys.path.insert(0, str(_VENDOR))
try:
    import logging as _logging

    import pypdf as _pypdf

    _logging.getLogger("pypdf").setLevel(_logging.ERROR)  # 坏 PDF 的 pypdf 警告不刷屏
except Exception:  # pragma: no cover - 内置依赖缺失时才走这里
    _pypdf = None
try:
    import xlrd as _xlrd
except Exception:  # pragma: no cover
    _xlrd = None

MAX_DOC_CHARS = 20000  # 单个文档最多提取多少字
MAX_TOTAL_DOC_CHARS = 50000  # 一次添加/说明框里附件内容总上限（GUI 拼接时用）
MAX_DOC_FILE_BYTES = 30 * 1024 * 1024  # 超过这个大小的文件不直接提取文字，避免卡死
MAX_ZIP_TOTAL_BYTES = 256 * 1024 * 1024  # 单个压缩容器（Office/ODF/EPUB）解压后读取总字节上限（防 zip 炸弹）
MAX_ZIP_ENTRY_BYTES = 64 * 1024 * 1024  # 单个压缩成员解压上限
MAX_PDF_PAGES = 200  # PDF 最多提取前多少页（超出只读前 N 页并在正文里标注总页数）


class ExtractionLimitError(ValueError):
    """压缩包解压后总大小 / 单成员大小 / PDF 页数等超过上限。"""


class ExtractionCancelled(Exception):
    """提取被取消（调用方传了 cancel 回调返回 True）。"""


_CANCEL = threading.local()  # 当前线程提取时的取消回调（threading.local 保证多线程互不影响）


def _cancelled() -> bool:
    cb = getattr(_CANCEL, "cb", None)
    if cb is None:
        return False
    try:
        return bool(cb())
    except Exception:
        return False


def _check_cancel():
    if _cancelled():
        raise ExtractionCancelled()


class _ZipReader:
    """带总字节 / 单成员上限和取消检查的 zip 读取器（边解压边累计，防 zip 炸弹）。"""

    def __init__(self, zf: zipfile.ZipFile, max_total: int | None = None,
                 max_entry: int | None = None):
        self.zf = zf
        self.max_total = int(MAX_ZIP_TOTAL_BYTES if max_total is None else max_total)
        self.max_entry = int(MAX_ZIP_ENTRY_BYTES if max_entry is None else max_entry)
        self.total = 0

    def read(self, name: str) -> bytes:
        info = self.zf.getinfo(name)  # 不存在时抛 KeyError（与 ZipFile.read 一致）
        if info.file_size > self.max_entry:
            raise ExtractionLimitError(
                f"压缩包内文件太大（{name} 解压后 {info.file_size // (1024 * 1024)} MB，"
                f"上限 {self.max_entry // (1024 * 1024)} MB），已停止读取"
            )
        if self.total + info.file_size > self.max_total:
            raise ExtractionLimitError(
                f"压缩包解压后内容超过总上限（{self.max_total // (1024 * 1024)} MB），已停止读取"
            )
        chunks: list[bytes] = []
        got = 0
        with self.zf.open(info) as f:
            while True:
                _check_cancel()
                chunk = f.read(1 << 20)
                if not chunk:
                    break
                got += len(chunk)
                if got > self.max_entry or self.total + got > self.max_total:
                    raise ExtractionLimitError(
                        f"压缩包解压后内容超过上限（总上限 {self.max_total // (1024 * 1024)} MB），已停止读取"
                    )
                chunks.append(chunk)
        self.total += got
        return b"".join(chunks)

DOCX_SUFFIXES = {".docx", ".docm", ".dotx", ".dotm"}
PPTX_SUFFIXES = {".pptx", ".pptm", ".potx", ".potm", ".ppsx", ".ppsm"}
XLSX_SUFFIXES = {".xlsx", ".xlsm", ".xltx", ".xltm"}
ODF_SUFFIXES = {".odt", ".ods", ".odp", ".ott", ".ots", ".otp"}
HTML_SUFFIXES = {".html", ".htm", ".xhtml", ".svg"}
MAIL_SUFFIXES = {".eml", ".mht", ".mhtml"}
TEXT_SUFFIXES = {
    ".txt", ".text", ".md", ".markdown", ".rst", ".log", ".csv", ".tsv", ".json", ".jsonl",
    ".yaml", ".yml", ".xml", ".ini", ".cfg", ".conf", ".toml", ".sql", ".env",
    ".css", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".vue",
    ".py", ".java", ".kt", ".c", ".h", ".cpp", ".hpp", ".cc", ".cs", ".go", ".rs",
    ".rb", ".php", ".swift", ".sh", ".bash", ".zsh", ".bat", ".cmd", ".ps1", ".r",
    ".tex", ".bib", ".srt", ".vtt", ".lrc", ".nfo", ".diff", ".patch", ".gitignore",
    ".properties", ".gradle", ".makefile", ".dockerfile", ".proto", ".graphql", ".gql",
    ".scss", ".sass", ".less", ".dart", ".lua", ".pl", ".m", ".mm", ".scala", ".groovy",
}
LEGACY_SUFFIXES = {".doc", ".wps", ".ppt", ".dps", ".et"}
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".tif", ".tiff", ".webp"}
UNSUPPORTED_HINTS = {
    ".msg": "暂不支持 Outlook .msg 二进制邮件：请另存为 .eml 或把正文复制进说明",
    ".pages": "暂不支持 Apple Pages .pages 格式：请导出为 .docx 或 .pdf 再拖入",
    ".numbers": "暂不支持 Apple Numbers .numbers 格式：请导出为 .xlsx 或 .csv 再拖入",
    ".key": "暂不支持 Apple Keynote .key 格式：请导出为 .pptx 或 .pdf 再拖入",
    ".caj": "暂不支持 CAJ 格式：请导出为 PDF 再拖入",
    ".ofd": "暂不支持 OFD 格式：请导出为 PDF 再拖入",
}


class _HtmlText(HTMLParser):
    _BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "table"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t in ("script", "style", "noscript", "template"):
            self._skip += 1
        elif t in self._BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in ("script", "style", "noscript", "template"):
            if self._skip:
                self._skip -= 1
        elif t in self._BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip and data:
            self.parts.append(data)

    def text(self) -> str:
        return "".join(self.parts)


def _html_to_text(text: str) -> str:
    parser = _HtmlText()
    try:
        parser.feed(text)
        parser.close()
    except Exception:
        pass
    return parser.text()


def _decode_bytes(data: bytes) -> str:
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            pass
    if data.startswith(b"\xef\xbb\xbf"):
        try:
            return data.decode("utf-8-sig")
        except UnicodeDecodeError:
            pass
    for enc in ("utf-8", "gb18030", "big5"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _decode_with_charset(data: bytes, charset: str | None) -> str:
    if charset:
        cs = str(charset).strip().strip('"').lower()
        if cs in ("gb2312", "gbk"):
            cs = "gb18030"
        try:
            return data.decode(cs)
        except (LookupError, UnicodeDecodeError):
            pass
    return _decode_bytes(data)


def _clean_text(text: str) -> str:
    s = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    s = re.sub(r"[ \t]+\n", "\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def _clip(text: str, max_chars: int) -> tuple[str, int, bool]:
    s = _clean_text(text)
    total = len(s)
    try:
        limit = max(200, int(max_chars))
    except (TypeError, ValueError):
        limit = MAX_DOC_CHARS
    if total <= limit:
        return s, total, False
    return s[:limit].rstrip() + f"\n…（已截断，原文共 {total} 字）", total, True


def _local(tag) -> str:
    return str(tag).rsplit("}", 1)[-1]


def _xml_root(reader, member: str):
    try:
        data = reader.read(member)
    except KeyError:
        return None
    except (ExtractionLimitError, ExtractionCancelled):
        raise
    try:
        return ET.fromstring(data)
    except ET.ParseError:
        return None


# ---------------- Office OOXML ----------------
def _extract_docx(path: Path) -> str:
    with zipfile.ZipFile(path) as zf:
        root = _xml_root(_ZipReader(zf), "word/document.xml")
    if root is None:
        raise ValueError("不是有效的 Word 文档（缺少 word/document.xml）")
    lines: list[str] = []
    for p in root.iter():
        if _local(p.tag) != "p":
            continue
        buf: list[str] = []
        for node in p.iter():
            tag = _local(node.tag)
            if tag == "t" and node.text:
                buf.append(node.text)
            elif tag == "tab":
                buf.append("\t")
            elif tag in ("br", "cr"):
                buf.append("\n")
        line = "".join(buf).strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


def _extract_pptx(path: Path) -> str:
    with zipfile.ZipFile(path) as zf:
        zr = _ZipReader(zf)
        slides = []
        for name in zf.namelist():
            m = re.match(r"^ppt/slides/slide(\d+)\.xml$", name)
            if m:
                slides.append((int(m.group(1)), name))
        if not slides:
            raise ValueError("不是有效的 PowerPoint 文档（没有找到幻灯片）")
        sections: list[str] = []
        for idx, name in sorted(slides):
            _check_cancel()
            try:
                root = _xml_root(zr, name)
            except (ExtractionLimitError, ExtractionCancelled):
                raise
            except Exception:  # 单张幻灯片损坏不影响其它页
                root = None
            if root is None:
                continue
            lines: list[str] = []
            for p in root.iter():
                if _local(p.tag) != "p":
                    continue
                buf = []
                for node in p.iter():
                    tag = _local(node.tag)
                    if tag == "t" and node.text:
                        buf.append(node.text)
                    elif tag in ("br", "cr"):
                        buf.append("\n")
                    elif tag == "tab":
                        buf.append("\t")
                line = "".join(buf).strip()
                if line:
                    lines.append(line)
            if lines:
                sections.append(f"【幻灯片 {idx}】\n" + "\n".join(lines))
    return "\n\n".join(sections)


def _format_cell_value(v) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _extract_xlsx(path: Path) -> str:
    with zipfile.ZipFile(path) as zf:
        zr = _ZipReader(zf)
        shared: list[str] = []
        try:
            root = _xml_root(zr, "xl/sharedStrings.xml")
        except (ExtractionLimitError, ExtractionCancelled):
            raise
        except Exception:
            root = None
        if root is not None:
            for si in root.iter():
                if _local(si.tag) != "si":
                    continue
                shared.append("".join(n.text or "" for n in si.iter() if _local(n.tag) == "t"))
        sheet_names: list[str] = []
        try:
            wb = _xml_root(zr, "xl/workbook.xml")
        except (ExtractionLimitError, ExtractionCancelled):
            raise
        except Exception:
            wb = None
        if wb is not None:
            for sh in wb.iter():
                if _local(sh.tag) == "sheet":
                    sheet_names.append(str(sh.attrib.get("name") or ""))
        sheets = []
        for name in zf.namelist():
            m = re.match(r"^xl/worksheets/sheet(\d+)\.xml$", name)
            if m:
                sheets.append((int(m.group(1)), name))
        if not sheets:
            raise ValueError("不是有效的 Excel 文档（没有找到工作表）")
        sections: list[str] = []
        for idx, name in sorted(sheets):
            _check_cancel()
            try:
                root = _xml_root(zr, name)
            except (ExtractionLimitError, ExtractionCancelled):
                raise
            except Exception:  # 单张工作表损坏不影响其它表
                root = None
            if root is None:
                continue
            lines: list[str] = []
            for row in root.iter():
                if _local(row.tag) != "row":
                    continue
                vals: list[str] = []
                for c in row:
                    if _local(c.tag) != "c":
                        continue
                    typ = str(c.attrib.get("t") or "")
                    v = next((n for n in c if _local(n.tag) == "v"), None)
                    if typ == "s" and v is not None and v.text:
                        try:
                            vals.append(shared[int(v.text)])
                        except (ValueError, IndexError):
                            vals.append(v.text)
                    elif typ == "inlineStr":
                        vals.append("".join(n.text or "" for n in c.iter() if _local(n.tag) == "t"))
                    elif typ == "b" and v is not None:
                        vals.append("TRUE" if str(v.text).strip() in ("1", "true", "TRUE") else "FALSE")
                    else:
                        vals.append((v.text or "") if v is not None else "")
                while vals and vals[-1] == "":
                    vals.pop()
                if any(x != "" for x in vals):
                    lines.append("\t".join(vals))
            if lines:
                label = sheet_names[idx - 1] if 0 < idx <= len(sheet_names) and sheet_names[idx - 1] else f"工作表 {idx}"
                sections.append(f"【{label}】\n" + "\n".join(lines))
    return "\n\n".join(sections)


def _extract_xls(path: Path) -> str:
    if _xlrd is None:
        raise ValueError("缺少 .xls 解析组件（handoff/_vendor/xlrd）")
    try:
        book = _xlrd.open_workbook(str(path), on_demand=True)
    except Exception as ex:
        raise ValueError(f"不是有效的 .xls 文档或文件已损坏：{ex}")
    sections: list[str] = []
    try:
        for si in range(book.nsheets):
            _check_cancel()
            sh = book.sheet_by_index(si)
            lines: list[str] = []
            for r in range(sh.nrows):
                if not (r & 255):
                    _check_cancel()
                vals: list[str] = []
                for c in range(sh.ncols):
                    cell = sh.cell(r, c)
                    v = cell.value
                    try:
                        if cell.ctype == _xlrd.XL_CELL_DATE:
                            dt = _xlrd.xldate_as_datetime(v, book.datemode)
                            vals.append(dt.strftime("%Y-%m-%d %H:%M:%S") if (dt.hour or dt.minute or dt.second) else dt.strftime("%Y-%m-%d"))
                            continue
                        if cell.ctype == _xlrd.XL_CELL_BOOLEAN:
                            vals.append("TRUE" if v else "FALSE")
                            continue
                        if cell.ctype == _xlrd.XL_CELL_ERROR:
                            vals.append("")
                            continue
                    except Exception:
                        pass
                    vals.append(_format_cell_value(v))
                while vals and vals[-1] == "":
                    vals.pop()
                if any(v != "" for v in vals):
                    lines.append("\t".join(vals))
            if lines:
                sections.append(f"【{sh.name}】\n" + "\n".join(lines))
    finally:
        try:
            book.release_resources()
        except Exception:
            pass
    return "\n\n".join(sections)


# ---------------- PDF ----------------
def _extract_pdf(path: Path, max_pages: int | None = None) -> str:
    if _pypdf is None:
        raise ValueError("缺少 PDF 解析组件（handoff/_vendor/pypdf）")
    try:
        reader = _pypdf.PdfReader(str(path))
    except Exception as ex:
        raise ValueError(f"不是有效的 PDF 或文件已损坏：{ex}")
    if getattr(reader, "is_encrypted", False):
        try:
            ok = reader.decrypt("")
        except Exception:
            ok = 0
        if not ok:
            raise ValueError("PDF 已加密，需要密码才能提取文字")
    try:
        total_pages = len(reader.pages)
    except Exception as ex:
        raise ValueError(f"PDF 无法读取（可能已加密或损坏）：{ex}")
    limit = max(1, int(MAX_PDF_PAGES if max_pages is None else max_pages))
    parts: list[str] = []
    for i in range(min(total_pages, limit)):
        _check_cancel()
        try:
            pg = reader.pages[i]
            t = pg.extract_text() or ""
        except (ExtractionLimitError, ExtractionCancelled):
            raise
        except Exception:  # 单页损坏不影响其它页
            t = ""
        t = _clean_text(t)
        if t:
            parts.append(t)
    if total_pages > limit:
        parts.append(f"…（PDF 共 {total_pages} 页，只提取了前 {limit} 页；完整内容请直接看原件）")
    return "\n\n".join(parts)


# ---------------- OpenDocument / EPUB ----------------
def _extract_odf(path: Path, suffix: str) -> str:
    with zipfile.ZipFile(path) as zf:
        try:
            data = _ZipReader(zf).read("content.xml")
        except KeyError:
            raise ValueError("不是有效的 OpenDocument 文件（缺少 content.xml）")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as ex:
        raise ValueError(f"OpenDocument 内容损坏：{ex}")
    lines: list[str] = []
    show_table_names = suffix in (".ods", ".ots")

    def walk(node):
        tag = _local(node.tag)
        if tag in ("p", "h"):
            t = _clean_text("".join(node.itertext()))
            if t:
                lines.append(t)
            return
        if tag == "table":
            if show_table_names:
                nm = ""
                for k, v in node.attrib.items():
                    if _local(k) == "name":
                        nm = str(v)
                        break
                if nm:
                    lines.append(f"【{nm}】")
            for row in node.iter():
                if _local(row.tag) != "table-row":
                    continue
                cells: list[str] = []
                for cell in row:
                    if _local(cell.tag) not in ("table-cell", "covered-table-cell"):
                        continue
                    ps = ["".join(p.itertext()) for p in cell.iter() if _local(p.tag) in ("p", "h")]
                    cells.append(_clean_text(" ".join(x for x in ps if x.strip())))
                while cells and cells[-1] == "":
                    cells.pop()
                if any(cells):
                    lines.append("\t".join(cells))
            return
        for ch in node:
            walk(ch)

    walk(root)
    return "\n".join(lines)


def _extract_epub(path: Path) -> str:
    with zipfile.ZipFile(path) as zf:
        zr = _ZipReader(zf)
        names = [n for n in zf.namelist() if n.lower().endswith((".xhtml", ".html", ".htm"))]
        if not names:
            raise ValueError("不是有效的 EPUB（没有找到网页正文）")
        names.sort()
        parts: list[str] = []
        for n in names:
            _check_cancel()
            base = n.rsplit("/", 1)[-1].lower()
            if base in ("toc.xhtml", "toc.html", "nav.xhtml", "nav.html", "cover.xhtml", "cover.html"):
                continue
            try:
                raw = zr.read(n)
            except KeyError:
                continue
            except (ExtractionLimitError, ExtractionCancelled):
                raise
            except Exception:  # 单个章节损坏不影响其它章节
                continue
            t = _clean_text(_html_to_text(_decode_bytes(raw)))
            if t:
                parts.append(t)
        return "\n\n".join(parts)


# ---------------- RTF ----------------
_RTF_SKIP_DESTS = {
    "fonttbl", "colortbl", "stylesheet", "info", "pict", "object", "objdata", "header", "headerl",
    "headerr", "headerf", "footer", "footerl", "footerr", "footerf", "footnote", "listtable",
    "listoverridetable", "rsidtbl", "generator", "xmlnstbl", "themedata", "colorschememapping",
    "latentstyles", "datastore", "mmathPr", "revtbl", "pgdsctbl", "filetbl", "operator",
    "author", "company", "title", "subject", "keywords", "comment", "nonshppict", "shppict",
    "bkmkstart", "bkmkend", "fldinst", "private",
}
_RTF_CODEPAGES = {
    936: "gb18030", 950: "big5", 932: "cp932", 949: "cp949", 1252: "cp1252", 1251: "cp1251",
    1250: "cp1250", 1253: "cp1253", 1254: "cp1254", 1255: "cp1255", 1256: "cp1256",
    1257: "cp1257", 1258: "cp1258", 65001: "utf-8", 437: "cp437", 850: "cp850",
}
_RTF_SYMBOLS = {
    "par": "\n", "line": "\n", "sect": "\n", "page": "\n", "row": "\n",
    "tab": "\t", "cell": "\t", "emdash": "—", "endash": "–",
    "lquote": "‘", "rquote": "’", "ldblquote": "“", "rdblquote": "”", "bullet": "•",
    "emspace": " ", "enspace": " ", "qmspace": " ",
}


def _extract_rtf(data: bytes) -> str:
    s = data.decode("latin-1")
    m = re.search(r"\\ansicpg(\d+)", s)
    codepage = _RTF_CODEPAGES.get(int(m.group(1)), "cp1252") if m else "cp1252"
    n = len(s)
    i = 0
    out: list[str] = []
    stack: list[tuple[bool, int]] = []
    skip = False
    uc = 1
    skip_fallback = 0
    pending = bytearray()
    skip_next_dest = False

    def flush_bytes():
        nonlocal pending
        if pending:
            try:
                out.append(pending.decode(codepage, errors="replace"))
            except LookupError:
                out.append(pending.decode("cp1252", errors="replace"))
            pending = bytearray()

    while i < n:
        if not (i & 0xFFFF):
            _check_cancel()
        ch = s[i]
        if ch == "{":
            flush_bytes()
            stack.append((skip, uc))
            i += 1
            skip_next_dest = False
            continue
        if ch == "}":
            flush_bytes()
            if stack:
                skip, uc = stack.pop()
            skip_next_dest = False
            i += 1
            continue
        if ch == "\\":
            i += 1
            if i >= n:
                break
            c = s[i]
            if c.isalpha():
                j = i
                while j < n and s[j].isalpha():
                    j += 1
                word = s[i:j]
                k = j
                if k < n and s[k] == "-":
                    k += 1
                while k < n and s[k].isdigit():
                    k += 1
                try:
                    param = int(s[j:k]) if k > j else None
                except ValueError:
                    param = None
                i = k
                if i < n and s[i] == " ":
                    i += 1
                if skip_next_dest:
                    skip_next_dest = False
                    skip = True
                    continue
                if word in _RTF_SKIP_DESTS:
                    skip = True
                    continue
                if word == "ansicpg":
                    continue
                if word == "uc" and param is not None:
                    uc = max(0, param)
                    continue
                if word == "u" and param is not None:
                    flush_bytes()
                    if not skip:
                        code = param if param >= 0 else param + 65536
                        try:
                            out.append(chr(code))
                        except ValueError:
                            pass
                        skip_fallback = uc
                    continue
                if skip:
                    continue
                if word in _RTF_SYMBOLS:
                    flush_bytes()
                    out.append(_RTF_SYMBOLS[word])
            elif c == "'":
                hexs = s[i + 1:i + 3]
                i += 3
                if len(hexs) == 2 and all(x in "0123456789abcdefABCDEF" for x in hexs):
                    if skip_fallback > 0:
                        skip_fallback -= 1
                    elif not skip:
                        pending.append(int(hexs, 16))
                continue
            elif c == "*":
                skip_next_dest = True
                i += 1
            elif c in "\\{}":
                i += 1
                if not skip:
                    flush_bytes()
                    out.append(c)
            elif c == "~":
                i += 1
                if not skip:
                    flush_bytes()
                    out.append(" ")
            elif c in "-_:":
                i += 1
            elif c in "\r\n":
                i += 1
            else:
                i += 1
            continue
        # 普通字符
        i += 1
        if ch in "\r\n":
            continue
        if skip_fallback > 0:
            skip_fallback -= 1
            continue
        if skip:
            continue
        flush_bytes()
        out.append("\t" if ch == "\t" else ch)
    flush_bytes()
    return "".join(out)


# ---------------- 邮件 (.eml / .mht / .mhtml) ----------------
def _extract_email(path: Path) -> str:
    raw = path.read_bytes()
    try:
        msg = email.message_from_bytes(raw, policy=policy.default)
    except Exception as ex:
        raise ValueError(f"不是有效的邮件文件：{ex}")
    head: list[str] = []
    for label, key in (("主题", "Subject"), ("发件人", "From"), ("收件人", "To"), ("抄送", "Cc"), ("时间", "Date")):
        try:
            val = msg.get(key)
        except Exception:
            val = None
        if val:
            head.append(f"{label}：{str(val).strip()}")
    plain: list[str] = []
    html: list[str] = []
    attachments: list[str] = []
    try:
        parts = list(msg.walk())
    except Exception:
        parts = [msg]
    for part in parts:
        if part.is_multipart():
            continue
        try:
            ctype = part.get_content_type()
            disp = str(part.get_content_disposition() or "")
            fname = part.get_filename()
        except Exception:
            continue
        if disp == "attachment" or fname:
            attachments.append(str(fname or "(未命名附件)"))
            continue
        if ctype == "text/plain":
            try:
                data = part.get_payload(decode=True) or b""
                if not data:
                    raw_payload = part.get_payload()
                    if isinstance(raw_payload, str):
                        plain.append(raw_payload)
                    continue
                plain.append(_decode_with_charset(data, part.get_content_charset()))
            except Exception:
                continue
        elif ctype == "text/html":
            try:
                data = part.get_payload(decode=True) or b""
                if not data:
                    raw_payload = part.get_payload()
                    if isinstance(raw_payload, str):
                        html.append(raw_payload)
                    continue
                html.append(_decode_with_charset(data, part.get_content_charset()))
            except Exception:
                continue
        elif ctype not in ("multipart/alternative",):
            attachments.append(str(fname or ctype))
    sections: list[str] = []
    if head:
        sections.append("\n".join(head))
    body = ""
    if plain:
        body = "\n\n".join(plain)
    elif html:
        body = "\n\n".join(_html_to_text(h) for h in html)
    body = _clean_text(body)
    if body:
        sections.append("正文：\n" + body)
    if attachments:
        shown = attachments[:30]
        extra = f" 等共 {len(attachments)} 个" if len(attachments) > len(shown) else ""
        sections.append("附件列表：" + "、".join(shown) + extra)
    return "\n\n".join(sections)


def _extract_ipynb(path: Path) -> str:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig", errors="replace"))
    except Exception as ex:
        raise ValueError(f"不是有效的 .ipynb 文件：{ex}")
    cells = data.get("cells") if isinstance(data, dict) else None
    if not isinstance(cells, list):
        raise ValueError("不是有效的 .ipynb 文件（没有 cells）")
    parts: list[str] = []
    for c in cells:
        if not isinstance(c, dict):
            continue
        src = c.get("source")
        if isinstance(src, list):
            src = "".join(str(x) for x in src)
        src = str(src or "").strip()
        if not src:
            continue
        ct = str(c.get("cell_type") or "")
        label = "【代码】" if ct == "code" else ("【Markdown】" if ct == "markdown" else f"【{ct or '单元'}】")
        parts.append(label + "\n" + src)
    return "\n\n".join(parts)


_LEGACY_SPLIT_RE = re.compile(
    r"[^\x09\x0a\x0d\x20-\x7e\u00a0-\u024f\u2000-\u206f\u3000-\u303f\u3400-\u9fff\uff00-\uffef]{2,}"
)


def _extract_legacy_binary(data: bytes) -> str:
    """从旧版二进制 Office/WPS 文档里尽力抠出可读文字（UTF-16LE 文本片段 + 较长 ASCII 片段）。
    只是启发式提取，可能不完整；提取不到返回空串（调用方会提示另存为新格式）。"""
    if not data:
        return ""
    cands: list[str] = []
    try:
        text16 = data.decode("utf-16-le", errors="ignore")
    except Exception:
        text16 = ""
    for raw in _LEGACY_SPLIT_RE.split(text16):
        seg = raw.strip("\x00 \t\r\n")
        if len(seg) < 4:
            continue
        cjk = len(re.findall(r"[\u4e00-\u9fff]", seg))
        letters = len(re.findall(r"[A-Za-z]", seg))
        printable = len(re.findall(r"[A-Za-z0-9\u4e00-\u9fff]", seg))
        if cjk == 0 and (letters < 4 or printable < len(seg) * 0.6):
            continue
        if cjk:
            seg = re.sub(
                r"[^\u4e00-\u9fff\u3000-\u303f\uff00-\uffefA-Za-z0-9\s.,;:()（）【】\[\]\"'\-_/%+!?，。；：、]",
                " ", seg,
            )
            seg = re.sub(r"\s+", " ", seg).strip()
            if len(seg) < 4:
                continue
        cands.append(seg)
    try:
        text8 = data.decode("latin-1", errors="ignore")
    except Exception:
        text8 = ""
    for m in re.finditer(r"[\x20-\x7e]{12,}", text8):
        s = m.group(0).strip()
        if re.search(r"[A-Za-z]{4,}", s) and sum(c.isalpha() or c == " " for c in s) >= len(s) * 0.6:
            cands.append(s)
    out: list[str] = []
    seen: set = set()
    for c in cands:
        key = " ".join(c.split())
        if len(key) < 4 or key in seen:
            continue
        seen.add(key)
        out.append(key)
        if len(out) >= 300:
            break
    return "\n".join(out)


def _extract_image_ocr(path: Path, max_chars: int = MAX_DOC_CHARS) -> str:
    """可选 OCR：装了 Pillow + pytesseract（以及系统 Tesseract）才可用，否则抛 ValueError 给出中文说明。"""
    try:
        from PIL import Image  # type: ignore
    except Exception:
        raise ValueError("未启用 OCR（缺少可选组件 Pillow）：图片原件已保存，可让支持读图的工具直接看原件")
    try:
        import pytesseract  # type: ignore
    except Exception:
        raise ValueError("未启用 OCR（缺少可选组件 pytesseract 或系统 Tesseract）：图片原件已保存，可让支持读图的工具直接看原件")
    try:
        with Image.open(str(path)) as img:
            _check_cancel()
            lang = os.environ.get("HANDOFF_OCR_LANG", "chi_sim+eng")
            try:
                text = pytesseract.image_to_string(img, lang=lang)
            except Exception:
                text = pytesseract.image_to_string(img)
    except ExtractionCancelled:
        raise
    except Exception as ex:
        raise ValueError(f"OCR 识别失败（{type(ex).__name__}）：{str(ex)[:200]}")
    return str(text or "")


def _looks_text(data: bytes) -> bool:
    if not data:
        return True
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        return True
    if b"\x00" in data[:4096]:
        return False
    sample = data[:4096]
    bad = sum(1 for b in sample if b < 9 or 14 <= b < 32)
    return bad / len(sample) < 0.02


def extract_document_text(path, max_chars: int = MAX_DOC_CHARS, cancel=None) -> dict:
    """读取一个文件并提取文本。返回 dict：
    {ok, path, name, suffix, kind, text, total_chars, truncated, cancelled, error}
    失败时 ok=False、error 给中文原因；不会抛异常。
    cancel：可选回调（返回 True 表示取消），提取中会尽快停下，返回 cancelled=True、error="已取消"。
    """
    p = Path(str(path))
    out = {
        "ok": False, "path": str(p), "name": p.name, "suffix": p.suffix.lower(),
        "kind": "", "text": "", "total_chars": 0, "truncated": False, "cancelled": False, "error": "",
    }
    prev_cb = getattr(_CANCEL, "cb", None)
    _CANCEL.cb = cancel
    try:
        if cancel is not None and _cancelled():
            raise ExtractionCancelled()
        if not p.exists():
            out["error"] = "文件不存在"
            return out
        if not p.is_file():
            out["error"] = "不是文件（可能是文件夹）"
            return out
        try:
            size = p.stat().st_size
        except OSError:
            size = 0
        if size > MAX_DOC_FILE_BYTES:
            out["error"] = f"文件太大（{size // (1024 * 1024)} MB，上限 {MAX_DOC_FILE_BYTES // (1024 * 1024)} MB），未提取文字"
            return out
        suffix = out["suffix"]
        if suffix in LEGACY_SUFFIXES:
            out["kind"] = "legacy"
            text = _extract_legacy_binary(p.read_bytes())
            if not text.strip():
                out["error"] = (
                    f"暂不支持直接读取旧版 {suffix} 二进制文档（没找到可读文字）：请另存为 .docx / .xlsx / .pptx 或 .txt "
                    "再拖入（原件已保存）"
                )
                return out
            text = "（旧版二进制格式，以下为尽力提取出的可读文字，可能不完整；重要内容请另存为新格式）\n" + text
        elif suffix in IMAGE_SUFFIXES:
            out["kind"] = "image"
            try:
                text = _extract_image_ocr(p)
            except ValueError as ex:
                out["error"] = str(ex)
                return out
            if not text.strip():
                out["error"] = "图片里没识别出文字（OCR 结果为空）：原件已保存，可让支持读图的工具直接看原件"
                return out
        elif suffix in UNSUPPORTED_HINTS:
            out["error"] = UNSUPPORTED_HINTS[suffix]
            return out
        elif suffix in DOCX_SUFFIXES:
            out["kind"] = "docx"
            text = _extract_docx(p)
        elif suffix in PPTX_SUFFIXES:
            out["kind"] = "pptx"
            text = _extract_pptx(p)
        elif suffix in XLSX_SUFFIXES:
            out["kind"] = "xlsx"
            text = _extract_xlsx(p)
        elif suffix == ".xls":
            out["kind"] = "xls"
            text = _extract_xls(p)
        elif suffix == ".pdf":
            out["kind"] = "pdf"
            text = _extract_pdf(p)
        elif suffix in ODF_SUFFIXES:
            out["kind"] = "odf"
            text = _extract_odf(p, suffix)
        elif suffix == ".epub":
            out["kind"] = "epub"
            text = _extract_epub(p)
        elif suffix == ".rtf":
            out["kind"] = "rtf"
            text = _extract_rtf(p.read_bytes())
        elif suffix in MAIL_SUFFIXES:
            out["kind"] = "email"
            text = _extract_email(p)
        elif suffix == ".ipynb":
            out["kind"] = "ipynb"
            text = _extract_ipynb(p)
        elif suffix in HTML_SUFFIXES:
            out["kind"] = "html"
            text = _html_to_text(_decode_bytes(p.read_bytes()))
        else:
            data = p.read_bytes()
            if suffix in TEXT_SUFFIXES:
                if b"\x00" in data[:4096] and not (data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff")):
                    out["error"] = "看起来是二进制文件，暂不支持直接读取（可转成 txt/docx/md 等文本格式）"
                    return out
                out["kind"] = "text"
                text = _decode_bytes(data)
            else:
                if not _looks_text(data):
                    shown = suffix or "该"
                    out["error"] = f"暂不支持直接读取 {shown} 这种二进制格式"
                    return out
                out["kind"] = "text"
                text = _decode_bytes(data)
        clipped, total, truncated = _clip(text, max_chars)
        if not clipped:
            out["error"] = "文件里没有可读取的文字内容"
            return out
        out.update({"ok": True, "text": clipped, "total_chars": total, "truncated": truncated})
        return out
    except ExtractionCancelled:
        out["cancelled"] = True
        out["error"] = "已取消"
        return out
    except ExtractionLimitError as ex:
        out["error"] = str(ex)
        return out
    except zipfile.BadZipFile:
        out["error"] = "文件损坏或不是有效的 Office / OpenDocument / EPUB 文件"
        return out
    except ValueError as ex:
        out["error"] = str(ex)
        return out
    except Exception as ex:
        out["error"] = f"读取失败：{type(ex).__name__}: {ex}"
        return out
    finally:
        _CANCEL.cb = prev_cb
