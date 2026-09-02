"""Robustness of a controller against relaxations of an environmental assumption.

This module is the library behind the ``computeRobustness.py`` command line tool:
it holds everything except argument parsing, so the same functions can be reused
by the helper scripts in ``scripts/`` and by other tooling.

An *assumption* is a cumulative triple ``(U, C, D)`` of edge-index sets with
``U ⊆ C ⊆ D`` (unsafe ⊆ co-live ⊆ dual-live), ordered by componentwise
containment: ``env1 ⪯ env2`` ("env1 is a relaxation of / weaker than env2") iff
every component of env1 is contained in the corresponding component of env2.

Contents:
  * edge enumeration and the module-level view of the current system
    (``set_system``, ``all_edges``, ``edges_by_src``);
  * the assumption lattice (``env_level``, ``join_envs``, ``meet_envs``);
  * the robustness check for one assumption (``checkRobustness``);
  * the two searches for Δ (``computeRobustness``, ``computeRobustness_dualize``);
  * printing (``print_env``, ``print_robustness``, ``env_changes``);
  * environment HOA files (``parse_env_hoa``, ``parse_env_hoas``, ``check_env_bounds``);
  * comparing two robustness sets (``compare_robustness``, Defs. 8 and 9 of the paper).

The edge tables ``all_edges`` / ``edges_by_src`` are module-level, so the module
describes **one system at a time**: install a system with ``set_system(Sys)``
before computing or checking anything for it. Assumptions are sets of edge
*indices* into that system's enumeration, so an assumption is only meaningful
together with the system it was computed for -- see ``compare_robustness`` for
how two systems are put into a common vocabulary.
"""

import spot
from collections import deque, namedtuple
import os, sys


# ---------- Global state ----------
# DEBUG controls all debug logging; dprint() is a no-op unless DEBUG is True.
# Set DEBUG = True (and assign log_file) before calling the library functions,
# or pass --debug on the command line.
DEBUG = False
log_file = None

# The system currently installed with set_system(); every function below reads
# these. all_edges is the stable edge enumeration that assumptions index into.
all_edges = []          # list of (idx, src, dst, cond_bdd, acc_mark)
edges_by_src = {}       # src state -> list of outgoing edge indices


def dprint(msg):
    """Print to the debug log file, but only when DEBUG is enabled."""
    if DEBUG and log_file is not None:
        print(msg, file=log_file)


# ---------- Edge enumeration ----------
def enumerate_edges(aut):
    """Return a stable list of edges as (idx, src, dst, cond_bdd, acc_mark)."""
    edges = []
    idx = 0
    for s in range(aut.num_states()):
        for e in aut.out(s):
            edges.append((idx, s, e.dst, e.cond, e.acc))
            dprint(f"[enum] Edge {idx}: {s} -- {e.cond} / {e.acc} --> {e.dst}")
            idx += 1
    return edges


def build_edges_by_src(edges):
    """Group edge indices by their source state."""
    grouped = {}
    for (idx, src, dst, cond, acc) in edges:
        grouped.setdefault(src, []).append(idx)
    return grouped


def install_system(edges, by_src=None):
    """Point the module-level tables at an already-enumerated system.

    Cheaper than set_system when the enumeration is in hand, which matters when
    two systems are analyzed in an interleaved fashion (see compare_robustness):
    switching sides then costs an assignment instead of a re-enumeration.
    """
    global all_edges, edges_by_src
    all_edges = edges
    edges_by_src = by_src if by_src is not None else build_edges_by_src(edges)
    return all_edges


def set_system(Sys):
    """Install `Sys` as the system the module-level edge tables describe.

    Recomputes `all_edges` and `edges_by_src`, which every other function in this
    module reads, and returns the new `all_edges`. Call this once per system,
    before computing or checking robustness for it. When two systems are analyzed
    in one process (e.g. `compare_robustness`), call it again in between and keep
    each system's edge list next to its own Δ -- assumptions are sets of edge
    indices, which mean different transitions in a different enumeration.
    """
    return install_system(enumerate_edges(Sys))


# ---------- Assumption levels and combination ----------
# An assumption constrains every transition at one level of the strengthening chain
#     unconstrained(0) < dual-live(1) < co-live(2) < unsafe(3),
# and is represented as the cumulative triple (U ⊆ C ⊆ D) of its level-sets. The
# order ⪯ on assumptions ("weaker-or-equal") is componentwise containment, which is
# exactly the pointwise order on levels, so the assumptions form a lattice: join is
# componentwise union (pointwise max of levels) and meet is componentwise
# intersection (pointwise min). Both keep the cumulative invariant, since it is
# preserved by union and intersection alike.
_LEVEL_NAME = {0: "unconstrained", 1: "dual-live", 2: "co-live", 3: "unsafe"}


def env_level(idx, envp):
    """Level of transition `idx` in the cumulative assumption envp (see _LEVEL_NAME)."""
    U, C, D = envp
    return 3 if idx in U else 2 if idx in C else 1 if idx in D else 0


def join_envs(envs):
    """Join (componentwise union) of a list of assumptions; None if the list is empty.

    The result is the *weakest* assumption that is at least as strong as every
    given one, so it is the right way to combine several lower bounds: an
    assumption is ⪰ all of them iff it is ⪰ their join.
    """
    envs = [e for e in envs if e is not None]
    if not envs:
        return None
    U = frozenset().union(*(e[0] for e in envs))
    C = frozenset().union(*(e[1] for e in envs))
    D = frozenset().union(*(e[2] for e in envs))
    return (U, C, D)


def meet_envs(envs):
    """Meet (componentwise intersection) of a list of assumptions; None if empty.

    The result is the *strongest* assumption that is at most as strong as every
    given one, so it is the right way to combine several upper bounds: an
    assumption is ⪯ all of them iff it is ⪯ their meet.
    """
    envs = [e for e in envs if e is not None]
    if not envs:
        return None
    U = frozenset(envs[0][0]).intersection(*(e[0] for e in envs[1:]))
    C = frozenset(envs[0][1]).intersection(*(e[1] for e in envs[1:]))
    D = frozenset(envs[0][2]).intersection(*(e[2] for e in envs[1:]))
    return (U, C, D)


