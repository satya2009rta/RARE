#!/usr/bin/env python3
"""Command line front end for the robustness computation.

Computes the robustness Δ of a controller against relaxations of an environmental
assumption, and -- with --compareSys / --compareSpec -- compares the robustness of
two systems or of two specifications (Defs. 8 and 9 of the paper).

All of the actual work lives in `robustness.py`; this file only parses arguments,
loads automata and prints results.

    python computeRobustness.py --sys system.hoa --ltl 'G(a -> Fb)' --env env.hoa

See README.md for the full argument list and the environment HOA format.
"""

import argparse
import os
import sys

import spot

import robustness as rb


# ---------- Argument parsing ----------
def build_parser():
    parser = argparse.ArgumentParser(
        description="Compute robustness Δ(system, spec, controller, env, env_min, env_max), "
                    "or compare the robustness of two systems / two specifications"
    )
    parser.add_argument(
        "--sys",
        required=True,
        nargs="+",
        help="One or more system automata files in HOA format (space-separated)",
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--spec",
        help="Specification automaton file in HOA format",
    )
    group.add_argument(
        "--ltl",
        help="LTL formula as specification (string in quotes)",
    )
    parser.add_argument(
        "--env",
        metavar="FILE",
        default=None,
        help="HOA file specifying the original assumption env, which bounds the explored relaxations "
             "from above. The automaton uses the system's APs and state numbering; edges are tagged "
             "with acceptance-set marks {0}=unsafe, {1}=co-live, {2}=dual-live (see the README). "
             "When given, each robust assumption is printed together with its changes w.r.t. "
             "this assumption (which transitions moved to which category). "
             "If omitted, env=None (no upper bound).",
    )
    parser.add_argument(
        "--env-min",
        metavar="FILE",
        nargs="+",
        default=None,
        help="One or more HOA files (space-separated) specifying minimum assumptions, each bounding the "
             "explored relaxations from below (same HOA format as --env). Several files are combined by "
             "componentwise UNION into a single env_min, the weakest assumption respecting all of them. "
             "If omitted, env_min=None (the empty assumption).",
    )
    parser.add_argument(
        "--env-max",
        metavar="FILE",
        nargs="+",
        default=None,
        help="One or more HOA files (space-separated) specifying maximum assumptions, each bounding the "
             "explored relaxations from above like --env (same HOA format). Several files are combined by "
             "componentwise INTERSECTION -- together with --env, if given -- into a single env_max, the "
             "strongest assumption respecting all of them. Unlike --env this only bounds the search; it is "
             "not used as the reference for the printed changes. If omitted, only --env bounds from above.",
    )

    # ---- Comparison mode: exactly one of the two comparisons at a time ----
    compare = parser.add_mutually_exclusive_group()
    compare.add_argument(
        "--compareSys", "--compare-sys",
        dest="compareSys",
        metavar="FILE",
        nargs="+",
        default=None,
        help="Compare the robustness of two systems, holding the specification and the assumption "
             "fixed (Def. 8). Takes the second system as one or more HOA files, composed exactly like "
             "--sys. Δ is computed for --sys and for --compareSys, and the two are compared.",
    )
    compare.add_argument(
        "--compareSpec", "--compare-spec",
        dest="compareSpec",
        metavar="FILE",
        default=None,
        help="Compare the robustness of two specifications, holding the system and the assumption "
             "fixed (Def. 9). Takes the second specification as a HOA file. Δ is computed for "
             "--spec/--ltl and for this one, and the two are compared.",
    )
    compare.add_argument(
        "--compareLtl", "--compare-ltl",
        dest="compareLtl",
        metavar="FORMULA",
        default=None,
        help="Like --compareSpec, but gives the second specification as an LTL formula "
             "(string in quotes) instead of a HOA file.",
    )

    parser.add_argument(
        "--compare-full",
        action="store_true",
        help="In comparison mode, compute both robustness sets Δ completely before comparing. "
             "By default the two searches are interleaved and stopped as soon as the verdict is "
             "settled, which is faster but can leave both Δ's partial; use this when you want to "
             "see the full Δ of each side as well as the verdict.",
    )
    parser.add_argument(
        "--exclusive-ap",
        action="store_true",
        help="Use the 'exclusive-ap' option when composing multiple --sys automata. "
             "If omitted, a plain product is taken.",
    )
    parser.add_argument(
        "--max_size",
        type=int,
        default=None,
        help="Limit the size of Δ (for testing)",
    )
    parser.add_argument(
        "--include-invalid",
        action="store_true",
        help="Include invalid (non-implementable) environments in the robustness set",
    )
    parser.add_argument(
        "--method",
        choices=["bfs", "dualize"],
        default="bfs",
        help="Robustness search strategy. 'bfs' (default) is the bottom-up "
             "algorithm; 'dualize' is an output-sensitive method that searches "
             "the robustness frontier directly via monotone dualization, faster "
             "when the relaxation space is large but the robustness set Δ is "
             "small. Both return the same Δ.",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable debug printing of algorithm steps and HOA files to folder log/",
    )
    return parser


