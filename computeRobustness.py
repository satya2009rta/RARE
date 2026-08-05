import spot
from collections import deque
import os, sys


# ---------- Global state ----------
# DEBUG controls all debug logging; dprint() is a no-op unless DEBUG is True.
# Set DEBUG = True (and assign log_file) before calling the library functions,
# or pass --debug on the command line.
DEBUG = False
log_file = None

# Populated once in __main__ (or by a library caller) from the system automaton.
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
            print(f"[algo] {counter} environments explored, {len(Delta)} robust assumptions found so far.", end='\r', flush=True)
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
            print(f"[algo] {counter} environments explored, {len(Delta)} robust assumptions found so far.", end='\r', flush=True)
            continue

        if checkRobustness(Sys, Spec, envp):
            # Reaching here means no d in Δ dominates envp (pre-check above), so envp
            # is a new minimal robust assumption.
            Delta.add(envp)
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
        print(f"[algo] {counter} environments explored, {len(Delta)} robust assumptions found so far.", end='\r', flush=True)
    print()
    return Delta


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
                print(f"[dualize] {counter} minimal robust assumptions found, "
                      f"{len(cache)} checkRobustness calls so far.", end='\r', flush=True)
                break
        if not advanced:
            break
    print()

    Delta = set()
    for m in MIN:
        envp = levels_to_env(m)
        if include_invalid or is_implementable(envp):
            Delta.add(envp)
    if max_size is not None and len(Delta) > max_size:
        Delta = set(list(Delta)[:max_size])
    return Delta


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


# ---------- CLI ----------
if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Compute robustness Δ(system, spec, controller, env, env_min, env_max)"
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

    args = parser.parse_args()

    # Enable global debug logging and set up the log file/folder if requested.
    DEBUG = args.debug
    if DEBUG:
        os.makedirs("log", exist_ok=True)
        for f in os.listdir("log"):
            os.remove(os.path.join("log", f))
        log_path = os.path.join("log", "debug.log")
        log_file = open(log_path, "w")
        dprint(f"[main] Debug logging enabled. Log file: {log_path}")

    # Load system
    sys_auts = [next(iter(spot.automata(f))) for f in args.sys]
    # take product of all system automata
    dprint(f"[main] Loaded {len(sys_auts)} system automata. Taking product...")
    Sys = sys_auts[0]
    for aut in sys_auts[1:]:
        if args.exclusive_ap:
            Sys = spot.product(Sys, aut, options="exclusive-ap")
        else:
            Sys = spot.product(Sys, aut)
    if DEBUG:
        with open(os.path.join("log", "sys.hoa"), "w") as f:
            f.write(Sys.to_str())
        dprint(f"[main] System automaton has {Sys.num_states()} states and {Sys.num_edges()} edges.")

    # Load specification
    if args.spec:
        dprint(f"[main] Loading specification automaton from file: {args.spec}")
        Spec = next(iter(spot.automata(args.spec)))
        # complement the spec as we check emptiness of product with negated spec
        Spec = spot.complement(Spec)
        dprint(f"[main] (Complemented) specification automaton has {Spec.num_states()} states and {Spec.num_edges()} edges.")
    elif args.ltl:
        dprint(f"[main] Parsing LTL formula: {args.ltl}")
        formula = spot.formula(f"!({args.ltl})")  # use negated formula
        dprint(f"[main] Translating LTL formula: {formula}")
        Spec = spot.translate(formula)
        dprint(f"[main] Specification automaton has {Spec.num_states()} states and {Spec.num_edges()} edges.")
    else:
        raise ValueError("You must provide either --spec (HOA file) or --ltl (formula).")

    if DEBUG:
        with open(os.path.join("log", "spec.hoa"), "w") as f:
            f.write(Spec.to_str())

    # Enumerate all edges once, and precompute the grouping by source state.
    all_edges = enumerate_edges(Sys)
    edges_by_src = build_edges_by_src(all_edges)

    # The bounds come from CLI-provided HOA files (None means "no such bound").
    #   * env: the single original assumption. It bounds the search from above and
    #     is the reference for the printed "Changes w.r.t. env" block.
    #   * env_min: the union (join) of the --env-min files -- an assumption must be
    #     at least as strong as every one of them, i.e. ⪰ their join.
    #   * env_max: the intersection (meet) of the --env-max files and env -- an
    #     assumption must be at most as strong as every one of them, i.e. ⪯ their meet.
    env = parse_env_hoa(args.env, Sys, all_edges)
    env_min = parse_env_hoas(args.env_min, Sys, all_edges, join_envs)
    env_max = meet_envs([parse_env_hoas(args.env_max, Sys, all_edges, meet_envs), env])

    # An empty search box is an input error, not something to silently work around.
    try:
        check_env_bounds(env_min, env_max, all_edges, Sys)
    except ValueError as e:
        sys.exit(f"error: {e}")

    if DEBUG:
        for name, e in (("env", env), ("env_min", env_min), ("env_max", env_max)):
            if e is None:
                dprint(f"\n[main] {name}: none")
            else:
                dprint(f"\n[main] {name}:")
                print_env(e, all_edges, Sys, log_file)
        if args.include_invalid:
            dprint("\n[main] Including invalid (non-implementable) environments in the robustness set.")

    # Compute robustness (default bottom-up BFS, or output-sensitive dualization)
    if args.method == "dualize":
        Delta = computeRobustness_dualize(Sys, Spec, env_max, env_min, max_size=args.max_size, include_invalid=args.include_invalid)
    else:
        Delta = computeRobustness(Sys, Spec, env_max, env_min, max_size=args.max_size, include_invalid=args.include_invalid)

    # print final results to log if debug
    if DEBUG:
        dprint(f"\n[main] Computation complete. Found {len(Delta)} robust assumptions.")
        with open(os.path.join("log", "robustness.txt"), "w") as f:
            print_robustness(Delta, all_edges, Sys, file=f, env=env)
        log_file.close()

    # Print final results to console. With an original assumption (--env) given,
    # each robust assumption is additionally reported as the change to it.
    print_robustness(Delta, all_edges, Sys, env=env)