# ---------- Implementability of an environment ----------
def is_implementable(envp):
    """Check if the environment (U,C,D) is implementable (valid).
    Returns True iff implementable.
    """
    U, C, D = envp

    dprint("[impl] Checking implementability for env")

    # Valid iff every enabled state has a non-dual-live successor (an edge not in D).
    # (edges_by_src is precomputed module-wide and only holds enabled states.)
    for src, edges in edges_by_src.items():
        if all(e in D for e in edges):
            dprint(f"[impl] Not implementable: State {src} has no non-dual-live successor (all outgoing edges in D).")
            return False
    dprint("[impl] Implementable.")
    return True


# ---------- Robustness check ----------
def checkRobustness(Sys, Spec, envp):
    """
    envp = (U, C, D), each a frozenset of edge indices.
    Returns True iff product(Sys', Spec) is empty.
    """
    U, C, D = envp

    dprint("[check] Testing robustness for env")

    # remove unsafe from colive and colive from dlive
    D = D - C
    C = C - U

    bdict = Sys.get_dict()
    Sys_prime = spot.make_twa_graph(bdict)
    Sys_prime.copy_ap_of(Sys)
    Sys_prime.copy_named_properties_of(Sys)

    orig_sets = Sys.num_sets()

    # --- Step 1. Create states
    for _ in range(Sys.num_states()):
        Sys_prime.new_state()
    Sys_prime.set_init_state(Sys.get_init_state_number())

    # --- Step 2. Keep edges not in U
    kept_edges = [(idx, src, dst, cond, acc) for idx, src, dst, cond, acc in all_edges if idx not in U]

    # --- Step 3. Allocate acceptance sets.
    # The assumption is encoded as a Streett condition using as few acceptance
    # sets as possible (Spot caps acceptance sets at 32):
    #   * co-live: ONE Fin set marking all co-live edges -> condition Fin(c),
    #     i.e. co-live edges are taken only finitely often (eventually never).
    #     A single global pair is exact because eventually-always-not-co-live over
    #     every branch of the non-determinism is equivalent to taking co-live
    #     edges only finitely often overall.
    #   * dual-live: for each source state u that has a dual-live edge, ONE Streett
    #     pair -- a Fin guard f_u marking every kept edge out of u ("u is taken
    #     i.o.") and an Inf set g_u marking the non-dual-live kept edges out of u
    #     ("a non-dual-live edge of u is taken i.o."). The pair Fin(f_u) | Inf(g_u)
    #     reads "if u is taken infinitely often then a non-dual-live edge of u is
    #     taken infinitely often", i.e. G F (not dual-live) at u. This is exactly
    #     one Streett pair per source state-action, independent of how many
    #     dual-live edges u has.
    next_set = orig_sets
    colive_set = None
    if C:
        colive_set = next_set
        next_set += 1
    dl_srcs = sorted({all_edges[id][1] for id in D})   # source states with a dual-live edge
    fin_of_src = {}                        # source state u -> Fin guard set ("u taken i.o.")
    inf_of_src = {}                        # source state u -> Inf set ("non-dual-live edge of u i.o.")
    for u in dl_srcs:
        fin_of_src[u] = next_set
        next_set += 1
        inf_of_src[u] = next_set
        next_set += 1
    total_sets = next_set

    if total_sets > 32:
        # Spot stores acceptance marks in a 32-bit set. The encoding uses two sets
        # per dual-live source state plus one co-live set, so an assumption whose
        # dual-live edges span very many source states exceeds the cap.
        raise RuntimeError(
            f"checkRobustness needs {total_sets} acceptance sets, but Spot's limit is 32. "
            f"This assumption has dual-live edges over {len(dl_srcs)} source state(s) "
            f"(two sets each){' plus a co-live set' if C else ''}. "
            f"Reduce the number of dual-live source states (e.g. bound the search with --env), "
            f"or rebuild Spot with a larger SPOT_MAX_ACCSETS."
        )

    # --- Step 4. Build acceptance condition string
    parts = []
    if colive_set is not None:
        parts.append(f"Fin({colive_set})")
    for u in dl_srcs:
        dprint(f"[live] live pair for source {u}: Fin {fin_of_src[u]} | Inf {inf_of_src[u]}")
        parts.append(f"(Fin({fin_of_src[u]}) | Inf({inf_of_src[u]}))")
    acc_formula = str(Sys.get_acceptance())
    if parts:
        acc_formula = f"({acc_formula}) & " + " & ".join(parts)
    Sys_prime.set_acceptance(spot.acc_cond(total_sets, spot.acc_code(acc_formula)))

    # --- Step 5. Add edges with proper acceptance marks.
    # After the subtraction above, U, C, D are disjoint level-sets; a kept edge is
    # non-dual-live (not in the cumulative dual-live set) iff it is in neither C nor D.
    for idx, src, dst, cond, acc in kept_edges:
        new_sets = list(acc.sets())
        if colive_set is not None and idx in C:
            new_sets.append(colive_set)
        if src in fin_of_src:                       # out-edge of a dual-live source
            new_sets.append(fin_of_src[src])        # guard: "src taken i.o."
            if idx not in C and idx not in D:       # non-dual-live edge of src
                new_sets.append(inf_of_src[src])
        Sys_prime.new_edge(src, dst, cond, new_sets)

    # --- Step 6. emptiness check of product with spec (already negated)
    prod = spot.product(Spec, Sys_prime)

    if DEBUG:
        with open(os.path.join("log", "sys_prime.hoa"), "a") as f:
            print_env(envp, all_edges, Sys, file=f)
            f.write(Sys_prime.to_str())
            f.write("--------------------------------\n")
        with open(os.path.join("log", "product.hoa"), "a") as f:
            print_env(envp, all_edges, Sys, file=f)
            f.write(prod.to_str())
            f.write("--------------------------------\n")

    robust = prod.is_empty()

    if DEBUG:
        if robust:
            dprint("[check] Result: robust (empty)")
        else:
            dprint("[check] Result: not robust")

            # TODO: For Testing: extract a witness (accepting run) from the product
            # run = spot.accepting_run(prod)
            # if run:
            #     dprint("[check] Witness accepting run:")
            #     dprint(run)  # human-readable run

    return robust


