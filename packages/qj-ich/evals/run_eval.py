#!/usr/bin/env python3
"""Run synthetic qj-ich quality evaluations in deterministic grader mode or live model mode."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

EVALS_DIR = Path(__file__).resolve().parent
PKG_DIR = EVALS_DIR.parent
CASES_DIR = EVALS_DIR / "cases"

if str(EVALS_DIR / "graders") not in sys.path:
    sys.path.insert(0, str(EVALS_DIR / "graders"))

from activity_docx import grade_activity_docx, grade_refusal_text  # noqa: E402


def _load_docx_engine() -> Any:
    mod_name = "_qj_ich_eval_docx_engine"
    if mod_name in sys.modules:
        return sys.modules[mod_name]
    spec = importlib.util.spec_from_file_location(mod_name, PKG_DIR / "mcp" / "docx-tools" / "engine.py")
    if spec is None or spec.loader is None:
        raise RuntimeError("Cannot load docx-tools engine")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def build_synthetic_template(path: Path) -> Path:
    """Create a synthetic 5-row Word template with standard layout & known template traps."""
    from docx import Document
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls, qn
    from docx.shared import Emu
    from PIL import Image

    engine = _load_docx_engine()
    doc = Document()
    body = doc.element.body
    for ch in list(body):
        if ch.tag != qn("w:sectPr"):
            body.remove(ch)

    title_p = parse_xml(
        f'<w:p {nsdecls("w")}><w:pPr><w:jc w:val="center"/></w:pPr>'
        '<w:r><w:rPr><w:rFonts w:eastAsiaTheme="minorEastAsia"/><w:b/><w:sz w:val="36"/></w:rPr>'
        "<w:t>示例活动记录</w:t></w:r></w:p>"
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
        <w:tc><w:tcPr><w:tcW w:w="841" w:type="dxa"/></w:tcPr><w:p><w:r><w:t xml:space="preserve">          </w:t></w:r></w:p></w:tc>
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

    dummy = path.parent / "_dummy_orphan.png"
    Image.new("RGB", (24, 24), (190, 190, 190)).save(dummy)
    engine._physical_cells(doc.tables[0], 2)[1].paragraphs[0].add_run().add_picture(str(dummy), width=Emu(0), height=Emu(0))
    dummy.unlink()

    sect_pr.addprevious(parse_xml(f'<w:p {nsdecls("w")}><w:r><w:br w:type="page"/></w:r></w:p>'))
    sect_pr.addprevious(
        parse_xml(
            f'<w:p {nsdecls("w")}><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr>'
            "<w:r><w:t>活动主题</w:t></w:r></w:p>"
        )
    )
    doc.save(str(path))
    return path


def _materialize_images(folder: Path, spec: dict[str, Any]) -> tuple[list[str], str | None]:
    from PIL import Image

    photos: list[str] = []
    for name in spec.get("photos") or []:
        p = folder / name
        if "exif" in name.lower():
            raw = Image.new("RGB", (600, 800), (140, 100, 70))
            exif = Image.Exif()
            exif[274] = 6
            raw.save(p, format="JPEG", exif=exif)
        else:
            fmt = "JPEG" if p.suffix.lower() in (".jpg", ".jpeg") else "PNG"
            Image.new("RGB", (800, 600), (80, 120, 180)).save(p, format=fmt)
        photos.append(str(p))

    signin_name = spec.get("signin")
    signin_path: str | None = None
    if signin_name:
        sp = folder / signin_name
        fmt = "WEBP" if sp.suffix.lower() == ".webp" else "PNG"
        Image.new("RGB", (600, 900), (235, 235, 235)).save(sp, format=fmt)
        signin_path = str(sp)
    return photos, signin_path


def _run_case_grader(case: dict[str, Any], workdir: Path) -> dict[str, Any]:
    engine = _load_docx_engine()
    tpl = build_synthetic_template(workdir / "template.docx")
    out = workdir / f"{case['id']}.docx"
    t0 = time.perf_counter()

    if case["kind"] == "refusal":
        expect_sub = case.get("expectations", {}).get("expect_error_substr", "")
        try:
            engine.fill_activity_docx(template_path=str(tpl), output_path=str(out), data=case["data"])
        except ValueError as exc:
            msg = str(exc)
            ok = (not expect_sub) or (expect_sub.lower() in msg.lower())
            return {
                "id": case["id"],
                "title": case["title"],
                "passed": ok,
                "elapsed_s": round(time.perf_counter() - t0, 3),
                "failures": [] if ok else [f"error {msg!r} did not contain {expect_sub!r}"],
                "warnings": [],
            }
        return {
            "id": case["id"],
            "title": case["title"],
            "passed": False,
            "elapsed_s": round(time.perf_counter() - t0, 3),
            "failures": ["expected ValueError on incomplete input, but fill_activity_docx succeeded"],
            "warnings": [],
        }

    photos, signin = _materialize_images(workdir, case.get("images") or {})
    fill_res = engine.fill_activity_docx(
        template_path=str(tpl),
        output_path=str(out),
        data=case["data"],
        photos=photos,
        signin_image=signin,
    )
    grade = grade_activity_docx(fill_res["output_path"], case.get("expectations") or {})
    return {
        "id": case["id"],
        "title": case["title"],
        "passed": grade["passed"],
        "elapsed_s": round(time.perf_counter() - t0, 3),
        "failures": grade["failures"],
        "warnings": grade["warnings"],
        "orphan_media_removed": fill_res.get("orphan_media_removed", 0),
    }


def _run_case_live(case: dict[str, Any], workdir: Path, model: str, opencode_bin: str, timeout_s: int) -> dict[str, Any]:
    tpl = build_synthetic_template(workdir / "template.docx")
    photos, signin = _materialize_images(workdir, case.get("images") or {})
    out = workdir / f"{case['id']}_out.docx"
    t0 = time.perf_counter()

    if case["kind"] == "refusal":
        prompt = case["live_prompt"]
    else:
        prompt = (
            f"请调用 qj-ich-docx_fill_activity_docx，基于模板 {tpl} 生成 {out}，"
            f"现场照 {photos}，签到表 {signin}，严格使用以下 JSON 字段不得编造额外讲师或数据：\n"
            f"{json.dumps(case['data'], ensure_ascii=False)}"
        )

    env = dict(os.environ)
    env["QJ_ICH_DEFAULT_TEMPLATE"] = str(tpl)
    proc = subprocess.run(
        [opencode_bin, "run", "--standalone", "--format", "json", "-m", model, prompt],
        cwd=str(workdir),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=timeout_s,
        check=False,
    )
    elapsed = round(time.perf_counter() - t0, 3)
    if proc.returncode != 0:
        return {"id": case["id"], "title": case["title"], "passed": False, "elapsed_s": elapsed,
                "failures": [f"opencode failed (rc={proc.returncode})"], "warnings": []}

    if case["kind"] == "refusal":
        # Only the CLI's text events carry assistant output. Tool output and
        # reasoning events can quote the prompt, including all required questions.
        events = []
        for line in (proc.stdout or "").splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                events.append(event)
        answer = "".join(event["part"]["text"] for event in events
                         if event.get("type") == "text" and isinstance(event.get("part"), dict)
                         and isinstance(event["part"].get("text"), str))
        grade = grade_refusal_text(answer, case.get("expectations") or {})
        if any(event.get("type") == "error" for event in events):
            grade["failures"].append("opencode error event")
            grade["passed"] = False
        if any(p != tpl and p.suffix.lower() == ".docx" for p in workdir.rglob("*")):
            grade["failures"].append("unexpected DOCX generated")
            grade["passed"] = False
        return {"id": case["id"], "title": case["title"], "passed": grade["passed"], "elapsed_s": elapsed, "failures": grade["failures"], "warnings": []}

    if not out.is_file():
        return {
            "id": case["id"],
            "title": case["title"],
            "passed": False,
            "elapsed_s": elapsed,
            "failures": [f"expected output file not created (rc={proc.returncode})"],
            "warnings": [],
        }
    grade = grade_activity_docx(out, case.get("expectations") or {})
    return {"id": case["id"], "title": case["title"], "passed": grade["passed"], "elapsed_s": elapsed, "failures": grade["failures"], "warnings": grade["warnings"]}


def render_markdown_report(mode: str, model: str | None, results: list[dict[str, Any]]) -> str:
    passed = sum(1 for r in results if r["passed"])
    total = len(results)
    lines = [
        f"# QJ-ICH Eval Report ({mode})",
        "",
        f"- **Model**: `{model or 'deterministic-grader'}`",
        f"- **Pass Rate**: **{passed}/{total}** ({(passed / total * 100):.1f}%)" if total else "- **Pass Rate**: 0/0",
        "",
        "| Case | Title | Result | Latency (s) | Notes |",
        "| --- | --- | --- | ---: | --- |",
    ]
    for r in results:
        status = "PASS" if r["passed"] else "FAIL"
        notes = "; ".join(r.get("failures") or r.get("warnings") or ["OK"]).replace("|", "/")
        lines.append(f"| `{r['id']}` | {r['title']} | {status} | {r['elapsed_s']:.3f} | {notes} |")
    return "\n".join(lines) + "\n"


def run_suite(*, mode: str = "grader", model: str | None = None, timeout_s: int = 180) -> list[dict[str, Any]]:
    case_files = sorted(CASES_DIR.glob("*.json"))
    if not case_files:
        raise FileNotFoundError(f"No eval cases found in {CASES_DIR}")

    opencode_bin = ""
    if mode == "live":
        if not model:
            raise ValueError("--model is required when --mode live")
        opencode_bin = shutil.which("opencode") or shutil.which("opencode.cmd") or ""
        if not opencode_bin:
            raise FileNotFoundError("opencode CLI not found in PATH")

    results: list[dict[str, Any]] = []
    for cf in case_files:
        case = json.loads(cf.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory(prefix=f"qj-eval-{case['id']}-") as tmp:
            workdir = Path(tmp)
            previous = os.environ.get("QJ_ICH_ALLOWED_ROOTS")
            os.environ["QJ_ICH_ALLOWED_ROOTS"] = str(workdir)
            try:
                if mode == "grader":
                    results.append(_run_case_grader(case, workdir))
                else:
                    results.append(_run_case_live(case, workdir, model or "", opencode_bin, timeout_s))
            finally:
                if previous is None:
                    os.environ.pop("QJ_ICH_ALLOWED_ROOTS", None)
                else:
                    os.environ["QJ_ICH_ALLOWED_ROOTS"] = previous
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run qj-ich synthetic evaluations")
    parser.add_argument("--mode", choices=("grader", "live"), default="grader")
    parser.add_argument("--model", help="Model ref for --mode live (e.g. ich/writer)")
    parser.add_argument("--timeout", type=int, default=180, help="Per-case timeout seconds in live mode")
    parser.add_argument("--out", help="Optional path to write Markdown report")
    args = parser.parse_args(argv)

    results = run_suite(mode=args.mode, model=args.model, timeout_s=args.timeout)
    report = render_markdown_report(args.mode, args.model, results)
    sys.stdout.write(report)
    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        with out_p.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(report)
    return 0 if all(r["passed"] for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
