#!/usr/bin/env python3
"""Lift an abstract environment HOA onto a system automaton's state space.

`computeRobustness.py` expects `--env` / `--env-min` HOA files to use the **same
state numbering**, **same atomic propositions**, and **exact (src, dst, guard)**
transitions as the system. Abstract env machines (e.g. `examples/voting/env.hoa`)
often live on a smaller state space with a subset of the APs. This script projects
such an env onto the system via a synchronous product and writes a new env HOA
that `parse_env_hoa` can consume.

Semantics (product projection)
------------------------------
From the pair of initial states `(sys.init, env.init)`, explore every reachable
pair `(s_sys, s_env)`. For each sys transition `s_sys --[g_sys]--> d_sys` and env
transition `s_env --[g_env]--> d_env` whose guards intersect (after aligning APs
by name), if the env edge carries acceptance marks `{0}`, `{1}`, and/or `{2}`,
those marks are copied onto the **sys** edge `(s_sys, d_sys, g_sys)`.

Marks have the same meaning as in `computeRobustness.py`:

    {0} = unsafe (U)    {1} = co-live (C)    {2} = dual-live (D)

AP alignment is by **name**: every env AP must appear in the system. Index order
may differ (e.g. env AP 0 = `v.enter` while sys AP 0 = `pass`).

Caveats
-------
* The output encodes **env.hoa's** semantics, not a hand-written per-state
  complement (e.g. `examples/voting/env.txt`). If the abstract env tags every
  protocol edge `{0}`, the lift tags every sys edge that synchronizes with that
  flow — not necessarily the "wrong action" edges of a manually written env.
* Only transitions **reachable in sync** with the env machine are tagged;
  sys-only transitions (no compatible env edge) remain untagged and are omitted
  from the output body (empty `State:` blocks are still emitted).
* If env and sys are incompatible (no reachable sync pairs with tagged edges),
  the output has no tagged edges and `parse_env_hoa` returns empty sets.
* Requires Spot Python bindings (same dependency as `computeRobustness.py`).

Usage
-----
    python lift_env_hoa.py --sys sys.hoa --env env.hoa --out env_sys.hoa
    python lift_env_hoa.py --sys sys.hoa --env env.hoa --out env_sys.hoa --check -v
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import deque

import buddy
import spot


def _ap_names(aut) -> list[str]:
    return [str(a) for a in aut.ap()]


def _validate_aps(sys_aut, env_aut) -> None:
    sys_names = set(_ap_names(sys_aut))
    env_names = _ap_names(env_aut)
    missing = [n for n in env_names if n not in sys_names]
    if missing:
        raise ValueError(
            "env APs must be a subset of sys APs (matched by name); "
            f"missing from sys: {missing}"
        )


def _env_cond_as_sys_bdd(env_aut, sys_aut, env_cond):
    """Translate an env-edge BDD into the system's BDD dictionary via AP names."""
    named = spot.bdd_format_formula(env_aut.get_dict(), env_cond)
    return spot.formula_to_bdd(spot.formula(named), sys_aut.get_dict(), sys_aut)


def _hoa_label(sys_aut, cond) -> str:
    """Format a sys BDD as an explicit HOA edge label with AP indices."""
    tmp = spot.make_twa_graph(sys_aut.get_dict())
    tmp.copy_ap_of(sys_aut)
    tmp.set_acceptance(0, "t")
    tmp.prop_state_acc(False)
    tmp.new_states(2)
    tmp.set_init_state(0)
    tmp.new_edge(0, 1, cond)
    hoa = tmp.to_str("hoa")
    m = re.search(r"^(\[[^\]]+\])\s+\d+", hoa, re.M)
    if not m:
        raise RuntimeError(
            "failed to format BDD as HOA label: "
            + spot.bdd_format_formula(sys_aut.get_dict(), cond)
        )
    return m.group(1)


def lift_env(sys_aut, env_aut, verbose: bool = False):
    """Return (tags, n_pairs) where tags maps (src, dst, cond_bdd) -> set(marks)."""
    _validate_aps(sys_aut, env_aut)

    init = (sys_aut.get_init_state_number(), env_aut.get_init_state_number())
    todo = deque([init])
    seen = {init}
    tags: dict[tuple, set] = {}

    while todo:
        s_sys, s_env = todo.popleft()
        for e_sys in sys_aut.out(s_sys):
            for e_env in env_aut.out(s_env):
                env_bdd = _env_cond_as_sys_bdd(env_aut, sys_aut, e_env.cond)
                if (e_sys.cond & env_bdd) == buddy.bddfalse:
                    continue
                marks = list(e_env.acc.sets())
                if marks:
                    key = (s_sys, e_sys.dst, e_sys.cond)
                    tags.setdefault(key, set()).update(marks)
                nxt = (e_sys.dst, e_env.dst)
                if nxt not in seen:
                    seen.add(nxt)
                    todo.append(nxt)

    if verbose:
        print(
            f"[lift] reachable pairs: {len(seen)}; tagged sys edges: {len(tags)}",
            file=sys.stderr,
        )
    return tags, len(seen)