# ---------- One-step strong ----------
def leq_env(env1, env2):
    """env1 <= env2 componentwise, skip if either is None."""
    if env1 is None or env2 is None:
        return True
    U1, C1, D1 = env1
    U2, C2, D2 = env2
    return U2.issuperset(U1) and C2.issuperset(C1) and D2.issuperset(D1)


def onestepstrong(envp, env_max):
    U, C, D = envp
    R = {idx for (idx, _, _, _, _) in all_edges}
    Set = set()
    for e in R:
        if e not in D:
            Set.add((U, C, frozenset(D | {e})))
        elif e not in C:
            Set.add((U, frozenset(C | {e}), D))
        elif e not in U:
            Set.add((frozenset(U | {e}), C, D))
    # Lower bound env_min ⪯ envpp is vacuously true here, so omitted.
    return {envpp for envpp in Set if leq_env(envpp, env_max)}


# ---------- Main robustness algorithm ----------
def computeRobustness(Sys, Spec, env_max=None, env_min=None, max_size=None, include_invalid=False):
    """
    Sys: system automaton (possibly already composed with controller)
    Spec: specification automaton
    env_max, env_min: triples (U,C,D) bounding the search from above/below, or None
        (no bound). Several user-given bounds are folded into one beforehand with
        meet_envs / join_envs.
    Returns Delta = set of robust assumptions.
    """
    return set(computeRobustness_iter(Sys, Spec, env_max, env_min,
                                      max_size=max_size, include_invalid=include_invalid))


def computeRobustness_iter(Sys, Spec, env_max=None, env_min=None, max_size=None,
                           include_invalid=False, label=""):
    """Generator form of computeRobustness: yields each new element of Δ as it is found.

    Every yielded assumption is a confirmed member of Δ (a minimal robust
    relaxation), so abandoning the generator early leaves a genuine *subset* of Δ
    rather than an approximation of it. compare_robustness uses this to interleave
    two searches and drop them as soon as the verdict is settled. `label` only
    tags the progress line.
    """
    Delta = set()
    visited = set()

    start_env = env_min if env_min is not None else (frozenset(), frozenset(), frozenset())
    queue = deque([start_env])
    # Mirror of the queue's membership: the same env is produced by many distinct
    # predecessors, so without this the deque can hold O(|R|) copies of each env.
    # `visited` already dedups at pop time; `queued` shrinks the queue from O(N*|R|)
    # to O(N) (a memory/iteration win, not a checkRobustness-count win).
    queued = {start_env}

    counter = 0
    while queue and (max_size is None or len(Delta) < max_size):
        envp = queue.popleft()
        if envp in visited:
            continue
        visited.add(envp)

        if DEBUG:
            dprint(f"\n[algo] Popped env: U={sorted(envp[0])}, C={sorted(envp[1])}, D={sorted(envp[2])}")
            print_env(envp, all_edges, Sys, log_file)

        if not include_invalid and not is_implementable(envp):
            counter += 1
            dprint(f"[algo] {counter} environments explored, {len(Delta)} robust assumptions found so far.")
            print(f"[algo{label}] {counter} environments explored, {len(Delta)} robust assumptions found so far.", end='\r', flush=True)
            continue

        # Δ-dominance pre-check: if some weaker assumption is already in Δ then envp
        # is robust by monotonicity AND non-minimal, so skip the expensive
        # checkRobustness call entirely. (Robust envs are never expanded, so there is
        # nothing else to do.) This is the main speedup: it moves the dominance test
        # ahead of the product+emptiness check. Scanning all of Δ (not just 1-step-
        # weaker neighbors) is required: a dominating robust env may be >=2 steps
        # weaker, with intermediate neighbors robust-but-not-in-Δ.
        if any(leq_env(d, envp) for d in Delta):
            dprint("[algo] Env dominated by Δ (robust by monotonicity, non-minimal); skipping check")
            counter += 1
            dprint(f"[algo] {counter} environments explored, {len(Delta)} robust assumptions found so far.")
            print(f"[algo{label}] {counter} environments explored, {len(Delta)} robust assumptions found so far.", end='\r', flush=True)
            continue

        found = None
        if checkRobustness(Sys, Spec, envp):
            # Reaching here means no d in Δ dominates envp (pre-check above), so envp
            # is a new minimal robust assumption.
            Delta.add(envp)
            found = envp
            dprint("[algo] Added env to Δ")
        else:
            # Enqueue 1-step-stronger envs, skipping any already popped or already
            # queued to keep the deque at O(N) instead of O(N*|R|).
            new_envs = [e for e in onestepstrong(envp, env_max)
                        if e not in visited and e not in queued]
            queue.extend(new_envs)
            queued.update(new_envs)
            if DEBUG:
                dprint(f"[algo] Expanded with {len(new_envs)} stronger envs: {[ (sorted(e[0]), sorted(e[1]), sorted(e[2])) for e in new_envs ]}")
        counter += 1
        dprint(f"[algo] {counter} environments explored, {len(Delta)} robust assumptions found so far.")
        print(f"[algo{label}] {counter} environments explored, {len(Delta)} robust assumptions found so far.", end='\r', flush=True)
        if found is not None:
            yield found
    print()


