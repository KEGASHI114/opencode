"""Core DOCX inspection, fill, audit, and rendering engine for qj-ich-docx MCP."""

from __future__ import annotations

import calendar
import glob
import io
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import unquote
from xml.etree import ElementTree as ET

from docx import Document
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Emu
from docx.table import _Cell
from PIL import Image, ImageOps

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
WP_NS = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"

W = f"{{{W_NS}}}"
WP = f"{{{WP_NS}}}"
A = f"{{{A_NS}}}"
R = f"{{{R_NS}}}"
REL = f"{{{REL_NS}}}"

EMU_PER_TWIP = 635
DEFAULT_LOCATION = "衢江区非遗馆"
DEFAULT_ORGANIZERS = ["衢江区文广旅体局", "衢江区非遗馆"]
BODY_FONT = "宋体"
BODY_SIZE_PT = 12
TITLE_SIZE_PT = 18
BODY_SZ_VAL = str(BODY_SIZE_PT * 2)  # 24 half-points
TITLE_SZ_VAL = str(TITLE_SIZE_PT * 2)  # 36 half-points
IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"})
THEME_FONT_ATTRS = ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme")
EXPECTED_ROW_CELL_COUNTS = (2, 8, 3, 3, 2)
SIGNIN_PLACEHOLDER = "签到表图"
TEMPLATE_STEM_MARKERS = ("空白模板", "template")

CN_NUMERALS = ("一", "二", "三", "四", "五", "六", "七", "八", "九", "十")


def _allowed_roots() -> list[Path]:
    raw = os.environ.get("QJ_ICH_ALLOWED_ROOTS", "").strip()
    if raw:
        return [Path(os.path.realpath(Path(part.strip()).expanduser())) for part in raw.split(os.pathsep) if part.strip()]
    home = Path.home().resolve()
    roots = [home / name for name in ("Documents", "Desktop", "Downloads")]
    if os.environ.get("RUNE_DIRS_ROOT"):
        roots.append(Path(os.environ["RUNE_DIRS_ROOT"]).expanduser().resolve() / "Documents")
    return [root for root in roots if root == Path(os.path.realpath(root))]


def _default_template_path() -> Path | None:
    raw = os.environ.get("QJ_ICH_DEFAULT_TEMPLATE", "").strip()
    if not raw:
        return None
    path = Path(raw).expanduser().absolute()
    if path.suffix.lower() != ".docx" or path != Path(os.path.realpath(path)):
        raise PermissionError("Default template must be a direct .docx path")
    return path


def _is_within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def resolve_safe_path(raw_path: str, *, allow_default_template: bool = False) -> Path:
    """Require an approved document root or the exact read-only template after resolving links."""
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ValueError("Path must be a non-empty string")
    resolved = Path(os.path.realpath(Path(raw_path).expanduser()))
    roots = _allowed_roots()
    if allow_default_template:
        tpl = _default_template_path()
        if tpl is not None and resolved == tpl:
            return resolved
    if any(_is_within(resolved, root) for root in roots):
        return resolved
    raise PermissionError(f"Access denied: path '{resolved}' is outside QJ_ICH_ALLOWED_ROOTS")


def parse_activity_date(raw: str) -> tuple[int, int, int]:
    """Parse YYYY/M/D, YYYY-M-D, or YYYY年M月D日 into validated (year, month, day)."""
    if not isinstance(raw, str):
        raise ValueError(f"Invalid date: {raw!r}")
    s = raw.strip()
    m = re.fullmatch(r"(\d{4})[/\-年]\s*0?(\d{1,2})[/\-月]\s*0?(\d{1,2})日?", s)
    if not m:
        raise ValueError(f"Invalid date {raw!r}: expected YYYY/M/D (e.g. 2026/10/24)")
    year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if not (1900 <= year <= 2100):
        raise ValueError(f"Date year out of range: {year}")
    if not (1 <= month <= 12):
        raise ValueError(f"Date month out of range: {month}")
    max_day = calendar.monthrange(year, month)[1]
    if not (1 <= day <= max_day):
        raise ValueError(f"Date day out of range for {year}/{month}: {day}")
    return year, month, day


def format_page1_date(year: int, month: int, day: int) -> str:
    return f"{year}/{month}/{day}"


def parse_time_range(raw: str) -> tuple[str, str, str]:
    """Parse HH:MM-HH:MM (24h) and return (normalized_range, start_hhmm, end_hhmm)."""
    if not isinstance(raw, str):
        raise ValueError(f"Invalid time range: {raw!r}")
    s = raw.strip()
    m = re.fullmatch(r"(\d{1,2}):(\d{2})\s*[-–—~～]\s*(\d{1,2}):(\d{2})", s)
    if not m:
        raise ValueError(f"Invalid time range {raw!r}: expected HH:MM-HH:MM (e.g. 10:00-11:30)")
    sh, sm, eh, em = (int(g) for g in m.groups())
    if not (0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 23 and 0 <= em <= 59):
        raise ValueError(f"Time out of 24-hour range: {raw!r}")
    if (sh, sm) >= (eh, em):
        raise ValueError(f"Start time must be earlier than end time: {raw!r}")
    start_s = f"{sh:02d}:{sm:02d}"
    end_s = f"{eh:02d}:{em:02d}"
    return f"{start_s}-{end_s}", start_s, end_s


def format_page2_datetime(year: int, month: int, day: int, start_hhmm: str) -> str:
    return f"{year}年{month}月{day}日 {start_hhmm}"


def parse_participants(raw: Any) -> str:
    """Validate participants as a positive/non-negative integer or digit-only string (no '人')."""
    if isinstance(raw, bool):
        raise ValueError("participants must be a number, not a boolean")
    if isinstance(raw, int):
        if raw < 0:
            raise ValueError(f"participants must be non-negative, got {raw}")
        return str(raw)
    if isinstance(raw, str):
        s = raw.strip()
        if re.fullmatch(r"\d+", s):
            return str(int(s))
        raise ValueError(f"participants must contain digits only (no unit such as '人'), got {raw!r}")
    raise ValueError(f"Invalid participants value: {raw!r}")


def _publish_docx(source: Path, requested: Path) -> tuple[Path, bool]:
    match = re.match(r"^(.*)_v(\d+)$", requested.stem)
    stem, version = (match.group(1), int(match.group(2)) + 1) if match else (requested.stem, 2)
    candidate = requested
    while True:
        try:
            # Same filesystem. Link publishes the complete file without replacing any existing version.
            os.link(source, candidate)
            return candidate, candidate != requested
        except FileExistsError:
            candidate = requested.with_name(f"{stem}_v{version}.docx")
            version += 1


def _set_rpr_font(rpr: Any, *, size_pt: int = BODY_SIZE_PT, bold: bool = False, font_name: str = BODY_FONT) -> None:
    """Populate w:rPr in OOXML-valid order with explicit East Asian font and zero theme attributes."""
    for child in list(rpr):
        tag = child.tag
        if tag in {qn("w:rFonts"), qn("w:b"), qn("w:bCs"), qn("w:sz"), qn("w:szCs"), qn("w:lang")}:
            rpr.remove(child)

    r_fonts = OxmlElement("w:rFonts")
    r_fonts.set(qn("w:hint"), "eastAsia")
    r_fonts.set(qn("w:ascii"), font_name)
    r_fonts.set(qn("w:hAnsi"), font_name)
    r_fonts.set(qn("w:eastAsia"), font_name)
    r_fonts.set(qn("w:cs"), font_name)

    sz_val = str(int(size_pt * 2))
    b_el = OxmlElement("w:b")
    b_cs_el = OxmlElement("w:bCs")
    if not bold:
        b_el.set(qn("w:val"), "0")
        b_cs_el.set(qn("w:val"), "0")

    sz_el = OxmlElement("w:sz")
    sz_el.set(qn("w:val"), sz_val)
    sz_cs_el = OxmlElement("w:szCs")
    sz_cs_el.set(qn("w:val"), sz_val)

    lang_el = OxmlElement("w:lang")
    lang_el.set(qn("w:eastAsia"), "zh-CN")

    # Insert in strict CT_RPr order: rStyle, rFonts, b, bCs, ..., sz, szCs, ..., lang
    insert_at = 0
    for i, child in enumerate(list(rpr)):
        if child.tag == qn("w:rStyle"):
            insert_at = i + 1
    for el in (r_fonts, b_el, b_cs_el):
        rpr.insert(insert_at, el)
        insert_at += 1

    # Place sz/szCs before lang or end (keep before highlight/u/effect if needed)
    after_sz = {qn("w:highlight"), qn("w:u"), qn("w:effect"), qn("w:bdr"), qn("w:shd"), qn("w:lang"), qn("w:rtl")}
    sz_pos = len(rpr)
    for i, child in enumerate(list(rpr)):
        if child.tag in after_sz:
            sz_pos = i
            break
    rpr.insert(sz_pos, sz_el)
    rpr.insert(sz_pos + 1, sz_cs_el)
    rpr.append(lang_el)


