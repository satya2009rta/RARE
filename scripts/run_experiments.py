#!/usr/bin/env python3
"""Run case-study robustness experiments (dualize + bfs) and write a results CSV.

Each active case-study .sh (excluding compose.sh) is run twice: once with
--dualize and once without (bfs). Child stdout/stderr go to log files only;
the runner prints the command being executed as a progress tracker.
"""

from __future__ import annotations

import argparse
import csv
import os
import re
import shlex
import signal
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

_SCRIPTS = Path(__file__).resolve().parent
_ROOT = _SCRIPTS.parent
_VIZ = _SCRIPTS / "viz.py"
_EXAMPLES = _ROOT / "examples"

_DELTA_RE = re.compile(r"Total robust assumptions found:\s*(\d+)")

# (case, property, viz.py args without --dualize/--dot)
_BASE: List[Tuple[str, str, List[str]]] = [
    ("pump", "safety", ["--sys", "sys.hoa", "--env", "env.hoa", "--spec", "p_safe.hoa"]),
    (
        "pump",
        "liveness",
        [
            "--sys",
            "sys.hoa",
            "--env",
            "env.hoa",
            "--ltl",
            "G(lock_unit -> F(start_dispense))",
        ],
    ),
    ("therac25", "safety", ["--sys", "sys.hoa", "--env", "env.hoa", "--spec", "p_safe.hoa"]),
    ("therac25", "live_e", ["--sys", "sys.hoa", "--env", "env.hoa", "--spec", "p_live_e.hoa"]),
    ("therac25", "live_x", ["--sys", "sys.hoa", "--env", "env.hoa", "--spec", "p_live_x.hoa"]),
    (
        "oyster",
        "safety",
        [
            "--sys",
            "sys.hoa",
            "--env",
            "env.hoa",
            "--ltl",
            "G(!clashCharge.0 & !clashCharge.1)",
            "--env-min",
            "env_min.hoa",
        ],
    ),
    (
        "oyster",
        "liveness",
        [
            "--sys",
            "sys.hoa",
            "--env",
            "env.hoa",
            "--ltl",
            "G(enter.0 -> F(leave.0)) & G(enter.1 -> F(leave.1))",
            "--env-min",
            "env_min.hoa",
        ],
    ),
    ("voting", "safety", ["--sys", "sys.hoa", "--env", "env.hoa", "--spec", "p_cfm.hoa"]),
    (
        "voting",
        "liveness",
        [
            "--sys",
            "sys.hoa",
            "--env",
            "env.hoa",
            "--ltl",
            "G(pass -> (!v.exit U cfm))",
        ],
    ),
    (
        "voting",
        "weak_liveness",
        [
            "--sys",
            "sys.hoa",
            "--env",
            "env.hoa",
            "--ltl",
            "G(v.enter -> F(v.exit))",
        ],
    ),
]

# bfs first, then dualize (execution order and results table)
_ALGORITHMS = ("bfs", "dualize")


@dataclass
class RunSpec:
    case: str
    property: str
    algorithm: str
    args: List[str]

    @property
    def key(self) -> str:
        return f"{self.case}/{self.property}/{self.algorithm}"

    @property
    def log_name(self) -> str:
        return f"{self.case}__{self.property}__{self.algorithm}.log"


@dataclass
class RunResult:
    case: str
    property: str
    algorithm: str
    status: str
    exit_code: Optional[int]
    wall_time_s: float
    timeout_s: float
    delta_count: Optional[int]
    log_path: str


def expand_runs() -> List[RunSpec]:
    """All bfs runs first (case-study order), then all dualize runs."""
    runs: List[RunSpec] = []
    for algo in _ALGORITHMS:
        for case, prop, base_args in _BASE:
            args = list(base_args)
            if algo == "dualize":
                args.append("--dualize")
            runs.append(RunSpec(case=case, property=prop, algorithm=algo, args=args))
    return runs

def build_cmd(spec: RunSpec) -> List[str]:
    return [sys.executable, str(_VIZ), *spec.args]


def format_cmd(cmd: Sequence[str]) -> str:
    return " ".join(shlex.quote(c) for c in cmd)


def parse_delta_count(text: str) -> Optional[int]:
    matches = _DELTA_RE.findall(text)
    if not matches:
        return None
    return int(matches[-1])


