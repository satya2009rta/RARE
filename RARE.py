#!/usr/bin/env python3
"""Command line interface of RARE."""

import argparse
import os
import sys

import spot

import library as lib


# ---------- Argument parsing ----------
def build_parser():
    parser = argparse.ArgumentParser(
        description="Compute the robustness of a system against relaxations of an assumption, "
                    "or compare the robustness of two systems or two specifications."
    )
    parser.add_argument(
        "--sys",
        required=True,
        nargs="+",
        metavar="FILE",
        help="system as one or more HOA files, composed by synchronous product",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--spec",
        metavar="FILE",
        help="specification as a HOA file",
    )
    group.add_argument(
        "--ltl",
        metavar="FORMULA",
        help="specification as an LTL formula",
    )
    parser.add_argument(
        "--assumption",
        metavar="FILE",
        default=None,
        help="assumption as a HOA file over the states and labels of the system, whose edges are "
             "marked {0} (unsafe), {1} (co-live), or {2} (dual-live); by default, every transition "
             "is unsafe",
    )
    parser.add_argument(
        "--bound",
        metavar="FILE",
        nargs="+",
        default=None,
        help="relaxation bound as one or more HOA files in the same format; by default, every "
             "transition may become unconstrained",
    )

    compare = parser.add_mutually_exclusive_group()
    compare.add_argument(
        "--compare-sys",
        dest="compareSys",
        metavar="FILE",
        nargs="+",
        default=None,
        help="compare the robustness with that of a second system",
    )
    compare.add_argument(
        "--compare-spec",
        dest="compareSpec",
        metavar="FILE",
        default=None,
        help="compare the robustness with that of a second specification given as a HOA file",
    )
    compare.add_argument(
        "--compare-ltl",
        dest="compareLtl",
        metavar="FORMULA",
        default=None,
        help="compare the robustness with that of a second specification given as an LTL formula",
    )

    parser.add_argument(
        "--compare-full",
        action="store_true",
        help="compute both robustness sets completely before comparing them",
    )
    parser.add_argument(
        "--method",
        choices=["top-down", "dualize"],
        default="top-down",
        help="algorithm: top-down (Algorithm 1) or dualize (Algorithm 2)",
    )
    parser.add_argument(
        "--exclusive-ap",
        action="store_true",
        help="compose several --sys files with the exclusive-ap option of Spot",
    )
    parser.add_argument(
        "--max-size",
        dest="max_size",
        type=int,
        default=None,
        help="stop after this many maximal relaxations",
    )
    parser.add_argument(
        "--include-invalid",
        action="store_true",
        help="also report invalid maximal relaxations",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="write debug information to the folder log/",
    )
    return parser


# ---------- Loading ----------
def load_system(paths, exclusive_ap, tag=""):
    """Load the system HOA files and compose them with a synchronous product."""
    sys_auts = [next(iter(spot.automata(f))) for f in paths]
    lib.dprint(f"[main] Loaded {len(sys_auts)} system automata{tag}. Taking product...")
    Sys = sys_auts[0]
    for aut in sys_auts[1:]:
        if exclusive_ap:
            Sys = spot.product(Sys, aut, options="exclusive-ap")
        else:
            Sys = spot.product(Sys, aut)
    if lib.DEBUG:
        with open(os.path.join("log", f"sys{tag}.hoa"), "w") as f:
            f.write(Sys.to_str())
        lib.dprint(f"[main] System automaton{tag} has {Sys.num_states()} states "
                   f"and {Sys.num_edges()} edges.")
    return Sys


def load_spec(spec_path, ltl, tag=""):
    """Load the specification and negate it (robustness is checked by product emptiness)."""
    if spec_path:
        lib.dprint(f"[main] Loading specification automaton{tag} from file: {spec_path}")
        Spec = spot.complement(next(iter(spot.automata(spec_path))))
        lib.dprint(f"[main] (Complemented) specification automaton{tag} has "
                   f"{Spec.num_states()} states and {Spec.num_edges()} edges.")
    elif ltl:
        lib.dprint(f"[main] Parsing LTL formula{tag}: {ltl}")
        formula = spot.formula(f"!({ltl})")  # use negated formula
        lib.dprint(f"[main] Translating LTL formula{tag}: {formula}")
        Spec = spot.translate(formula)
        lib.dprint(f"[main] Specification automaton{tag} has {Spec.num_states()} "
                   f"states and {Spec.num_edges()} edges.")
    else:
        raise ValueError("You must provide either --spec (HOA file) or --ltl (formula).")
    if lib.DEBUG:
        with open(os.path.join("log", f"spec{tag}.hoa"), "w") as f:
            f.write(Spec.to_str())
    return Spec


def parse_bounds(Sys, edges, args):
    """Parse the assumption and the relaxation bound for Sys."""
    env = lib.parse_env_hoa(args.assumption, Sys, edges)
    env_min = lib.parse_env_hoas(args.bound, Sys, edges, lib.join_envs)
    env_max = lib.meet_envs([env])
    lib.check_env_bounds(env_min, env_max, edges, Sys)
    return env, env_min, env_max


