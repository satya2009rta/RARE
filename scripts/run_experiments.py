#!/usr/bin/env python3
"""Run case-study robustness experiments (dualize + top-down) and write results.

Each active case-study .sh (excluding compose.sh) is run twice: once with
--dualize and once without (top-down). Child stdout/stderr go to log files only;
the runner prints the command being executed as a progress tracker, then
writes results.csv, a LaTeX results.txt, and an ASCII table to stdout.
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
from typing import Dict, List, Optional, Sequence, Tuple

_SCRIPTS = Path(__file__).resolve().parent
_ROOT = _SCRIPTS.parent
_VIZ = _SCRIPTS / "viz.py"
_EXAMPLES = _ROOT / "examples"

_DELTA_RE = re.compile(r"Number of maximal relaxations:\s*(\d+)")
_STATES_RE = re.compile(r"^States:\s*(\d+)\s*$", re.MULTILINE)

# (case, property, viz.py args without --dualize/--dot)
_BASE: List[Tuple[str, str, List[str]]] = [
    ("pump", "safety", ["--sys", "sys.hoa", "--assumption", "assumption.hoa", "--spec", "p_safe.hoa"]),
    (
        "pump",
        "liveness",
        [
            "--sys",
            "sys.hoa",
            "--assumption",
            "assumption.hoa",
            "--ltl",
            "G(lock_unit -> F(start_dispense))",
        ],
    ),
    ("pump", "all", ["--sys", "sys.hoa", "--assumption", "assumption.hoa", "--spec", "p_all.hoa"]),
    ("therac25", "safety", ["--sys", "sys.hoa", "--assumption", "assumption.hoa", "--spec", "p_safe.hoa"]),
    ("therac25", "live_e", ["--sys", "sys.hoa", "--assumption", "assumption.hoa", "--spec", "p_live_e.hoa"]),
    ("therac25", "live_x", ["--sys", "sys.hoa", "--assumption", "assumption.hoa", "--spec", "p_live_x.hoa"]),
    ("therac25", "all", ["--sys", "sys.hoa", "--assumption", "assumption.hoa", "--spec", "p_all.hoa"]),
    (
        "therac25",
        "naive_fix",
        ["--sys", "sys_naive_fix.hoa", "--assumption", "assumption_naive_fix.hoa", "--spec", "p_all.hoa"],
    ),
    (
        "therac25",
        "robust_fix",
        ["--sys", "sys_robust_fix.hoa", "--assumption", "assumption_robust_fix.hoa", "--spec", "p_all.hoa"],
    ),
    (
        "oyster",
        "safety",
        [
            "--sys",
            "sys.hoa",
            "--assumption",
            "assumption.hoa",
            "--ltl",
            "G(!clashCharge.0 & !clashCharge.1)",
            "--bound",
            "bound.hoa",
        ],
    ),
    (
        "oyster",
        "liveness",
        [
            "--sys",
            "sys.hoa",
            "--assumption",
            "assumption.hoa",
            "--ltl",
            "G(enter.0 -> F(leave.0)) & G(enter.1 -> F(leave.1))",
            "--bound",
            "bound.hoa",
        ],
    ),
    (
        "oyster",
        "all",
        [
            "--sys",
            "sys.hoa",
            "--assumption",
            "assumption.hoa",
            "--ltl",
            "G(!clashCharge.0 & !clashCharge.1) & G(enter.0 -> F(leave.0)) & G(enter.1 -> F(leave.1))",
            "--bound",
            "bound.hoa",
        ],
    ),
    ("voting", "safety", ["--sys", "sys.hoa", "--assumption", "assumption.hoa", "--spec", "p_cfm.hoa"]),
    (
        "voting",
        "liveness",
        [
            "--sys",
            "sys.hoa",
            "--assumption",
            "assumption.hoa",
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
            "--assumption",
            "assumption.hoa",
            "--ltl",
            "G(v.enter -> F(v.exit))",
        ],
    ),
    (
        "voting",
        "all",
        [
            "--sys",
            "sys.hoa",
            "--assumption",
            "assumption.hoa",
            "--ltl",
            "G(pass -> (!v.exit W cfm)) & G(pass -> (!v.exit U cfm)) & G(v.enter -> F(v.exit))",
        ],
    ),
]

_BASE_BY_KEY: Dict[Tuple[str, str], List[str]] = {
    (case, prop): args for case, prop, args in _BASE
}

# top-down first, then dualize (execution order)
_ALGORITHMS = ("top-down", "dualize")

# Display order and labels for the paper-style results table
_CASE_ORDER = ("therac25", "voting", "oyster", "pump")
_CASE_DISPLAY = {
    "therac25": "Therac-25",
    "voting": "Voting",
    "oyster": "Oyster",
    "pump": "PCA Pump",
}
_EXPERIMENT_DISPLAY = {
    "safety": "Safety",
    "live_e": "Liveness E-beam",
    "live_x": "Liveness X-beam",
    "all": "Safety & Liveness",
    "naive_fix": "Naive Fix",
    "robust_fix": "Robust Fix",
    "liveness": "Liveness",
    "weak_liveness": "Liveness Exit",
}

_CSV_FIELDS = [
    "Case Study",
    "Experiment",
    "|Q|",
    "|Δ|",
    "Top-Down (s)",
    "Dualize (s)",
]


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


@dataclass
class TableRow:
    case: str
    property: str
    case_display: str
    experiment_display: str
    q: str
    delta: str
    bfs_s: str
    dualize_s: str


def expand_runs() -> List[RunSpec]:
    """All top-down runs first (case-study order), then all dualize runs."""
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


def parse_num_states(path: Path) -> Optional[int]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    match = _STATES_RE.search(text)
    return int(match.group(1)) if match else None


def case_display_name(case: str) -> str:
    return _CASE_DISPLAY.get(case, case)


def experiment_display_name(prop: str) -> str:
    return _EXPERIMENT_DISPLAY.get(prop, prop)


def experiments_in_table_order() -> List[Tuple[str, str]]:
    by_case: Dict[str, List[str]] = {c: [] for c in _CASE_ORDER}
    extra: List[Tuple[str, str]] = []
    for case, prop, _args in _BASE:
        if case in by_case:
            by_case[case].append(prop)
        else:
            extra.append((case, prop))
    ordered = [(case, prop) for case in _CASE_ORDER for prop in by_case[case]]
    ordered.extend(extra)
    return ordered


def time_cell(result: Optional[RunResult]) -> str:
    if result is None:
        return "--"
    if result.status == "timeout":
        return "TO"
    if result.status != "ok":
        return "ERR"
    return f"{result.wall_time_s:.2f}"


def delta_cell(bfs: Optional[RunResult], dualize: Optional[RunResult]) -> str:
    for result in (dualize, bfs):
        if result is not None and result.delta_count is not None:
            return str(result.delta_count)
    return "--"


def sys_hoa_paths(case: str, args: Sequence[str]) -> List[Path]:
    """HOA files passed to --sys, resolved under examples/<case>/."""
    paths: List[Path] = []
    i = 0
    while i < len(args):
        if args[i] == "--sys":
            i += 1
            while i < len(args) and not args[i].startswith("--"):
                paths.append(_EXAMPLES / case / args[i])
                i += 1
            continue
        i += 1
    return paths


def q_cell(case: str, prop: str) -> str:
    """|Q| for this experiment: state count of --sys (product if several files)."""
    args = _BASE_BY_KEY.get((case, prop))
    if not args:
        return ""
    paths = sys_hoa_paths(case, args)
    if not paths:
        return ""
    total = 1
    for path in paths:
        n = parse_num_states(path)
        if n is None:
            return ""
        total *= n
    return str(total)


def build_table_rows(results: Sequence[RunResult]) -> List[TableRow]:
    by_key: Dict[Tuple[str, str], Dict[str, RunResult]] = {}
    for result in results:
        by_key.setdefault((result.case, result.property), {})[result.algorithm] = result

    rows: List[TableRow] = []
    for case, prop in experiments_in_table_order():
        pair = by_key.get((case, prop))
        if not pair:
            continue
        bfs = pair.get("top-down")
        dualize = pair.get("dualize")
        rows.append(
            TableRow(
                case=case,
                property=prop,
                case_display=case_display_name(case),
                experiment_display=experiment_display_name(prop),
                q=q_cell(case, prop),
                delta=delta_cell(bfs, dualize),
                bfs_s=time_cell(bfs),
                dualize_s=time_cell(dualize),
            )
        )
    return rows


def latex_escape(text: str) -> str:
    return (
        text.replace("\\", "\\textbackslash{}")
        .replace("&", "\\&")
        .replace("%", "\\%")
        .replace("#", "\\#")
        .replace("_", "\\_")
        .replace("{", "\\{")
        .replace("}", "\\}")
    )


def timeout_caption(timeout_s: float) -> str:
    minutes = timeout_s / 60.0
    if timeout_s >= 60 and abs(minutes - round(minutes)) < 1e-9:
        n = int(round(minutes))
        unit = "minute" if n == 1 else "minutes"
        return f"TO stands for a timeout of {n} {unit}."
    if abs(timeout_s - round(timeout_s)) < 1e-9:
        n = int(round(timeout_s))
        unit = "second" if n == 1 else "seconds"
        return f"TO stands for a timeout of {n} {unit}."
    return f"TO stands for a timeout of {timeout_s:g} seconds."


def grouped_rows(rows: Sequence[TableRow]) -> List[List[TableRow]]:
    groups: List[List[TableRow]] = []
    for row in rows:
        if not groups or groups[-1][0].case != row.case:
            groups.append([row])
        else:
            groups[-1].append(row)
    return groups


def format_latex(rows: Sequence[TableRow], timeout_s: float) -> str:
    lines = [
        r"\begin{table}[t]",
        r"    \centering",
        r"    \setlength{\tabcolsep}{10pt}",
        r"    \begin{threeparttable}",
        r"        \caption{Empirical evaluation of \toolname{} on our case studies.",
        f"            {timeout_caption(timeout_s)}" + "}",
        r"        \label{tab:results}",
        r"        \begin{tabular}{llrrrr}",
        r"            \toprule",
        r"            Case Study & Experiment & $|Q|$ & $|\Delta|$ & Top-Down (s) & Dualize (s) \\",
        r"            \midrule",
    ]
    groups = grouped_rows(rows)
    for g_i, group in enumerate(groups):
        n = len(group)
        for i, row in enumerate(group):
            exp = latex_escape(row.experiment_display)
            if i == 0:
                case_cell = f"\\multirow{{{n}}}{{*}}{{{latex_escape(row.case_display)}}}"
                prefix = f"            {case_cell}\n              & "
            else:
                prefix = "              & "
            lines.append(
                f"{prefix}{exp} & {row.q} & {row.delta} & {row.bfs_s} & {row.dualize_s} \\\\"
            )
        if g_i != len(groups) - 1:
            lines.append(r"            \midrule")
    lines.extend(
        [
            r"            \bottomrule",
            r"        \end{tabular}",
            r"    \end{threeparttable}",
            r"\end{table}",
            "",
        ]
    )
    return "\n".join(lines)


def format_ascii(rows: Sequence[TableRow]) -> str:
    headers = list(_CSV_FIELDS)
    display_rows: List[List[str]] = []
    for group in grouped_rows(rows):
        for i, row in enumerate(group):
            display_rows.append(
                [
                    row.case_display if i == 0 else "",
                    row.experiment_display,
                    row.q,
                    row.delta,
                    row.bfs_s,
                    row.dualize_s,
                ]
            )
    widths = [len(h) for h in headers]
    for cells in display_rows:
        for i, cell in enumerate(cells):
            widths[i] = max(widths[i], len(cell))

    right_align = {2, 3, 4, 5}

    def fmt(cells: Sequence[str]) -> str:
        parts = []
        for i, cell in enumerate(cells):
            parts.append(cell.rjust(widths[i]) if i in right_align else cell.ljust(widths[i]))
        return "  ".join(parts)

    rule = fmt(["-" * w for w in widths])
    out = ["", fmt(headers), rule]
    start = 0
    for group in grouped_rows(rows):
        end = start + len(group)
        for cells in display_rows[start:end]:
            out.append(fmt(cells))
        start = end
        if start < len(display_rows):
            out.append(rule)
    return "\n".join(out)


def write_csv(path: Path, rows: Sequence[TableRow]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=_CSV_FIELDS)
        writer.writeheader()
        for group in grouped_rows(rows):
            for i, row in enumerate(group):
                writer.writerow(
                    {
                        "Case Study": row.case_display if i == 0 else "",
                        "Experiment": row.experiment_display,
                        "|Q|": row.q,
                        "|Δ|": row.delta,
                        "Top-Down (s)": row.bfs_s,
                        "Dualize (s)": row.dualize_s,
                    }
                )


def write_latex(path: Path, rows: Sequence[TableRow], timeout_s: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(format_latex(rows, timeout_s), encoding="utf-8")


def print_table(rows: Sequence[TableRow]) -> None:
    print(format_ascii(rows))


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
        description=(
            "Run case-study robustness experiments and write results.csv, "
            "a LaTeX results.txt, and an ASCII table"
        )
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
        help="output directory for results.csv, results.txt, and logs/ "
        "(default: <repo>/benchmark_out)",
    )
    p.add_argument(
        "--only",
        action="append",
        default=[],
        metavar="case/property/algorithm",
        help="run only this experiment (may be repeated)",
    )
    return p.parse_args(argv)


def _relpath(path: Path) -> str:
    try:
        return str(path.relative_to(Path.cwd()))
    except ValueError:
        return str(path)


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
    latex_path = out_dir / "results.txt"

    runs = filter_runs(expand_runs(), args.only)
    results: List[RunResult] = []
    total = len(runs)

    for i, spec in enumerate(runs, start=1):
        cmd = build_cmd(spec)
        print(f"[{i}/{total}] {spec.key}")
        print(f"  {format_cmd(cmd)}", flush=True)
        log_path = log_dir / spec.log_name
        result = run_one(spec, timeout=args.timeout, log_path=log_path)
        result.log_path = _relpath(log_path)
        results.append(result)

    rows = build_table_rows(results)
    write_csv(csv_path, rows)
    write_latex(latex_path, rows, args.timeout)
    print(f"\nWrote {_relpath(csv_path)}")
    print(f"Wrote {_relpath(latex_path)}")
    print_table(rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
