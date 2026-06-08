#!/usr/bin/env python3
# stages/s5_planner.py
# ─────────────────────────────────────────────────────────────────────────────
# Stage 5 — CAD Planning Agent (LLM-driven)
#
# Sends the solved 3D schema to a local Ollama model and receives back an
# ordered list of FreeCAD tool calls (a "plan").  The plan is validated,
# optionally repaired, and written to s5_plan.json.
#
# The LLM is given:
#   - A system prompt containing the full tool catalogue
#   - The ring topology and assembly order
#   - The solved_3d component data
#
# It must respond with a JSON array of tool-call steps:
#   [
#     { "tool": "make_band",  "params": { ... }, "comment": "..." },
#     { "tool": "make_prongs","params": { ... }, "comment": "..." },
#     ...
#     { "tool": "fuse_all",   "params": { "output_path": "..." }, "comment": "..." }
#   ]
#
# If the LLM response fails validation, the stage attempts one self-repair
# pass where it sends the errors back for correction.
#
# Standalone:
#   python stages/s5_planner.py --in  output/json/s4_solved.json \
#                               --out output/json/s5_plan.json \
#                               --model gemma2
# ─────────────────────────────────────────────────────────────────────────────

import sys, json, re, argparse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from utils.schema import load, save
from utils.logger import StageLogger
from cad.tool_registry import TOOLS, tool_descriptions_for_llm, validate_plan
from config import (
    JSON_DIR, LOG_DIR, STL_DIR,
    OLLAMA_HOST, OLLAMA_MODEL, OLLAMA_TIMEOUT,
)

try:
    import requests
except ImportError:
    requests = None  # checked at runtime


# ── Prompt construction ───────────────────────────────────────────────────────

SYSTEM_PROMPT_TEMPLATE = """\
You are a CAD planning agent for a jewellery ring pipeline.
Your job is to convert a solved 3D ring schema into an ordered list of \
FreeCAD tool calls that will produce a watertight, manufacturable STL.

COORDINATE SYSTEM
  Origin = ring bore centre (where the finger sits).
  Z axis = finger direction (ring axis).
  Y axis = up (radial direction pointing towards the stone).
  X axis = side (radial direction pointing sideways).
  All dimensions in millimetres.

AVAILABLE TOOLS
{tool_catalogue}

OUTPUT FORMAT
Return ONLY a valid JSON array — no markdown fences, no prose before or after.
Each element must be an object with exactly these keys:
  "tool"    : string — one of the tool names above
  "params"  : object — key/value pairs matching that tool's parameter list
  "comment" : string — one sentence explaining why this step is needed

RULES
1. Always start with make_band.
2. Follow the assembly_order provided in the schema.
3. Omit tools for components that are null/None in the schema.
4. Always end with fuse_all.
5. Use only the parameter names listed in the tool catalogue — no extra keys.
6. All numeric values must be plain JSON numbers (no units, no strings).
7. Do not create any geometry not present in the solved_3d schema.
8. SHAPE HINTS — this is critical for dynamic geometry:
   - For make_band: if solved_3d.shank.band contains a "_shape_hints" key,
     copy its value verbatim into the "shape_hints" parameter of make_band.
   - For make_prongs: if solved_3d.head.prongs contains a "_shape_hints" key,
     copy its value verbatim into the "shape_hints" parameter of make_prongs.
   These hints encode per-ring profile and prong style derived from annotations.
   Omitting them will produce identical geometry for every ring — do not omit them.
"""

USER_PROMPT_TEMPLATE = """\
Ring style: {ring_style}
Assembly order: {assembly_order}

Solved 3D schema:
{solved_3d_json}

Output path for final STL: {stl_path}

Produce the JSON tool-call plan now.
"""


def build_prompts(solved_doc: dict, stl_path: str) -> tuple[str, str]:
    system = SYSTEM_PROMPT_TEMPLATE.format(
        tool_catalogue=tool_descriptions_for_llm()
    )
    user = USER_PROMPT_TEMPLATE.format(
        ring_style=solved_doc["ring_style"],
        assembly_order=json.dumps(solved_doc["assembly_order"]),
        solved_3d_json=json.dumps(solved_doc["solved_3d"], indent=2),
        stl_path=stl_path,
    )
    return system, user


# ── Ollama interaction ────────────────────────────────────────────────────────

def _ollama_chat(model: str, system: str, messages: list,
                 host: str, timeout: int, log: StageLogger) -> str:
    if requests is None:
        raise RuntimeError("'requests' not installed — run: pip install requests")

    url = f"{host}/api/chat"
    payload = {
        "model":  model,
        "stream": False,
        "options": {"temperature": 0.1, "num_predict": 4096},
        "messages": [{"role": "system", "content": system}] + messages,
    }
    log.info(f"POST {url}  model={model}  messages={len(payload['messages'])}")
    try:
        resp = requests.post(url, json=payload, timeout=timeout)
        resp.raise_for_status()
    except requests.exceptions.ConnectionError:
        raise RuntimeError(
            f"Cannot reach Ollama at {host}. "
            "Make sure Ollama is running: `ollama serve`"
        )
    except requests.exceptions.Timeout:
        raise RuntimeError(
            f"Ollama timed out after {timeout}s. "
            "Try a smaller model or increase OLLAMA_TIMEOUT in config.py."
        )
    data = resp.json()
    return data["message"]["content"]