def _build_ppr(
    *,
    jc: str | None = None,
    space_before: int | None = None,
    space_after: int | None = None,
    line: int | None = None,
    line_rule: str = "auto",
    ind_left: int | None = None,
    first_line: int | None = None,
    first_line_chars: int | None = None,
    keep_next: bool = False,
    font_size_pt: int = BODY_SIZE_PT,
    bold: bool = False,
) -> Any:
    """Create a clean CT_PPr with no w:numPr and valid child ordering."""
    ppr = OxmlElement("w:pPr")
    if keep_next:
        ppr.append(OxmlElement("w:keepNext"))
    if any(v is not None for v in (space_before, space_after, line)):
        sp = OxmlElement("w:spacing")
        if space_before is not None:
            sp.set(qn("w:before"), str(space_before))
        if space_after is not None:
            sp.set(qn("w:after"), str(space_after))
        if line is not None:
            sp.set(qn("w:line"), str(line))
            sp.set(qn("w:lineRule"), line_rule)
        ppr.append(sp)
    if any(v is not None for v in (ind_left, first_line, first_line_chars)):
        ind = OxmlElement("w:ind")
        if ind_left is not None:
            ind.set(qn("w:left"), str(ind_left))
        if first_line is not None:
            ind.set(qn("w:firstLine"), str(first_line))
        if first_line_chars is not None:
            ind.set(qn("w:firstLineChars"), str(first_line_chars))
        ppr.append(ind)
    if jc is not None:
        jc_el = OxmlElement("w:jc")
        jc_el.set(qn("w:val"), jc)
        ppr.append(jc_el)
    rpr = OxmlElement("w:rPr")
    _set_rpr_font(rpr, size_pt=font_size_pt, bold=bold)
    ppr.append(rpr)
    return ppr


def _make_text_paragraph(
    text: str,
    *,
    size_pt: int = BODY_SIZE_PT,
    bold: bool = False,
    jc: str | None = None,
    space_before: int | None = None,
    space_after: int | None = None,
    line: int | None = None,
    ind_left: int | None = None,
    first_line: int | None = None,
    first_line_chars: int | None = None,
    keep_next: bool = False,
) -> Any:
    p = OxmlElement("w:p")
    p.append(
        _build_ppr(
            jc=jc,
            space_before=space_before,
            space_after=space_after,
            line=line,
            ind_left=ind_left,
            first_line=first_line,
            first_line_chars=first_line_chars,
            keep_next=keep_next,
            font_size_pt=size_pt,
            bold=bold,
        )
    )
    if text:
        r = OxmlElement("w:r")
        rpr = OxmlElement("w:rPr")
        _set_rpr_font(rpr, size_pt=size_pt, bold=bold)
        r.append(rpr)
        t = OxmlElement("w:t")
        if text[0].isspace() or text[-1].isspace():
            t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        t.text = text
        r.append(t)
        p.append(r)
    return p


def _normalize_existing_paragraph_runs(p_el: Any, *, size_pt: int = BODY_SIZE_PT, bold: bool = False) -> None:
    """Force explicit 宋体 font on an untouched label/title paragraph without changing its text."""
    ppr = p_el.find(qn("w:pPr"))
    if ppr is not None:
        rpr = ppr.find(qn("w:rPr"))
        if rpr is not None:
            _set_rpr_font(rpr, size_pt=size_pt, bold=bold)
    for r in p_el.findall(qn("w:r")):
        t_text = "".join(t.text or "" for t in r.findall(qn("w:t")))
        if not t_text:
            continue
        rpr = r.find(qn("w:rPr"))
        if rpr is None:
            rpr = OxmlElement("w:rPr")
            r.insert(0, rpr)
        _set_rpr_font(rpr, size_pt=size_pt, bold=bold)


def _physical_cells(table: Any, row_idx: int) -> list[_Cell]:
    trs = table._tbl.findall(qn("w:tr"))
    if row_idx < 0 or row_idx >= len(trs):
        raise ValueError(f"Template table missing row index {row_idx} (found {len(trs)} rows)")
    return [_Cell(tc, table) for tc in trs[row_idx].findall(qn("w:tc"))]


def _clear_tc_content(tc: Any) -> None:
    """Remove all content elements from w:tc while keeping w:tcPr intact."""
    for child in list(tc):
        if child.tag != qn("w:tcPr"):
            tc.remove(child)


def _set_tc_text(
    tc: Any,
    paragraphs: list[str],
    *,
    jc: str = "center",
    size_pt: int = BODY_SIZE_PT,
    bold: bool = False,
    space_before: int | None = None,
    space_after: int | None = None,
    line: int | None = None,
    ind_left: int | None = None,
) -> None:
    _clear_tc_content(tc)
    items = paragraphs if paragraphs else [""]
    for text in items:
        tc.append(
            _make_text_paragraph(
                text,
                size_pt=size_pt,
                bold=bold,
                jc=jc,
                space_before=space_before,
                space_after=space_after,
                line=line,
                ind_left=ind_left,
            )
        )


def _cell_box_emu(table: Any, row_idx: int, tc_idx: int, *, vmerge_rows: int = 1) -> tuple[int, int]:
    trs = table._tbl.findall(qn("w:tr"))
    tc = trs[row_idx].findall(qn("w:tc"))[tc_idx]
    tc_pr = tc.find(qn("w:tcPr"))
    tc_w = 4600
    if tc_pr is not None:
        w_el = tc_pr.find(qn("w:tcW"))
        if w_el is not None and w_el.get(qn("w:w")):
            tc_w = int(w_el.get(qn("w:w")))

    mar_left, mar_right = 108, 108
    tbl_pr = table._tbl.find(qn("w:tblPr"))
    for holder in (
        tbl_pr.find(qn("w:tblCellMar")) if tbl_pr is not None else None,
        tc_pr.find(qn("w:tcMar")) if tc_pr is not None else None,
    ):
        if holder is None:
            continue
        l_el = holder.find(qn("w:left"))
        r_el = holder.find(qn("w:right"))
        if l_el is not None and l_el.get(qn("w:w")):
            mar_left = int(l_el.get(qn("w:w")))
        if r_el is not None and r_el.get(qn("w:w")):
            mar_right = int(r_el.get(qn("w:w")))

    total_h = 0
    for ri in range(row_idx, min(row_idx + vmerge_rows, len(trs))):
        tr_pr = trs[ri].find(qn("w:trPr"))
        h_el = tr_pr.find(qn("w:trHeight")) if tr_pr is not None else None
        if h_el is not None and h_el.get(qn("w:val")):
            total_h += int(h_el.get(qn("w:val")))
        else:
            total_h += 3932

    avail_w = max(720, tc_w - mar_left - mar_right - 60)
    avail_h = max(720, total_h - 180)
    return avail_w * EMU_PER_TWIP, avail_h * EMU_PER_TWIP


def _fit_emu(width_px: int, height_px: int, max_w_emu: int, max_h_emu: int) -> tuple[int, int]:
    if width_px <= 0 or height_px <= 0:
        raise ValueError(f"Invalid image dimensions: {width_px}x{height_px}")
    scale = min(max_w_emu / width_px, max_h_emu / height_px)
    return max(1, round(width_px * scale)), max(1, round(height_px * scale))