# ---------- Output-sensitive (dualization) robustness algorithm ----------
# The default computeRobustness explores the whole valid, non-robust region
# bottom-up. The version below is an output-sensitive alternative that searches
# the robustness *frontier* directly. It exploits two order-theoretic facts:
#   * checkRobustness is monotone (an up-set): if a controller is robust against
#     an assumption it is robust against every stronger one. (Invalid assumptions
#     have empty assumption-language, so checkRobustness reports them robust too;
#     this keeps the predicate an up-set over the whole lattice.)
#   * is_implementable (validity) is a down-set: weakening an assumption keeps it
#     valid. Hence Δ = (minimal robust assumptions) ∩ valid, and we can enumerate
#     the minimal robust assumptions by dualizing the monotone checkRobustness
#     oracle, then keep the valid ones.
# This does ~O(|Δ|·|R|) descents instead of touching every non-robust assumption,
# so it wins when the search box is large but Δ is a thin frontier. On small or
# dense instances the bottom-up BFS is usually faster (the dualization pays a
# combinatorial cost to regenerate uncovered seeds). It returns exactly the same
# Δ as computeRobustness; it is offered as an opt-in via --method dualize.
#
# Assumptions are handled as per-edge "level" vectors over the strengthening
# chain unconstrained(0) < dual-live(1) < co-live(2) < unsafe(3).

def env_to_levels(envp):
    """Map a cumulative assumption (U,C,D) to a per-edge level vector.

    The chain (see env_level) matches the one-step strengthening done by
    onestepstrong. Assumes the cumulative invariant U ⊆ C ⊆ D.
    """
    return tuple(env_level(idx, envp) for idx in range(len(all_edges)))


def levels_to_env(levels):
    """Inverse of env_to_levels: a level vector to a cumulative (U,C,D)."""
    U = frozenset(i for i, l in enumerate(levels) if l >= 3)
    C = frozenset(i for i, l in enumerate(levels) if l >= 2)
    D = frozenset(i for i, l in enumerate(levels) if l >= 1)
    return (U, C, D)


def _vec_leq(a, b):
    """Componentwise a ⪯ b (a is weaker-or-equal to b)."""
    return all(x <= y for x, y in zip(a, b))


def computeRobustness_dualize(Sys, Spec, env_max=None, env_min=None, max_size=None, include_invalid=False):
    """Output-sensitive computation of the robustness Δ via monotone dualization.

    Same signature as computeRobustness: env_max / env_min bound the search from
    above / below. Returns the same set (modulo max_size truncation order), but
    searches the robustness frontier instead of the whole non-robust region.
    """
    Delta = set(computeRobustness_dualize_iter(
        Sys, Spec, env_max, env_min, max_size=max_size, include_invalid=include_invalid))
    if max_size is not None and len(Delta) > max_size:
        Delta = set(list(Delta)[:max_size])
    return Delta


def computeRobustness_dualize_iter(Sys, Spec, env_max=None, env_min=None, max_size=None,
                                   include_invalid=False, label=""):
    """Generator form of computeRobustness_dualize (see computeRobustness_iter).

    Yields each newly found minimal robust assumption that survives the validity
    filter; the internal frontier MIN keeps the invalid ones too, since the
    uncovered-seed regeneration needs every minimal robust element.
    """
    n = len(all_edges)
    edges = range(n)
    hi = list(env_to_levels(env_max)) if env_max is not None else [3] * n
    lo = list(env_to_levels(env_min)) if env_min is not None else [0] * n
    # Clamp the floor below the ceiling so the box is well-formed. check_env_bounds
    # rejects crossing bounds up front, so this is a no-op for CLI-given envs.
    lo = [min(lo[e], hi[e]) for e in edges]

    cache = {}

    def oracle(levels):
        """checkRobustness as a monotone (up-set) membership oracle, memoized."""
        v = cache.get(levels)
        if v is None:
            v = checkRobustness(Sys, Spec, levels_to_env(levels))
            cache[levels] = v
        return v

    def descend(u):
        """Greedily weaken u to a minimal robust assumption.

        Lowers each edge as far as it can (staying robust and ⪰ lo) before moving
        on to the next edge, rather than sweeping all edges down one level at a
        time. Processing one edge at a time keeps the number of source states that
        are *simultaneously* dual-live low along the descent: a sweep would, between
        passes, put every edge at the dual-live level at once, and since
        checkRobustness encodes two acceptance sets per dual-live source state
        while Spot caps acceptance sets at 32, that midpoint can spread dual-live
        edges across many source states and blow past the limit even when the
        minimal robust assumptions themselves are confined to few source states.

        Correctness is unaffected: since the oracle is an up-set, one such pass
        already reaches a *global* minimal robust element --- once an edge cannot
        be lowered, weakening other edges (which only makes the assumption weaker)
        can never make it lowerable again.
        """
        v = list(u)
        for e in edges:
            while v[e] > lo[e]:
                v[e] -= 1
                if not oracle(tuple(v)):
                    v[e] += 1
                    break
        return tuple(v)

    def maximal_uncovered(MIN):
        """Maximal vectors u in [lo,hi] with u ⋡ m for every m in MIN.

        These are the only candidates that can host an as-yet-undiscovered
        minimal robust element. Computed by, for each m, capping some edge
        strictly below m (a transversal), then keeping the maximal results.
        """
        if not MIN:
            return [tuple(hi)]
        cands = []

        def rec(idx, curhi):
            if idx == len(MIN):
                cands.append(tuple(curhi))
                return
            m = MIN[idx]
            for e in edges:
                if m[e] > lo[e]:  # can drop edge e to m[e]-1 ≥ lo[e] to block m
                    nh = list(curhi)
                    if m[e] - 1 < nh[e]:
                        nh[e] = m[e] - 1
                    rec(idx + 1, nh)

        rec(0, list(hi))
        cands = list(set(cands))
        return [c for c in cands if not any(d != c and _vec_leq(c, d) for d in cands)]

    MIN = []  # minimal robust (checkRobustness-true) level vectors found so far
    counter = 0
    while max_size is None or len(MIN) < max_size:
        seeds = maximal_uncovered(MIN)
        advanced = False
        found = None
        for u in seeds:
            if oracle(u):
                m = descend(u)
                if m in MIN:  # cannot happen if invariants hold; guard against loops
                    continue
                MIN.append(m)
                advanced = True
                counter += 1
                dprint(f"[dualize] {counter} minimal robust assumptions found, "
                       f"{len(cache)} checkRobustness calls so far.")
                print(f"[dualize{label}] {counter} minimal robust assumptions found, "
                      f"{len(cache)} checkRobustness calls so far.", end='\r', flush=True)
                envp = levels_to_env(m)
                if include_invalid or is_implementable(envp):
                    found = envp
                break
        if found is not None:
            yield found
        if not advanced:
            break
    print()