# ---------- Driving one robustness computation ----------
def make_side(name, desc, Sys, Spec, args, tag=""):
    """Set up the robustness computation for one system and one specification."""
    edges = lib.set_system(Sys)
    env, env_min, env_max = parse_bounds(Sys, edges, args)

    if lib.DEBUG:
        for label, e in (("assumption", env), ("bound", env_min)):
            if e is None:
                lib.dprint(f"\n[main] {label}{tag}: none")
            else:
                lib.dprint(f"\n[main] {label}{tag}:")
                lib.print_env(e, edges, Sys, lib.log_file)
        if args.include_invalid:
            lib.dprint("\n[main] Including invalid relaxations.")

    search_iter = (lib.computeRobustness_dualize_iter if args.method == "dualize"
                   else lib.computeRobustness_iter)
    return lib.ComparisonSide(
        name, desc, Sys, Spec, edges,
        search=lambda: search_iter(Sys, Spec, env_max, env_min,
                                   max_size=args.max_size,
                                   include_invalid=args.include_invalid,
                                   label=tag),
        env=env, env_min=env_min, env_max=env_max,
        include_invalid=args.include_invalid)


# ---------- Main ----------
def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)

    lib.DEBUG = args.debug
    if lib.DEBUG:
        os.makedirs("log", exist_ok=True)
        for f in os.listdir("log"):
            os.remove(os.path.join("log", f))
        log_path = os.path.join("log", "debug.log")
        lib.log_file = open(log_path, "w")
        lib.dprint(f"[main] Debug logging enabled. Log file: {log_path}")

    comparing = (args.compareSys is not None
                 or args.compareSpec is not None
                 or args.compareLtl is not None)

    try:
        if not comparing:
            run_single(args)
        elif args.compareSys is not None:
            run_compare_sys(args)
        else:
            run_compare_spec(args)
    except ValueError as e:
        sys.exit(f"error: {e}")
    finally:
        if lib.log_file is not None:
            lib.log_file.close()
    return 0


def run_single(args):
    """Compute and print the robustness Δ for one system and one specification."""
    Sys = load_system(args.sys, args.exclusive_ap)
    Spec = load_spec(args.spec, args.ltl)
    side = make_side("Δ", "", Sys, Spec, args)
    Delta = set(side.run_to_completion())
    lib.dprint(f"\n[main] Computation complete. Found {len(Delta)} maximal relaxations.")

    if lib.DEBUG:
        with open(os.path.join("log", "robustness.txt"), "w") as f:
            lib.print_robustness(Delta, side.edges, Sys, file=f, env=side.env)

    lib.print_robustness(Delta, side.edges, Sys, env=side.env)


def run_compare_sys(args):
    """Compare the robustness of two systems for the same specification and assumption."""
    Spec = load_spec(args.spec, args.ltl)

    sides = []
    for name, desc, paths in (
            ("Sys1", f"system {name_of(args.sys)} (--sys)", args.sys),
            ("Sys2", f"system {name_of(args.compareSys)} (--compare-sys)", args.compareSys)):
        Sys = load_system(paths, args.exclusive_ap, tag="_" + name)
        try:
            sides.append(make_side(name, desc, Sys, Spec, args, tag=" " + name))
        except ValueError as e:
            raise ValueError(f"{desc}: {e}")

    report_comparison(args, *sides)


def run_compare_spec(args):
    """Compare the robustness of two specifications for the same system and assumption."""
    Sys = load_system(args.sys, args.exclusive_ap)

    def describe(spec_path, ltl, flag):
        what = name_of([spec_path]) if spec_path else f"'{ltl}'"
        return f"specification {what} ({flag})"

    sides = []
    for name, desc, spec_path, ltl in (
            ("Spec1", describe(args.spec, args.ltl,
                               "--spec" if args.spec else "--ltl"), args.spec, args.ltl),
            ("Spec2", describe(args.compareSpec, args.compareLtl,
                               "--compare-spec" if args.compareSpec else "--compare-ltl"),
             args.compareSpec, args.compareLtl)):
        Spec = load_spec(spec_path, ltl, tag="_" + name)
        sides.append(make_side(name, desc, Sys, Spec, args, tag=" " + name))

    report_comparison(args, *sides)


def report_comparison(args, sideA, sideB):
    """Compare the two sides and print the result."""
    for side in (sideA, sideB):
        print(f"[main] {side.name} = {side.desc}")
    result = lib.compare_robustness(sideA, sideB, early=not args.compare_full)
    if lib.DEBUG:
        with open(os.path.join("log", "comparison.txt"), "w") as f:
            lib.print_comparison(sideA, sideB, result, file=f)
        lib.dprint(f"\n[main] Verdict: {result.verdict}.")
    lib.print_comparison(sideA, sideB, result)


def name_of(paths):
    """Short label for a list of files: the basenames, joined with '+'."""
    return "'" + "+".join(os.path.basename(p) for p in paths) + "'"


if __name__ == "__main__":
    sys.exit(main())