def _prepare_image(img_path: Path) -> tuple[str | io.BytesIO, int, int, bool]:
    """Read image, apply EXIF orientation when needed, and convert non-PNG/JPEG to PNG."""
    with Image.open(img_path) as im:
        fmt = (im.format or "").upper()
        exif = im.getexif()
        orientation = exif.get(274, 1) if exif else 1
        needs_reencode = orientation != 1 or fmt not in ("PNG", "JPEG")
        if needs_reencode:
            transposed = ImageOps.exif_transpose(im)
            buf = io.BytesIO()
            if fmt == "JPEG" and transposed.mode in ("RGB", "L"):
                transposed.save(buf, format="JPEG", quality=92)
            else:
                if transposed.mode not in ("RGB", "RGBA", "L"):
                    transposed = transposed.convert("RGB")
                transposed.save(buf, format="PNG")
            buf.seek(0)
            w, h = transposed.size
            return buf, w, h, orientation != 1
        w, h = im.size
        return str(img_path), w, h, False


def _set_tc_image(cell: _Cell, img_path: Path, max_w_emu: int, max_h_emu: int) -> dict[str, Any]:
    _clear_tc_content(cell._tc)
    p_el = _make_text_paragraph("", jc="center", space_before=0, space_after=0)
    cell._tc.append(p_el)
    source, w_px, h_px, transposed = _prepare_image(img_path)
    cx, cy = _fit_emu(w_px, h_px, max_w_emu, max_h_emu)
    p = cell.paragraphs[0]
    run = p.add_run()
    run.add_picture(source, width=Emu(cx), height=Emu(cy))
    return {
        "source": str(img_path),
        "width_px": w_px,
        "height_px": h_px,
        "exif_transposed": transposed,
        "width_emu": cx,
        "height_emu": cy,
    }


