#!/usr/bin/env python3
"""Validate inputs, run computeRobustness.py, and optionally export Δ as HOA/DOT.

Checks (abort with an error message on failure)
----------------------------------------------
1. ``--env`` / ``--env-min`` / ``--env-max`` (when given) use the system state
   space and tag transitions with ``{0}`` (unsafe), ``{1}`` (co-live), or
   ``{2}`` (dual-live). ``--env-min`` and ``--env-max`` accept several files.
2. Under the restrictions of ``--env``, ``--sys`` satisfies the given property.
3. ``--sys`` uses exclusive APs (exactly one positive AP per transition).

Then the same arguments are handed to ``computeRobustness.py`` (stdout is shown).
With ``--dualize``, the search method is ``dualize``.

Optional export (``-o`` / ``--output``, default ``out/``)
--------------------------------------------------------
* ``--hoa`` : for each member of Δ, write a minimized HOA for the system under
  that environmental assumption (Streett encoding of co-live / dual-live;
  unsafe edges removed).
* ``--dot`` : for each member of Δ, write a minimized DOT graph of the system
  under that assumption (unsafe edges omitted unless ``--include-unsafe``).
  Edge labels keep only the true AP. Colors: unconstrained=black, co-live=orange,
  dual-live=blue, unsafe=red (when shown). Edges whose category differs from
  ``--env`` are drawn dotted; others solid.
* ``--include-unsafe`` : with ``--dot`` / ``--viz-env``, draw unsafe edges in red
  instead of dropping them.
* ``--viz-env`` : with ``--sys`` and ``--env``, print a minimized, category-colored
  DOT of the environment to stdout (unsafe edges omitted unless
  ``--include-unsafe``; no dotted edges; does not run computeRobustness).

Usage
-----
    python scripts/viz.py --sys examples/system.hoa --ltl 'G(a -> Fb)' \\
        --env examples/env_system.hoa --hoa --dot

    python scripts/viz.py --sys examples/system.hoa --spec examples/spec.hoa \\
        --dualize --hoa -o out/

    python scripts/viz.py --sys sys.hoa --env env.hoa --viz-env
"""

from __future__ import annotations

import argparse
import io
import os
import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import List, Optional, Sequence, Set, Tuple

import buddy
import spot

_SCRIPTS = Path(__file__).resolve().parent
_ROOT = _SCRIPTS.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from robustness import (  # noqa: E402
    checkRobustness,
    enumerate_edges,
    env_changes,
    match_transition,
    parse_env_hoa,
    set_system,
)

from delta_to_env_hoa import (  # noqa: E402
    assumption_to_envp,
    build_env_automaton,
    minimize_automaton,
    parse_delta_text,
    positive_label_from_bdd,
    strip_negative_guards_hoa,
)

_COMPUTE = _ROOT / "computeRobustness.py"

EnvTriple = Tuple[frozenset, frozenset, frozenset]

# Level on the strengthening chain: unconstrained < dual-live < co-live < unsafe.
_LEVEL_COLOR = {
    0: "black",  # unconstrained
    1: "blue",  # dual-live
    2: "orange",  # co-live
    3: "red",  # unsafe (shown only with --include-unsafe)
}

# Auxiliary APs baked into edge guards so Spot minimization preserves category /
# change info; stripped again when emitting DOT labels.
_VIZ_AP_DLIVE = "__viz_dlive"
_VIZ_AP_COLIVE = "__viz_colive"
_VIZ_AP_UNSAFE = "__viz_unsafe"
_VIZ_AP_CHANGED = "__viz_changed"
_VIZ_APS = (_VIZ_AP_DLIVE, _VIZ_AP_COLIVE, _VIZ_AP_UNSAFE, _VIZ_AP_CHANGED)


def _positive_ap_names(aut, cond) -> List[str]:
    d = aut.get_dict()
    names: List[str] = []
    for a in aut.ap():
        v = buddy.bdd_ithvar(d.varnum(a))
        if (cond & buddy.bdd_not(v)) == buddy.bddfalse:
            names.append(str(a))
    return names


