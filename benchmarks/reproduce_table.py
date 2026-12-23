#!/usr/bin/env python3
"""Reproduce Table 1: run every experiment with both algorithms and write the results to a CSV file."""

import argparse
import csv
import json
import math
import os
import subprocess
import sys
import time

BENCHMARKS = os.path.dirname(os.path.abspath(__file__))  # the case studies, one folder each
ROOT = os.path.dirname(BENCHMARKS)                       # RARE.py and library.py

SYS = ["--sys", "sys.hoa", "--assumption", "assumption.hoa"]
EXPERIMENTS = [
    ("Therac-25", "Safety", "therac25", SYS + ["--spec", "p_safe.hoa"]),
    ("Therac-25", "Liveness E-beam", "therac25", SYS + ["--spec", "p_live_e.hoa"]),
    ("Therac-25", "Liveness X-beam", "therac25", SYS + ["--spec", "p_live_x.hoa"]),
    ("Therac-25", "Safety & Liveness", "therac25", SYS + ["--spec", "p_all.hoa"]),
    ("Therac-25", "Naive Fix", "therac25",
     ["--sys", "sys_naive_fix.hoa", "--assumption", "assumption_naive_fix.hoa", "--spec", "p_all.hoa"]),
    ("Therac-25", "Robust Fix", "therac25",
     ["--sys", "sys_robust_fix.hoa", "--assumption", "assumption_robust_fix.hoa", "--spec", "p_all.hoa"]),
    ("Voting", "Safety", "voting", SYS + ["--spec", "p_cfm.hoa"]),
    ("Voting", "Liveness", "voting", SYS + ["--ltl", "G(pass -> (!v.exit U cfm))"]),
    ("Voting", "Liveness Exit", "voting", SYS + ["--ltl", "G(v.enter -> F(v.exit))"]),
    ("Voting", "Safety & Liveness", "voting",
     SYS + ["--ltl", "G(pass -> (!v.exit W cfm)) & G(pass -> (!v.exit U cfm)) & G(v.enter -> F(v.exit))"]),
    ("Oyster", "Safety", "oyster",
     SYS + ["--bound", "bound.hoa", "--ltl", "G(!clashCharge.0 & !clashCharge.1)"]),
    ("Oyster", "Liveness", "oyster",
     SYS + ["--bound", "bound.hoa", "--ltl", "G(enter.0 -> F(leave.0)) & G(enter.1 -> F(leave.1))"]),
    ("Oyster", "Safety & Liveness", "oyster",
     SYS + ["--bound", "bound.hoa", "--ltl",
            "G(!clashCharge.0 & !clashCharge.1) & G(enter.0 -> F(leave.0)) & G(enter.1 -> F(leave.1))"]),
    ("PCA Pump", "Safety", "pump", SYS + ["--spec", "p_safe.hoa"]),
    ("PCA Pump", "Liveness", "pump", SYS + ["--ltl", "G(lock_unit -> F(start_dispense))"]),
    ("PCA Pump", "Safety & Liveness", "pump", SYS + ["--spec", "p_all.hoa"]),
]


def worker(argv):
    """Run one experiment; print |Q|, |R|, and N, and then |Δ| and the number of robustness checks."""
    sys.path.insert(0, ROOT)
    import library as lib
    import RARE

    args = RARE.build_parser().parse_args(argv)
    Sys = RARE.load_system(args.sys, args.exclusive_ap)
    Spec = RARE.load_spec(args.spec, args.ltl)
    edges = lib.set_system(Sys)
    env, env_min, env_max = RARE.parse_bounds(Sys, edges, args)
    hi = lib.env_to_levels(env_max) if env_max is not None else [3] * len(edges)
    lo = lib.env_to_levels(env_min) if env_min is not None else [0] * len(edges)
    n = math.prod(h - min(l, h) + 1 for l, h in zip(lo, hi))
    print(json.dumps({"Q": Sys.num_states(), "R": len(edges), "N": n}), flush=True)

    checks = [0]
    check = lib.checkRobustness

    def counted(*a):
        checks[0] += 1
        return check(*a)

    lib.checkRobustness = counted
    search = lib.computeRobustness_dualize if args.method == "dualize" else lib.computeRobustness
    stdout, sys.stdout = sys.stdout, open(os.devnull, "w")  # hide the progress output
    delta = search(Sys, Spec, env_max, env_min)
    sys.stdout = stdout
    print(json.dumps({"delta": len(delta), "checks": checks[0]}), flush=True)


def run(directory, argv, method, timeout):
    """Run one experiment in a separate process; the time is None on a timeout."""
    cmd = [sys.executable, os.path.abspath(__file__), "--worker", *argv, "--method", method]
    start = time.perf_counter()
    try:
        proc = subprocess.run(cmd, cwd=os.path.join(BENCHMARKS, directory),
                              capture_output=True, text=True, timeout=timeout)
        if proc.returncode != 0:
            sys.exit(proc.stderr)
        out, elapsed = proc.stdout, time.perf_counter() - start
    except subprocess.TimeoutExpired as e:
        out, elapsed = (e.stdout or b"").decode(), None
    result = {}
    for line in out.splitlines():
        if line.startswith("{"):
            result.update(json.loads(line))
    return result, elapsed


def main():
    if sys.argv[1:2] == ["--worker"]:
        worker(sys.argv[2:])
        return
    parser = argparse.ArgumentParser(description="Reproduce Table 1 as a CSV file.")
    parser.add_argument("--timeout", type=float, default=1200,
                        help="timeout per run in seconds (default: 1200, as in the paper)")
    parser.add_argument("--output", default=os.path.join(BENCHMARKS, "table.csv"),
                        help="CSV file (default: table.csv in the folder of this script)")
    args = parser.parse_args()

    with open(args.output, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["Case Study", "Experiment", "|Q|", "|R|", "N", "|Delta|",
                         "Top-Down Time (s)", "Top-Down Checks", "Dualize Time (s)", "Dualize Checks"])
        for case, experiment, directory, argv in EXPERIMENTS:
            stats, cells = {}, []
            for method in ("top-down", "dualize"):
                result, elapsed = run(directory, argv, method, args.timeout)
                stats.update(result)
                cells += ["TO", "--"] if elapsed is None else [f"{elapsed:.2f}", result["checks"]]
                print(f"{case} / {experiment} / {method}: {cells[-2]}", file=sys.stderr, flush=True)
            n = stats["N"]
            writer.writerow([case, experiment, stats["Q"], stats["R"], f"{n:.1e}" if n >= 10**5 else n,
                             stats.get("delta", "--"), *cells])
            f.flush()


if __name__ == "__main__":
    main()
