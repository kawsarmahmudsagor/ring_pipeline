# utils/logger.py
"""Structured logger that writes stage-prefixed lines to stdout and a log file."""

import sys
import datetime
from pathlib import Path


class StageLogger:
    def __init__(self, stage: str, log_dir: str = "output/logs"):
        self.stage = stage
        log_dir = Path(log_dir)
        log_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        self._fh = open(log_dir / f"{stage}_{ts}.log", "w", encoding="utf-8")

    def _write(self, level: str, msg: str):
        line = f"[{self.stage}][{level}] {msg}"
        print(line, flush=True)
        self._fh.write(line + "\n")
        self._fh.flush()

    def info(self, msg):  self._write("INFO ", msg)
    def warn(self, msg):  self._write("WARN ", msg)
    def error(self, msg): self._write("ERROR", msg)
    def ok(self, msg):    self._write("OK   ", msg)

    def section(self, title: str):
        bar = "─" * (60 - len(title) - 3)
        self._write("─────", f" {title} {bar}")

    def close(self):
        self._fh.close()