def require_exclusive_aps(aut, what: str = "automaton") -> None:
    """Raise ValueError unless every edge has exactly one positive AP."""
    for s in range(aut.num_states()):
        for e in aut.out(s):
            names = _positive_ap_names(aut, e.cond)
            if len(names) != 1:
                guard = spot.bdd_format_formula(aut.get_dict(), e.cond)
                raise ValueError(
                    f"{what} edge {s} --> {e.dst}: label [{guard}] is not "
                    f"exclusive-AP (expected exactly one positive AP, found {names})"
                )


def load_sys(sys_paths: Sequence[str]):
    auts = [next(iter(spot.automata(p))) for p in sys_paths]
    Sys = auts[0]
    for aut in auts[1:]:
        Sys = spot.product(Sys, aut, options="exclusive-ap")
    return Sys


def load_spec(spec: Optional[str], ltl: Optional[str]):
    if spec is not None:
        return spot.complement(next(iter(spot.automata(spec))))
    assert ltl is not None
    return spot.translate(spot.formula(f"!({ltl})"))


def validate_env_overlay(path: str, Sys, edges, what: str) -> EnvTriple:
    """Ensure ``path`` is a system-aligned env overlay; return (U, C, D)."""
    env_aut = next(iter(spot.automata(path)))
    if env_aut.num_states() != Sys.num_states():
        raise ValueError(
            f"{what} ({path}): expected {Sys.num_states()} states (same as --sys), "
            f"found {env_aut.num_states()}"
        )

    sys_aps = [str(a) for a in Sys.ap()]
    env_aps = [str(a) for a in env_aut.ap()]
    if env_aps != sys_aps:
        # Allow same names in any order only if the sets match; parse_env_hoa
        # remaps guards by formula text, so name-set equality is the real check.
        if set(env_aps) != set(sys_aps):
            raise ValueError(
                f"{what} ({path}): APs must match --sys "
                f"(sys={sys_aps}, {what}={env_aps})"
            )

    for src in range(env_aut.num_states()):
        for e in env_aut.out(src):
            marks = list(e.acc.sets())
            if not marks:
                continue
            for m in marks:
                if m not in (0, 1, 2):
                    guard = spot.bdd_format_formula(env_aut.get_dict(), e.cond)
                    raise ValueError(
                        f"{what} ({path}): edge {src} --[{guard}]--> {e.dst} uses "
                        f"acceptance set {{{m}}}; only {{0}}=unsafe, {{1}}=co-live, "
                        f"{{2}}=dual-live are allowed"
                    )
            guard = spot.bdd_format_formula(env_aut.get_dict(), e.cond)
            if not match_transition(src, e.dst, guard, Sys, edges):
                raise ValueError(
                    f"{what} ({path}): edge {src} --[{guard}]--> {e.dst} has no "
                    f"matching transition in the system automaton"
                )

    return parse_env_hoa(path, Sys, edges)


def edge_level(idx: int, envp: EnvTriple) -> int:
    U, C, D = envp
    if idx in U:
        return 3
    if idx in C:
        return 2
    if idx in D:
        return 1
    return 0


def _viz_ap_bdd(aut, name: str):
    """BDD variable for a (possibly newly registered) atomic proposition."""
    for a in aut.ap():
        if str(a) == name:
            return buddy.bdd_ithvar(aut.get_dict().varnum(a))
    aut.register_ap(name)
    for a in aut.ap():
        if str(a) == name:
            return buddy.bdd_ithvar(aut.get_dict().varnum(a))
    raise RuntimeError(f"failed to register AP {name!r}")


def build_dot_automaton(
    Sys,
    edges,
    envp: EnvTriple,
    orig_env: Optional[EnvTriple] = None,
    mark_changes: bool = True,
    include_unsafe: bool = False,
):
    """Automaton for DOT export: category encoded in auxiliary APs.

    Unsafe edges are dropped unless ``include_unsafe``. Co-live / dual-live /
    unsafe / ``changed vs --env`` are forced-true auxiliary APs on the edge
    guard so ``minimize_monitor`` (and similar) preserve those distinctions.
    Unreachable states are purged before return.
    """
    changed: Set[int] = set()
    if mark_changes and orig_env is not None:
        changed = {idx for idx, _old, _new in env_changes(envp, orig_env, edges)}

    bdict = Sys.get_dict()
    aut = spot.make_twa_graph(bdict)
    aut.copy_ap_of(Sys)
    aut.set_acceptance(0, "t")

    dlive_v = _viz_ap_bdd(aut, _VIZ_AP_DLIVE)
    colive_v = _viz_ap_bdd(aut, _VIZ_AP_COLIVE)
    changed_v = _viz_ap_bdd(aut, _VIZ_AP_CHANGED)
    unsafe_v = _viz_ap_bdd(aut, _VIZ_AP_UNSAFE) if include_unsafe else None

    for _ in range(Sys.num_states()):
        aut.new_state()
    aut.set_init_state(Sys.get_init_state_number())

    for idx, src, dst, cond, _acc in edges:
        level = edge_level(idx, envp)
        if level == 3 and not include_unsafe:
            continue
        guard = cond
        if level == 3:
            guard &= unsafe_v
        elif level == 2:
            guard &= colive_v
        elif level == 1:
            guard &= dlive_v
        if idx in changed:
            guard &= changed_v
        aut.new_edge(src, dst, guard)

    aut.purge_unreachable_states()
    try:
        aut.purge_dead_states()
    except Exception:
        pass
    return aut


