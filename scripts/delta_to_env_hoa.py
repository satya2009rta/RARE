#!/usr/bin/env python3
"""Convert computeRobustness Δ text + system HOA into environment HOA or DOT files.

Each member of Δ is an assumption (S, C, L) over system edges. This script builds,
for each assumption, an automaton whose language is exactly the infinite behaviors
of the system allowed under that assumption:

  * unsafe (S) edges are removed;
  * co-live (C) and dual-live (L) constraints are encoded as Streett acceptance,
    using the same encoding as ``checkRobustness`` in ``robustness.py``.

By default the automaton is minimized with Spot (``postprocess``). If that fails,
a TGBA conversion + subset construction (``tgba_determinize``) is tried as a
fallback. The minimized automaton need not share the system's state space.

With ``--exclusive-ap``, negated literals are also stripped from output edge
guards (e.g. ``[!1&!2&3]`` → ``[3]``), matching exclusive-AP LTS conventions.

``--dot`` writes Graphviz DOT instead of HOA. DOT mode keeps the system's state
numbering (no minimization) so the graph stays readable. With ``--dot --assumption``,
edges relaxed relative to the original assumption are highlighted by their
*new* Δ category:

  * new co-live (C\\S)   → orange dotted
  * new dual-live (L\\C) → blue
  * new unconstrained    → black dotted

So e.g. an edge that moves unsafe→dual-live is kept in the environment graph
and drawn blue (not omitted as a plain "extra" edge).

``--bound`` (relaxation bound overlay HOA) strengthens each Δ
assumption before export: filter-forbidden edges stay constrained, so they are
not highlighted as unconstrained relaxations.

``--highlight-delta`` writes the older Δ-overlay DOT view (full system graph with
S / C\\S / L\\C edges restyled). Combine with ``--delta-only`` to emit only those
Δ edges.

HOA outputs are standalone environment automata (over the system's APs), *not*
the tagged overlay format expected by ``computeRobustness.py --assumption`` /
``parse_env_hoa``; use ``lift_env_hoa.py`` / ``format_env_hoa`` for that.

Usage
-----
    python delta_to_env_hoa.py --sys system.hoa --delta robustness.txt -o envs/
    python delta_to_env_hoa.py --sys system.hoa --delta robustness.txt -o envs/ --max 3
    python delta_to_env_hoa.py --sys system.hoa --delta robustness.txt -o envs/ \\
        --dot --assumption assumption.hoa --exclusive-ap
    python delta_to_env_hoa.py --sys system.hoa --delta robustness.txt -o dots/ \\
        --highlight-delta
    python computeRobustness.py --sys system.hoa --ltl 'GFb' | \\
        python delta_to_env_hoa.py --sys system.hoa --delta - -o envs/ --max 3
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

import spot

_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from robustness import (  # noqa: E402
    enumerate_edges,
    env_changes,
    match_transition,
    parse_env_hoa,
)


EnvTriple = Tuple[frozenset, frozenset, frozenset]  # (U, C, D), cumulative

# AP name pattern matching hoa_to_lts_dot.sh
_NEG_AP = r"![A-Za-z_][A-Za-z0-9_.]*"
_EDGE_RE = re.compile(r"^(\d+)\s*--\[(.*)\]-->\s*(\d+)$")
_BUCKET_RE = re.compile(r"^(S|C\\S|L\\C):\s*\[(.*)\]\s*$")

# Highlight styles for --highlight-delta (absolute Δ buckets).
_DELTA_STYLES = {
    "S": {"color": "red", "style": "dashed"},
    "C\\S": {"color": "orange", "style": "dotted"},
    "L\\C": {"color": "blue", "penwidth": "2"},
}

# Styles for edges relaxed vs. --assumption, keyed by new level in Δ.
_RELAX_STYLES = {
    2: {"color": "orange", "style": "dotted"},  # co-live (C\S)
    1: {"color": "blue", "penwidth": "2"},  # dual-live (L\C)
    0: {"color": "black", "style": "dotted"},  # unconstrained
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
            out.append(("S", e))
        for e in self.C:
            out.append(("C\\S", e))
        for e in self.D:
            out.append(("L\\C", e))
        return out


def strip_negative_labels(label: str) -> str:
    """Remove negated AP conjuncts; same idea as hoa_to_lts_dot.sh sed pipeline."""
    s = label
    s = re.sub(rf"[ ]*{_NEG_AP} & ", "", s)
    s = re.sub(rf"[ ]*&[ ]*{_NEG_AP}", "", s)
    s = re.sub(_NEG_AP, "", s)
    s = s.strip()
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
    """Parse printed 'Robustness Δ:' output into assumption list."""
    lines = text.splitlines()
    start = 0
    for i, line in enumerate(lines):
        if line.strip().startswith("Robustness Δ"):
            start = i + 1
            break

    assumptions: List[Assumption] = []
    current: Optional[Assumption] = None

    def flush() -> None:
        nonlocal current
        if current is not None:
            assumptions.append(current)
            current = None

    for line in lines[start:]:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("Number of maximal relaxations"):
            flush()
            break
        if stripped == "---":
            flush()
            continue
        if stripped.startswith("[") and not stripped.startswith("S:"):
            continue

        m = _BUCKET_RE.match(stripped)
        if not m:
            continue
        if current is None:
            current = Assumption()
        bucket, body = m.group(1), m.group(2)
        edges = _parse_edge_list(body)
        if bucket == "S":
            current.U = edges
        elif bucket == "C\\S":
            current.C = edges
        else:
            current.D = edges

    flush()
    return assumptions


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


def load_system(sys_paths: Sequence[str], exclusive_ap: bool = False):
    """Load one or more system HOA files; product if multiple (same as computeRobustness)."""
    auts = [next(iter(spot.automata(p))) for p in sys_paths]
    Sys = auts[0]
    for aut in auts[1:]:
        if exclusive_ap:
            Sys = spot.product(Sys, aut, options="exclusive-ap")
        else:
            Sys = spot.product(Sys, aut)
    return Sys


def assumption_to_envp(assumption: Assumption, Sys, edges) -> EnvTriple:
    """Map a parsed Δ assumption (S / C\\S / L\\C edges) to cumulative (U, C, D)."""
    U: Set[int] = set()
    C: Set[int] = set()
    D: Set[int] = set()

    for pe in assumption.U:
        matched = match_transition(pe.src, pe.dst, pe.guard, Sys, edges)
        if not matched:
            raise ValueError(
                f"Δ edge not found in system: {pe.src} --[{pe.guard}]--> {pe.dst}"
            )
        U |= matched
    for pe in assumption.C:
        matched = match_transition(pe.src, pe.dst, pe.guard, Sys, edges)
        if not matched:
            raise ValueError(
                f"Δ edge not found in system: {pe.src} --[{pe.guard}]--> {pe.dst}"
            )
        C |= matched
    for pe in assumption.D:
        matched = match_transition(pe.src, pe.dst, pe.guard, Sys, edges)
        if not matched:
            raise ValueError(
                f"Δ edge not found in system: {pe.src} --[{pe.guard}]--> {pe.dst}"
            )
        D |= matched

    U_f = frozenset(U)
    C_f = frozenset(C) | U_f
    D_f = frozenset(D) | C_f
    return (U_f, C_f, D_f)


def apply_env_min_filter(envp: EnvTriple, env_min: EnvTriple) -> EnvTriple:
    """Strengthen ``envp`` by the env-min filter (cumulative union).

    Edges tagged in ``env_min`` stay at least as constrained in the result, so
    filter-forbidden transitions do not appear as unconstrained relaxations in
    exported DOT/HOA.
    """
    U, C, D = envp
    Um, Cm, Dm = env_min
    U2 = frozenset(U | Um)
    C2 = frozenset(C | Cm | U2)
    D2 = frozenset(D | Dm | C2)
    return (U2, C2, D2)


def build_env_automaton(Sys, edges, envp: EnvTriple):
    """Build the system restricted by (U, C, D), with Streett encoding of C/D.

    Mirrors the Sys' construction in ``checkRobustness``, but uses only the
    assumption's Streett condition as acceptance (not the system's original
    acceptance): the result is the environment language over the system APs.
    """
    U, C, D = envp
    # Disjoint level-sets for marking (same as checkRobustness).
    D = D - C
    C = C - U

    bdict = Sys.get_dict()
    aut = spot.make_twa_graph(bdict)
    aut.copy_ap_of(Sys)

    for _ in range(Sys.num_states()):
        aut.new_state()
    aut.set_init_state(Sys.get_init_state_number())

    next_set = 0
    colive_set = None
    if C:
        colive_set = next_set
        next_set += 1

    dl_srcs = sorted({edges[i][1] for i in D})
    fin_of_src = {}
    inf_of_src = {}
    for u in dl_srcs:
        fin_of_src[u] = next_set
        next_set += 1
        inf_of_src[u] = next_set
        next_set += 1

    if next_set > 32:
        raise RuntimeError(
            f"environment needs {next_set} acceptance sets, but Spot's limit is 32 "
            f"(dual-live edges over {len(dl_srcs)} source state(s)"
            f"{' plus a co-live set' if C else ''})."
        )

    parts = []
    if colive_set is not None:
        parts.append(f"Fin({colive_set})")
    for u in dl_srcs:
        parts.append(f"(Fin({fin_of_src[u]}) | Inf({inf_of_src[u]}))")

    if parts:
        acc_formula = " & ".join(parts)
        aut.set_acceptance(spot.acc_cond(next_set, spot.acc_code(acc_formula)))
    else:
        aut.set_acceptance(0, "t")

    for idx, src, dst, cond, _acc, *_rest in edges:
        if idx in U:
            continue
        new_sets = []
        if colive_set is not None and idx in C:
            new_sets.append(colive_set)
        if src in fin_of_src:
            new_sets.append(fin_of_src[src])
            if idx not in C and idx not in D:
                new_sets.append(inf_of_src[src])
        aut.new_edge(src, dst, cond, new_sets)

    aut.purge_unreachable_states()
    try:
        aut.purge_dead_states()
    except Exception:
        # Some acceptance conditions reject dead-state purging; keep reachable graph.
        pass
    return aut


def minimize_automaton(aut, verbose: bool = False):
    """Minimize with Spot postprocess; fall back to subset construction if needed."""
    n_before = aut.num_states()

    try:
        # Default Spot pipeline: prefer a small equivalent automaton.
        out = spot.postprocess(aut, "Generic", "Small", "High")
        if verbose:
            print(
                f"[min] postprocess: {n_before} -> {out.num_states()} states",
                file=sys.stderr,
            )
        return out
    except Exception as exc:
        if verbose:
            print(f"[min] postprocess failed ({exc}); trying subset construction",
                  file=sys.stderr)

    try:
        # Convert toward Büchi, determinize (subset construction), then shrink.
        tgba = spot.postprocess(aut, "Buchi", "Any", "Low")
        det = spot.tgba_determinize(tgba)
        out = spot.postprocess(det, "Generic", "Small", "High")
        if verbose:
            print(
                f"[min] subset construction: {n_before} -> {out.num_states()} states",
                file=sys.stderr,
            )
        return out
    except Exception as exc:
        if verbose:
            print(
                f"[min] subset construction failed ({exc}); keeping unminimized automaton",
                file=sys.stderr,
            )
        return aut


def _strip_neg_label_body(body: str) -> str:
    """Drop negated conjuncts from a HOA edge-label body (exclusive-AP cubes).

    Examples: ``!1&!2&3`` → ``3``; ``0&!1&!2`` → ``0``; ``!0&!1`` → ``t``.
    Disjunctions are handled per alternative.
    """
    body = body.strip()
    if body in ("", "t", "1"):
        return body if body else "t"

    def strip_cube(cube: str) -> str:
        parts = [p.strip() for p in cube.split("&")]
        pos = [p for p in parts if p and not p.startswith("!")]
        return "&".join(pos) if pos else "t"

    if "|" in body:
        return "|".join(strip_cube(alt) for alt in body.split("|"))
    return strip_cube(body)


def strip_negative_guards_hoa(hoa: str) -> str:
    """Rewrite HOA edge labels to keep only positive literals (BODY only)."""

    def repl(match: re.Match) -> str:
        return "[" + _strip_neg_label_body(match.group(1)) + "]"

    if "--BODY--" not in hoa:
        return re.sub(r"\[([^\]]*)\]", repl, hoa)
    head, body = hoa.split("--BODY--", 1)
    body = re.sub(r"\[([^\]]*)\]", repl, body)
    return head + "--BODY--" + body


def _reachable_kept_states(Sys, edges, U: Set[int]) -> Set[int]:
    """States reachable from the initial state using only edges not in U."""
    succ: dict[int, List[int]] = {}
    for idx, src, dst, _cond, _acc, *_rest in edges:
        if idx in U:
            continue
        succ.setdefault(src, []).append(dst)

    start = Sys.get_init_state_number()
    seen = {start}
    todo = deque([start])
    while todo:
        s = todo.popleft()
        for d in succ.get(s, []):
            if d not in seen:
                seen.add(d)
                todo.append(d)
    return seen


def _relax_style_by_new_level(new_level: int) -> Optional[dict]:
    """Return DOT attrs for a relaxed edge, based on its new level in Δ."""
    return _RELAX_STYLES.get(new_level)


def emit_env_dot(
    Sys,
    edges,
    envp: EnvTriple,
    assumption_idx: int,
    orig_env: Optional[EnvTriple] = None,
    exclusive_ap: bool = False,
) -> Tuple[str, int]:
    """DOT for the environment graph of ``envp`` (system states, U edges removed).

    If ``orig_env`` is given, every edge whose category was relaxed (via
    ``env_changes``) and that remains in the environment (not unsafe in Δ) is
    highlighted by its *new* category (co-live / dual-live / unconstrained).

    Returns ``(dot_text, n_highlighted)``.
    """
    U, _C, _D = envp
    U_set = set(U)

    # idx -> new_level for edges relaxed relative to orig_env (and kept in envp).
    relax_new_level: dict[int, int] = {}
    if orig_env is not None:
        for idx, _old, new in env_changes(envp, orig_env, edges):
            if new == 3:
                continue  # still / newly unsafe: absent from the env graph
            relax_new_level[idx] = new

    states = _reachable_kept_states(Sys, edges, U_set)
    start = Sys.get_init_state_number()

    if orig_env is not None:
        legend = (
            f"environment {assumption_idx}\\n"
            "relaxed vs. --assumption: "
            "unconstrained=black dotted; "
            "dual-live=blue; "
            "co-live=orange dotted"
        )
    else:
        legend = f"environment {assumption_idx}"

    lines = [
        'digraph "" {',
        "  rankdir=LR",
        f'  label="{legend}"',
        '  labelloc="t"',
        '  node [shape="box",style="rounded",width="0.5"]',
        '  I [label="", style=invis, width=0]',
        f"  I -> {start}",
    ]
    for s in sorted(states):
        lines.append(f'  {s} [label="{state_acc_label(Sys, s)}"]')

    n_highlighted = 0
    for idx, src, dst, cond, _acc, *_rest in edges:
        if idx in U_set:
            continue
        if src not in states:
            continue
        if exclusive_ap:
            label = positive_label_from_bdd(Sys, cond)
        else:
            label = spot.bdd_format_formula(Sys.get_dict(), cond)
        attrs = [f'label="{label}"']
        style = None
        if idx in relax_new_level:
            style = _relax_style_by_new_level(relax_new_level[idx])
        if style:
            n_highlighted += 1
            for k, v in style.items():
                attrs.append(f'{k}="{v}"')
        lines.append(f"  {src} -> {dst} [" + ", ".join(attrs) + "]")

    lines.append("}")
    return "\n".join(lines) + "\n", n_highlighted


def _delta_edge_attrs(bucket: Optional[str], label: str) -> str:
    parts = [f'label="{label}"']
    if bucket is not None:
        for k, v in _DELTA_STYLES[bucket].items():
            parts.append(f'{k}="{v}"')
    return "[" + ", ".join(parts) + "]"


def _delta_dot_header(assumption_idx: int, full_system: bool) -> List[str]:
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


def emit_delta_only_dot(assumption: Assumption, assumption_idx: int, Sys) -> str:
    """DOT containing only the Δ edges for one assumption."""
    lines = _delta_dot_header(assumption_idx, full_system=False)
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
        lines.append(f"  {e.src} -> {e.dst} {_delta_edge_attrs(bucket, label)}")

    lines.append("}")
    return "\n".join(lines) + "\n"


def emit_full_system_dot(
    assumption: Assumption, assumption_idx: int, Sys, edges
) -> str:
    """Full system DOT with S / C\\S / L\\C edges highlighted by category."""
    bucket_of: Dict[int, str] = {}
    for bucket, pe in assumption.all_edges():
        matched = match_transition(pe.src, pe.dst, pe.guard, Sys, edges)
        if not matched:
            raise ValueError(
                f"Δ edge not found in system: {pe.src} --[{pe.guard}]--> {pe.dst}"
            )
        for idx in matched:
            bucket_of[idx] = bucket

    lines = _delta_dot_header(assumption_idx, full_system=True)
    start = Sys.get_init_state_number()
    lines.append('  I [label="", style=invis, width=0]')
    lines.append(f"  I -> {start}")

    for s in range(Sys.num_states()):
        lines.append(f'  {s} [label="{state_acc_label(Sys, s)}"]')

    for idx, src, dst, cond, _acc, *_rest in edges:
        label = positive_label_from_bdd(Sys, cond)
        bucket = bucket_of.get(idx)
        lines.append(f"  {src} -> {dst} {_delta_edge_attrs(bucket, label)}")

    lines.append("}")
    return "\n".join(lines) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Convert computeRobustness Δ text + system HOA into environment "
            "HOA or DOT files (one per maximal relaxation)."
        )
    )
    parser.add_argument(
        "--sys",
        required=True,
        nargs="+",
        help="System automaton HOA(s), same as computeRobustness.py --sys",
    )
    parser.add_argument(
        "--delta",
        required=True,
        help="Text file with the printed robustness Δ (use '-' for stdin)",
    )
    parser.add_argument(
        "-o",
        "--output-dir",
        default="envs",
        help="Directory for env_i.hoa / env_i.dot / assumption_i.dot (default: envs/)",
    )
    parser.add_argument(
        "--max",
        type=int,
        default=None,
        metavar="N",
        help="Convert at most N environments (default: all)",
    )
    parser.add_argument(
        "--exclusive-ap",
        action="store_true",
        help=(
            "Use exclusive-ap when composing multiple --sys automata, and strip "
            "negated literals from output edge guards "
            "(e.g. [!1&!2&3] becomes [3])"
        ),
    )
    parser.add_argument(
        "--dot",
        action="store_true",
        help=(
            "Write Graphviz DOT files instead of HOA (environment graphs with "
            "unsafe edges removed). Keeps system state numbering (skips minimization). "
            "See also --assumption."
        ),
    )
    parser.add_argument(
        "--highlight-delta",
        action="store_true",
        help=(
            "Write Δ-overlay DOT files (assumption_i.dot): full system graph "
            "with S / C\\S / L\\C edges highlighted. Mutually exclusive with --dot."
        ),
    )
    parser.add_argument(
        "--delta-only",
        action="store_true",
        help="With --highlight-delta: emit only Δ edges (default: full system).",
    )
    parser.add_argument(
        "--assumption",
        default=None,
        metavar="FILE",
        help=(
            "Assumption HOA passed to computeRobustness.py --assumption. "
            "Only valid with --dot: highlight edges relaxed relative to this "
            "assumption, styled by their new Δ category "
            "(unconstrained=black dotted, dual-live=blue, co-live=orange dotted)."
        ),
    )
    parser.add_argument(
        "--bound",
        default=None,
        metavar="FILE",
        help=(
            "Relaxation bound HOA in computeRobustness overlay format. "
            "Strengthens each Δ assumption before export so that edges "
            "constrained by the bound stay constrained."
        ),
    )
    parser.add_argument(
        "--no-minimize",
        action="store_true",
        help="Skip minimization for HOA output (ignored with --dot / --highlight-delta)",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Print per-assumption state counts to stderr",
    )
    args = parser.parse_args(argv)

    if args.dot and args.highlight_delta:
        parser.error("--dot and --highlight-delta are mutually exclusive")
    if args.delta_only and not args.highlight_delta:
        parser.error("--delta-only requires --highlight-delta")
    if args.assumption is not None and not args.dot:
        parser.error("--assumption requires --dot")

    for p in args.sys:
        if not os.path.isfile(p):
            print(f"error: system HOA not found: {p}", file=sys.stderr)
            return 1

    if args.assumption is not None and not os.path.isfile(args.assumption):
        print(f"error: assumption HOA not found: {args.assumption}", file=sys.stderr)
        return 1

    if args.delta == "-":
        delta_text = sys.stdin.read()
    else:
        if not os.path.isfile(args.delta):
            print(f"error: delta file not found: {args.delta}", file=sys.stderr)
            return 1
        with open(args.delta, encoding="utf-8") as f:
            delta_text = f.read()

    assumptions = parse_delta_text(delta_text)
    if not assumptions:
        print("no robust assumptions found")
        return 0

    if args.max is not None:
        if args.max < 0:
            print("error: --max must be non-negative", file=sys.stderr)
            return 1
        assumptions = assumptions[: args.max]

    os.makedirs(args.output_dir, exist_ok=True)

    Sys = load_system(args.sys, exclusive_ap=args.exclusive_ap)
    edges = enumerate_edges(Sys)

    orig_env = None
    if args.assumption is not None:
        orig_env = parse_env_hoa(args.assumption, Sys, edges)

    env_min = None
    if args.bound is not None:
        env_min = parse_env_hoa(args.bound, Sys, edges)

    kind = (
        "Δ-overlay DOT"
        if args.highlight_delta
        else ("DOT" if args.dot else "HOA")
    )
    for i, assump in enumerate(assumptions):
        if args.highlight_delta:
            if args.delta_only:
                dot = emit_delta_only_dot(assump, i, Sys)
            else:
                dot = emit_full_system_dot(assump, i, Sys, edges)
            path = os.path.join(args.output_dir, f"assumption_{i}.dot")
            with open(path, "w", encoding="utf-8") as f:
                f.write(dot)
            print(f"Wrote {path}")
            continue

        envp = assumption_to_envp(assump, Sys, edges)
        if env_min is not None:
            envp = apply_env_min_filter(envp, env_min)
        if args.dot:
            dot, n_extra = emit_env_dot(
                Sys,
                edges,
                envp,
                i,
                orig_env=orig_env,
                exclusive_ap=args.exclusive_ap,
            )
            path = os.path.join(args.output_dir, f"env_{i}.dot")
            with open(path, "w", encoding="utf-8") as f:
                f.write(dot)
            if args.verbose:
                print(
                    f"[env {i}] highlighted_relaxed={n_extra} -> {path}",
                    file=sys.stderr,
                )
            else:
                extra_note = (
                    f", {n_extra} relaxed highlighted"
                    if orig_env is not None
                    else ""
                )
                print(f"Wrote {path}{extra_note}")
        else:
            aut = build_env_automaton(Sys, edges, envp)
            n_built = aut.num_states()
            if not args.no_minimize:
                aut = minimize_automaton(aut, verbose=args.verbose)
            path = os.path.join(args.output_dir, f"env_{i}.hoa")
            hoa = aut.to_str("hoa")
            if args.exclusive_ap:
                hoa = strip_negative_guards_hoa(hoa)
            if not hoa.endswith("\n"):
                hoa += "\n"
            with open(path, "w", encoding="utf-8") as f:
                f.write(hoa)
            if args.verbose:
                print(
                    f"[env {i}] sys_states={Sys.num_states()} "
                    f"built={n_built} out={aut.num_states()} -> {path}",
                    file=sys.stderr,
                )
            else:
                print(f"Wrote {path} ({aut.num_states()} states)")

    print(f"Total: {len(assumptions)} environment {kind} file(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
