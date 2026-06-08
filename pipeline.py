#!/usr/bin/env python3
# pipeline.py
# ─────────────────────────────────────────────────────────────────────────────
# Ring Pipeline — Master Runner
#
# Orchestrates all six stages in order, passing outputs from one stage
# as inputs to the next.  Any stage can be used as a stop point.
#
# Usage:
#   python pipeline.py --coco _annotations.coco.json
#
# Full options:
#   python pipeline.py \
#       --coco      _annotations.coco.json \
#       --side-id   0                        \
#       --top-id    2                        \
#       --inner-r   8.5                      \
#       --stone-r   3.045                    \
#       --model     gemma2                   \
#       --out-stl   output/stl/ring.stl      \
#       --stop-after s5                      \
#       --keep-script                        \
#       --freecadcmd FreeCADCmd
#
# Running individual stages is still possible via their own __main__ blocks.
# ─────────────────────────────────────────────────────────────────────────────

import argparse
import sys
import time
from pathlib import Path

# Allow absolute imports from project root
sys.path.insert(0, str(Path(__file__).resolve().parent))

from utils.logger import StageLogger
from config import (
    INNER_R_MM, STONE_R_MM, PRONG_R_MM,
    OLLAMA_MODEL, OLLAMA_HOST, OLLAMA_TIMEOUT,
    FREECADCMD,
    JSON_DIR, STL_DIR, LOG_DIR,
    STAGES,
)

# ── Import all stages ─────────────────────────────────────────────────────────
from stages.s1_extract     import extract  as s1_run
from stages.s2_topology    import run      as s2_run
from stages.s3_approximate import run      as s3_run
from stages.s4_solver      import run      as s4_run
from stages.s4b_validate   import run      as s4b_run
from stages.s5_planner     import run      as s5_run
from stages.s6_execute     import run      as s6_run


# ── Helpers ───────────────────────────────────────────────────────────────────

def _hline(char="═", width=70):
    return char * width

def _banner(title: str):
    pad = max(0, 68 - len(title))
    left = pad // 2
    right = pad - left
    print(f"\n{'═' * 70}")
    print(f"║{' ' * left}{title}{' ' * right}║")
    print(f"{'═' * 70}\n")


# ── Main pipeline ─────────────────────────────────────────────────────────────

def run_pipeline(args) -> dict:
    t_start = time.time()
    _banner("Ring Pipeline")

    stop_after = args.stop_after  # e.g. "s3" → run s1 s2 s3 then stop

    # Paths for all intermediate JSON files
    s1_out   = f"{JSON_DIR}/s1_components.json"
    s2_out   = f"{JSON_DIR}/s2_topology.json"
    s3_out   = f"{JSON_DIR}/s3_approx.json"
    s4_out   = f"{JSON_DIR}/s4_solved.json"
    s4b_out  = f"{JSON_DIR}/s4b_validated.json"
    s5_out   = f"{JSON_DIR}/s5_plan.json"
    stl_out  = args.out_stl or f"{STL_DIR}/ring.stl"

    results = {}

    # ── Stage 1: COCO extraction ──────────────────────────────────────────────
    print(_hline("─"))
    print("  Stage 1 / 6  —  Component Extraction")
    print(_hline("─"))
    log1 = StageLogger("s1", LOG_DIR)
    t = time.time()
    results["s1"] = s1_run(
        coco_path = args.coco,
        out_path  = s1_out,
        side_id   = args.side_id,
        top_id    = args.top_id,
        inner_r   = args.inner_r,
        stone_r   = args.stone_r,
        prong_r   = args.prong_r,
        log       = log1,
    )
    log1.close()
    print(f"  ✓  s1 done ({time.time()-t:.1f}s)\n")
    if stop_after == "s1":
        return _finish(results, t_start, stop_after, s1_out)

    # ── Stage 2: Topology detection ───────────────────────────────────────────
    print(_hline("─"))
    print("  Stage 2 / 6  —  Topology Detection")
    print(_hline("─"))
    log2 = StageLogger("s2", LOG_DIR)
    t = time.time()
    results["s2"] = s2_run(s1_out, s2_out, log2)
    log2.close()
    print(f"  ✓  s2 done ({time.time()-t:.1f}s)\n")
    if stop_after == "s2":
        return _finish(results, t_start, stop_after, s2_out)

    # ── Stage 3: Dimension estimation ─────────────────────────────────────────
    print(_hline("─"))
    print("  Stage 3 / 6  —  Approximate 3D Dimensions")
    print(_hline("─"))
    log3 = StageLogger("s3", LOG_DIR)
    t = time.time()
    results["s3"] = s3_run(s2_out, s3_out, log3)
    log3.close()
    print(f"  ✓  s3 done ({time.time()-t:.1f}s)\n")
    if stop_after == "s3":
        return _finish(results, t_start, stop_after, s3_out)

    # ── Stage 4: Constraint solver ────────────────────────────────────────────
    print(_hline("─"))
    print("  Stage 4 / 6  —  Constraint Solver")
    print(_hline("─"))
    log4 = StageLogger("s4", LOG_DIR)
    t = time.time()
    results["s4"] = s4_run(s3_out, s4_out, log4)
    log4.close()
    print(f"  ✓  s4 done ({time.time()-t:.1f}s)\n")
    if stop_after == "s4":
        return _finish(results, t_start, stop_after, s4_out)

    # ── Stage 4b: Annotation-anchored validator ───────────────────────────────
    print(_hline("─"))
    print("  Stage 4b/ 6  —  Annotation-Anchored Validator")
    print(_hline("─"))
    log4b = StageLogger("s4b", LOG_DIR)
    t = time.time()
    results["s4b"] = s4b_run(
        in_path   = s4_out,
        coco_path = args.coco,
        out_path  = s4b_out,
        log       = log4b,
    )
    log4b.close()
    print(f"  ✓  s4b done ({time.time()-t:.1f}s)\n")
    if stop_after == "s4b":
        return _finish(results, t_start, stop_after, s4b_out)

    # ── Stage 5: LLM CAD planner ──────────────────────────────────────────────
    print(_hline("─"))
    print("  Stage 5 / 6  —  CAD Planning Agent (LLM)")
    print(_hline("─"))
    print(f"  model: {args.model}  host: {args.ollama_host}")
    log5 = StageLogger("s5", LOG_DIR)
    t = time.time()
    results["s5"] = s5_run(
        in_path  = s4b_out,
        out_path = s5_out,
        model    = args.model,
        stl_path = stl_out,
        host     = args.ollama_host,
        timeout  = args.ollama_timeout,
        log      = log5,
    )
    log5.close()
    print(f"  ✓  s5 done ({time.time()-t:.1f}s)\n")
    if stop_after == "s5":
        return _finish(results, t_start, stop_after, s5_out)

    # ── Stage 6: FreeCAD execution ────────────────────────────────────────────
    print(_hline("─"))
    print("  Stage 6 / 6  —  FreeCAD Tool Execution → STL")
    print(_hline("─"))
    log6 = StageLogger("s6", LOG_DIR)
    t = time.time()
    results["s6"] = s6_run(
        in_path     = s5_out,
        out_stl     = stl_out,
        freecadcmd  = args.freecadcmd,
        timeout     = args.freecad_timeout,
        keep_script = args.keep_script,
        log         = log6,
    )
    log6.close()
    print(f"  ✓  s6 done ({time.time()-t:.1f}s)\n")

    return _finish(results, t_start, None, stl_out)