def minimize_dot_automaton(aut):
    """Minimize a DOT automaton, preferring monitor minimization."""
    try:
        return spot.minimize_monitor(aut)
    except Exception:
        pass
    try:
        return spot.postprocess(aut, "Monitor", "Small", "High")
    except Exception:
        pass
    return minimize_automaton(aut)


def _viz_ap_var(aut, name: str):
    """Return the BDD variable for ``name``, or None if unregistered."""
    d = aut.get_dict()
    for a in aut.ap():
        if str(a) == name:
            return buddy.bdd_ithvar(d.varnum(a))
    return None


def _without_viz_aps(aut, cond):
    """Existentially quantify out auxiliary ``__viz_*`` APs for display labels.

    BuDDy's ``bdd_exist(r, var)`` quantifies the variables in ``var`` out of
    ``r`` (formula first, variable cube second).
    """
    cube = None
    for name in _VIZ_APS:
        v = _viz_ap_var(aut, name)
        if v is None:
            continue
        cube = v if cube is None else (cube & v)
    if cube is None:
        return cond
    return buddy.bdd_exist(cond, cube)


def _cond_forces_viz_ap(aut, cond, name: str) -> bool:
    """True if every satisfying assignment of ``cond`` sets ``name`` true."""
    v = _viz_ap_var(aut, name)
    if v is None:
        return False
    return (cond & buddy.bdd_not(v)) == buddy.bddfalse


def _level_and_changed_from_cond(aut, cond) -> Tuple[int, bool]:
    """Decode category / change flags from auxiliary APs on ``cond``."""
    changed = _cond_forces_viz_ap(aut, cond, _VIZ_AP_CHANGED)
    if _cond_forces_viz_ap(aut, cond, _VIZ_AP_UNSAFE):
        return 3, changed
    if _cond_forces_viz_ap(aut, cond, _VIZ_AP_COLIVE):
        return 2, changed
    if _cond_forces_viz_ap(aut, cond, _VIZ_AP_DLIVE):
        return 1, changed
    return 0, changed


