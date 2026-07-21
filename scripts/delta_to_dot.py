#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Convert computeRobustness Delta text + system HOA into readable DOT files.

Default: full system graph with Delta edges (U / C\\U / D\\C) highlighted by category.
With --delta-only: one DOT per assumption containing only the Delta edges.

Negative labels (!AP) are stripped from all edge labels.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

import spot

# AP name pattern matching hoa_to_lts_dot.sh
_NEG_AP = r"![A-Za-z_][A-Za-z0-9_.]*"

_EDGE_RE = re.compile(
    r"^(\d+)\s*--\[(.*)\]-->\s*(\d+)$"
)
_BUCKET_RE = re.compile(
    r"^(U|C\\U|D\\C):\s*\[(.*)\]\s*$"
)

# Highlight styles for full-system mode (and used as edge attrs in Δ-only mode too).
_STYLES = {
    "U": {"color": "red", "style": "dashed"},
    "C\\U": {"color": "orange", "style": "dotted"},
    "D\\C": {"color": "blue", "penwidth": "2"},
}


@dataclass
class ParsedEdge:
    src: int
    dst: int
    guard: str  # original guard string from Δ text


@dataclass
class Assumption:
    U: List[ParsedEdge] = field(default_factory=list)
    C: List[ParsedEdge] = field(default_factory=list)  # C\U
    D: List[ParsedEdge] = field(default_factory=list)  # D\C

    def all_edges(self) -> List[Tuple[str, ParsedEdge]]:
        out: List[Tuple[str, ParsedEdge]] = []
        for e in self.U:
            out.append(("U", e))
        for e in self.C:
            out.append(("C\\U", e))
        for e in self.D:
            out.append(("D\\C", e))
        return out


def strip_negative_labels(label: str) -> str:
    """Remove negated AP conjuncts; same idea as hoa_to_lts_dot.sh sed pipeline."""
    s = label
    s = re.sub(rf"[ ]*{_NEG_AP} & ", "", s)
    s = re.sub(rf"[ ]*&[ ]*{_NEG_AP}", "", s)
    s = re.sub(_NEG_AP, "", s)
    s = s.strip()
    # Collapse leftover whitespace / empty &
    s = re.sub(r"\s+&\s+", " & ", s)
    s = re.sub(r"^\s*&\s*", "", s)
    s = re.sub(r"\s*&\s*$", "", s)
    s = s.strip()
    return s if s else "1"  # true / empty cube


def _parse_edge_list(body: str) -> List[ParsedEdge]:
    body = body.strip()
    if not body:
        return []
    edges = []
    for part in body.split("; "):
        part = part.strip()
        if not part:
            continue
        m = _EDGE_RE.match(part)
        if not m:
            raise ValueError(f"cannot parse edge: {part!r}")
        edges.append(ParsedEdge(int(m.group(1)), int(m.group(3)), m.group(2)))
    return edges


def parse_delta_text(text: str) -> List[Assumption]:
    """Parse printed 'Robust assumptions Δ:' output into assumption list."""
    lines = text.splitlines()
    # Prefer content after the header if present.
    start = 0
    for i, line in enumerate(lines):
        if line.strip().startswith("Robust assumptions"):
            start = i + 1
            break

    assumptions: List[Assumption] = []
    current: Optional[Assumption] = None

    def flush():
        nonlocal current
        if current is not None:
            assumptions.append(current)
            current = None

    for line in lines[start:]:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("Total robust assumptions"):
            flush()
            break
        if stripped == "---":
            flush()
            continue
        if stripped.startswith("[") and not stripped.startswith("U:"):
            # progress lines like [dualize] ...
            continue

        m = _BUCKET_RE.match(stripped)
        if not m:
            continue
        if current is None:
            current = Assumption()
        bucket, body = m.group(1), m.group(2)
        edges = _parse_edge_list(body)
        if bucket == "U":
            current.U = edges
        elif bucket == "C\\U":
            current.C = edges
        else:
            current.D = edges

    flush()
    return assumptions


def enumerate_edges(aut):
    """Return list of (idx, src, dst, cond_bdd, acc_mark)."""
    edges = []
    idx = 0
    for s in range(aut.num_states()):
        for e in aut.out(s):
            edges.append((idx, s, e.dst, e.cond, e.acc))
            idx += 1
    return edges


def match_transition(src: int, dst: int, guard: str, Sys, edges) -> Set[int]:
    """Edge indices matching src --[guard]--> dst (BDD equality)."""
    target = spot.formula_to_bdd(spot.formula(guard), Sys.get_dict(), Sys)
    return {
        idx
        for (idx, s, d, cond, _acc) in edges
        if s == src and d == dst and cond == target
    }


def positive_label_from_bdd(aut, cond) -> str:
    raw = spot.bdd_format_formula(aut.get_dict(), cond)
    return strip_negative_labels(raw)


