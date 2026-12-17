"""Unit and stdio-protocol tests for packages/qj-ich/mcp/docx-tools (synthetic data only)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Emu
from PIL import Image

MCP_DIR = Path(__file__).resolve().parent.parent / "mcp" / "docx-tools"
if str(MCP_DIR) not in sys.path:
    sys.path.insert(0, str(MCP_DIR))

import engine  # noqa: E402


@pytest.fixture(autouse=True)
def allowed_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("QJ_ICH_ALLOWED_ROOTS", str(tmp_path))


def _make_synthetic_template(path: Path) -> Path:
    """Build a synthetic .docx matching the exact 5-row physical geometry & known template traps."""
    doc = Document()
    # Clear initial empty paragraph
    body = doc.element.body
    for ch in list(body):
        if ch.tag != qn("w:sectPr"):
            body.remove(ch)

    title_p = parse_xml(
        f'<w:p {nsdecls("w")}><w:pPr><w:jc w:val="center"/></w:pPr>'
        '<w:r><w:rPr><w:rFonts w:eastAsiaTheme="minorEastAsia"/><w:b/><w:sz w:val="36"/></w:rPr>'
        "<w:t>测试活动记录</w:t></w:r></w:p>"
    )
    body.insert(0, title_p)

    tbl_xml = f"""
    <w:tbl {nsdecls("w")}>
      <w:tblPr>
        <w:tblW w:w="10200" w:type="dxa"/>
        <w:tblCellMar>
          <w:top w:w="0" w:type="dxa"/>
          <w:left w:w="108" w:type="dxa"/>
          <w:bottom w:w="0" w:type="dxa"/>
          <w:right w:w="108" w:type="dxa"/>
        </w:tblCellMar>
      </w:tblPr>
      <w:tblGrid>
        <w:gridCol w:w="790"/><w:gridCol w:w="1688"/><w:gridCol w:w="787"/>
        <w:gridCol w:w="2044"/><w:gridCol w:w="295"/><w:gridCol w:w="493"/>
        <w:gridCol w:w="2475"/><w:gridCol w:w="787"/><w:gridCol w:w="841"/>
      </w:tblGrid>
      <w:tr>
        <w:trPr><w:trHeight w:val="850" w:hRule="atLeast"/></w:trPr>
        <w:tc><w:tcPr><w:tcW w:w="790" w:type="dxa"/></w:tcPr><w:p><w:r><w:t>活动主题</w:t></w:r></w:p></w:tc>
        <w:tc><w:tcPr><w:tcW w:w="9410" w:type="dxa"/><w:gridSpan w:val="8"/></w:tcPr><w:p><w:r><w:t>旧占位主题</w:t></w:r></w:p></w:tc>
      </w:tr>
      <w:tr>
        <w:trPr><w:trHeight w:val="850" w:hRule="atLeast"/></w:trPr>
        <w:tc><w:tcPr><w:tcW w:w="790" w:type="dxa"/></w:tcPr><w:p><w:r><w:t>日期</w:t></w:r></w:p></w:tc>
        <w:tc><w:tcPr><w:tcW w:w="1688" w:type="dxa"/></w:tcPr><w:p><w:r><w:rPr><w:rFonts w:eastAsiaTheme="minorEastAsia"/></w:rPr><w:t/></w:r></w:p></w:tc>
        <w:tc><w:tcPr><w:tcW w:w="787" w:type="dxa"/></w:tcPr><w:p><w:r><w:t>时间</w:t></w:r></w:p></w:tc>
        <w:tc><w:tcPr><w:tcW w:w="2044" w:type="dxa"/></w:tcPr><w:p/></w:tc>
        <w:tc><w:tcPr><w:tcW w:w="788" w:type="dxa"/><w:gridSpan w:val="2"/></w:tcPr><w:p><w:r><w:t>地点</w:t></w:r></w:p></w:tc>
        <w:tc><w:tcPr><w:tcW w:w="2475" w:type="dxa"/></w:tcPr><w:p/></w:tc>
        <w:tc><w:tcPr><w:tcW w:w="787" w:type="dxa"/></w:tcPr><w:p><w:r><w:t>人数</w:t></w:r></w:p></w:tc>
        <w:tc><w:tcPr><w:tcW w:w="841" w:type="dxa"/></w:tcPr><w:p><w:r><w:t xml:space="preserve">                    </w:t></w:r></w:p></w:tc>
      </w:tr>
      <w:tr>
        <w:trPr><w:trHeight w:val="3932" w:hRule="atLeast"/></w:trPr>
        <w:tc><w:tcPr><w:tcW w:w="790" w:type="dxa"/><w:vMerge w:val="restart"/></w:tcPr><w:p><w:r><w:t>活动图片</w:t></w:r></w:p></w:tc>
        <w:tc><w:tcPr><w:tcW w:w="4814" w:type="dxa"/><w:gridSpan w:val="4"/></w:tcPr><w:p/></w:tc>
        <w:tc><w:tcPr><w:tcW w:w="4596" w:type="dxa"/><w:gridSpan w:val="4"/><w:vMerge w:val="restart"/></w:tcPr><w:p><w:r><w:t>签到表图</w:t></w:r></w:p></w:tc>
      </w:tr>
      <w:tr>
        <w:trPr><w:trHeight w:val="3932" w:hRule="atLeast"/></w:trPr>
        <w:tc><w:tcPr><w:tcW w:w="790" w:type="dxa"/><w:vMerge/></w:tcPr><w:p/></w:tc>
        <w:tc><w:tcPr><w:tcW w:w="4814" w:type="dxa"/><w:gridSpan w:val="4"/></w:tcPr><w:p/></w:tc>
        <w:tc><w:tcPr><w:tcW w:w="4596" w:type="dxa"/><w:gridSpan w:val="4"/><w:vMerge/></w:tcPr><w:p/></w:tc>
      </w:tr>
      <w:tr>
        <w:trPr><w:trHeight w:val="2983" w:hRule="atLeast"/></w:trPr>
        <w:tc><w:tcPr><w:tcW w:w="790" w:type="dxa"/></w:tcPr><w:p><w:r><w:t>活动简介</w:t></w:r></w:p></w:tc>
        <w:tc><w:tcPr><w:tcW w:w="9410" w:type="dxa"/><w:gridSpan w:val="8"/></w:tcPr>
          <w:p><w:pPr><w:rPr><w:rFonts w:eastAsia="等线"/><w:sz w:val="24"/></w:rPr></w:pPr></w:p>
        </w:tc>
      </w:tr>
    </w:tbl>
    """
    sect_pr = body.find(qn("w:sectPr"))
    sect_pr.addprevious(parse_xml(tbl_xml))

    # Inject a real 0x0 dummy image in r2.tc1 to mimic the real template's orphan media trap
    dummy_img = path.parent / "_dummy_orphan.png"
    Image.new("RGB", (32, 32), (200, 200, 200)).save(dummy_img)
    r2_tc1 = engine._physical_cells(doc.tables[0], 2)[1]
    r2_tc1.paragraphs[0].add_run().add_picture(str(dummy_img), width=Emu(0), height=Emu(0))
    dummy_img.unlink()

    # Page break + stray auto-numbered heading
    sect_pr.addprevious(parse_xml(f'<w:p {nsdecls("w")}><w:r><w:br w:type="page"/></w:r></w:p>'))
    sect_pr.addprevious(parse_xml(f'<w:p {nsdecls("w")}><w:r><w:t>标题</w:t></w:r></w:p>'))
    sect_pr.addprevious(
        parse_xml(
            f'<w:p {nsdecls("w")}><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr>'
            "<w:r><w:t>活动主题</w:t></w:r></w:p>"
        )
    )
    doc.save(str(path))
    return path


def _make_sample_images(folder: Path) -> tuple[Path, Path, Path]:
    p1 = folder / "photo1.png"
    p2 = folder / "photo2_exif.jpg"
    signin = folder / "signin.webp"

    Image.new("RGB", (800, 600), (80, 120, 180)).save(p1, format="PNG")
    # Stored as 600x800 with EXIF orientation 6 (90 deg CW -> displayed 800x600 landscape)
    raw = Image.new("RGB", (600, 800), (140, 100, 70))
    exif = Image.Exif()
    exif[274] = 6
    raw.save(p2, format="JPEG", exif=exif)
    # Portrait sign-in sheet in WebP format
    Image.new("RGB", (600, 900), (240, 240, 240)).save(signin, format="WEBP")
    return p1, p2, signin


def _sample_data(*, has_lecturer: bool = False) -> dict:
    d = {
        "theme": "巧手匠心——示例手工体验活动",
        "date": "2026/05/08",
        "time": "9:30-11:00",
        "participants": 24,
        "intro_paragraphs": [
            "本次活动准备了基础竹篾、棉线与环保胶等材料。参与者先完成骨架裁剪与编织，再依次固定边缘并修整造型，顺利完成作品。",
            "大家在动手体验中感受到传统工艺的耐心与乐趣，纷纷展示亲手制作的手工成品，现场氛围轻松热烈。",
        ],
        "plan_title": "巧手匠心——示例手工体验活动方案",
        "background": "传统竹编工艺历史悠久、取材自然。本次活动旨在通过动手实践普及非遗常识，丰富公众文化生活。",
        "has_lecturer": has_lecturer,
        "steps": [
            "1. 签到入场并领取工具材料。",
            "介绍工艺由来与制作要领。",
            "分组完成基础编织、修边与成品合影。",
        ],
    }
    if has_lecturer:
        d["lecturer"] = "张示例（区级非遗代表性传承人）"
    return d


def test_inspect_activity_folder(tmp_path: Path):
    p1, p2, signin = _make_sample_images(tmp_path)
    tpl = _make_synthetic_template(tmp_path / "sample_template.docx")
    (tmp_path / "~$lock.docx").write_bytes(b"ignore")

    res = engine.inspect_activity_folder(str(tmp_path))
    assert res["image_count"] == 3
    by_name = {item["name"]: item for item in res["images"]}
    assert by_name[p1.name]["orientation"] == "landscape"
    # EXIF orientation 6 swaps 600x800 -> 800x600
    assert (by_name[p2.name]["width"], by_name[p2.name]["height"]) == (800, 600)
    assert by_name[p2.name]["orientation"] == "landscape"
    assert by_name[signin.name]["orientation"] == "portrait"
    assert res["docx_count"] == 1
    assert res["docx_files"][0]["path"] == str(tpl)
    assert res["docx_files"][0]["is_template"] is True


@pytest.mark.parametrize("has_lecturer", [False, True])
def test_fill_and_audit_roundtrip(tmp_path: Path, has_lecturer: bool):
    tpl = _make_synthetic_template(tmp_path / "tpl.docx")
    p1, p2, signin = _make_sample_images(tmp_path)
    out = tmp_path / "2026年5月8日示例活动.docx"

    fill_res = engine.fill_activity_docx(
        template_path=str(tpl),
        output_path=str(out),
        data=_sample_data(has_lecturer=has_lecturer),
        photos=[str(p1), str(p2)],
        signin_image=str(signin),
        overwrite=False,
    )
    assert fill_res["version_incremented"] is False
    assert fill_res["section_count"] == (7 if has_lecturer else 6)
    assert fill_res["normalized"]["page1_date"] == "2026/5/8"
    assert fill_res["normalized"]["page1_time"] == "09:30-11:00"
    assert fill_res["normalized"]["page2_time"] == "2026年5月8日 09:30"
    assert fill_res["normalized"]["participants"] == "24"
    assert fill_res["placed_images"]["photo_2"]["exif_transposed"] is True
    assert fill_res["orphan_media_removed"] == 1
    assert fill_res["warnings"] == []

    # Verify audit passes with 0 failures and 0 warnings
    audit = engine.audit_activity_docx(str(out), has_lecturer=has_lecturer)
    assert audit["passed"] is True, json.dumps(audit, ensure_ascii=False, indent=2)
    assert audit["summary"]["fail"] == 0
    assert audit["summary"]["warn"] == 0
    assert audit["detected_has_lecturer"] is has_lecturer

    # Verify wrong lecturer expectation is caught
    wrong_audit = engine.audit_activity_docx(str(out), has_lecturer=not has_lecturer)
    assert wrong_audit["passed"] is False

    # Verify read_activity_docx sees clean non-duplicated step numbering and no auto-numbering
    parsed = engine.read_activity_docx(str(out))
    assert parsed["has_page_break"] is True
    assert all(not p["has_auto_numbering"] for p in parsed["page2_paragraphs"])
    texts = [p["text"] for p in parsed["page2_paragraphs"]]
    assert "1. 签到入场并领取工具材料。" in texts
    assert "1. 1. 签到入场并领取工具材料。" not in texts

    # Verify 等线 and theme font attributes are completely gone from document.xml
    with zipfile.ZipFile(out) as z:
        xml_text = z.read("word/document.xml").decode("utf-8")
    assert "等线" not in xml_text
    assert "eastAsiaTheme" not in xml_text
    assert "asciiTheme" not in xml_text


def test_non_overwrite_version_increment(tmp_path: Path):
    tpl = _make_synthetic_template(tmp_path / "tpl.docx")
    p1, p2, signin = _make_sample_images(tmp_path)
    out = tmp_path / "report.docx"
    out.write_bytes(b"hand-edited-sentinel")

    r1 = engine.fill_activity_docx(
        template_path=str(tpl), output_path=str(out), data=_sample_data(), photos=[str(p1), str(p2)], signin_image=str(signin)
    )
    assert Path(r1["output_path"]).name == "report_v2.docx"
    assert r1["version_incremented"] is True
    assert out.read_bytes() == b"hand-edited-sentinel"

    r2 = engine.fill_activity_docx(
        template_path=str(tpl), output_path=str(out), data=_sample_data(), photos=[str(p1), str(p2)], signin_image=str(signin)
    )
    assert Path(r2["output_path"]).name == "report_v3.docx"

    r3 = engine.fill_activity_docx(
        template_path=str(tpl), output_path=r2["output_path"], data=_sample_data(), photos=[str(p1), str(p2)], signin_image=str(signin)
    )
    assert Path(r3["output_path"]).name == "report_v4.docx"


def test_validation_rejects_bad_inputs(tmp_path: Path):
    tpl = _make_synthetic_template(tmp_path / "tpl.docx")
    out = tmp_path / "bad.docx"

    # Participants with unit '人'
    d = _sample_data()
    d["participants"] = "27人"
    with pytest.raises(ValueError, match="digits only"):
        engine.fill_activity_docx(template_path=str(tpl), output_path=str(out), data=d)

    # Start >= end time
    d = _sample_data()
    d["time"] = "11:30-10:00"
    with pytest.raises(ValueError, match="earlier"):
        engine.fill_activity_docx(template_path=str(tpl), output_path=str(out), data=d)

    # Only 1 intro paragraph
    d = _sample_data()
    d["intro_paragraphs"] = ["只有一段。"]
    with pytest.raises(ValueError, match="exactly 2"):
        engine.fill_activity_docx(template_path=str(tpl), output_path=str(out), data=d)

    # Missing em-dash in title
    d = _sample_data()
    d["plan_title"] = "没有破折号的标题"
    with pytest.raises(ValueError, match="——"):
        engine.fill_activity_docx(template_path=str(tpl), output_path=str(out), data=d)

    # has_lecturer=True without lecturer text
    d = _sample_data(has_lecturer=True)
    del d["lecturer"]
    with pytest.raises(ValueError, match="lecturer is required"):
        engine.fill_activity_docx(template_path=str(tpl), output_path=str(out), data=d)


def test_missing_and_extra_photos_warn(tmp_path: Path):
    tpl = _make_synthetic_template(tmp_path / "tpl.docx")
    p1, p2, signin = _make_sample_images(tmp_path)
    p3 = tmp_path / "photo3.png"
    Image.new("RGB", (400, 300), (10, 20, 30)).save(p3)

    res = engine.fill_activity_docx(
        template_path=str(tpl),
        output_path=str(tmp_path / "extra.docx"),
        data=_sample_data(),
        photos=[str(p1), str(p2), str(p3)],
        signin_image=None,
    )
    assert len(res["unused_photos"]) == 1
    assert any("Unused" in w for w in res["warnings"])
    assert any("sign-in" in w.lower() for w in res["warnings"])

    audit = engine.audit_activity_docx(res["output_path"], has_lecturer=False)
    assert audit["passed"] is True
    assert audit["summary"]["warn"] == 1


def test_allowed_roots_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    tpl = _make_synthetic_template(outside / "tpl.docx")

    monkeypatch.setenv("QJ_ICH_ALLOWED_ROOTS", str(allowed))
    monkeypatch.setenv("QJ_ICH_DEFAULT_TEMPLATE", str(tpl))

    # Reading default template is permitted, writing outside is blocked
    with pytest.raises(PermissionError):
        engine.inspect_activity_folder(str(outside))
    with pytest.raises(PermissionError):
        engine.fill_activity_docx(output_path=str(outside / "x.docx"), data=_sample_data())

    # Writing inside allowed root using QJ_ICH_DEFAULT_TEMPLATE succeeds
    res = engine.fill_activity_docx(output_path=str(allowed / "ok.docx"), data=_sample_data())
    assert Path(res["output_path"]).is_file()


def test_mcp_stdio_server_handshake_and_call(tmp_path: Path):
    tpl = _make_synthetic_template(tmp_path / "tpl.docx")
    p1, p2, signin = _make_sample_images(tmp_path)
    out = tmp_path / "mcp_out.docx"

    env = dict(os.environ)
    env["QJ_ICH_ALLOWED_ROOTS"] = str(tmp_path)
    env["QJ_ICH_DEFAULT_TEMPLATE"] = str(tpl)

    proc = subprocess.Popen(
        [sys.executable, str(MCP_DIR / "server.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    assert proc.stdin and proc.stdout

    def send(msg: dict) -> None:
        proc.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
        proc.stdin.flush()

    def recv() -> dict:
        line = proc.stdout.readline()
        assert line, "MCP server closed stdout unexpectedly"
        return json.loads(line.decode("utf-8"))

    try:
        send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {}}})
        init_resp = recv()
        assert init_resp["result"]["protocolVersion"] == "2025-03-26"
        assert init_resp["result"]["serverInfo"]["name"] == "qj-ich-docx"

        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tools_resp = recv()
        tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
        assert tool_names == {
            "inspect_activity_folder",
            "read_activity_docx",
            "fill_activity_docx",
            "audit_activity_docx",
            "render_docx_pages",
        }

        send(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "fill_activity_docx",
                    "arguments": {
                        "output_path": str(out),
                        "data": _sample_data(has_lecturer=True),
                        "photos": [str(p1), str(p2)],
                        "signin_image": str(signin),
                    },
                },
            }
        )
        call_resp = recv()
        assert call_resp["result"]["isError"] is False
        payload = json.loads(call_resp["result"]["content"][0]["text"])
        assert payload["section_count"] == 7

        send(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "audit_activity_docx", "arguments": {"docx_path": str(out)}},
            }
        )
        audit_resp = recv()
        assert audit_resp["result"]["isError"] is False
        audit_payload = json.loads(audit_resp["result"]["content"][0]["text"])
        assert audit_payload["passed"] is True
        assert audit_payload["detected_has_lecturer"] is True

        # Expected error returns isError=True instead of crashing server
        send(
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "inspect_activity_folder", "arguments": {"folder_path": str(tmp_path.parent)}},
            }
        )
        err_resp = recv()
        assert err_resp["result"]["isError"] is True
        assert "Access denied" in err_resp["result"]["content"][0]["text"]
    finally:
        proc.stdin.close()
        proc.wait(timeout=10)


def test_parallel_generation_cannot_replace_output(tmp_path):
    tpl = _make_synthetic_template(tmp_path / "tpl.docx")
    out = tmp_path / "approved.docx"
    out.write_bytes(b"hand edited")
    args = dict(template_path=str(tpl), output_path=str(out), data=_sample_data())
    for invalid in (True, "false", 0, None):
        with pytest.raises(ValueError, match="overwrite"):
            engine.fill_activity_docx(**args, overwrite=invalid)
    requests = [json.dumps({"jsonrpc": "2.0", "id": n, "method": "tools/call",
                           "params": {"name": "fill_activity_docx", "arguments": args}}).encode() + b"\n"
                for n in range(2)]
    procs = [subprocess.Popen([sys.executable, str(MCP_DIR / "server.py")], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in requests]
    for proc, msg in zip(procs, requests):
        proc.stdin.write(msg)
        proc.stdin.flush()
    for proc in procs:
        stdout, stderr = proc.communicate(timeout=20)
        assert proc.returncode == 0, stderr
        assert not json.loads(stdout)["result"]["isError"]
    assert out.read_bytes() == b"hand edited"
    assert all(zipfile.is_zipfile(tmp_path / f"approved_v{i}.docx") for i in (2, 3))


def test_render_isolates_old_pages_and_rejects_invalid_output(tmp_path, monkeypatch):
    src = _make_synthetic_template(tmp_path / "[preview].docx")
    dest = tmp_path / "[old]"
    dest.mkdir()
    old = dest / "[preview]_page-3.png"
    old.write_bytes(b"old")
    numbers = [2, 1]

    def convert(docx, folder):
        assert folder != dest
        pdf = folder / (docx.stem + ".pdf")
        pdf.write_bytes(b"%PDF-")
        return "fixture", pdf

    def rasterize(cmd, **kwargs):
        for number in numbers:
            Image.new("RGB", (4, 4)).save(f"{cmd[-1]}-{number}.png")
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(engine, "_convert_pdf", convert)
    monkeypatch.setattr(engine.shutil, "which", lambda _: "pdftoppm")
    monkeypatch.setattr(engine.subprocess, "run", rasterize)
    result = engine.render_docx_pages(str(src), str(dest))
    assert result["page_count"] == 2 and result["pages"][0].endswith("-1.png")
    assert old.read_bytes() == b"old"
    assert all(Path(p).is_file() and Path(p).parent.parent == dest for p in result["pages"])
    for sequence in ([], [1, 3]):
        numbers[:] = sequence
        with pytest.raises(RuntimeError):
            engine.render_docx_pages(str(src), str(dest))
    assert len(list(dest.iterdir())) == 2
    invalid = tmp_path / "invalid.docx"
    invalid.write_bytes(b"not a document")
    with pytest.raises(ValueError):
        engine.render_docx_pages(str(invalid), str(dest))
    with zipfile.ZipFile(invalid, "w") as z:
        z.writestr("word/document.xml", b"invalid")
    with pytest.raises(ValueError):
        engine.render_docx_pages(str(invalid), str(dest))
    monkeypatch.setenv("QJ_ICH_DOCX_READONLY", "1")
    with pytest.raises(PermissionError):
        engine.render_docx_pages(str(src), str(tmp_path.parent))
    numbers[:] = [1]
    readonly = engine.render_docx_pages(str(src), str(dest))
    assert Path(readonly["pages"][0]).parent.parent == src.parent
    with pytest.raises(PermissionError):
        engine.fill_activity_docx(template_path=str(src), output_path=str(tmp_path / "out.docx"), data=_sample_data())


def test_default_roots_and_realpath(tmp_path, monkeypatch):
    monkeypatch.delenv("QJ_ICH_ALLOWED_ROOTS")
    monkeypatch.setenv("RUNE_DIRS_ROOT", str(tmp_path))
    docs = tmp_path / "Documents"
    docs.mkdir()
    assert engine.resolve_safe_path(str(docs)) == docs
    outside = tmp_path / "private.docx"
    outside.write_bytes(b"outside")
    with pytest.raises(PermissionError):
        engine.resolve_safe_path(str(outside))
    try:
        (docs / "escape.docx").symlink_to(outside)
    except OSError:
        if os.name != "nt":
            raise
        # Simulate a resolved junction on hosts without Windows symlink privileges.
        realpath = os.path.realpath
        monkeypatch.setattr(os.path, "realpath", lambda p, **kwargs: str(outside) if Path(p).name == "escape.docx" else realpath(p, **kwargs))
    with pytest.raises(PermissionError):
        engine.resolve_safe_path(str(docs / "escape.docx"))
    assert not engine.inspect_activity_folder(str(docs))["docx_files"]
    monkeypatch.setenv("QJ_ICH_DEFAULT_TEMPLATE", str(docs / "escape.docx"))
    with pytest.raises(PermissionError):
        engine.resolve_safe_path(str(docs / "escape.docx"), allow_default_template=True)


@pytest.mark.parametrize("first,second,expected", [
    ("restart", "continue", "pass"), ("restart", None, "pass"),
    ("continue", None, "fail"), ("restart", "restart", "fail"),
])
def test_vmerge_roles(tmp_path, first, second, expected):
    tpl = _make_synthetic_template(tmp_path / "tpl.docx")
    doc = Document(str(tpl))
    for row, value in ((2, first), (3, second)):
        cell = engine._physical_cells(doc.tables[0], row)[2]
        tag = cell._tc.find(qn("w:tcPr")).find(qn("w:vMerge"))
        if value is not None:
            tag.set(qn("w:val"), value)
    doc.save(str(tpl))
    checks = engine.audit_activity_docx(str(tpl))["checks"]
    assert next(c["status"] for c in checks if c["id"] == "table_structure") == expected