# ---------- printing robustness ----------
def edge_to_str(idx, edges, aut):
    """Pretty-print a single edge with AP conditions."""
    _, src, dst, cond, _ = edges[idx]
    cond_str = spot.bdd_format_formula(aut.get_dict(), cond)
    return f"{src} --[{cond_str}]--> {dst}"

def env_changes(envp, env, edges):
    """List how envp re-categorizes each transition relative to env.

    Returns [(idx, old_level, new_level), ...] for every transition whose
    category differs, sorted by edge index; levels are the ones of env_level.
    The search only ever produces envp ⪯ env, so in practice every change is a
    *demotion* (new_level < old_level), i.e. exactly the relaxation of the
    original assumption that makes the controller robust.
    """
    return [(idx, env_level(idx, env), env_level(idx, envp))
            for idx in range(len(edges))
            if env_level(idx, env) != env_level(idx, envp)]


def print_env(envp, edges, aut, file=sys.stdout, env=None):
    """Pretty-print a single environment (U,C,D) with decoded APs.

    If `env` is given, the absolute triple is followed by a "Changes w.r.t. env"
    block naming, per transition, the category it moved from and to.
    """
    U, C, D = envp
    D = D - C
    C = C - U
    U_str = [edge_to_str(i, edges, aut) for i in sorted(U)]
    C_str = [edge_to_str(i, edges, aut) for i in sorted(C)]
    D_str = [edge_to_str(i, edges, aut) for i in sorted(D)]
    print("U:", "[{}]".format("; ".join(U_str)), file=file)
    print("C\\U:", "[{}]".format("; ".join(C_str)), file=file)
    print("D\\C:", "[{}]".format("; ".join(D_str)), file=file)
    if env is not None:
        changes = env_changes(envp, env, edges)
        if not changes:
            print("Changes w.r.t. env: none (env itself is robust)", file=file)
        else:
            print(f"Changes w.r.t. env ({len(changes)}):", file=file)
            # Pad so the "old -> new" columns line up across the block.
            rows = [(edge_to_str(i, edges, aut), _LEVEL_NAME[o], _LEVEL_NAME[n])
                    for i, o, n in changes]
            w_edge = max(len(r[0]) for r in rows)
            w_old = max(len(r[1]) for r in rows)
            for e_str, old, new in rows:
                print(f"  {e_str:<{w_edge}}  :  {old:>{w_old}} -> {new}", file=file)
    print("---", file=file)

def print_robustness(Delta, edges, aut, file=sys.stdout, env=None):
    """Pretty-print robustness assumptions Δ with decoded APs.

    If `env` is given, each assumption is additionally reported as its change
    w.r.t. env (the relaxation view).
    """
    if env is not None:
        print("Robust assumptions Δ (each followed by its changes w.r.t. the "
              "original assumption --env):", file=file)
    else:
        print("Robust assumptions Δ:", file=file)
    for envp in Delta:
        print_env(envp, edges, aut, file=file, env=env)
    print(f"Total robust assumptions found: {len(Delta)}", file=file)


# ---------- Environment HOA files ----------
# Acceptance-set marks used to tag edges in an env HOA file. The mark named on an
# edge decides which bucket that edge joins:
#   {0} = unsafe (U)   {1} = co-live (C)   {2} = dual-live (D)
_ENV_MARK_TO_BUCKET = {0: "U", 1: "C", 2: "D"}


def match_transition(src, dst, guard, Sys, edges):
    """Return the set of edge indices matching the transition src --[guard]--> dst.

    `guard` is a Boolean formula over the system's atomic propositions; only edges
    whose label is exactly that guard match (compared as BDDs, so the syntactic
    order of literals does not matter).
    """
    target = spot.formula_to_bdd(spot.formula(guard), Sys.get_dict(), Sys)
    return {idx for (idx, s, d, cond, acc) in edges
            if s == src and d == dst and cond == target}


def parse_env_hoa(path, Sys, edges):
    """Parse an environment HOA file into a cumulative (U, C, D) triple.

    The env is given as a HOA automaton over the same atomic propositions and the
    same state numbering as the system, so the user never needs internal edge
    indices. Edges are tagged with acceptance-set marks that name their category:

        {0} = unsafe (U)    {1} = co-live (C)    {2} = dual-live (D)

    Each tagged edge is matched against the system automaton by its source,
    destination and label (compared as BDDs, so the syntactic order of literals
    does not matter); its marks decide which bucket(s) it joins. An edge may carry
    several marks. Untagged edges are ignored, and the env automaton's own
    acceptance *condition* is not used (only the marks are read), so any acceptance
    declaration with at least 3 sets works, e.g. `Acceptance: 3 t`.

    The three sets are interpreted cumulatively (U ⊆ C ⊆ D); any missing
    containment is closed automatically. Returns None if `path` is None (meaning
    "no such bound").
    """
    if path is None:
        return None

    env_aut = next(iter(spot.automata(path)))
    buckets = {"U": set(), "C": set(), "D": set()}

    for src in range(env_aut.num_states()):
        for e in env_aut.out(src):
            marks = list(e.acc.sets())
            if not marks:
                continue  # untagged structural edge: ignore
            guard = spot.bdd_format_formula(env_aut.get_dict(), e.cond)
            matched = match_transition(src, e.dst, guard, Sys, edges)
            if not matched:
                raise ValueError(
                    f"{path}: env edge {src} --[{guard}]--> {e.dst} has no matching "
                    f"transition in the system automaton."
                )
            for m in marks:
                bucket = _ENV_MARK_TO_BUCKET.get(m)
                if bucket is None:
                    raise ValueError(
                        f"{path}: env edge {src} --[{guard}]--> {e.dst} uses acceptance "
                        f"set {{{m}}}, but only {{0}}=unsafe, {{1}}=co-live, "
                        f"{{2}}=dual-live are defined."
                    )
                buckets[bucket] |= matched

    U = frozenset(buckets["U"])
    C = frozenset(buckets["C"]) | U
    D = frozenset(buckets["D"]) | C
    return (U, C, D)