def run_one(
    spec: RunSpec,
    *,
    timeout: float,
    log_path: Path,
) -> RunResult:
    cmd = build_cmd(spec)
    cwd = _EXAMPLES / spec.case
    log_path.parent.mkdir(parents=True, exist_ok=True)

    start = time.perf_counter()
    status = "error"
    exit_code: Optional[int] = None
    delta_count: Optional[int] = None

    with open(log_path, "w", encoding="utf-8") as logf:
        logf.write(f"# cwd: {cwd}\n")
        logf.write(f"# cmd: {format_cmd(cmd)}\n")
        logf.write(f"# timeout: {timeout}\n")
        logf.flush()

        try:
            proc = subprocess.Popen(
                cmd,
                cwd=str(cwd),
                stdout=logf,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        except OSError as exc:
            logf.write(f"\nerror: failed to spawn process: {exc}\n")
            wall = time.perf_counter() - start
            return RunResult(
                case=spec.case,
                property=spec.property,
                algorithm=spec.algorithm,
                status="error",
                exit_code=None,
                wall_time_s=wall,
                timeout_s=timeout,
                delta_count=None,
                log_path=str(log_path),
            )

        timed_out = False
        try:
            exit_code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            exit_code = None

        wall = time.perf_counter() - start

        if timed_out:
            logf.write("\n# runner: timed out; sent SIGKILL to process group\n")
            status = "timeout"
        elif exit_code == 0:
            status = "ok"
        else:
            status = "error"

    if status == "ok":
        try:
            text = log_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        delta_count = parse_delta_count(text)

    return RunResult(
        case=spec.case,
        property=spec.property,
        algorithm=spec.algorithm,
        status=status,
        exit_code=exit_code,
        wall_time_s=wall,
        timeout_s=timeout,
        delta_count=delta_count,
        log_path=str(log_path),
    )


def write_csv(path: Path, results: Sequence[RunResult]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "case",
        "property",
        "algorithm",
        "status",
        "exit_code",
        "wall_time_s",
        "timeout_s",
        "delta_count",
        "log_path",
    ]
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in results:
            writer.writerow(
                {
                    "case": r.case,
                    "property": r.property,
                    "algorithm": r.algorithm,
                    "status": r.status,
                    "exit_code": "" if r.exit_code is None else r.exit_code,
                    "wall_time_s": f"{r.wall_time_s:.2f}",
                    "timeout_s": f"{r.timeout_s:.2f}",
                    "delta_count": "" if r.delta_count is None else r.delta_count,
                    "log_path": r.log_path,
                }
            )


def print_table(results: Sequence[RunResult]) -> None:
    headers = [
        "case",
        "property",
        "algorithm",
        "status",
        "exit_code",
        "wall_time_s",
        "timeout_s",
        "delta_count",
        "log_path",
    ]
    rows = [
        [
            r.case,
            r.property,
            r.algorithm,
            r.status,
            "" if r.exit_code is None else str(r.exit_code),
            f"{r.wall_time_s:.2f}",
            f"{r.timeout_s:.2f}",
            "" if r.delta_count is None else str(r.delta_count),
            r.log_path,
        ]
        for r in results
    ]
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))

    def fmt(row: Sequence[str]) -> str:
        return "  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row))

    print()
    print(fmt(headers))
    print(fmt(["-" * w for w in widths]))
    for row in rows:
        print(fmt(row))


def filter_runs(runs: Sequence[RunSpec], only: Sequence[str]) -> List[RunSpec]:
    if not only:
        return list(runs)
    wanted = set(only)
    selected = [r for r in runs if r.key in wanted]
    missing = wanted - {r.key for r in selected}
    if missing:
        known = ", ".join(r.key for r in runs)
        raise SystemExit(
            f"error: unknown --only value(s): {', '.join(sorted(missing))}\n"
            f"known keys: {known}"
        )
    return selected


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Run case-study robustness experiments and write results.csv"
    )
    p.add_argument(
        "--timeout",
        type=float,
        default=1200.0,
        help="per-run wall-clock timeout in seconds (default: 1200)",
    )
    p.add_argument(
        "--out-dir",
        type=Path,
        default=_ROOT / "benchmark_out",
        help="output directory for results.csv and logs/ (default: <repo>/benchmark_out)",
    )
    p.add_argument(
        "--only",
        action="append",
        default=[],
        metavar="case/property/algorithm",
        help="run only this experiment (may be repeated)",
    )
    return p.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    if args.timeout <= 0:
        print("error: --timeout must be positive", file=sys.stderr)
        return 2
    if not _VIZ.is_file():
        print(f"error: viz.py not found at {_VIZ}", file=sys.stderr)
        return 2

    out_dir = args.out_dir
    if not out_dir.is_absolute():
        out_dir = Path.cwd() / out_dir
    log_dir = out_dir / "logs"
    csv_path = out_dir / "results.csv"

    runs = filter_runs(expand_runs(), args.only)
    results: List[RunResult] = []
    total = len(runs)

    for i, spec in enumerate(runs, start=1):
        cmd = build_cmd(spec)
        print(f"[{i}/{total}] {spec.key}")
        print(f"  {format_cmd(cmd)}", flush=True)
        log_path = log_dir / spec.log_name
        result = run_one(spec, timeout=args.timeout, log_path=log_path)
        # Prefer paths relative to cwd when possible
        try:
            result.log_path = str(log_path.relative_to(Path.cwd()))
        except ValueError:
            result.log_path = str(log_path)
        results.append(result)

    write_csv(csv_path, results)
    try:
        csv_display = str(csv_path.relative_to(Path.cwd()))
    except ValueError:
        csv_display = str(csv_path)
    print(f"\nWrote {csv_display}")
    print_table(results)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
