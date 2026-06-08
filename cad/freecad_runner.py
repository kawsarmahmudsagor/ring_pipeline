# cad/freecad_runner.py
# ─────────────────────────────────────────────────────────────────────────────
# Renders the FreeCAD script template, writes it to a temp file, and runs it
# via FreeCADCmd (headless).
#
# Why FreeCADCmd?
#   - No GUI needed — works in CI, servers, Docker.
#   - Stable, ships with every FreeCAD installation.
#   - The generated script uses only the Part module, which is always present.
#
# Swap-out point:
#   If you prefer cadquery, replace _run_freecadcmd() with a cadquery backend
#   that reads the same plan dict and calls the equivalent cq operations.
#   The plan format (list of {"tool", "params", "comment"} dicts) is
#   backend-agnostic by design.
# ─────────────────────────────────────────────────────────────────────────────

import os
import subprocess
import sys
import tempfile
from pathlib import Path

# Allow import from project root
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cad.freecad_script import build_script
from utils.logger import StageLogger
from config import FREECADCMD, LOG_DIR


# ── Script rendering ──────────────────────────────────────────────────────────

def render_script(plan: list, stl_path: str) -> str:
    """
    Build the complete FreeCAD Python script source for the given plan.
    Returns the Python source that FreeCADCmd will execute.
    """
    return build_script(plan, stl_path)


# ── FreeCADCmd execution ──────────────────────────────────────────────────────

def _run_freecadcmd(script_path: str, freecadcmd: str,
                    timeout: int, log: StageLogger) -> tuple[int, str]:
    """
    Run FreeCADCmd <script_path> and capture output.
    Returns (returncode, combined_stdout_stderr).
    """
    cmd = [freecadcmd, script_path]
    log.info(f"running: {' '.join(cmd)}")

    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            text=True,
        )
    except FileNotFoundError:
        raise RuntimeError(
            f"FreeCADCmd not found at '{freecadcmd}'.\n"
            "Install FreeCAD and make sure FreeCADCmd is on PATH, or set\n"
            "FREECADCMD in config.py to the full path, e.g.:\n"
            "  /usr/lib/freecad/bin/FreeCADCmd          (Linux)\n"
            "  /Applications/FreeCAD.app/Contents/MacOS/FreeCADCmd  (macOS)\n"
            "  C:\\Program Files\\FreeCAD\\bin\\FreeCADCmd.exe          (Windows)"
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(
            f"FreeCADCmd timed out after {timeout}s — "
            "model may be too complex or FreeCAD hung."
        )

    return proc.returncode, proc.stdout


# ── Public API ────────────────────────────────────────────────────────────────

def execute_plan(plan: list, stl_path: str,
                 freecadcmd: str = FREECADCMD,
                 timeout: int = 300,
                 keep_script: bool = False,
                 log: StageLogger = None) -> str:
    """
    Render the plan to a FreeCAD Python script, execute it, and return the
    path of the produced STL.

    Parameters
    ----------
    plan        : list of tool-call dicts from Stage 5.
    stl_path    : desired output STL path.
    freecadcmd  : name or path of the FreeCADCmd executable.
    timeout     : subprocess timeout in seconds.
    keep_script : if True, the generated script is not deleted (useful for debugging).
    log         : StageLogger instance.

    Returns
    -------
    stl_path if successful.

    Raises
    ------
    RuntimeError on FreeCAD execution failure.
    """
    log = log or StageLogger("freecad_runner", LOG_DIR)

    # Ensure output directory exists
    Path(stl_path).parent.mkdir(parents=True, exist_ok=True)

    # Render script
    script_src = render_script(plan, stl_path)

    # Write to temp file (in same dir as STL for easy debugging)
    script_dir = Path(stl_path).parent
    fd, script_path = tempfile.mkstemp(
        suffix=".py", prefix="ring_freecad_", dir=script_dir
    )
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(script_src)

    log.info(f"script written → {script_path}")
    if keep_script:
        log.info("(keep_script=True — script will not be deleted)")

    try:
        returncode, output = _run_freecadcmd(script_path, freecadcmd, timeout, log)
    finally:
        if not keep_script:
            try:
                os.unlink(script_path)
            except OSError:
                pass

    # Echo all FreeCAD output through the logger
    for line in output.splitlines():
        if "ERROR" in line or "error" in line.lower():
            log.error(f"  {line}")
        elif "WARN" in line:
            log.warn(f"  {line}")
        else:
            log.info(f"  {line}")

    if returncode != 0:
        raise RuntimeError(
            f"FreeCADCmd exited with code {returncode}.\n"
            f"Last 20 lines of output:\n"
            + "\n".join(output.splitlines()[-20:])
        )

    if not Path(stl_path).exists():
        raise RuntimeError(
            f"FreeCADCmd returned 0 but STL was not created at {stl_path}.\n"
            "Check the script output above for clues."
        )

    stl_size = Path(stl_path).stat().st_size
    log.ok(f"STL written → {stl_path}  ({stl_size:,} bytes)")
    return stl_path
