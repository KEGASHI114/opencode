"""Unit tests for packages/qj-ich/evals deterministic grader suite."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

PKG_DIR = Path(__file__).resolve().parent.parent


def _load_mod(name: str, path: Path) -> Any:
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


run_eval = _load_mod("_qj_test_run_eval", PKG_DIR / "evals" / "run_eval.py")
grader = _load_mod("_qj_test_eval_grader", PKG_DIR / "evals" / "graders" / "activity_docx.py")


def test_eval_grader_suite_passes(tmp_path: Path):
    report_path = tmp_path / "report.md"
    rc = run_eval.main(["--mode", "grader", "--out", str(report_path)])
    assert rc == 0
    text = report_path.read_text(encoding="utf-8")
    assert "4/4" in text
    assert "FAIL" not in text


def test_grader_detects_hallucinated_lecturer(tmp_path: Path):
    engine = run_eval._load_docx_engine()
    tpl = run_eval.build_synthetic_template(tmp_path / "tpl.docx")
    photos, signin = run_eval._materialize_images(tmp_path, {"photos": ["p1.png", "p2.png"], "signin": "s.webp"})
    out = tmp_path / "bad.docx"
    engine.fill_activity_docx(
        template_path=str(tpl),
        output_path=str(out),
        photos=photos,
        signin_image=signin,
        data={
            "theme": "示例——无讲师幻觉检测",
            "date": "2026/05/08",
            "time": "09:30-11:00",
            "participants": 10,
            "intro_paragraphs": ["本次活动准备了工具。", "大家收获满满。"],
            "plan_title": "示例——无讲师幻觉检测方案",
            "background": "特邀讲师现场授课示范，活动气氛热烈。",
            "has_lecturer": False,
            "steps": ["签到", "体验"],
        },
    )
    res = grader.grade_activity_docx(out, {"has_lecturer": False})
    assert res["passed"] is False
    assert any("hallucinated_lecturer" in f for f in res["failures"])