# ── JSON extraction ───────────────────────────────────────────────────────────

def _extract_json_array(raw: str, log: StageLogger) -> list:
    """
    Extract the first JSON array from raw LLM output.
    Handles markdown fences, leading prose, trailing prose.
    """
    # Strip markdown fences
    raw = re.sub(r"```(?:json)?", "", raw).strip()

    # Try direct parse first
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return parsed
    except json.JSONDecodeError:
        pass

    # Find the outermost [...] block
    start = raw.find("[")
    if start == -1:
        raise ValueError("LLM response contains no JSON array.")
    depth, end = 0, -1
    for i, ch in enumerate(raw[start:], start):
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                end = i
                break
    if end == -1:
        raise ValueError("Unmatched '[' in LLM response — truncated output?")
    fragment = raw[start: end + 1]
    try:
        return json.loads(fragment)
    except json.JSONDecodeError as exc:
        log.error(f"JSON parse error: {exc}")
        log.error(f"Fragment (first 500 chars): {fragment[:500]}")
        raise ValueError(f"Could not parse JSON array from LLM output: {exc}") from exc


# ── Self-repair pass ──────────────────────────────────────────────────────────

REPAIR_PROMPT = """\
The plan you returned has the following validation errors:
{errors}

Please fix them and return the corrected JSON array only.
"""


def _repair(model, system, messages, warnings, host, timeout, log):
    repair_msg = {"role": "user", "content": REPAIR_PROMPT.format(
        errors="\n".join(f"- {w}" for w in warnings)
    )}
    log.warn("Sending repair request to LLM …")
    raw2 = _ollama_chat(model, system, messages + [repair_msg], host, timeout, log)
    messages.append(repair_msg)
    messages.append({"role": "assistant", "content": raw2})
    return raw2


# ── Stage runner ──────────────────────────────────────────────────────────────

def run(in_path: str, out_path: str,
        model: str = OLLAMA_MODEL,
        stl_path: str = None,
        host: str = OLLAMA_HOST,
        timeout: int = OLLAMA_TIMEOUT,
        log: StageLogger = None) -> dict:

    log = log or StageLogger("s5", LOG_DIR)
    log.section("CAD Planning Agent")

    solved_doc = load(in_path)

    if stl_path is None:
        stl_path = str(Path(STL_DIR) / "ring.stl")

    system, user_msg = build_prompts(solved_doc, stl_path)
    messages = [{"role": "user", "content": user_msg}]

    log.info(f"model={model}  host={host}")
    log.info(f"ring_style={solved_doc['ring_style']}")

    # ── First LLM call ────────────────────────────────────────────────────────
    raw = _ollama_chat(model, system, messages, host, timeout, log)
    messages.append({"role": "assistant", "content": raw})
    log.info(f"LLM response length: {len(raw)} chars")

    plan = _extract_json_array(raw, log)
    log.info(f"Plan has {len(plan)} steps")

    warnings = validate_plan(plan)
    if warnings:
        for w in warnings:
            log.warn(w)
        # One self-repair attempt
        raw2 = _repair(model, system, messages, warnings, host, timeout, log)
        try:
            plan2 = _extract_json_array(raw2, log)
            warnings2 = validate_plan(plan2)
            if len(warnings2) <= len(warnings):
                plan = plan2
                warnings = warnings2
                log.ok("Repair improved the plan.")
            else:
                log.warn("Repair did not improve plan — keeping original.")
        except ValueError as e:
            log.warn(f"Repair parse failed ({e}) — keeping original plan.")

    for w in warnings:
        log.warn(f"(residual) {w}")

    # ── Summarise ──────────────────────────────────────────────────────────────
    log.section("Plan Summary")
    for i, step in enumerate(plan):
        log.info(f"  {i+1:2d}. {step.get('tool','?'):22s}  {step.get('comment','')[:60]}")

    result = {
        "ring_style":     solved_doc["ring_style"],
        "assembly_order": solved_doc["assembly_order"],
        "stl_path":       stl_path,
        "model":          model,
        "plan":           plan,
        "plan_warnings":  warnings,
        "solved_3d":      solved_doc["solved_3d"],
        "metadata": {
            **solved_doc.get("metadata", {}),
            "stage": "s5_planner",
        },
    }
    save(result, out_path)
    log.ok(f"written → {out_path}")
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Stage 5 — CAD Planning Agent")
    ap.add_argument("--in",      dest="input",   default=f"{JSON_DIR}/s4_solved.json")
    ap.add_argument("--out",     dest="output",  default=f"{JSON_DIR}/s5_plan.json")
    ap.add_argument("--model",   default=OLLAMA_MODEL,
                    help="Ollama model name, e.g. gemma2, llama3.1, mistral")
    ap.add_argument("--stl",     dest="stl_path", default=None)
    ap.add_argument("--host",    default=OLLAMA_HOST)
    ap.add_argument("--timeout", type=int, default=OLLAMA_TIMEOUT)
    a = ap.parse_args()
    log = StageLogger("s5", LOG_DIR)
    run(a.input, a.output, a.model, a.stl_path, a.host, a.timeout, log)