def _prune_orphan_media(src_zip: Path, dst_zip: Path) -> int:
    """Copy a .docx zip atomically while dropping unreferenced image rels and word/media/* entries."""
    removed = 0
    ET.register_namespace("", REL_NS)
    with zipfile.ZipFile(src_zip, "r") as zin:
        names = set(zin.namelist())
        doc_used_rids: set[str] = set()
        doc_parsed = False
        if "word/document.xml" in names:
            try:
                doc_root = ET.fromstring(zin.read("word/document.xml"))
                doc_parsed = True
                for el in doc_root.iter():
                    for attr, val in el.attrib.items():
                        if attr.startswith(R) and val:
                            doc_used_rids.add(val)
            except ET.ParseError:
                pass

        rewritten_rels: dict[str, bytes] = {}
        referenced: set[str] = set()
        for name in zin.namelist():
            if not name.endswith(".rels"):
                continue
            rel_dir = posixpath.dirname(name)
            # `_rels/.rels` -> root `""`; `word/_rels/document.xml.rels` -> `"word"`
            base_dir = posixpath.dirname(rel_dir) if posixpath.basename(rel_dir) == "_rels" else rel_dir
            try:
                root = ET.fromstring(zin.read(name))
            except ET.ParseError:
                continue
            modified = False
            for rel in list(root.findall(f"{REL}Relationship")):
                if rel.get("TargetMode") == "External":
                    continue
                rel_type = rel.get("Type", "")
                rid = rel.get("Id", "")
                if (
                    name == "word/_rels/document.xml.rels"
                    and doc_parsed
                    and rel_type.endswith("/image")
                    and rid
                    and rid not in doc_used_rids
                ):
                    root.remove(rel)
                    modified = True
                    continue
                target = rel.get("Target", "")
                if not target:
                    continue
                target_clean = unquote(target.split("#", 1)[0])
                if target_clean.startswith("/"):
                    norm = posixpath.normpath(target_clean.lstrip("/"))
                else:
                    norm = posixpath.normpath(posixpath.join(base_dir, target_clean))
                referenced.add(norm)
            if modified:
                rewritten_rels[name] = ET.tostring(root, encoding="utf-8", xml_declaration=True)

        with zipfile.ZipFile(dst_zip, "w", compression=zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                if item.filename.startswith("word/media/") and not item.is_dir():
                    if posixpath.normpath(item.filename) not in referenced:
                        removed += 1
                        continue
                data = rewritten_rels.get(item.filename)
                if data is None:
                    data = zin.read(item.filename)
                zout.writestr(item, data)
    return removed


def _paragraph_has_page_break(el: Any) -> bool:
    if el.tag != qn("w:p"):
        return False
    ppr = el.find(qn("w:pPr"))
    if ppr is not None and ppr.find(qn("w:pageBreakBefore")) is not None:
        return True
    for br in el.iter(qn("w:br")):
        if br.get(qn("w:type")) == "page":
            return True
    return False


def _rebuild_page2(
    doc: Document,
    *,
    plan_title: str,
    theme: str,
    background_paragraphs: list[str],
    page2_time: str,
    location: str,
    has_lecturer: bool,
    lecturer_paragraphs: list[str],
    organizers: list[str],
    steps: list[str],
) -> None:
    body = doc.element.body
    children = list(body)
    tbl_idx = next((i for i, ch in enumerate(children) if ch.tag == qn("w:tbl")), None)
    if tbl_idx is None:
        raise ValueError("Template document has no table")

    pb_idx = None
    for i in range(tbl_idx + 1, len(children)):
        if _paragraph_has_page_break(children[i]):
            pb_idx = i
            break

    sect_pr = body.find(qn("w:sectPr"))

    if pb_idx is not None:
        # Remove every non-sectPr element after the page break paragraph.
        for ch in children[pb_idx + 1 :]:
            if ch is not sect_pr:
                body.remove(ch)
        # Ensure the page-break paragraph itself only carries the page break (no stray text).
        pb_p = children[pb_idx]
        if "".join(t.text or "" for t in pb_p.iter(qn("w:t"))).strip():
            # Preserve a dedicated clean page-break paragraph right before it.
            body.remove(pb_p)
            pb_p = parse_xml(f"<w:p {nsdecls('w')}><w:r><w:br w:type=\"page\"/></w:r></w:p>")
            if sect_pr is not None:
                sect_pr.addprevious(pb_p)
            else:
                body.append(pb_p)
    else:
        for ch in children[tbl_idx + 1 :]:
            if ch is not sect_pr:
                body.remove(ch)
        pb_p = parse_xml(f"<w:p {nsdecls('w')}><w:r><w:br w:type=\"page\"/></w:r></w:p>")
        if sect_pr is not None:
            sect_pr.addprevious(pb_p)
        else:
            body.append(pb_p)

    sections: list[tuple[str, list[str]]] = [
        ("活动主题", [theme]),
        ("活动背景", background_paragraphs),
        ("活动时间", [page2_time]),
        ("活动地点", [location]),
    ]
    if has_lecturer:
        sections.append(("活动讲师", lecturer_paragraphs))
    sections.append(("主办单位", organizers))
    numbered_steps = []
    for idx, raw_step in enumerate(steps, start=1):
        cleaned = re.sub(r"^\s*\d+\s*[\.、．]\s*", "", raw_step.strip())
        numbered_steps.append(f"{idx}. {cleaned}")
    sections.append(("活动内容及流程", numbered_steps))

    new_nodes = [
        _make_text_paragraph(
            plan_title,
            size_pt=TITLE_SIZE_PT,
            bold=True,
            jc="center",
            space_before=0,
            space_after=120,
            line=360,
        )
    ]

    for idx, (heading, body_lines) in enumerate(sections):
        if idx >= len(CN_NUMERALS):
            raise ValueError(f"Too many sections: {len(sections)}")
        new_nodes.append(
            _make_text_paragraph(
                f"{CN_NUMERALS[idx]}、{heading}",
                size_pt=BODY_SIZE_PT,
                bold=True,
                space_before=60,
                space_after=0,
                line=360,
                keep_next=True,
            )
        )
        for line_text in body_lines:
            new_nodes.append(
                _make_text_paragraph(
                    line_text,
                    size_pt=BODY_SIZE_PT,
                    bold=False,
                    space_before=0,
                    space_after=0,
                    line=360,
                    first_line=480,
                    first_line_chars=200,
                )
            )

    for node in new_nodes:
        if sect_pr is not None:
            sect_pr.addprevious(node)
        else:
            body.append(node)


def inspect_activity_folder(folder_path: str) -> dict[str, Any]:
    """List images (with EXIF-aware resolution/orientation) and existing .docx files in a folder."""
    folder = resolve_safe_path(folder_path)
    if not folder.exists() or not folder.is_dir():
        raise FileNotFoundError(f"Activity folder not found: {folder}")

    default_tpl = _default_template_path()
    images: list[dict[str, Any]] = []
    docx_files: list[dict[str, Any]] = []
    other_files: list[str] = []

    for entry in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
        if entry.is_symlink() or entry.name.startswith(("~$", ".")):
            continue
        entry = resolve_safe_path(str(entry))
        if not entry.is_file():
            continue
        ext = entry.suffix.lower()
        if ext in IMAGE_EXTENSIONS:
            info: dict[str, Any] = {
                "name": entry.name,
                "path": str(entry),
                "size_bytes": entry.stat().st_size,
            }
            try:
                with Image.open(entry) as im:
                    exif = im.getexif()
                    orientation = exif.get(274, 1) if exif else 1
                    w, h = im.size
                    if orientation in (5, 6, 7, 8):
                        w, h = h, w
                    ratio = round(w / h, 3) if h else 0.0
                    info.update(
                        {
                            "format": im.format,
                            "width": w,
                            "height": h,
                            "aspect_ratio": ratio,
                            "orientation": "landscape" if w > h * 1.05 else ("portrait" if h > w * 1.05 else "square"),
                            "exif_orientation": orientation,
                        }
                    )
            except Exception as exc:
                info["error"] = str(exc)
            images.append(info)
        elif ext == ".docx":
            stem_lower = entry.stem.lower()
            is_tpl = (default_tpl is not None and entry.resolve() == default_tpl) or any(
                marker in stem_lower for marker in TEMPLATE_STEM_MARKERS
            )
            docx_files.append(
                {
                    "name": entry.name,
                    "path": str(entry),
                    "size_bytes": entry.stat().st_size,
                    "mtime": int(entry.stat().st_mtime),
                    "is_template": is_tpl,
                }
            )
        else:
            other_files.append(entry.name)

    return {
        "folder": str(folder),
        "folder_name": folder.name,
        "image_count": len(images),
        "images": images,
        "docx_count": len(docx_files),
        "docx_files": docx_files,
        "other_files": other_files,
    }


def _el_text(el: Any) -> str:
    return "".join(t.text or "" for t in el.iter(f"{W}t"))


def read_activity_docx(docx_path: str) -> dict[str, Any]:
    """Return a structured read-only view of an activity record & plan .docx."""
    path = resolve_safe_path(docx_path, allow_default_template=True)
    if not path.is_file():
        raise FileNotFoundError(f"DOCX file not found: {path}")

    with zipfile.ZipFile(path, "r") as z:
        root = ET.fromstring(z.read("word/document.xml"))

    body = root.find(f"{W}body")
    if body is None:
        raise ValueError("Invalid DOCX: missing w:body")

    children = list(body)
    tbl_idx = next((i for i, ch in enumerate(children) if ch.tag == f"{W}tbl"), None)
    page1_title = ""
    if tbl_idx is not None:
        for ch in children[:tbl_idx]:
            txt = _el_text(ch).strip()
            if txt:
                page1_title = txt
                break

    fields: dict[str, Any] = {}
    images_info: list[dict[str, Any]] = []
    if tbl_idx is not None:
        trs = children[tbl_idx].findall(f"{W}tr")
        def _tc(r: int, c: int) -> Any | None:
            if r < len(trs):
                tcs = trs[r].findall(f"{W}tc")
                if c < len(tcs):
                    return tcs[c]
            return None

        mapping = {
            "theme": (0, 1),
            "date": (1, 1),
            "time": (1, 3),
            "location": (1, 5),
            "participants": (1, 7),
        }
        for key, (ri, ci) in mapping.items():
            tc = _tc(ri, ci)
            fields[key] = _el_text(tc).strip() if tc is not None else ""
        intro_tc = _tc(4, 1)
        fields["intro_paragraphs"] = (
            [_el_text(p).strip() for p in intro_tc.findall(f"{W}p") if _el_text(p).strip()]
            if intro_tc is not None
            else []
        )
        for slot_name, (ri, ci) in (("photo_1", (2, 1)), ("photo_2", (3, 1)), ("signin", (2, 2))):
            tc = _tc(ri, ci)
            if tc is None:
                continue
            exts = [
                {"width_emu": int(e.get("cx", "0")), "height_emu": int(e.get("cy", "0"))}
                for e in tc.iter(f"{WP}extent")
            ]
            images_info.append({"slot": slot_name, "count": len(exts), "extents": exts, "text": _el_text(tc).strip()})

    page2_paragraphs: list[dict[str, Any]] = []
    seen_break = False
    start_scan = (tbl_idx + 1) if tbl_idx is not None else 0
    for ch in children[start_scan:]:
        if ch.tag != f"{W}p":
            continue
        ppr = ch.find(f"{W}pPr")
        has_br = (ppr is not None and ppr.find(f"{W}pageBreakBefore") is not None) or any(
            br.get(f"{W}type") == "page" for br in ch.iter(f"{W}br")
        )
        if has_br:
            seen_break = True
        if not seen_break:
            continue
        txt = _el_text(ch).strip()
        if not txt:
            continue
        has_num = ppr is not None and ppr.find(f"{W}numPr") is not None
        page2_paragraphs.append({"text": txt, "has_auto_numbering": has_num})

    return {
        "path": str(path),
        "page1_title": page1_title,
        "page1_fields": fields,
        "image_slots": images_info,
        "has_page_break": seen_break,
        "page2_paragraphs": page2_paragraphs,
    }


def fill_activity_docx(
    *,
    output_path: str,
    data: dict[str, Any],
    template_path: str | None = None,
    photos: list[str] | None = None,
    signin_image: str | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Fill an activity record & plan DOCX from a template using physical cell coordinates."""
    if overwrite is not False:
        raise ValueError("overwrite must be false")
    if os.environ.get("QJ_ICH_DOCX_READONLY") == "1":
        raise PermissionError("只读角色禁止生成成稿")
    if not isinstance(data, dict):
        raise ValueError("'data' must be an object")

    tpl_raw = template_path or os.environ.get("QJ_ICH_DEFAULT_TEMPLATE", "")
    if not tpl_raw:
        raise ValueError("template_path is required when QJ_ICH_DEFAULT_TEMPLATE is not set")
    tpl = resolve_safe_path(tpl_raw, allow_default_template=True)
    if not tpl.is_file():
        raise FileNotFoundError(f"Template DOCX not found: {tpl}")

    theme = str(data.get("theme", "")).strip()
    if not theme:
        raise ValueError("data.theme is required")
    year, month, day = parse_activity_date(str(data.get("date", "")))
    page1_date = format_page1_date(year, month, day)
    page1_time, start_hhmm, _ = parse_time_range(str(data.get("time", "")))
    page2_time = format_page2_datetime(year, month, day, start_hhmm)
    participants = parse_participants(data.get("participants"))
    location = str(data.get("location") or DEFAULT_LOCATION).strip() or DEFAULT_LOCATION

    raw_organizers = data.get("organizers")
    if raw_organizers is None:
        organizers = list(DEFAULT_ORGANIZERS)
    elif isinstance(raw_organizers, str):
        organizers = [x.strip() for x in re.split(r"[;；\n]+", raw_organizers) if x.strip()]
    elif isinstance(raw_organizers, list):
        organizers = [str(x).strip() for x in raw_organizers if str(x).strip()]
    else:
        raise ValueError("data.organizers must be a list of strings or a semicolon-separated string")
    if not organizers:
        raise ValueError("data.organizers must contain at least one organization")

    raw_intro = data.get("intro_paragraphs")
    if not isinstance(raw_intro, list):
        raise ValueError("data.intro_paragraphs must be a list of exactly 2 non-empty paragraphs")
    intro_paragraphs = [str(x).strip() for x in raw_intro if str(x).strip()]
    if len(intro_paragraphs) != 2:
        raise ValueError(f"data.intro_paragraphs must contain exactly 2 non-empty paragraphs, got {len(intro_paragraphs)}")

    plan_title = str(data.get("plan_title", "")).strip()
    if not plan_title:
        raise ValueError("data.plan_title is required")
    if "——" not in plan_title and not data.get("allow_plain_title", False):
        raise ValueError("data.plan_title must connect theme and plan name with Chinese double em-dash '——'")

    raw_bg = data.get("background")
    if isinstance(raw_bg, str):
        bg_paragraphs = [p.strip() for p in re.split(r"\n+", raw_bg) if p.strip()]
    elif isinstance(raw_bg, list):
        bg_paragraphs = [str(p).strip() for p in raw_bg if str(p).strip()]
    else:
        bg_paragraphs = []
    if not bg_paragraphs:
        raise ValueError("data.background is required and must be non-empty")

    if "has_lecturer" not in data:
        raise ValueError("data.has_lecturer (boolean) is required")
    has_lecturer = bool(data["has_lecturer"])
    raw_lecturer = data.get("lecturer")
    if isinstance(raw_lecturer, str):
        lecturer_paragraphs = [p.strip() for p in re.split(r"\n+", raw_lecturer) if p.strip()]
    elif isinstance(raw_lecturer, list):
        lecturer_paragraphs = [str(p).strip() for p in raw_lecturer if str(p).strip()]
    else:
        lecturer_paragraphs = []
    if has_lecturer and not lecturer_paragraphs:
        raise ValueError("data.lecturer is required when data.has_lecturer is true")

    raw_steps = data.get("steps")
    if not isinstance(raw_steps, list):
        raise ValueError("data.steps must be a non-empty list of step descriptions")
    steps = [str(s).strip() for s in raw_steps if str(s).strip()]
    if not steps:
        raise ValueError("data.steps must be a non-empty list of step descriptions")

    photo_paths = [resolve_safe_path(p) for p in (photos or []) if str(p).strip()]
    for pp in photo_paths:
        if not pp.is_file():
            raise FileNotFoundError(f"Photo file not found: {pp}")
    signin_path = resolve_safe_path(signin_image) if signin_image and str(signin_image).strip() else None
    if signin_path is not None and not signin_path.is_file():
        raise FileNotFoundError(f"Sign-in image file not found: {signin_path}")

    doc = Document(str(tpl))
    if not doc.tables:
        raise ValueError("Template DOCX contains no table")
    table = doc.tables[0]
    trs = table._tbl.findall(qn("w:tr"))
    if len(trs) < 5:
        raise ValueError(f"Template table must have at least 5 rows, found {len(trs)}")
    for ri, expected_n in enumerate(EXPECTED_ROW_CELL_COUNTS):
        actual_n = len(trs[ri].findall(qn("w:tc")))
        if actual_n != expected_n:
            raise ValueError(
                f"Template table row {ri} expected {expected_n} physical cells, found {actual_n}"
            )

    # Normalize page-1 title and fixed label cells to explicit 宋体 without altering text.
    body_children = list(doc.element.body)
    tbl_idx = next(i for i, ch in enumerate(body_children) if ch.tag == qn("w:tbl"))
    for ch in body_children[:tbl_idx]:
        if ch.tag == qn("w:p"):
            _normalize_existing_paragraph_runs(ch, size_pt=TITLE_SIZE_PT, bold=True)

    r0 = _physical_cells(table, 0)
    r1 = _physical_cells(table, 1)
    r2 = _physical_cells(table, 2)
    r3 = _physical_cells(table, 3)
    r4 = _physical_cells(table, 4)

    for label_cell in (r0[0], r1[0], r1[2], r1[4], r1[6], r2[0], r4[0]):
        for p_el in label_cell._tc.findall(qn("w:p")):
            _normalize_existing_paragraph_runs(p_el, size_pt=BODY_SIZE_PT, bold=False)

    _set_tc_text(r0[1]._tc, [theme], jc="center", space_before=0, space_after=0)
    _set_tc_text(r1[1]._tc, [page1_date], jc="center")
    _set_tc_text(r1[3]._tc, [page1_time], jc="center")
    _set_tc_text(r1[5]._tc, [location], jc="center")
    _set_tc_text(r1[7]._tc, [participants], jc="center")
    _set_tc_text(
        r4[1]._tc,
        intro_paragraphs,
        jc="left",
        space_before=120,
        space_after=120,
        line=288,
        ind_left=0,
    )

    warnings: list[str] = []
    placed_images: dict[str, Any] = {}
    photo_slots = [("photo_1", 2, r2[1]), ("photo_2", 3, r3[1])]
    for idx, (slot_name, ri, cell) in enumerate(photo_slots):
        if idx < len(photo_paths):
            max_w, max_h = _cell_box_emu(table, ri, 1, vmerge_rows=1)
            placed_images[slot_name] = _set_tc_image(cell, photo_paths[idx], max_w, max_h)
        else:
            _set_tc_text(cell._tc, [""], jc="center")
            warnings.append(f"No photo supplied for {slot_name}; slot left empty.")

    unused_photos = [str(p) for p in photo_paths[2:]]
    if unused_photos:
        warnings.append(f"Received {len(photo_paths)} photos; only the first 2 were placed. Unused: {unused_photos}")

    if signin_path is not None:
        max_w, max_h = _cell_box_emu(table, 2, 2, vmerge_rows=2)
        placed_images["signin"] = _set_tc_image(r2[2], signin_path, max_w, max_h)
    else:
        _set_tc_text(r2[2]._tc, [""], jc="center")
        warnings.append("No sign-in sheet image supplied; slot cleared and left empty.")

    _rebuild_page2(
        doc,
        plan_title=plan_title,
        theme=theme,
        background_paragraphs=bg_paragraphs,
        page2_time=page2_time,
        location=location,
        has_lecturer=has_lecturer,
        lecturer_paragraphs=lecturer_paragraphs,
        organizers=organizers,
        steps=steps,
    )

    requested = resolve_safe_path(output_path)
    if requested.suffix.lower() != ".docx":
        requested = resolve_safe_path(str(requested.with_suffix(".docx")))
    requested.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".qj-docx-", dir=str(requested.parent)) as tmpdir:
        raw_out = Path(tmpdir) / "raw.docx"
        pruned_out = Path(tmpdir) / "ready.docx"
        doc.save(str(raw_out))
        orphan_media_removed = _prune_orphan_media(raw_out, pruned_out)
        final_path, version_incremented = _publish_docx(pruned_out, requested)

    return {
        "requested_path": str(Path(output_path).expanduser()),
        "output_path": str(final_path),
        "version_incremented": version_incremented,
        "has_lecturer": has_lecturer,
        "section_count": 7 if has_lecturer else 6,
        "normalized": {
            "page1_date": page1_date,
            "page1_time": page1_time,
            "page2_time": page2_time,
            "participants": participants,
            "location": location,
            "organizers": organizers,
        },
        "placed_images": placed_images,
        "unused_photos": unused_photos,
        "orphan_media_removed": orphan_media_removed,
        "warnings": warnings,
    }


def _load_document_rels(z: zipfile.ZipFile) -> dict[str, str]:
    rels: dict[str, str] = {}
    if "word/_rels/document.xml.rels" not in z.namelist():
        return rels
    root = ET.fromstring(z.read("word/_rels/document.xml.rels"))
    for rel in root.findall(f"{REL}Relationship"):
        rid = rel.get("Id")
        target = rel.get("Target")
        if rid and target and rel.get("TargetMode") != "External":
            t_clean = unquote(target.split("#", 1)[0])
            norm = posixpath.normpath(t_clean.lstrip("/")) if t_clean.startswith("/") else posixpath.normpath(posixpath.join("word", t_clean))
            rels[rid] = norm
    return rels


def _is_bold_rpr(rpr: Any | None) -> bool:
    if rpr is None:
        return False
    b = rpr.find(f"{W}b")
    if b is None:
        return False
    val = (b.get(f"{W}val") or "true").lower()
    return val not in ("0", "false", "off")


def audit_activity_docx(docx_path: str, has_lecturer: bool | None = None) -> dict[str, Any]:
    """Programmatically verify an activity record & plan DOCX against institutional rules."""
    path = resolve_safe_path(docx_path, allow_default_template=True)
    if not path.is_file():
        raise FileNotFoundError(f"DOCX file not found: {path}")

    checks: list[dict[str, Any]] = []

    def add(check_id: str, status: str, message: str, details: Any = None) -> None:
        item: dict[str, Any] = {"id": check_id, "status": status, "message": message}
        if details is not None:
            item["details"] = details
        checks.append(item)

    with zipfile.ZipFile(path, "r") as z:
        root = ET.fromstring(z.read("word/document.xml"))
        rels = _load_document_rels(z)
        body = root.find(f"{W}body")
        if body is None:
            add("document_body", "fail", "DOCX missing w:body")
            return _finalize_audit(checks, None)

        children = list(body)
        tbl_idx = next((i for i, ch in enumerate(children) if ch.tag == f"{W}tbl"), None)
        if tbl_idx is None:
            add("table_structure", "fail", "DOCX missing page-1 record table")
            return _finalize_audit(checks, None)

        tbl = children[tbl_idx]
        trs = tbl.findall(f"{W}tr")
        row_counts = tuple(len(tr.findall(f"{W}tc")) for tr in trs[:5])
        if len(trs) >= 5 and row_counts == EXPECTED_ROW_CELL_COUNTS:
            r2_tcs = trs[2].findall(f"{W}tc")
            r3_tcs = trs[3].findall(f"{W}tc")
            first = r2_tcs[2].find(f"{W}tcPr/{W}vMerge")
            second = r3_tcs[2].find(f"{W}tcPr/{W}vMerge")
            vm_ok = (first is not None and first.get(f"{W}val") == "restart"
                     and second is not None and second.get(f"{W}val", "continue") == "continue")
            active = set()
            for row in trs:
                current = set()
                column = 0
                for cell in row.findall(f"{W}tc"):
                    span = cell.find(f"{W}tcPr/{W}gridSpan")
                    width = int(span.get(f"{W}val", "1")) if span is not None else 1
                    merge = cell.find(f"{W}tcPr/{W}vMerge")
                    if merge is not None:
                        kind = merge.get(f"{W}val", "continue")
                        if kind != "restart" and (kind != "continue" or (column, width) not in active):
                            vm_ok = False
                        current.add((column, width))
                    column += width
                active = current
            if vm_ok:
                add("table_structure", "pass", "Record table matches 5-row physical layout with intact sign-in vMerge.")
            else:
                add("table_structure", "fail", "Sign-in column vertical merge (vMerge) is missing or inconsistent.")
        else:
            add(
                "table_structure",
                "fail",
                f"Unexpected table shape: rows={len(trs)}, first-5 physical cell counts={row_counts}, expected {EXPECTED_ROW_CELL_COUNTS}.",
            )
            return _finalize_audit(checks, None)

        r0 = trs[0].findall(f"{W}tc")
        r1 = trs[1].findall(f"{W}tc")
        r2 = trs[2].findall(f"{W}tc")
        r3 = trs[3].findall(f"{W}tc")
        r4 = trs[4].findall(f"{W}tc")

        p1_theme = _el_text(r0[1]).strip()
        p1_date_raw = _el_text(r1[1]).strip()
        p1_time_raw = _el_text(r1[3]).strip()
        p1_loc = _el_text(r1[5]).strip()
        p1_count_raw = _el_text(r1[7])

        # Date
        parsed_date: tuple[int, int, int] | None = None
        if re.fullmatch(r"\d{4}/[1-9]\d?/[1-9]\d?", p1_date_raw):
            try:
                parsed_date = parse_activity_date(p1_date_raw)
                add("page1_date_format", "pass", f"Page-1 date valid: {p1_date_raw}")
            except ValueError as exc:
                add("page1_date_format", "fail", str(exc))
        else:
            add("page1_date_format", "fail", f"Page-1 date must match YYYY/M/D without leading zeros, got {p1_date_raw!r}")

        # Time
        parsed_start: str | None = None
        if re.fullmatch(r"\d{2}:\d{2}-\d{2}:\d{2}", p1_time_raw):
            try:
                _, parsed_start, _ = parse_time_range(p1_time_raw)
                add("page1_time_format", "pass", f"Page-1 time valid: {p1_time_raw}")
            except ValueError as exc:
                add("page1_time_format", "fail", str(exc))
        else:
            add("page1_time_format", "fail", f"Page-1 time must match HH:MM-HH:MM (half-width hyphen), got {p1_time_raw!r}")

        # Participants
        if re.fullmatch(r"\d+", p1_count_raw):
            add("participants_digits_only", "pass", f"Participants digits-only: {p1_count_raw}")
        else:
            add("participants_digits_only", "fail", f"Participants must be digits only with no unit or padding, got {p1_count_raw.strip()!r} (len={len(p1_count_raw)})")

        # Theme & location
        if not p1_theme:
            add("theme_nonempty", "fail", "Page-1 activity theme is empty.")
        else:
            add("theme_nonempty", "pass", "Page-1 activity theme is present.")
        if not p1_loc:
            add("location_nonempty", "fail", "Page-1 activity location is empty.")
        elif p1_loc != DEFAULT_LOCATION:
            add("location_nonempty", "warn", f"Location differs from default ('{DEFAULT_LOCATION}'): '{p1_loc}'. Please confirm.")
        else:
            add("location_nonempty", "pass", f"Location matches default: {p1_loc}")

        # Intro paragraphs
        intro_ps = [_el_text(p).strip() for p in r4[1].findall(f"{W}p") if _el_text(p).strip()]
        if len(intro_ps) == 2:
            add("intro_two_paragraphs", "pass", "Activity intro contains exactly 2 non-empty paragraphs.")
        else:
            add("intro_two_paragraphs", "fail", f"Activity intro must contain exactly 2 paragraphs, found {len(intro_ps)}.")

        # Images & aspect ratio
        img_issues: list[str] = []
        img_warns: list[str] = []
        for slot_name, tc in (("photo_1", r2[1]), ("photo_2", r3[1]), ("signin", r2[2])):
            txt = _el_text(tc).strip()
            if slot_name == "signin" and SIGNIN_PLACEHOLDER in txt:
                img_issues.append(f"{slot_name}: leftover placeholder text '{SIGNIN_PLACEHOLDER}'")
            drawings = list(tc.iter(f"{W}drawing"))
            if not drawings:
                img_warns.append(f"{slot_name}: no image present")
                continue
            for d_idx, drawing in enumerate(drawings):
                ext = drawing.find(f".//{WP}extent")
                if ext is None:
                    img_issues.append(f"{slot_name}[{d_idx}]: missing wp:extent")
                    continue
                cx = int(ext.get("cx", "0"))
                cy = int(ext.get("cy", "0"))
                if cx <= 0 or cy <= 0:
                    img_issues.append(f"{slot_name}[{d_idx}]: zero/non-positive dimensions ({cx}x{cy} EMU)")
                    continue
                blip = drawing.find(f".//{A}blip")
                embed_rid = blip.get(f"{R}embed") if blip is not None else None
                media_path = rels.get(embed_rid or "")
                if not media_path or media_path not in z.namelist():
                    img_issues.append(f"{slot_name}[{d_idx}]: broken image relationship {embed_rid!r}")
                    continue
                with Image.open(io.BytesIO(z.read(media_path))) as im:
                    pw, ph = im.size
                if pw > 0 and ph > 0:
                    disp_ratio = cx / cy
                    px_ratio = pw / ph
                    rel_diff = abs(disp_ratio - px_ratio) / px_ratio
                    if rel_diff > 0.025:
                        img_issues.append(
                            f"{slot_name}[{d_idx}]: aspect ratio distorted (display={disp_ratio:.3f}, source={px_ratio:.3f})"
                        )
        if img_issues:
            add("images_integrity", "fail", "Image placement or aspect ratio issues found.", img_issues + img_warns)
        elif img_warns:
            add("images_integrity", "warn", "Some image slots are empty.", img_warns)
        else:
            add("images_integrity", "pass", "All 3 image slots contain non-zero, aspect-ratio-preserved images with no placeholder text.")

        # Page break & page 2 extraction
        page2_els: list[Any] = []
        seen_break = False
        for ch in children[tbl_idx + 1 :]:
            if ch.tag != f"{W}p":
                continue
            ppr = ch.find(f"{W}pPr")
            has_br = (ppr is not None and ppr.find(f"{W}pageBreakBefore") is not None) or any(
                br.get(f"{W}type") == "page" for br in ch.iter(f"{W}br")
            )
            if has_br:
                seen_break = True
            if seen_break:
                page2_els.append(ch)

        if not seen_break:
            add("page_break_present", "fail", "Missing page break between page-1 record table and page-2 plan.")
        else:
            add("page_break_present", "pass", "Page break separating page 1 and page 2 is present.")

        page2_nonempty = [(el, _el_text(el).strip()) for el in page2_els if _el_text(el).strip()]
        p2_title_el = page2_nonempty[0][0] if page2_nonempty else None
        p2_title_txt = page2_nonempty[0][1] if page2_nonempty else ""

        if not p2_title_txt:
            add("page2_title", "fail", "Page-2 plan title is missing.")
        else:
            title_runs = [r for r in p2_title_el.findall(f"{W}r") if "".join(t.text or "" for t in r.findall(f"{W}t")).strip()]
            all_bold = bool(title_runs) and all(_is_bold_rpr(r.find(f"{W}rPr")) for r in title_runs)
            if "——" not in p2_title_txt:
                add("page2_title", "fail", f"Page-2 title missing Chinese double em-dash '——': {p2_title_txt!r}")
            elif not all_bold:
                add("page2_title", "fail", "Page-2 title must be bold across all runs.")
            else:
                add("page2_title", "pass", f"Page-2 title is bold and complete: {p2_title_txt}")

        # Auto-numbering check
        auto_num_texts = [
            txt for el, txt in page2_nonempty if el.find(f"{W}pPr/{W}numPr") is not None
        ]
        if auto_num_texts:
            add("page2_no_auto_numbering", "fail", "Page-2 contains Word auto-numbering (w:numPr); use plain-text Chinese numerals.", auto_num_texts)
        else:
            add("page2_no_auto_numbering", "pass", "No Word auto-numbering (w:numPr) detected on page 2.")

        # Fonts & sizes check
        font_issues: list[str] = []
        title_els: set[int] = set()
        for ch in children[:tbl_idx]:
            if ch.tag == f"{W}p" and _el_text(ch).strip():
                title_els.add(id(ch))
        if p2_title_el is not None:
            title_els.add(id(p2_title_el))

        def check_paragraph_runs(p_el: Any, where: str, expected_sz: str) -> None:
            for r in p_el.findall(f"{W}r"):
                if r.find(f"{W}drawing") is not None:
                    continue
                txt = "".join(t.text or "" for t in r.findall(f"{W}t"))
                if not txt.strip():
                    continue
                rpr = r.find(f"{W}rPr")
                rf = rpr.find(f"{W}rFonts") if rpr is not None else None
                sz = rpr.find(f"{W}sz").get(f"{W}val") if (rpr is not None and rpr.find(f"{W}sz") is not None) else None
                if rf is None:
                    font_issues.append(f"{where}: missing w:rFonts on {txt[:16]!r}")
                else:
                    bad_themes = [a for a in THEME_FONT_ATTRS if rf.get(f"{W}{a}")]
                    if bad_themes:
                        font_issues.append(f"{where}: theme font attrs {bad_themes} on {txt[:16]!r}")
                    ea = rf.get(f"{W}eastAsia")
                    if ea != BODY_FONT:
                        font_issues.append(f"{where}: eastAsia={ea!r} (expected '{BODY_FONT}') on {txt[:16]!r}")
                if sz != expected_sz:
                    font_issues.append(f"{where}: sz={sz!r} (expected {expected_sz!r}) on {txt[:16]!r}")

        for ch in children[:tbl_idx]:
            if ch.tag == f"{W}p":
                check_paragraph_runs(ch, "page1_title", TITLE_SZ_VAL)
        for ri, tr in enumerate(trs):
            for ci, tc in enumerate(tr.findall(f"{W}tc")):
                for p_el in tc.findall(f"{W}p"):
                    check_paragraph_runs(p_el, f"table.r{ri}.tc{ci}", BODY_SZ_VAL)
        for idx, p_el in enumerate(page2_els):
            exp = TITLE_SZ_VAL if id(p_el) in title_els else BODY_SZ_VAL
            check_paragraph_runs(p_el, f"page2.p{idx}", exp)

        if font_issues:
            add("fonts_and_sizes", "fail", f"Found {len(font_issues)} font/size violation(s).", font_issues[:20])
        else:
            add("fonts_and_sizes", "pass", "All runs use explicit 宋体 with no theme attributes (12pt body, 18pt titles).")

        # Section numbering & cross-page consistency
        heading_re = re.compile(r"^([一二三四五六七八九十])、(.+)$")
        sections_found: list[tuple[str, str, list[str]]] = []
        for el, txt in page2_nonempty[1:]:
            m = heading_re.match(txt)
            if m:
                sections_found.append((m.group(1), m.group(2).strip(), []))
            elif sections_found:
                sections_found[-1][2].append(txt)

        detected_has_lecturer = any(name == "活动讲师" for _, name, _ in sections_found)
        target_lecturer = detected_has_lecturer if has_lecturer is None else bool(has_lecturer)
        expected_headings = (
            ["活动主题", "活动背景", "活动时间", "活动地点", "活动讲师", "主办单位", "活动内容及流程"]
            if target_lecturer
            else ["活动主题", "活动背景", "活动时间", "活动地点", "主办单位", "活动内容及流程"]
        )
        expected_pairs = [(CN_NUMERALS[i], name) for i, name in enumerate(expected_headings)]
        actual_pairs = [(num, name) for num, name, _ in sections_found]
        if actual_pairs == expected_pairs:
            add(
                "page2_section_numbering",
                "pass",
                f"Page-2 has all {len(expected_pairs)} sections in exact order ({'with' if target_lecturer else 'without'} lecturer).",
            )
        else:
            add(
                "page2_section_numbering",
                "fail",
                "Page-2 section headings/numbering mismatch.",
                {"expected": [f"{n}、{t}" for n, t in expected_pairs], "actual": [f"{n}、{t}" for n, t in actual_pairs]},
            )

        sec_map = {name: lines for _, name, lines in sections_found}
        if target_lecturer:
            if sec_map.get("活动讲师"):
                add("lecturer_nonempty", "pass", "Lecturer section is populated.")
            else:
                add("lecturer_nonempty", "fail", "Lecturer section is empty despite has_lecturer=true.")

        # Cross-page consistency
        consistency_issues: list[str] = []
        p2_theme = " ".join(sec_map.get("活动主题", [])).strip()
        if p1_theme and p2_theme != p1_theme:
            consistency_issues.append(f"theme mismatch: page1={p1_theme!r}, page2={p2_theme!r}")
        p2_loc = " ".join(sec_map.get("活动地点", [])).strip()
        if p1_loc and p2_loc != p1_loc:
            consistency_issues.append(f"location mismatch: page1={p1_loc!r}, page2={p2_loc!r}")
        p2_time = " ".join(sec_map.get("活动时间", [])).strip()
        if parsed_date and parsed_start:
            expected_p2_time = format_page2_datetime(*parsed_date, parsed_start)
            if p2_time != expected_p2_time:
                consistency_issues.append(f"time mismatch: expected {expected_p2_time!r}, got {p2_time!r}")
        if consistency_issues:
            add("cross_page_consistency", "fail", "Page-1 and page-2 fields diverge.", consistency_issues)
        else:
            add("cross_page_consistency", "pass", "Theme, location, and start date/time match across page 1 and page 2.")

        orgs = sec_map.get("主办单位", [])
        if orgs:
            add("organizers_nonempty", "pass", f"Organizers listed: {len(orgs)}")
        else:
            add("organizers_nonempty", "fail", "Organizers section is empty.")

        step_lines = sec_map.get("活动内容及流程", [])
        if not step_lines:
            add("steps_numbered", "fail", "Activity steps section is empty.")
        else:
            bad_steps = [
                line for i, line in enumerate(step_lines, start=1) if not re.match(rf"^{i}\.\s*\S", line)
            ]
            if bad_steps:
                add("steps_numbered", "warn", "Some steps do not strictly start with sequential '1. 2. 3.' numbering.", bad_steps)
            else:
                add("steps_numbered", "pass", f"{len(step_lines)} steps sequentially numbered.")

        return _finalize_audit(checks, detected_has_lecturer)


def _finalize_audit(checks: list[dict[str, Any]], detected_has_lecturer: bool | None) -> dict[str, Any]:
    counts = {"total": len(checks), "pass": 0, "warn": 0, "fail": 0}
    for c in checks:
        counts[c["status"]] = counts.get(c["status"], 0) + 1
    return {
        "passed": counts["fail"] == 0,
        "summary": counts,
        "detected_has_lecturer": detected_has_lecturer,
        "checks": checks,
    }


def _convert_docx_to_pdf_libreoffice(docx_path: Path, out_dir: Path) -> Path:
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise FileNotFoundError("LibreOffice (soffice) not found")
    with tempfile.TemporaryDirectory(prefix="qj-lo-profile-", dir=str(out_dir)) as profile_dir:
        profile_uri = Path(profile_dir).resolve().as_uri()
        cmd = [
            soffice,
            f"-env:UserInstallation={profile_uri}",
            "--headless",
            "--nologo",
            "--nofirststartwizard",
            "--convert-to",
            "pdf",
            "--outdir",
            str(out_dir),
            str(docx_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
        if proc.returncode != 0:
            raise RuntimeError(f"LibreOffice PDF conversion failed (rc={proc.returncode}): {proc.stderr.strip()}")
    pdf_path = out_dir / f"{docx_path.stem}.pdf"
    if not pdf_path.is_file():
        raise RuntimeError(f"LibreOffice did not produce expected PDF: {pdf_path}")
    return pdf_path


def _convert_docx_to_pdf_word_com(docx_path: Path, out_dir: Path) -> Path:
    if sys.platform != "win32":
        raise FileNotFoundError("Word COM is only available on Windows")
    import pythoncom  # type: ignore[import-not-found]
    import win32com.client  # type: ignore[import-not-found]

    pdf_path = out_dir / f"{docx_path.stem}.pdf"
    pythoncom.CoInitialize()
    word = None
    doc = None
    try:
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        doc = word.Documents.Open(str(docx_path), ReadOnly=True, AddToRecentFiles=False)
        doc.ExportAsFixedFormat(OutputFileName=str(pdf_path), ExportFormat=17)  # 17 = wdExportFormatPDF
    finally:
        if doc is not None:
            try:
                doc.Close(False)
            except Exception:
                pass
        if word is not None:
            try:
                word.Quit()
            except Exception:
                pass
        pythoncom.CoUninitialize()
    if not pdf_path.is_file():
        raise RuntimeError(f"Word COM did not produce expected PDF: {pdf_path}")
    return pdf_path


def _render_pdf_to_pngs(pdf_path: Path, out_dir: Path, dpi: int) -> tuple[str, list[Path]]:
    pdftoppm = shutil.which("pdftoppm")
    if pdftoppm:
        prefix = out_dir / f"{pdf_path.stem}_page"
        proc = subprocess.run(
            [pdftoppm, "-png", "-r", str(dpi), str(pdf_path), str(prefix)],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"pdftoppm failed (rc={proc.returncode}): {proc.stderr.strip()}")
        pages = list(out_dir.glob(glob.escape(pdf_path.stem) + "_page-*.png"))
        return "pdftoppm", pages

    try:
        import pypdfium2 as pdfium  # type: ignore[import-not-found]

        doc = pdfium.PdfDocument(str(pdf_path))
        pages: list[Path] = []
        scale = dpi / 72.0
        for i, page in enumerate(doc, start=1):
            bitmap = page.render(scale=scale)
            pil_img = bitmap.to_pil()
            out_png = out_dir / f"{pdf_path.stem}_page-{i}.png"
            pil_img.save(out_png, format="PNG")
            pages.append(out_png)
            page.close()
        doc.close()
        return "pypdfium2", pages
    except ImportError:
        pass

    try:
        import pymupdf as fitz  # type: ignore[import-not-found]
    except ImportError:
        try:
            import fitz  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "No PDF-to-PNG renderer available. Install 'poppler-utils' (pdftoppm), 'pypdfium2', or 'pymupdf'."
            ) from exc

    doc = fitz.open(str(pdf_path))
    pages = []
    zoom = dpi / 72.0
    mat = fitz.Matrix(zoom, zoom)
    try:
        for i, page in enumerate(doc, start=1):
            pix = page.get_pixmap(matrix=mat)
            out_png = out_dir / f"{pdf_path.stem}_page-{i}.png"
            pix.save(str(out_png))
            pages.append(out_png)
    finally:
        doc.close()
    return "pymupdf", pages


def render_docx_pages(docx_path: str, out_dir: str | None = None, dpi: int = 150) -> dict[str, Any]:
    src = resolve_safe_path(docx_path)
    if not src.is_file():
        raise FileNotFoundError(f"DOCX file not found: {src}")
    if src.suffix.lower() != ".docx" or not zipfile.is_zipfile(src):
        raise ValueError("Expected a valid .docx file")
    try:
        Document(str(src))
    except Exception as exc:
        raise ValueError("Invalid DOCX package") from exc
    if type(dpi) is not int or not (72 <= dpi <= 300):
        raise ValueError("dpi must be an integer between 72 and 300")

    dest = resolve_safe_path(out_dir) if out_dir is not None else src.parent
    if os.environ.get("QJ_ICH_DOCX_READONLY") == "1":
        dest = src.parent
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".qj-preview-", dir=str(dest)) as tmp:
        staging = Path(tmp) / "pages"
        staging.mkdir(mode=0o700)
        backend_pdf, pdf_path = _convert_pdf(src, staging)
        if pdf_path.is_symlink() or pdf_path.parent != staging or not pdf_path.stat().st_size:
            raise RuntimeError("Invalid PDF output")
        backend_png, pages = _render_pdf_to_pngs(pdf_path, staging, dpi=dpi)
        if not pages:
            raise RuntimeError("No PNG pages generated")
        pages.sort(key=lambda page: int(page.stem.rsplit("-", 1)[1]))
        for number, page in enumerate(pages, 1):
            if (page.parent != staging or page.is_symlink() or not page.is_file()
                    or int(page.stem.rsplit("-", 1)[1]) != number):
                raise RuntimeError("Missing or invalid preview page")
            with Image.open(page) as image:
                if image.format != "PNG":
                    raise RuntimeError("Invalid preview PNG")
                image.verify()
        published = dest / Path(tmp).name[1:]
        staging.rename(published)
    return {
        "source": str(src), "backend_pdf": backend_pdf, "backend_png": backend_png, "dpi": dpi,
        "pdf_path": str(published / pdf_path.name), "page_count": len(pages),
        "pages": [str(published / page.name) for page in pages],
    }


def _convert_pdf(src: Path, dest: Path) -> tuple[str, Path]:
    backend_pdf = ""
    pdf_path: Path | None = None
    errors: list[str] = []
    if shutil.which("soffice") or shutil.which("libreoffice"):
        try:
            pdf_path = _convert_docx_to_pdf_libreoffice(src, dest)
            backend_pdf = "libreoffice"
        except Exception as exc:
            errors.append(str(exc))
    if pdf_path is None and sys.platform == "win32":
        try:
            pdf_path = _convert_docx_to_pdf_word_com(src, dest)
            backend_pdf = "word-com"
        except Exception as exc:
            errors.append(str(exc))
    if pdf_path is None:
        detail = f" ({'; '.join(errors)})" if errors else ""
        raise RuntimeError(
            "No DOCX-to-PDF converter available. Install 'libreoffice-writer' (Linux/Kylin) "
            f"or Microsoft Word + pywin32 (Windows){detail}."
        )

    return backend_pdf, pdf_path