# ---------- Loading ----------
def load_system(paths, exclusive_ap, tag=""):
    """Load the system HOA files and compose them with a synchronous product."""
    sys_auts = [next(iter(spot.automata(f))) for f in paths]
    rb.dprint(f"[main] Loaded {len(sys_auts)} system automata{tag}. Taking product...")
    Sys = sys_auts[0]
    for aut in sys_auts[1:]:
        if exclusive_ap:
            Sys = spot.product(Sys, aut, options="exclusive-ap")
        else:
            Sys = spot.product(Sys, aut)
    if rb.DEBUG:
        with open(os.path.join("log", f"sys{tag}.hoa"), "w") as f:
            f.write(Sys.to_str())
        rb.dprint(f"[main] System automaton{tag} has {Sys.num_states()} states "
                  f"and {Sys.num_edges()} edges.")
    return Sys


def load_spec(spec_path, ltl, tag=""):
    """Load the specification and negate/complement it (we check product emptiness)."""
    if spec_path:
        rb.dprint(f"[main] Loading specification automaton{tag} from file: {spec_path}")
        # complement the spec as we check emptiness of product with negated spec
        Spec = spot.complement(next(iter(spot.automata(spec_path))))
        rb.dprint(f"[main] (Complemented) specification automaton{tag} has "
                  f"{Spec.num_states()} states and {Spec.num_edges()} edges.")
    elif ltl:
        rb.dprint(f"[main] Parsing LTL formula{tag}: {ltl}")
        formula = spot.formula(f"!({ltl})")  # use negated formula
        rb.dprint(f"[main] Translating LTL formula{tag}: {formula}")
        Spec = spot.translate(formula)
        rb.dprint(f"[main] Specification automaton{tag} has {Spec.num_states()} "
                  f"states and {Spec.num_edges()} edges.")
    else:
        raise ValueError("You must provide either --spec (HOA file) or --ltl (formula).")
    if rb.DEBUG:
        with open(os.path.join("log", f"spec{tag}.hoa"), "w") as f:
            f.write(Spec.to_str())
    return Spec


def parse_bounds(Sys, edges, args):
    """Build the (env, env_min, env_max) triple for `Sys` from the CLI files.

    None means "no such bound".
      * env: the single original assumption. It bounds the search from above and
        is the reference for the printed "Changes w.r.t. env" block.
      * env_min: the union (join) of the --env-min files -- an assumption must be
        at least as strong as every one of them, i.e. ⪰ their join.
      * env_max: the intersection (meet) of the --env-max files and env -- an
        assumption must be at most as strong as every one of them, i.e. ⪯ their meet.
    The files are matched against `Sys` by (source, label, destination), so in
    comparison mode this is redone for each system.
    """
    env = rb.parse_env_hoa(args.env, Sys, edges)
    env_min = rb.parse_env_hoas(args.env_min, Sys, edges, rb.join_envs)
    env_max = rb.meet_envs([rb.parse_env_hoas(args.env_max, Sys, edges, rb.meet_envs), env])

    # An empty search box is an input error, not something to silently work around.
    rb.check_env_bounds(env_min, env_max, edges, Sys)
    return env, env_min, env_max


