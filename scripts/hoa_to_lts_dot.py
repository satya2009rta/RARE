#!/usr/bin/env python3
"""Convert a HOA automaton to a DOT graph with positive-only transition labels.

Runs ``autfilt -d``, then strips negated (``!``) conjuncts from edge labels so
that e.g. ``!back & !cfm & v.enter & !vote`` becomes ``v.enter``.
Transition acceptance marks (e.g. ``\\n{0}``) are preserved and used to color
edges (same palette as ``delta_to_env_hoa.py``):

  {0} unsafe        → red dashed
  {1} co-live       → orange dotted
  {2} dual-live     → blue (penwidth 2)
  untagged          → default (black solid)

By default, actions that appear on every state as a self-loop and nowhere else
are omitted (common stutter / interleaving noise). Pass
``--keep-universal-self-loops`` to retain them.

Parallel edges with the same source and destination (including self-loops)
are merged into one edge whose label lists each action (comma-separated).

Usage:
  ./hoa_to_lts_dot.py INPUT.hoa
  ./hoa_to_lts_dot.py INPUT.hoa -o OUTPUT.dot
  ./hoa_to_lts_dot.py INPUT.hoa --keep-universal-self-loops
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple

# AP name pattern matching the former hoa_to_lts_dot.sh sed pipeline.
_NEG_AP = r"![A-Za-z_][A-Za-z0-9_.]*"

_EDGE_RE = re.compile(
    r'^(\s*)(\S+)\s*->\s*(\S+)\s*\[label="([^"]*)"(.*?)\]\s*$'
)

# Lower index = more severe (used when merging mixed acceptance edges).
_MARK_SEVERITY = {0: 0, 1: 1, 2: 2}

_MARK_ATTRS = {
    0: ', color="red", style="dashed"',
    1: ', color="orange", style="dotted"',
    2: ', color="blue", penwidth="2"',
}


@dataclass
class Edge:
    indent: str
    src: str
    dst: str
    action: str
    mark: Optional[int]  # acceptance set index, or None
    newline: str


def strip_negative_body(body: str) -> str:
    """Remove negated AP conjuncts from the action part of a label."""
    s = body
    s = re.sub(rf"[ ]*{_NEG_AP} & ", "", s)
    s = re.sub(rf"[ ]*&[ ]*{_NEG_AP}", "", s)
    s = re.sub(_NEG_AP, "", s)
    s = s.strip()
    s = re.sub(r"\s+&\s+", " & ", s)
    s = re.sub(r"^\s*&\s*", "", s)
    s = re.sub(r"\s*&\s*$", "", s)
    s = s.strip()
    return s if s else "1"


def parse_label(label: str) -> Tuple[str, Optional[int]]:
    """Split a raw DOT label into (positive action, optional acceptance mark)."""
    if "\\n" in label:
        body, rest = label.split("\\n", 1)
        mark: Optional[int] = None
        m = re.fullmatch(r"\{(\d+)\}", rest)
        if m:
            mark = int(m.group(1))
        action = strip_negative_body(body)
        return action, mark
    return strip_negative_body(label), None


def format_edge(edge: Edge) -> str:
    if edge.mark is None:
        label = edge.action
        attrs = ""
    else:
        label = f"{edge.action}\\n{{{edge.mark}}}"
        attrs = _MARK_ATTRS.get(edge.mark, "")
    return (
        f'{edge.indent}{edge.src} -> {edge.dst} '
        f'[label="{label}"{attrs}]{edge.newline}'
    )


def format_merged_edge(indent: str, src: str, dst: str, parts: List[Edge], newline: str) -> str:
    """One edge listing every action; shared mark when all agree."""
    actions = [e.action for e in parts]
    marks = {e.mark for e in parts}
    if len(marks) == 1:
        mark = next(iter(marks))
        label = ", ".join(actions)
        if mark is None:
            attrs = ""
        else:
            label = f"{label}\\n{{{mark}}}"
            attrs = _MARK_ATTRS.get(mark, "")
    else:
        marked = {m for m in marks if m is not None}
        if len(marked) == 1:
            # Untagged + one shared mark: list all actions, one acceptance suffix.
            mark = next(iter(marked))
            label = f"{', '.join(actions)}\\n{{{mark}}}"
            attrs = _MARK_ATTRS.get(mark, "")
        else:
            # Distinct marks: annotate per action; style by most severe.
            chunks: List[str] = []
            for e in parts:
                if e.mark is None:
                    chunks.append(e.action)
                else:
                    chunks.append(f"{e.action} {{{e.mark}}}")
            label = ", ".join(chunks)
            mark = min(marked, key=lambda m: _MARK_SEVERITY.get(m, 99))
            attrs = _MARK_ATTRS.get(mark, "")
    return f'{indent}{src} -> {dst} [label="{label}"{attrs}]{newline}'


def prune_universal_self_loop_actions(edges: List[Edge], states: Set[str]) -> List[Edge]:
    """Drop actions that are a self-loop on every state and never leave a state."""
    self_loop_states: Dict[str, Set[str]] = defaultdict(set)
    non_self_actions: Set[str] = set()

    for e in edges:
        if e.src == "I":
            continue
        if e.src == e.dst:
            self_loop_states[e.action].add(e.src)
        else:
            non_self_actions.add(e.action)

    drop_actions = {
        action
        for action, loop_states in self_loop_states.items()
        if action not in non_self_actions and loop_states == states
    }
    if not drop_actions:
        return edges
    return [e for e in edges if e.action not in drop_actions]


def process_dot(dot: str, prune_universal_self_loops: bool) -> str:
    # Parse into an ordered mix of raw lines and edges so we can prune/merge
    # with the full state set, then rebuild in the original order.
    pieces: List[Edge | str] = []
    states: Set[str] = set()

    for line in dot.splitlines(keepends=True):
        m = _EDGE_RE.match(line.rstrip("\n"))
        if m:
            indent, src, dst, label, _trailing = m.groups()
            action, mark = parse_label(label)
            newline = "\n" if line.endswith("\n") else ""
            if src != "I":
                states.add(src)
            if dst != "I":
                states.add(dst)
            pieces.append(
                Edge(
                    indent=indent,
                    src=src,
                    dst=dst,
                    action=action,
                    mark=mark,
                    newline=newline,
                )
            )
        else:
            pieces.append(line)

    edges = [p for p in pieces if isinstance(p, Edge)]
    if prune_universal_self_loops and states and edges:
        keep = set(id(e) for e in prune_universal_self_loop_actions(edges, states))
        pieces = [p for p in pieces if not isinstance(p, Edge) or id(p) in keep]
        edges = [p for p in pieces if isinstance(p, Edge)]

    # Merge parallel edges (same src→dst), keyed by identity of the first edge.
    pair_idxs: Dict[Tuple[str, str], List[int]] = defaultdict(list)
    for i, e in enumerate(edges):
        if e.src == "I":
            continue
        pair_idxs[(e.src, e.dst)].append(i)

    replace_first: Dict[int, str] = {}
    drop_ids: Set[int] = set()
    for (src, dst), idxs in pair_idxs.items():
        if len(idxs) < 2:
            continue
        parts = [edges[i] for i in idxs]
        parts_sorted = sorted(
            parts, key=lambda e: (e.action, e.mark if e.mark is not None else -1)
        )
        replace_first[id(parts[0])] = format_merged_edge(
            parts[0].indent, src, dst, parts_sorted, parts[0].newline
        )
        for e in parts[1:]:
            drop_ids.add(id(e))

    out: List[str] = []
    for p in pieces:
        if isinstance(p, Edge):
            eid = id(p)
            if eid in drop_ids:
                continue
            if eid in replace_first:
                out.append(replace_first[eid])
            else:
                out.append(format_edge(p))
        else:
            out.append(p)
    return "".join(out)


def hoa_to_dot(path: str, keep_universal_self_loops: bool = False) -> str:
    if shutil.which("autfilt") is None:
        raise SystemExit(
            "error: 'autfilt' not found on PATH. Install Spot and add it to PATH."
        )
    try:
        proc = subprocess.run(
            ["autfilt", path, "-d"],
            check=True,
            capture_output=True,
            text=True,
        )
    except subprocess.CalledProcessError as exc:
        msg = (exc.stderr or exc.stdout or str(exc)).strip()
        raise SystemExit(f"error: autfilt failed: {msg}") from exc

    return process_dot(proc.stdout, prune_universal_self_loops=not keep_universal_self_loops)


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Convert a HOA file to DOT via autfilt -d, keeping only positive "
            "(non-!) transition labels. Transition acceptance sets are kept and "
            "colored: {0}=unsafe (red dashed), {1}=co-live (orange dotted), "
            "{2}=dual-live (blue), untagged=default. By default, actions that "
            "appear on every state only as self-loops are omitted. Parallel "
            "edges with the same source and destination are merged into one."
        )
    )
    parser.add_argument("input", metavar="INPUT.hoa", help="Input HOA file")
    parser.add_argument(
        "-o",
        "--output",
        metavar="PATH",
        help="Write DOT to PATH instead of stdout",
    )
    parser.add_argument(
        "--keep-universal-self-loops",
        action="store_true",
        help=(
            "Do not remove actions that appear on every state as a self-loop "
            "and nowhere else (original behavior)"
        ),
    )
    args = parser.parse_args(argv)

    if not args.input.endswith(".hoa"):
        print(f"error: input must end in .hoa: {args.input}", file=sys.stderr)
        return 1

    try:
        with open(args.input, encoding="utf-8"):
            pass
    except OSError:
        print(f"error: file not found: {args.input}", file=sys.stderr)
        return 1

    dot = hoa_to_dot(args.input, keep_universal_self_loops=args.keep_universal_self_loops)

    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(dot)
        print(f"Wrote {args.output}", file=sys.stderr)
    else:
        sys.stdout.write(dot)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