def _strip_viz_tokens_from_label(label: str) -> str:
    """Fallback string cleanup for any residual ``__viz_*`` tokens in a label.

    Disjunctive actions (from minimized/merged edges) are joined with commas,
    e.g. ``up | enter`` → ``up, enter``.
    """
    s = label
    for name in _VIZ_APS:
        s = re.sub(rf"\b{re.escape(name)}\b", "", s)
    # Tidy after deletions: "( & up)", "up & ", " | ", empty parens, etc.
    s = re.sub(r"\(\s*&", "(", s)
    s = re.sub(r"&\s*\)", ")", s)
    s = re.sub(r"^\s*&\s*", "", s)
    s = re.sub(r"\s*&\s*$", "", s)
    s = re.sub(r"\s*&\s*&\s*", " & ", s)
    s = re.sub(r"\(\s*\)", "", s)
    s = re.sub(r"\s*\|\s*", " | ", s)
    s = re.sub(r"(\|\s*)+", "| ", s)
    s = re.sub(r"^\s*\|\s*", "", s)
    s = re.sub(r"\s*\|\s*$", "", s)
    s = re.sub(r"\s+&\s+", " & ", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\(\s*", "(", s)
    s = re.sub(r"\s*\)", ")", s)
    # Group merged exclusive-AP actions with commas instead of pipes.
    if "|" in s:
        parts = [p.strip().strip("()") for p in s.split("|")]
        parts = [p for p in parts if p]
        s = ", ".join(parts)
    else:
        s = s.strip("()")
    return s if s else "1"


def emit_assumption_dot(
    Sys,
    edges,
    envp: EnvTriple,
    assumption_idx: Optional[int] = None,
    orig_env: Optional[EnvTriple] = None,
    mark_changes: bool = True,
    include_unsafe: bool = False,
) -> str:
    """Minimized DOT for Sys under ``envp``.

    Colors: unconstrained=black, co-live=orange, dual-live=blue. Unsafe edges
    are omitted unless ``include_unsafe``, in which case they are red. When
    ``mark_changes`` is True and ``orig_env`` is given, edges whose category
    differs from ``orig_env`` are dotted.
    """
    aut = build_dot_automaton(
        Sys,
        edges,
        envp,
        orig_env=orig_env,
        mark_changes=mark_changes,
        include_unsafe=include_unsafe,
    )
    aut = minimize_dot_automaton(aut)

    if include_unsafe:
        colors = "unconstrained=black; co-live=orange; dual-live=blue; unsafe=red"
    else:
        colors = "unconstrained=black; co-live=orange; dual-live=blue (unsafe omitted)"
    if assumption_idx is None:
        legend = f"environment\\n{colors}"
    elif mark_changes and orig_env is not None:
        legend = (
            f"assumption {assumption_idx}\\n{colors}; dotted=changed vs --env"
        )
    else:
        legend = f"assumption {assumption_idx}\\n{colors}"

    start = aut.get_init_state_number()
    lines = [
        'digraph "" {',
        "  rankdir=LR",
        f'  label="{legend}"',
        '  labelloc="t"',
        '  node [shape="box",style="rounded",width="0.5"]',
        '  I [label="", style=invis, width=0]',
        f"  I -> {start}",
    ]
    for s in range(aut.num_states()):
        lines.append(f'  {s} [label="{s}"]')

    for s in range(aut.num_states()):
        for e in aut.out(s):
            level, is_changed = _level_and_changed_from_cond(aut, e.cond)
            # Strip __viz_* APs in the BDD so disjunctive labels like
            # (__viz_changed & up) | (__viz_changed & enter) become "up, enter".
            label = positive_label_from_bdd(aut, _without_viz_aps(aut, e.cond))
            label = _strip_viz_tokens_from_label(label)
            style = "dotted" if is_changed else "solid"
            color = _LEVEL_COLOR[level]
            attrs = [
                f'label="{label}"',
                f'color="{color}"',
                f'style="{style}"',
            ]
            lines.append(f"  {s} -> {e.dst} [" + ", ".join(attrs) + "]")

    lines.append("}")
    return "\n".join(lines) + "\n"


def _run_compute_teed(cmd: Sequence[str]) -> Tuple[int, str]:
    """Run computeRobustness, tee stdout to the terminal, return (rc, text)."""
    p = subprocess.Popen(
        list(cmd),
        stdout=subprocess.PIPE,
        stderr=None,
        bufsize=0,
    )
    assert p.stdout is not None
    captured = io.BytesIO()
    tee_error: List[BaseException] = []

    def tee() -> None:
        try:
            while True:
                chunk = p.stdout.read(4096)
                if not chunk:
                    break
                captured.write(chunk)
                try:
                    sys.stdout.buffer.write(chunk)
                    sys.stdout.buffer.flush()
                except BrokenPipeError:
                    pass
        except BaseException as exc:  # noqa: BLE001
            tee_error.append(exc)

    reader = threading.Thread(target=tee, name="computeRobustness-tee", daemon=True)
    reader.start()
    rc = p.wait()
    reader.join()
    if tee_error:
        raise tee_error[0]
    return rc, captured.getvalue().decode("utf-8", errors="replace")


def export_delta(
    delta_text: str,
    Sys,
    edges,
    output_dir: str,
    write_hoa: bool,
    write_dot: bool,
    orig_env: Optional[EnvTriple],
    include_unsafe: bool = False,
) -> int:
    """Write HOA and/or DOT files for each parsed Δ member. Return count written."""
    assumptions = parse_delta_text(delta_text)
    if not assumptions:
        print("no robust assumptions found; nothing to export", file=sys.stderr)
        return 0

    os.makedirs(output_dir, exist_ok=True)
    n = 0
    for i, assump in enumerate(assumptions):
        envp = assumption_to_envp(assump, Sys, edges)
        if write_hoa:
            aut = build_env_automaton(Sys, edges, envp)
            aut = minimize_automaton(aut)
            hoa = strip_negative_guards_hoa(aut.to_str("hoa"))
            if not hoa.endswith("\n"):
                hoa += "\n"
            path = os.path.join(output_dir, f"env_{i}.hoa")
            with open(path, "w", encoding="utf-8") as f:
                f.write(hoa)
            print(f"Wrote {path} ({aut.num_states()} states)", file=sys.stderr)
            n += 1
        if write_dot:
            dot = emit_assumption_dot(
                Sys,
                edges,
                envp,
                i,
                orig_env=orig_env,
                mark_changes=True,
                include_unsafe=include_unsafe,
            )
            path = os.path.join(output_dir, f"env_{i}.dot")
            with open(path, "w", encoding="utf-8") as f:
                f.write(dot)
            print(f"Wrote {path}", file=sys.stderr)
            n += 1
    return n


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Validate env/sys inputs, run computeRobustness.py, and optionally "
            "export each Δ member as minimized HOA and/or colored DOT."
        )
    )
    parser.add_argument(
        "--sys",
        required=True,
        nargs="+",
        help="One or more system automata files in HOA format (space-separated)",
    )
    group = parser.add_mutually_exclusive_group(required=False)
    group.add_argument("--spec", help="Specification automaton file in HOA format")
    group.add_argument("--ltl", help="LTL formula as specification (string in quotes)")
    parser.add_argument(
        "--env",
        metavar="FILE",
        default=None,
        help=(
            "Environment HOA overlay (same state space as --sys; tags "
            "{0}=unsafe, {1}=co-live, {2}=dual-live). Bounds relaxations from above."
        ),
    )
    parser.add_argument(
        "--env-min",
        metavar="FILE",
        nargs="+",
        default=None,
        help=(
            "One or more minimum assumption HOA overlays (same format as "
            "--env). Several files are combined by union into a single "
            "env_min (passed through to computeRobustness.py)."
        ),
    )
    parser.add_argument(
        "--env-max",
        metavar="FILE",
        nargs="+",
        default=None,
        help=(
            "One or more maximum assumption HOA overlays (same format as "
            "--env). Several files are combined by intersection -- together "
            "with --env, if given -- into a single env_max (passed through "
            "to computeRobustness.py). Bounds the search only; not used as "
            "the reference for change highlighting."
        ),
    )
    parser.add_argument(
        "--dualize",
        action="store_true",
        help="Use the dualize search strategy (passed as --method dualize).",
    )
    parser.add_argument(
        "--max_size",
        type=int,
        default=None,
        help="Limit the size of Δ (passed to computeRobustness.py)",
    )
    parser.add_argument(
        "--include-invalid",
        action="store_true",
        help="Include invalid (non-implementable) environments in Δ",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable computeRobustness.py debug logging to log/",
    )
    parser.add_argument(
        "--hoa",
        action="store_true",
        help="Write a minimized HOA per Δ member under -o/--output (default out/)",
    )
    parser.add_argument(
        "--dot",
        action="store_true",
        help=(
            "Write a minimized DOT per Δ member under -o/--output "
            "(unsafe edges omitted unless --include-unsafe; category colors; "
            "dotted=changed vs --env)"
        ),
    )
    parser.add_argument(
        "--include-unsafe",
        action="store_true",
        help=(
            "With --dot / --viz-env, draw unsafe edges in red instead of "
            "omitting them. Has no effect on --hoa."
        ),
    )
    parser.add_argument(
        "--viz-env",
        action="store_true",
        help=(
            "Print a minimized category-colored DOT of --env to stdout "
            "(requires --sys and --env; unsafe edges omitted unless "
            "--include-unsafe; no change highlighting; does not run "
            "computeRobustness)"
        ),
    )
    parser.add_argument(
        "-o",
        "--output",
        default="out",
        metavar="DIR",
        help="Output directory for --hoa / --dot files (default: out/)",
    )

    args = parser.parse_args(argv)

    if not args.viz_env and args.spec is None and args.ltl is None:
        parser.error("one of --spec or --ltl is required (unless using --viz-env)")
    if args.viz_env and args.env is None:
        parser.error("--viz-env requires --env")

    for p in args.sys:
        if not os.path.isfile(p):
            print(f"error: system HOA not found: {p}", file=sys.stderr)
            return 1
    if args.spec is not None and not os.path.isfile(args.spec):
        print(f"error: spec HOA not found: {args.spec}", file=sys.stderr)
        return 1
    if args.env is not None and not os.path.isfile(args.env):
        print(f"error: env HOA not found: {args.env}", file=sys.stderr)
        return 1
    if args.env_min is not None:
        for p in args.env_min:
            if not os.path.isfile(p):
                print(f"error: env-min HOA not found: {p}", file=sys.stderr)
                return 1
    if args.env_max is not None:
        for p in args.env_max:
            if not os.path.isfile(p):
                print(f"error: env-max HOA not found: {p}", file=sys.stderr)
                return 1
    if not args.viz_env and not _COMPUTE.is_file():
        print(f"error: missing computeRobustness.py at {_COMPUTE}", file=sys.stderr)
        return 1

    try:
        Sys = load_sys(args.sys)
    except Exception as exc:
        print(f"error: failed to load --sys: {exc}", file=sys.stderr)
        return 1

    edges = enumerate_edges(Sys)

    # 3. Exclusive APs on the system.
    try:
        require_exclusive_aps(Sys, what="system")
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    # 1. Validate env / env-min / env-max overlay format.
    env: Optional[EnvTriple] = None
    try:
        if args.env is not None:
            env = validate_env_overlay(args.env, Sys, edges, what="--env")
        if args.env_min is not None:
            for p in args.env_min:
                validate_env_overlay(p, Sys, edges, what="--env-min")
        if args.env_max is not None:
            for p in args.env_max:
                validate_env_overlay(p, Sys, edges, what="--env-max")
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    # --viz-env: print the environment DOT and exit (no robustness run).
    if args.viz_env:
        assert env is not None
        sys.stdout.write(
            emit_assumption_dot(
                Sys,
                edges,
                env,
                assumption_idx=None,
                mark_changes=False,
                include_unsafe=args.include_unsafe,
            )
        )
        return 0

    # 2. Sys under --env must satisfy the property.
    if args.env is not None:
        try:
            Spec = load_spec(args.spec, args.ltl)
        except Exception as exc:
            print(f"error: failed to load specification: {exc}", file=sys.stderr)
            return 1
        set_system(Sys)   # install Sys as the system the library works on
        if not checkRobustness(Sys, Spec, env):
            print(
                "error: the system does not satisfy the given property "
                "under the restrictions of --env",
                file=sys.stderr,
            )
            return 1

    # 4. Hand args to computeRobustness.py and show its output.
    cmd: List[str] = [sys.executable, str(_COMPUTE), "--sys", *args.sys]
    if args.spec is not None:
        cmd += ["--spec", args.spec]
    else:
        cmd += ["--ltl", args.ltl]
    if args.env is not None:
        cmd += ["--env", args.env]
    if args.env_min is not None:
        cmd += ["--env-min", *args.env_min]
    if args.env_max is not None:
        cmd += ["--env-max", *args.env_max]
    if args.dualize:
        cmd += ["--method", "dualize"]
    if args.max_size is not None:
        cmd += ["--max_size", str(args.max_size)]
    if args.include_invalid:
        cmd.append("--include-invalid")
    if args.debug:
        cmd.append("--debug")
    # Multi-file --sys was composed with exclusive-ap above; pass the flag so
    # computeRobustness builds the same product.
    if len(args.sys) > 1:
        cmd.append("--exclusive-ap")

    rc, delta_text = _run_compute_teed(cmd)
    if rc != 0:
        print(f"error: computeRobustness.py failed (exit {rc})", file=sys.stderr)
        return rc if rc > 0 else 1

    # 5 / 6. Optional HOA / DOT export.
    if args.hoa or args.dot:
        try:
            export_delta(
                delta_text,
                Sys,
                edges,
                args.output,
                write_hoa=args.hoa,
                write_dot=args.dot,
                orig_env=env,
                include_unsafe=args.include_unsafe,
            )
        except Exception as exc:
            print(f"error: failed to export Δ: {exc}", file=sys.stderr)
            return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
