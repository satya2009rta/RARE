#!/usr/bin/env python3
"""Lift an abstract environment HOA onto a system automaton's state space.

`computeRobustness.py` expects `--assumption` / `--bound` HOA files to use the **same
state numbering**, **same atomic propositions**, and **exact (src, dst, guard)**
transitions as the system. Abstract env machines often live on a smaller state
space with a subset of the APs (e.g. an FSP process). This script projects such
an env onto the system via a synchronous product and writes a new env HOA that
`parse_env_hoa` can consume.

Semantics (SYS || ENV projection)
---------------------------------
The abstract env is treated as an **FSP process**: its language is the set of
allowed behaviors. Explore the product from `(sys.init, env.init)`. The env
alphabet is the set of env AP names (matched by name into the system).

For each sys transition `s_sys --[g_sys]--> d_sys` at a reachable pair:

* **Shared action** (positive AP in the env alphabet): must synchronize with an
  env edge whose guard intersects `g_sys`. If it does, the sys edge is *allowed*
  and the product moves to `(d_sys, d_env)`. Any acceptance marks on the env edge
  are copied onto that sys edge.
* **Foreign action** (in the system alphabet but not the env alphabet): FSP
  interleaving — the env stutters (implicit self-loop), the sys edge is *allowed*,
  and the product moves to `(d_sys, s_env)`.
* **No sync** (shared action with no compatible env edge): the sys edge is
  *forbidden* by the env.

After exploration, every sys edge that was never allowed is tagged `{0}`
(unsafe), matching `old/examples/pump/gen_env_hoa.py`. Allowed edges stay
untagged unless the abstract env itself marked them `{0}`/`{1}`/`{2}`.

Marks have the same meaning as in `computeRobustness.py`:

    {0} = unsafe (S)    {1} = co-live (C)    {2} = dual-live (L)

AP alignment is by **name**: every env AP must appear in the system. Index order
may differ. Actions use the exclusive-AP convention (unique positive AP = action).

Caveats
-------
* Only tagged transitions appear in the output body (empty `State:` blocks are
  still emitted for every sys state).
* Requires Spot Python bindings (same dependency as `computeRobustness.py`).

Usage
-----
    python lift_env_hoa.py --sys sys.hoa --env env.hoa --out assumption.hoa
    python lift_env_hoa.py --sys sys.hoa --env env.hoa --out assumption.hoa --check -v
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


def _positive_ap_names(aut, cond) -> list[str]:
    """AP names forced true by ``cond`` (exclusive-AP cubes have exactly one)."""
    d = aut.get_dict()
    names: list[str] = []
    for a in aut.ap():
        v = buddy.bdd_ithvar(d.varnum(a))
        if (cond & buddy.bdd_not(v)) == buddy.bddfalse:
            names.append(str(a))
    return names


def _is_foreign_sys_edge(sys_aut, cond, env_alphabet: set[str]) -> bool:
    """True when the sys edge's action(s) lie outside the env alphabet.

    Under exclusive-AP labeling the action is the unique positive AP. Edges with
    no forced-true AP fall back to ordinary synchronization.
    """
    positives = _positive_ap_names(sys_aut, cond)
    if not positives:
        return False
    return all(name not in env_alphabet for name in positives)


def lift_env(sys_aut, env_aut, verbose: bool = False):
    """Return (tags, n_pairs) where tags maps (src, dst, cond_bdd) -> set(marks).

    Sys edges outside the SYS||ENV language are tagged ``{0}``. Marks already
    present on synchronizing abstract-env edges are copied as well.
    """
    _validate_aps(sys_aut, env_aut)
    env_alphabet = set(_ap_names(env_aut))

    init = (sys_aut.get_init_state_number(), env_aut.get_init_state_number())
    todo = deque([init])
    seen = {init}
    tags: dict[tuple, set] = {}
    allowed: set[tuple] = set()
    n_foreign = 0

    while todo:
        s_sys, s_env = todo.popleft()
        for e_sys in sys_aut.out(s_sys):
            key = (s_sys, e_sys.dst, e_sys.cond)

            # FSP: actions outside the env alphabet interleave as env self-loops.
            if _is_foreign_sys_edge(sys_aut, e_sys.cond, env_alphabet):
                n_foreign += 1
                allowed.add(key)
                nxt = (e_sys.dst, s_env)
                if nxt not in seen:
                    seen.add(nxt)
                    todo.append(nxt)
                continue

            for e_env in env_aut.out(s_env):
                env_bdd = _env_cond_as_sys_bdd(env_aut, sys_aut, e_env.cond)
                if (e_sys.cond & env_bdd) == buddy.bddfalse:
                    continue
                allowed.add(key)
                marks = list(e_env.acc.sets())
                if marks:
                    tags.setdefault(key, set()).update(marks)
                nxt = (e_sys.dst, e_env.dst)
                if nxt not in seen:
                    seen.add(nxt)
                    todo.append(nxt)

    # FSP language: sys edges never taken in the product are unsafe under env.
    n_forbidden = 0
    for s in range(sys_aut.num_states()):
        for e in sys_aut.out(s):
            key = (s, e.dst, e.cond)
            if key not in allowed:
                n_forbidden += 1
                tags.setdefault(key, set()).add(0)

    if verbose:
        print(
            f"[lift] reachable pairs: {len(seen)}; allowed sys edges: {len(allowed)}; "
            f"forbidden (tagged {{0}}): {n_forbidden}; "
            f"foreign (env-stutter) edges: {n_foreign}; tagged sys edges: {len(tags)}",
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
