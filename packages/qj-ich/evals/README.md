# `packages/qj-ich/evals` — Model-Agnostic Quality Benchmarks

100% synthetic, anonymized benchmark cases for regression testing activity document generation and comparing candidate models (e.g. `basalt/qwen4-35b-a3b` vs future local or external models).

## Modes

- **Deterministic grader check (offline, runs in CI)**:
  ```bash
  python3 packages/qj-ich/evals/run_eval.py --mode grader
  ```
  Generates a synthetic 5-row Word template and synthetic images, runs `fill_activity_docx` with each case's structured input (or validates `expect_error` refusal cases), and grades outputs with `graders/activity_docx.py`.

- **Live model evaluation (requires configured `opencode` CLI & model endpoint)**:
  ```bash
  python3 packages/qj-ich/evals/run_eval.py \
    --mode live \
    --model ich/writer \
    --out eval_report.md
  ```
  Invokes `opencode run --standalone -m <model>` for each case inside an isolated temporary folder, grades the resulting `.docx` (or refusal text), and writes a Markdown report with pass rate and latency.