def parse_env_hoas(paths, Sys, edges, combine):
    """Parse several env HOA files and fold them into a single assumption.

    `paths` may be None or empty (returns None, i.e. "no such bound"); `combine`
    is join_envs for lower bounds (they must all be satisfied, so take the
    weakest assumption above all of them) and meet_envs for upper bounds (take
    the strongest assumption below all of them).
    """
    if not paths:
        return None
    return combine([parse_env_hoa(p, Sys, edges) for p in paths])


def check_env_bounds(env_min, env_max, edges, aut):
    """Raise ValueError if env_min ⋠ env_max, i.e. the search box is empty.

    The bounds cross exactly when some transition is constrained more strongly by
    env_min than env_max allows; no assumption can then satisfy both, so the
    search would silently explore a different box than the one asked for.
    """
    if env_min is None or env_max is None:
        return
    bad = [(idx, env_level(idx, env_min), env_level(idx, env_max))
           for idx in range(len(edges))
           if env_level(idx, env_min) > env_level(idx, env_max)]
    if not bad:
        return
    lines = [f"  {edge_to_str(idx, edges, aut)} : env_min={_LEVEL_NAME[lo]}  but  "
             f"env_max={_LEVEL_NAME[hi]}" for idx, lo, hi in bad]
    raise ValueError(
        f"the lower bound is stronger than the upper bound on {len(bad)} transition(s):\n"
        + "\n".join(lines)
        + "\nThe search box is empty; relax --env-min or the upper bound "
          "(--env-max / --env)."
    )


# ---------- Comparing robustness (Defs. 8 and 9) ----------
# Def. 8 compares two controllers and Def. 9 two specifications; both hold
# everything else (system, assumption env, minimum assumption env_min) fixed and
# read the same way. Entity 1 is **at least as robust** as entity 2 if every
# minimal robust relaxation of entity 2 is matched by a relaxation of entity 1
# that is at least as relaxed:
#
#     Δ1 ⊒ Δ2   iff   ∀ env2 ∈ Δ2. ∃ env1 ∈ Δ1. env1 ⪯ env2                (*)
#
# Since robustness is monotone in strength (robust against env' implies robust
# against every env'' ⪰ env') and Δ is the antichain of *minimal* robust
# relaxations, the set of all robust relaxations is the up-closure of Δ. So (*)
# says exactly that entity 1 is robust against every relaxation entity 2 is
# robust against, i.e. against a wider range of them. Consequently Δ1 ⊒ Δ2
# and Δ2 ⊒ Δ1 together mean Δ1 = Δ2 (equally robust), one direction alone means
# strictly more robust, and neither means incomparable.
#
# (Defs. 8 and 9 in the paper write the matching condition as env1 ⪰ env2, but
# the sentence following Def. 8 asks for a relaxation of C1 that is "at least as
# relaxed as the one of C2", and the paragraph before it for "a wider range of
# relaxations" -- both of which are env1 ⪯ env2 in the paper's own order, where
# ⪯ means "is a relaxation of". We implement ⪯, the reading that makes "at least
# as robust" match the robust regions.)
#
# Deciding (*) does not need both Δ's in full. Two facts let the comparison run
# *alongside* the two searches and stop as soon as the answer is fixed:
#
#   (N) If env2 ∈ Δ2 is **not robust** for entity 1, then no env1 ∈ Δ1 can be
#       ⪯ env2: such an env1 would make env2 robust for entity 1 by monotonicity.
#       So one failed robustness check on one confirmed element of Δ2 refutes
#       Δ1 ⊒ Δ2 permanently -- no matter how much of either Δ is still unknown.
#   (P) If env2 is **robust** for entity 1, lies inside entity 1's search box
#       (env_min ⪯ env2 ⪯ env_max) and is valid there, then the ⪯-minimal robust
#       relaxation below it is also inside the box and valid (validity is
#       down-closed), hence really is an element of Δ1 -- whether or not the
#       search has reached it yet. So env2 is settled as covered without
#       completing entity 1's search.
#
# Each element yielded by computeRobustness_iter is a confirmed member of Δ, so
# (N) and (P) apply to partial runs. That gives:
#
#   * **incomparable** as soon as (N) fires in both directions -- both searches
#     are abandoned, often long before either Δ is complete;
#   * **strictly more robust** once one Δ is complete and every element of it is
#     covered, plus one (N) witness in the other direction -- the second search
#     stops at that witness;
#   * **equally robust** only when both searches finish, since Δ1 ⊒ Δ2 quantifies
#     over all of Δ2 (and vice versa).
#
# Before spending a robustness check on an element, the cheap test from (*) is
# tried against the part of the other Δ already found; that keeps the extra cost
# at a handful of checks -- negligible next to the searches themselves.


