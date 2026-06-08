#!/usr/bin/env python3
# stages/s6_execute.py
# ─────────────────────────────────────────────────────────────────────────────
# Stage 6 — FreeCAD Tool Execution → STL
#
# Reads the Stage 5 plan document and executes each tool call inside FreeCAD
# via FreeCADCmd (headless).
#
# Flow:
#   1. Load s5_plan.json
#   2. Validate the plan (basic sanity check)
#   3. Render plan → a self-contained FreeCAD Python script
#   4. Run FreeCADCmd on the script
#   5. Verify STL was created
#   6. Write s6_result.json (execution report)
#
# Standalone:
#   python stages/s6_execute.py --in  output/json/s5_plan.json \
#                               --out output/stl/ring.stl
#
# To inspect the generated FreeCAD script without running FreeCAD:
#   python stages/s6_execute.py --in output/json/s5_plan.json \
#                               --dump-script output/json/freecad_script.py
# ─────────────────────────────────────────────────────────────────────────────

import sys, argparse, time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from utils.schema import load, save
from utils.logger import StageLogger
from cad.tool_registry import validate_plan
from cad.freecad_runner import execute_plan, render_script
from config import JSON_DIR, STL_DIR, LOG_DIR, FREECADCMD


def run(in_path: str, out_stl: str,
        result_json: str = None,
        freecadcmd: str = FREECADCMD,
        timeout: int = 300,
        keep_script: bool = False,
        log: StageLogger = None) -> dict:

    log = log or StageLogger("s6", LOG_DIR)
    log.section("FreeCAD Execution")

    plan_doc = load(in_path)
    plan     = plan_doc.get("plan", [])

    if not plan:
        log.error("Plan is empty — nothing to execute.")
        raise SystemExit(1)

    # Pre-execution validation
    warnings = validate_plan(plan)
    for w in warnings:
        log.warn(f"[pre-check] {w}")

    log.info(f"ring_style={plan_doc.get('ring_style','?')}  "
             f"steps={len(plan)}  stl={out_stl}")

    # Execute
    t0 = time.time()
    try:
        stl_path = execute_plan(
            plan        = plan,
            stl_path    = out_stl,
            freecadcmd  = freecadcmd,
            timeout     = timeout,
            keep_script = keep_script,
            log         = log,
        )
        elapsed  = round(time.time() - t0, 2)
        success  = True
        error    = None
        log.ok(f"FreeCAD completed in {elapsed}s")
    except RuntimeError as exc:
        elapsed  = round(time.time() - t0, 2)
        success  = False
        error    = str(exc)
        stl_path = None
        log.error(f"FreeCAD FAILED after {elapsed}s:")
        for line in error.splitlines():
            log.error(f"  {line}")

    # Write execution report
    result = {
        "ring_style":   plan_doc.get("ring_style"),
        "stl_path":     stl_path,
        "success":      success,
        "elapsed_sec":  elapsed,
        "error":        error,
        "plan_steps":   len(plan),
        "plan_warnings": warnings,
        "metadata": {
            **plan_doc.get("metadata", {}),
            "stage": "s6_execute",
        },
    }

    rj = result_json or str(Path(JSON_DIR) / "s6_result.json")
    save(result, rj)
    log.ok(f"result written → {rj}")

    if not success:
        raise SystemExit(f"\n[s6] Pipeline failed: {error}")

    return result


def dump_script(in_path: str, script_out: str):
    """Write the generated FreeCAD script to disk without executing it."""
    plan_doc = load(in_path)
    plan     = plan_doc.get("plan", [])
    stl_path = plan_doc.get("stl_path", "output/stl/ring.stl")
    src      = render_script(plan, stl_path)
    Path(script_out).parent.mkdir(parents=True, exist_ok=True)
    Path(script_out).write_text(src, encoding="utf-8")
    print(f"Script written → {script_out}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Stage 6 — FreeCAD Execution → STL")
    ap.add_argument("--in",          dest="input",       default=f"{JSON_DIR}/s5_plan.json")
    ap.add_argument("--out",         dest="stl",         default=f"{STL_DIR}/ring.stl")
    ap.add_argument("--result-json", dest="result_json", default=None,
                    help="Where to write the execution report JSON.")
    ap.add_argument("--freecadcmd",  default=FREECADCMD,
                    help="Name or path of FreeCADCmd executable.")
    ap.add_argument("--timeout",     type=int, default=300,
                    help="FreeCADCmd subprocess timeout in seconds.")
    ap.add_argument("--keep-script", action="store_true",
                    help="Do not delete the rendered FreeCAD script after execution.")
    ap.add_argument("--dump-script", dest="dump_script", default=None,
                    help="Write the generated script to this path (no FreeCAD execution).")
    a = ap.parse_args()

    if a.dump_script:
        dump_script(a.input, a.dump_script)
    else:
        log = StageLogger("s6", LOG_DIR)
        run(a.input, a.stl, a.result_json, a.freecadcmd, a.timeout, a.keep_script, log)