# ---------- Driving one robustness computation ----------
def make_side(name, desc, Sys, Spec, args, tag=""):
    """Set up one robustness computation: bounds, edge tables and the Δ search.

    Returns a `robustness.ComparisonSide`, which holds everything the search needs
    and pulls Δ from it one element at a time. A single (non-comparison) run just
    drives that side to completion.
    """
    edges = rb.set_system(Sys)
    env, env_min, env_max = parse_bounds(Sys, edges, args)

    if rb.DEBUG:
        for label, e in (("env", env), ("env_min", env_min), ("env_max", env_max)):
            if e is None:
                rb.dprint(f"\n[main] {label}{tag}: none")
            else:
                rb.dprint(f"\n[main] {label}{tag}:")
                rb.print_env(e, edges, Sys, rb.log_file)
        if args.include_invalid:
            rb.dprint("\n[main] Including invalid (non-implementable) environments "
                      "in the robustness set.")

    search_iter = (rb.computeRobustness_dualize_iter if args.method == "dualize"
                   else rb.computeRobustness_iter)
    return rb.ComparisonSide(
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

    # Enable global debug logging and set up the log file/folder if requested.
    rb.DEBUG = args.debug
    if rb.DEBUG:
        os.makedirs("log", exist_ok=True)
        for f in os.listdir("log"):
            os.remove(os.path.join("log", f))
        log_path = os.path.join("log", "debug.log")
        rb.log_file = open(log_path, "w")
        rb.dprint(f"[main] Debug logging enabled. Log file: {log_path}")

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
        if rb.log_file is not None:
            rb.log_file.close()
    return 0


def run_single(args):
    """Compute and print Δ for one system and one specification."""
    Sys = load_system(args.sys, args.exclusive_ap)
    Spec = load_spec(args.spec, args.ltl)
    side = make_side("Δ", "", Sys, Spec, args)
    Delta = set(side.run_to_completion())
    rb.dprint(f"\n[main] Computation complete. Found {len(Delta)} robust assumptions.")

    if rb.DEBUG:
        with open(os.path.join("log", "robustness.txt"), "w") as f:
            rb.print_robustness(Delta, side.edges, Sys, file=f, env=side.env)

    # With an original assumption (--env) given, each robust assumption is
    # additionally reported as the change to it.
    rb.print_robustness(Delta, side.edges, Sys, env=side.env)


def run_compare_sys(args):
    """Compare the robustness of two systems against a common spec and assumption (Def. 8)."""
    Spec = load_spec(args.spec, args.ltl)

    sides = []
    for name, desc, paths in (
            ("A", f"system {name_of(args.sys)} (--sys)", args.sys),
            ("B", f"system {name_of(args.compareSys)} (--compareSys)", args.compareSys)):
        Sys = load_system(paths, args.exclusive_ap, tag="_" + name)
        try:
            sides.append(make_side(name, desc, Sys, Spec, args, tag=" " + name))
        except ValueError as e:
            raise ValueError(f"{desc}: {e}")

    report_comparison(args, *sides)


def run_compare_spec(args):
    """Compare the robustness of two specs against a common system and assumption (Def. 9)."""
    Sys = load_system(args.sys, args.exclusive_ap)

    def describe(spec_path, ltl, flag):
        what = name_of([spec_path]) if spec_path else f"'{ltl}'"
        return f"specification {what} ({flag})"

    sides = []
    for name, desc, spec_path, ltl in (
            ("A", describe(args.spec, args.ltl,
                           "--spec" if args.spec else "--ltl"), args.spec, args.ltl),
            ("B", describe(args.compareSpec, args.compareLtl,
                           "--compareSpec" if args.compareSpec else "--compareLtl"),
             args.compareSpec, args.compareLtl)):
        Spec = load_spec(spec_path, ltl, tag="_" + name)
        sides.append(make_side(name, desc, Sys, Spec, args, tag=" " + name))

    report_comparison(args, *sides)


def report_comparison(args, sideA, sideB):
    """Compare two sides and print the result (also to log/ in debug mode).

    The two Δ searches run inside compare_robustness: by default interleaved and
    stopped as soon as the verdict is settled, or both in full with --compare-full.
    """
    for side in (sideA, sideB):
        print(f"[main] {side.name} = {side.desc}")
    result = rb.compare_robustness(sideA, sideB, early=not args.compare_full)
    if rb.DEBUG:
        with open(os.path.join("log", "comparison.txt"), "w") as f:
            rb.print_comparison(sideA, sideB, result, file=f)
        rb.dprint(f"\n[main] Verdict: {result.verdict}.")
    rb.print_comparison(sideA, sideB, result)


def name_of(paths):
    """Short label for a list of files: the basenames, joined with '+'."""
    return "'" + "+".join(os.path.basename(p) for p in paths) + "'"


if __name__ == "__main__":
    sys.exit(main())