class ComparisonSide:
    """One side of a robustness comparison: its inputs and its Δ so far.

    `search` is a zero-argument callable returning a fresh iterator over Δ for
    this side (typically a computeRobustness_iter / _dualize_iter closure). The
    side pulls from it one element at a time, so `Delta` is a prefix of Δ and
    `complete` says whether the search was exhausted.

    Every method installs this side's edge tables before touching the library, so
    two sides over two different systems can be advanced in an interleaved way.
    """

    def __init__(self, name, desc, Sys, Spec, edges, search,
                 env=None, env_min=None, env_max=None, include_invalid=False):
        self.name = name              # short label used in the verdict lines
        self.desc = desc              # human-readable description for the legend
        self.Sys = Sys
        self.Spec = Spec
        self.edges = edges            # this system's edge enumeration
        self.by_src = build_edges_by_src(edges)
        self.search = search
        self.env = env                # original assumption, for the change report
        self.env_min = env_min        # search box, needed by fact (P)
        self.env_max = env_max
        self.include_invalid = include_invalid
        self.Delta = []               # elements of Δ found so far, in discovery order
        self.keyed = []               # the same, in the common transition vocabulary
        self.complete = False         # True once the search has been exhausted
        self.checks = 0               # robustness checks spent on the *comparison*
        self._gen = None
        self._index = None

    # -- driving the search --
    def activate(self):
        """Make this side's system the one the module-level functions work on."""
        install_system(self.edges, self.by_src)

    def next_element(self):
        """Pull the next element of Δ, or None when the search is exhausted."""
        if self.complete:
            return None
        self.activate()
        if self._gen is None:
            self._gen = self.search()
        envp = next(self._gen, None)
        if envp is None:
            self.complete = True
            return None
        self.Delta.append(envp)
        self.keyed.append(env_to_keyed(envp, self.edges, self.Sys))
        return envp

    def run_to_completion(self):
        """Enumerate all of Δ for this side."""
        while self.next_element() is not None:
            pass
        return self.Delta

    # -- answering questions about assumptions from the *other* side --
    def key_index(self):
        """Transition key -> edge index in this system (built once)."""
        if self._index is None:
            self._index = {edge_key(idx, self.edges, self.Sys): idx
                           for idx in range(len(self.edges))}
        return self._index

    def translate(self, keyed):
        """A keyed assumption as a cumulative (U,C,D) over this system's edges.

        Transitions this system does not have are dropped: an assumption cannot
        constrain a transition that is not there, so they impose nothing here.
        """
        index = self.key_index()
        U, C, D = set(), set(), set()
        for key, level in keyed.items():
            idx = index.get(key)
            if idx is None:
                continue
            D.add(idx)
            if level >= 2:
                C.add(idx)
            if level >= 3:
                U.add(idx)
        return (frozenset(U), frozenset(C), frozenset(D))

    def in_box(self, envp):
        """Is `envp` inside this side's search box, and valid here? (fact (P))"""
        if not (leq_env(self.env_min, envp) and leq_env(envp, self.env_max)):
            return False
        self.activate()
        return self.include_invalid or is_implementable(envp)

    def is_robust_against(self, keyed):
        """Is this side robust against the assumption `keyed`? Costs one robustness check."""
        self.activate()
        self.checks += 1
        return checkRobustness(self.Sys, self.Spec, self.translate(keyed))

    def covers(self, keyed):
        """Does an already-found element of this side's Δ satisfy (*) for `keyed`?"""
        return any(keyed_leq(mine, keyed) for mine in self.keyed)


class _Direction:
    """Bookkeeping for one direction of the comparison: does `tester` ⊒ `source`?

    The evidence is `source`'s Δ: `tester` must be robust against every element of
    it. `verdict` is None until the direction is settled.
    """

    def __init__(self, tester, source):
        self.tester = tester
        self.source = source
        self.verdict = None
        self.pending = []     # indices into source.keyed still to be settled
        self.deferred = set()  # pending indices robust for tester but outside its box
        self.blocking = []    # (envp, keyed) witnesses refuting this direction

    def note(self, idx):
        self.pending.append(idx)

    def needs(self, side):
        """Is this direction still waiting for more of `side`'s Δ?"""
        if self.verdict is not None:
            return False
        return side is self.source or (side is self.tester and self.deferred)

    def classify(self):
        """Settle as many pending elements as possible; set verdict when decided."""
        still = []
        for idx in self.pending:
            keyed = self.source.keyed[idx]
            if self.tester.covers(keyed):        # cheap: (*) against the known part
                self.deferred.discard(idx)
                continue
            if self.tester.complete:
                # Δ(tester) is fully known, so (*) itself refutes this element and
                # no robustness check is needed. (This is the whole comparison when
                # both searches are run to completion.)
                self.blocking.append((self.source.Delta[idx], keyed))
                self.verdict = False
                continue
            if idx in self.deferred:             # oracle already said "robust"
                still.append(idx)
                continue
            if not self.tester.is_robust_against(keyed):   # fact (N): permanent refutation
                self.blocking.append((self.source.Delta[idx], keyed))
                self.verdict = False
                continue
            if self.tester.in_box(self.tester.translate(keyed)):  # fact (P): covered
                continue
            self.deferred.add(idx)                # only a complete Δ can settle it
            still.append(idx)
        self.pending = still
        if self.verdict is None and self.source.complete and not self.pending:
            self.verdict = True