def state_acc_label(aut, state: int) -> str:
    """Node label like '0\\n{0,1}' when the automaton has state acceptance."""
    if not aut.prop_state_acc():
        return str(state)
    acc = aut.state_acc_sets(state)
    if acc is None or acc.count() == 0:
        return str(state)
    marks = ",".join(str(i) for i in range(aut.num_sets()) if acc.has(i))
    return f"{state}\\n{{{marks}}}" if marks else str(state)


def _edge_attrs(bucket: Optional[str], label: str) -> str:
    parts = [f'label="{label}"']
    if bucket is not None:
        for k, v in _STYLES[bucket].items():
            parts.append(f'{k}="{v}"')
    return "[" + ", ".join(parts) + "]"


def _dot_header(assumption_idx: int, full_system: bool) -> List[str]:
    mode = "full system" if full_system else "Δ only"
    legend = (
        f"assumption {assumption_idx} ({mode})\\n"
        "U=red dashed; C\\\\U=orange dotted; D\\\\C=blue"
    )
    return [
        'digraph "" {',
        "  rankdir=LR",
        f'  label="{legend}"',
        '  labelloc="t"',
        '  node [shape="box",style="rounded",width="0.5"]',
    ]


def emit_delta_only_dot(
    assumption: Assumption,
    assumption_idx: int,
    Sys,
) -> str:
    lines = _dot_header(assumption_idx, full_system=False)
    states: Set[int] = set()
    for _, e in assumption.all_edges():
        states.add(e.src)
        states.add(e.dst)

    start = Sys.get_init_state_number()
    if start in states:
        lines.append('  I [label="", style=invis, width=0]')
        lines.append(f"  I -> {start}")

    for s in sorted(states):
        lines.append(f'  {s} [label="{state_acc_label(Sys, s)}"]')

    for bucket, e in assumption.all_edges():
        label = strip_negative_labels(e.guard)
        lines.append(f"  {e.src} -> {e.dst} {_edge_attrs(bucket, label)}")

    lines.append("}")
    return "\n".join(lines) + "\n"


def emit_full_system_dot(
    assumption: Assumption,
    assumption_idx: int,
    Sys,
    edges,
) -> str:
    # Map system edge idx -> bucket (U wins over C over D if overlap; shouldn't overlap).
    bucket_of: Dict[int, str] = {}
    for bucket, pe in assumption.all_edges():
        matched = match_transition(pe.src, pe.dst, pe.guard, Sys, edges)
        if not matched:
            raise ValueError(
                f"Δ edge not found in system: "
                f"{pe.src} --[{pe.guard}]--> {pe.dst}"
            )
        for idx in matched:
            bucket_of[idx] = bucket

    lines = _dot_header(assumption_idx, full_system=True)
    start = Sys.get_init_state_number()
    lines.append('  I [label="", style=invis, width=0]')
    lines.append(f"  I -> {start}")

    for s in range(Sys.num_states()):
        lines.append(f'  {s} [label="{state_acc_label(Sys, s)}"]')

    for idx, src, dst, cond, _acc in edges:
        label = positive_label_from_bdd(Sys, cond)
        bucket = bucket_of.get(idx)
        lines.append(f"  {src} -> {dst} {_edge_attrs(bucket, label)}")

    lines.append("}")
    return "\n".join(lines) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Convert computeRobustness Δ text + system HOA into DOT files "
            "(one per robust assumption)."
        )
    )
    parser.add_argument(
        "--sys",
        required=True,
        help="System automaton HOA (same as computeRobustness.py --sys)",
    )
    parser.add_argument(
        "--delta",
        required=True,
        help="Text file with printed Robust assumptions Δ output",
    )
    parser.add_argument(
        "-o",
        "--output-dir",
        default=None,
        help="Directory for assumption_i.dot (default: directory of --delta)",
    )
    parser.add_argument(
        "--delta-only",
        action="store_true",
        help="Emit only Δ edges (default: full system graph with Δ edges highlighted)",
    )
    args = parser.parse_args(argv)

    if not os.path.isfile(args.sys):
        print(f"error: system HOA not found: {args.sys}", file=sys.stderr)
        return 1
    if not os.path.isfile(args.delta):
        print(f"error: delta file not found: {args.delta}", file=sys.stderr)
        return 1

    out_dir = args.output_dir
    if out_dir is None:
        out_dir = os.path.dirname(os.path.abspath(args.delta)) or "."
    os.makedirs(out_dir, exist_ok=True)

    with open(args.delta, encoding="utf-8") as f:
        delta_text = f.read()

    assumptions = parse_delta_text(delta_text)
    if not assumptions:
        print("error: no robust assumptions found in delta text", file=sys.stderr)
        return 1

    Sys = next(iter(spot.automata(args.sys)))
    edges = enumerate_edges(Sys)

    for i, assump in enumerate(assumptions):
        if args.delta_only:
            dot = emit_delta_only_dot(assump, i, Sys)
        else:
            dot = emit_full_system_dot(assump, i, Sys, edges)
        path = os.path.join(out_dir, f"assumption_{i}.dot")
        with open(path, "w", encoding="utf-8") as f:
            f.write(dot)
        print(f"Wrote {path}")

    print(f"Total: {len(assumptions)} DOT file(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
