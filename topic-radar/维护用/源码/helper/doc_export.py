"""纯 Python 标准库导出 Word（.docx）与带 UTF-8 BOM 的 txt 文稿，支持单篇、多篇 ZIP 或合并导出。"""

import io
import re
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from settings import COMMON

if str(COMMON) not in sys.path:
    sys.path.insert(0, str(COMMON))

import storage  # noqa: E402
from wxc.util import UserError, safe_name  # noqa: E402

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
TXT_MIME = "text/plain; charset=utf-8"
ZIP_MIME = "application/zip"

_XML_ILLEGAL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")

_CONTENT_TYPES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
</Types>
"""

_ROOT_RELS_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>
"""

_DOC_RELS_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>
"""

_STYLES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:docDefaults>
    <w:rPrDefault>
      <w:rPr>
        <w:rFonts w:ascii="PingFang SC" w:eastAsia="PingFang SC" w:hAnsi="PingFang SC" w:cs="PingFang SC"/>
        <w:sz w:val="22"/>
        <w:szCs w:val="22"/>
      </w:rPr>
    </w:rPrDefault>
  </w:docDefaults>
</w:styles>
"""


def _xml_text(value):
    cleaned = _XML_ILLEGAL_RE.sub("", str(value or ""))
    return escape(cleaned)


def _docx_paragraph(text, *, bold=False, size_half_pt=22, space_after=120, color=None):
    rpr_parts = [
        '<w:rFonts w:ascii="PingFang SC" w:eastAsia="PingFang SC" w:hAnsi="PingFang SC" w:cs="PingFang SC"/>',
        f'<w:sz w:val="{size_half_pt}"/>',
        f'<w:szCs w:val="{size_half_pt}"/>',
    ]
    if bold:
        rpr_parts.append("<w:b/>")
    if color:
        rpr_parts.append(f'<w:color w:val="{color}"/>')
    rpr = f"<w:rPr>{''.join(rpr_parts)}</w:rPr>"
    ppr = f'<w:pPr><w:spacing w:after="{space_after}" w:line="320" w:lineRule="auto"/></w:pPr>'
    return f'<w:p>{ppr}<w:r>{rpr}<w:t xml:space="preserve">{_xml_text(text)}</w:t></w:r></w:p>'


def build_docx_bytes(sections):
    """用纯标准库把一篇或多篇文稿打包成合法 OOXML .docx 字节流。"""
    paras = []
    for idx, sec in enumerate(sections):
        if idx > 0:
            paras.append(_docx_paragraph("————————————————————", size_half_pt=20, space_after=160, color="94A3B8"))
        title = str(sec.get("title") or "未命名文稿").strip()
        meta = str(sec.get("meta") or "").strip()
        body = str(sec.get("body") or "").replace("\r\n", "\n").replace("\r", "\n")
        paras.append(_docx_paragraph(title, bold=True, size_half_pt=28, space_after=100))
        if meta:
            paras.append(_docx_paragraph(meta, size_half_pt=19, space_after=160, color="64748B"))
        for line in body.split("\n"):
            paras.append(_docx_paragraph(line, size_half_pt=22, space_after=100))

    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">\n'
        "  <w:body>\n"
        f"    {''.join(paras)}\n"
        '    <w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr>\n'
        "  </w:body>\n"
        "</w:document>\n"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", _CONTENT_TYPES_XML.encode("utf-8"))
        zf.writestr("_rels/.rels", _ROOT_RELS_XML.encode("utf-8"))
        zf.writestr("word/_rels/document.xml.rels", _DOC_RELS_XML.encode("utf-8"))
        zf.writestr("word/styles.xml", _STYLES_XML.encode("utf-8"))
        zf.writestr("word/document.xml", document_xml.encode("utf-8"))
    return buf.getvalue()


def build_txt_bytes(sections):
    """生成带 UTF-8 BOM 的纯文本字节流，确保 Windows 记事本打开不乱码。"""
    blocks = []
    for sec in sections:
        title = str(sec.get("title") or "未命名文稿").strip()
        meta = str(sec.get("meta") or "").strip()
        body = str(sec.get("body") or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        lines = [title]
        if meta:
            lines.append(meta)
        lines.append("")
        lines.append(body)
        blocks.append("\n".join(lines))
    joined = "\n\n========================================\n\n".join(blocks) + "\n"
    return joined.replace("\n", "\r\n").encode("utf-8-sig")


def _format_meta(item, content_label):
    parts = []
    if item.get("blogger"):
        parts.append(f"博主：{item['blogger']}")
    if item.get("date"):
        parts.append(f"发布日期：{item['date']}")
    if item.get("forward") is not None and item.get("forward") != "":
        parts.append(f"转发数：{item['forward']}")
    if content_label:
        parts.append(f"版本：{content_label}")
    return " ｜ ".join(parts)


CONTENT_LABELS = {
    "mandarin": ("普通话稿", "普通话稿"),
    "cantonese": ("粤语逐字稿", "粤语逐字稿"),
    "raw": ("原始识别稿", "原始识别稿"),
}


def export_scripts(material_root, items, *, fmt="docx", content="mandarin", multi_mode="zip"):
    """按严格路径白名单读取素材目录内文稿，导出 .docx / .txt 或多篇 ZIP/合并文件。"""
    if fmt not in ("docx", "txt"):
        raise UserError("导出格式只能选 Word（docx）或纯文本（txt）。")
    if content not in CONTENT_LABELS:
        raise UserError("导出内容只能选普通话稿、粤语逐字稿或原始识别稿。")
    if multi_mode not in ("zip", "merged"):
        raise UserError("多条导出方式只能选打包成 ZIP 或合并成一个文件。")
    if not items:
        raise UserError("请先选择要导出的文稿。")

    _, content_label = CONTENT_LABELS[content]
    sections = []
    for idx, item in enumerate(items, start=1):
        rel = item.get("rel_path")
        abs_path = storage.resolve_material_path(material_root, rel, forbid_symlink=True)
        if not abs_path.is_file():
            raise UserError(f"找不到要导出的文稿文件：{item.get('title') or idx}")
        text = abs_path.read_text(encoding="utf-8-sig").strip()
        title = str(item.get("title") or abs_path.stem).strip()
        sections.append({
            "title": title,
            "meta": _format_meta(item, content_label),
            "body": text,
            "filename_stem": safe_name(f"{item.get('date') or ''}-{item.get('blogger') or ''}-{title}".strip("-"), max_len=60) or f"文稿-{idx}",
        })

    ext = ".docx" if fmt == "docx" else ".txt"
    builder = build_docx_bytes if fmt == "docx" else build_txt_bytes
    mime = DOCX_MIME if fmt == "docx" else TXT_MIME

    if len(sections) == 1:
        sec = sections[0]
        return f"{sec['filename_stem']}-{content_label}{ext}", mime, builder([sec])

    if multi_mode == "merged":
        return f"视频号文稿合集-{content_label}-{len(sections)}篇{ext}", mime, builder(sections)

    buf = io.BytesIO()
    used_names = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for idx, sec in enumerate(sections, start=1):
            base = f"{idx:02d}-{sec['filename_stem']}-{content_label}"
            cand = base + ext
            suffix = 2
            while cand in used_names:
                cand = f"{base}-{suffix}{ext}"
                suffix += 1
            used_names.add(cand)
            zf.writestr(cand, builder([sec]))
    return f"视频号文稿打包-{content_label}-{len(sections)}篇.zip", ZIP_MIME, buf.getvalue()