def _finish(results: dict, t_start: float, stop_after, last_output: str) -> dict:
    elapsed = round(time.time() - t_start, 1)
    _banner("Pipeline Complete")
    if stop_after:
        print(f"  Stopped after: {stop_after}")
    print(f"  Total time   : {elapsed}s")
    print(f"  Last output  : {last_output}")
    print()
    return results


# ── CLI ───────────────────────────────────────────────────────────────────────

def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="pipeline.py",
        description="Ring Pipeline — COCO annotations → manufacturable STL",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Full pipeline with defaults
  python pipeline.py --coco _annotations.coco.json

  # Custom stone/band sizes and model
  python pipeline.py --coco ann.json --inner-r 8.5 --stone-r 3.0 --model llama3.1

  # Run only stages 1–3 (no LLM, no FreeCAD)
  python pipeline.py --coco ann.json --stop-after s3

  # Inspect the COCO file and pick view IDs manually
  python stages/s1_extract.py --coco ann.json --list

  # Run a single stage standalone
  python stages/s4_solver.py --in output/json/s3_approx.json
        """,
    )

    # Input
    io = ap.add_argument_group("Input / Output")
    io.add_argument("--coco",    required=True,
                    help="Path to COCO annotation JSON file.")
    io.add_argument("--side-id", type=int, default=None,
                    help="Image ID of the side view. Auto-detected if omitted.")
    io.add_argument("--top-id",  type=int, default=None,
                    help="Image ID of the top view. Auto-detected if omitted.")
    io.add_argument("--out-stl", default=None,
                    help=f"Output STL path. Default: {STL_DIR}/ring.stl")

    # Physical priors
    phys = ap.add_argument_group("Physical Priors")
    phys.add_argument("--inner-r", type=float, default=INNER_R_MM,
                      help=f"Ring bore radius mm (default {INNER_R_MM}).")
    phys.add_argument("--stone-r", type=float, default=STONE_R_MM,
                      help=f"Centre stone radius mm (default {STONE_R_MM}).")
    phys.add_argument("--prong-r", type=float, default=PRONG_R_MM,
                      help=f"Prong wire radius mm (default {PRONG_R_MM}).")

    # LLM
    llm = ap.add_argument_group("LLM / Ollama (Stage 5)")
    llm.add_argument("--model",         default=OLLAMA_MODEL,
                     help=f"Ollama model name (default: {OLLAMA_MODEL}).")
    llm.add_argument("--ollama-host",   default=OLLAMA_HOST,
                     help=f"Ollama API host (default: {OLLAMA_HOST}).")
    llm.add_argument("--ollama-timeout",type=int, default=OLLAMA_TIMEOUT,
                     help=f"Ollama request timeout s (default: {OLLAMA_TIMEOUT}).")

    # FreeCAD
    fc = ap.add_argument_group("FreeCAD (Stage 6)")
    fc.add_argument("--freecadcmd",    default=FREECADCMD,
                    help=f"FreeCADCmd executable (default: {FREECADCMD}).")
    fc.add_argument("--freecad-timeout", type=int, default=300,
                    help="FreeCADCmd timeout s (default: 300).")
    fc.add_argument("--keep-script",   action="store_true",
                    help="Keep the generated FreeCAD script for debugging.")

    # Control
    ctrl = ap.add_argument_group("Pipeline Control")
    ctrl.add_argument("--stop-after", choices=STAGES, default=None,
                      help="Stop after this stage (s1–s6). Useful for inspection.")

    return ap


if __name__ == "__main__":
    parser = _build_parser()
    args   = parser.parse_args()
    run_pipeline(args)