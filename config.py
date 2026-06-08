# config.py
# ─────────────────────────────────────────────────────────────────────────────
# All tuneable constants for the ring pipeline.
# Override any value on the CLI; this file is the source of defaults.
# ─────────────────────────────────────────────────────────────────────────────

# ── Physical priors ───────────────────────────────────────────────────────────
INNER_R_MM    = 8.5      # ring bore radius (mm) — US size ~7.5
STONE_R_MM    = 3.045    # centre-stone equivalent radius (mm)
PRONG_R_MM    = 0.487    # prong wire radius (mm)
BAND_MIN_THICKNESS_MM = 0.6   # minimum allowed band radial thickness

# ── Ollama / LLM ─────────────────────────────────────────────────────────────
OLLAMA_HOST   = "http://localhost:11434"
OLLAMA_MODEL  = "gemma4:31b-cloud"          # default; override with --model
OLLAMA_TIMEOUT = 240              # seconds

# ── Constraint solver tolerances ─────────────────────────────────────────────
PRONG_MIN_HEIGHT_FACTOR = 1.05    # prong_height >= stone_height * this
HALO_MIN_MARGIN_MM      = 0.8     # halo outer radius > stone radius + this
GALLERY_MAX_HEIGHT_FACTOR = 0.85  # gallery_height < head_height * this
SHOULDER_MIN_WIDTH_FACTOR = 1.05  # shoulder_width >= band_top_width * this

# ── FreeCAD ───────────────────────────────────────────────────────────────────
FREECADCMD = r"C:/Program Files/FreeCAD 1.1/bin/freecadcmd.exe"         # name/path of FreeCADCmd executable
                                  # change to full path if not on PATH:
                                  # e.g. "/usr/lib/freecad/bin/FreeCADCmd"

# ── Output paths ─────────────────────────────────────────────────────────────
OUTPUT_DIR      = "output"
JSON_DIR        = "output/json"
STL_DIR         = "output/stl"
LOG_DIR         = "output/logs"

# ── Pipeline stage keys (used by --stop-after) ────────────────────────────────
STAGES = ["s1", "s2", "s3", "s4", "s4b", "s5", "s6"]

# ── Confidence thresholds ─────────────────────────────────────────────────────
# Components with confidence below this are treated as inferred, not measured.
CONFIDENCE_MEASURED_THRESHOLD = 0.6