def format_env_hoa(sys_aut, tags) -> str:
    """Build a HOA string with sys state space and only tagged edges."""
    aps = _ap_names(sys_aut)
    n = sys_aut.num_states()
    by_src: dict[int, list] = {}
    for (src, dst, cond), marks in tags.items():
        by_src.setdefault(src, []).append((dst, cond, sorted(marks)))

    lines = [
        "HOA: v1",
        f'States: {n}',
        f"Start: {sys_aut.get_init_state_number()}",
        f'AP: {len(aps)} ' + " ".join(f'"{a}"' for a in aps),
        "Acceptance: 3 t",
        "properties: trans-labels explicit-labels trans-acc",
        "--BODY--",
    ]
    for s in range(n):
        lines.append(f"State: {s}")
        for dst, cond, marks in by_src.get(s, []):
            label = _hoa_label(sys_aut, cond)
            mark_str = "{" + " ".join(str(m) for m in marks) + "}"
            lines.append(f"{label} {dst} {mark_str}")
    lines.append("--END--")
    return "\n".join(lines) + "\n"


def check_lifted(sys_aut, hoa_text: str) -> None:
    """Assert every tagged edge in the lifted HOA matches a system transition.

    Mirrors the matching logic of `parse_env_hoa` / `match_transition` in
    `strategy-template-based-robustness/computeRobustness.py`.
    """
    env_aut = next(iter(spot.automata(hoa_text)))
    if env_aut.num_states() != sys_aut.num_states():
        raise ValueError(
            f"--check: lifted env has {env_aut.num_states()} states, "
            f"sys has {sys_aut.num_states()}"
        )

    sys_edges = []
    for s in range(sys_aut.num_states()):
        for e in sys_aut.out(s):
            sys_edges.append((s, e.dst, e.cond))

    tagged = 0
    for src in range(env_aut.num_states()):
        for e in env_aut.out(src):
            marks = list(e.acc.sets())
            if not marks:
                continue
            tagged += 1
            guard = spot.bdd_format_formula(env_aut.get_dict(), e.cond)
            target = spot.formula_to_bdd(
                spot.formula(guard), sys_aut.get_dict(), sys_aut
            )
            matched = [
                (s, d, c)
                for (s, d, c) in sys_edges
                if s == src and d == e.dst and c == target
            ]
            if not matched:
                raise ValueError(
                    f"--check: env edge {src} --[{guard}]--> {e.dst} has no "
                    f"matching transition in the system automaton"
                )
            for m in marks:
                if m not in (0, 1, 2):
                    raise ValueError(
                        f"--check: env edge {src} --[{guard}]--> {e.dst} uses "
                        f"acceptance set {{{m}}}; only {{0}}, {{1}}, {{2}} are defined"
                    )
    if tagged == 0:
        print("[check] warning: lifted env has no tagged edges", file=sys.stderr)
    else:
        print(f"[check] OK: {tagged} tagged edge(s) match the system", file=sys.stderr)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Lift an abstract env HOA onto a system automaton's state space "
            "via synchronous-product projection."
        )
    )
    parser.add_argument("--sys", required=True, help="System automaton (HOA)")
    parser.add_argument("--env", required=True, help="Abstract environment automaton (HOA)")
    parser.add_argument(
        "--out",
        default=None,
        help="Output path for the lifted env HOA (default: stdout)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify every tagged output edge matches a system transition",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Print reachable-pair and tagged-edge counts to stderr",
    )
    args = parser.parse_args(argv)

    sys_aut = next(iter(spot.automata(args.sys)))
    env_aut = next(iter(spot.automata(args.env)))

    tags, _n_pairs = lift_env(sys_aut, env_aut, verbose=args.verbose)
    hoa_text = format_env_hoa(sys_aut, tags)

    if args.check:
        check_lifted(sys_aut, hoa_text)

    if args.out is None:
        sys.stdout.write(hoa_text)
    else:
        with open(args.out, "w") as f:
            f.write(hoa_text)
        if args.verbose:
            print(f"[lift] wrote {args.out}", file=sys.stderr)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