def compare_robustness(sideA, sideB, early=True):
    """Compare the robustness of two sides per Defs. 8 and 9. Returns a Comparison.

    With `early` (the default) the two searches are interleaved and stopped as
    soon as the verdict is fixed, so `sideA.Delta` / `sideB.Delta` may be proper
    subsets of Δ afterwards (`side.complete` tells which). With early=False both
    Δ's are computed in full first and the definition is applied directly; the
    verdict is the same either way.

    `blocking_a` holds the elements of Δ(B) that keep A from being at least as
    robust as B (and symmetrically for `blocking_b`), so both lists are empty
    exactly when the two sides are equally robust.
    """
    dirs = (_Direction(sideA, sideB), _Direction(sideB, sideA))

    if not early:
        sideA.run_to_completion()
        sideB.run_to_completion()

    for d in dirs:
        d.pending = list(range(len(d.source.Delta)))
        d.classify()

    while any(d.verdict is None for d in dirs):
        advanced = False
        for side in (sideB, sideA):   # B first: it feeds the A ⊒ B direction
            if any(d.needs(side) for d in dirs) and side.next_element() is not None:
                advanced = True
                for d in dirs:
                    if d.source is side and d.verdict is None:
                        d.note(len(side.Delta) - 1)
        for d in dirs:
            if d.verdict is None:
                d.classify()
        if not advanced:
            break

    a_ge_b = dirs[0].verdict if dirs[0].verdict is not None else not dirs[0].blocking
    b_ge_a = dirs[1].verdict if dirs[1].verdict is not None else not dirs[1].blocking
    return Comparison(a_ge_b, b_ge_a, dirs[0].blocking, dirs[1].blocking,
                      _verdict_text(sideA, sideB, a_ge_b, b_ge_a),
                      sideA.checks + sideB.checks)


# The outcome of comparing two sides: the two domination directions, the elements
# of the other side's Δ that block each direction, a verdict string, and the
# number of robustness checks the comparison itself spent.
Comparison = namedtuple(
    "Comparison", "a_ge_b b_ge_a blocking_a blocking_b verdict checks")


def _verdict_text(sideA, sideB, a_ge_b, b_ge_a):
    if a_ge_b and b_ge_a:
        return f"{sideA.name} and {sideB.name} are equally robust"
    if a_ge_b:
        return f"{sideA.name} is strictly more robust than {sideB.name}"
    if b_ge_a:
        return f"{sideB.name} is strictly more robust than {sideA.name}"
    return (f"{sideA.name} and {sideB.name} are incomparably robust "
            f"(neither is at least as robust as the other)")


def edge_key(idx, edges, aut):
    """Identity of transition `idx` independent of the edge enumeration.

    A transition is identified by its source, its label and its destination --
    the same triple `parse_env_hoa` matches env files by. Spot keys BDD variables
    by atomic proposition *name* across all automata loaded in one process, so
    the printed label is canonical: the same guard over the same APs yields the
    same string in two different automata.
    """
    _, src, dst, cond, _ = edges[idx]
    return (src, spot.bdd_format_formula(aut.get_dict(), cond), dst)


def env_to_keyed(envp, edges, aut):
    """An assumption as {transition key: level}, dropping unconstrained transitions.

    This is the representation used to compare assumptions computed for two
    *different* systems, whose edge indices are unrelated.
    """
    keyed = {}
    for idx in range(len(edges)):
        level = env_level(idx, envp)
        if level:
            keyed[edge_key(idx, edges, aut)] = level
    return keyed


def keyed_leq(a, b):
    """a ⪯ b on keyed assumptions: no transition is constrained more strongly in a."""
    return all(level <= b.get(key, 0) for key, level in a.items())


def keyed_env_lines(keyed):
    """A keyed assumption as one "transition : level" line per constrained transition."""
    if not keyed:
        return ["(no constraints)"]
    return [f"{src} --[{guard}]--> {dst} : {_LEVEL_NAME[level]}"
            for (src, guard, dst), level in sorted(keyed.items())]


def vocabulary_diff(sideA, sideB):
    """Transition keys present in only one of the two sides' systems."""
    return (sorted(set(sideA.key_index()) - set(sideB.key_index())),
            sorted(set(sideB.key_index()) - set(sideA.key_index())))


def print_comparison(sideA, sideB, cmp_result, file=sys.stdout):
    """Print both robustness sets, the two domination directions, and the verdict."""
    for side in (sideA, sideB):
        state = "" if side.complete else " (partial)"
        print(f"\n===== Δ for {side.name} = {side.desc}{state} =====", file=file)
        print_robustness(side.Delta, side.edges, side.Sys, file=file, env=side.env)
        if not side.complete:
            print(f"  ^ the search for {side.name} was stopped once the verdict was "
                  f"settled, so this is a subset of Δ({side.name}); pass "
                  f"--compare-full for the complete set.", file=file)

    print("\n===== Robustness comparison =====", file=file)
    for side in (sideA, sideB):
        print(f"{side.name} = {side.desc}", file=file)
    if not sideA.Delta and not sideB.Delta and sideA.complete and sideB.complete:
        print("Both robustness sets are empty: neither side is robust against any "
              "relaxation in the search box, so the comparison is vacuous.", file=file)

    only_a, only_b = vocabulary_diff(sideA, sideB)
    if only_a or only_b:
        print(f"\nnote: the two sides do not share the same transitions "
              f"({len(only_a)} only in {sideA.name}, {len(only_b)} only in "
              f"{sideB.name}); a transition a side does not have counts as "
              f"unconstrained for it.", file=file)

    for name, other, holds, blocking, other_delta in (
            (sideA.name, sideB.name, cmp_result.a_ge_b, cmp_result.blocking_a, sideB.Delta),
            (sideB.name, sideA.name, cmp_result.b_ge_a, cmp_result.blocking_b, sideA.Delta)):
        print(f"\n{name} is at least as robust as {other}: "
              f"{'yes' if holds else 'no'}", file=file)
        if not blocking:
            continue
        # Witnesses: relaxations the other side is robust against and this one is not.
        print(f"  {len(blocking)} relaxation(s) in Δ({other}) have no "
              f"at-least-as-relaxed counterpart in Δ({name}):", file=file)
        for _, keyed in blocking:
            for i, line in enumerate(keyed_env_lines(keyed)):
                print(f"  {'-' if i == 0 else ' '} {line}", file=file)

    print(f"\nVerdict: {cmp_result.verdict}.", file=file)
    print(f"(the comparison itself spent {cmp_result.checks} extra robustness "
          f"check(s))", file=file)
