"""Library of RARE: robustness checks, the Top-Down and Dualize algorithms, and robustness comparison."""

import spot
from collections import deque, namedtuple
import os, sys


# ---------- Global state ----------
DEBUG = False
log_file = None

# Edge enumeration of the current system (see set_system); assumptions are sets of edge indices.
all_edges = []          # list of (idx, src, dst, cond_bdd, acc_mark)
edges_by_src = {}       # src state -> list of outgoing edge indices


def dprint(msg):
    """Print to the debug log if debugging is enabled."""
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
    """Install an already enumerated system as the current system."""
    global all_edges, edges_by_src
    all_edges = edges
    edges_by_src = by_src if by_src is not None else build_edges_by_src(edges)
    return all_edges


def set_system(Sys):
    """Enumerate the edges of Sys and install it as the current system."""
    return install_system(enumerate_edges(Sys))


# ---------- Assumption levels ----------
# Constraint level of a transition; a higher level is less relaxed.
_LEVEL_NAME = {0: "unconstrained", 1: "dual-live", 2: "co-live", 3: "unsafe"}


def env_level(idx, envp):
    """Level of transition idx in the cumulative assumption envp."""
    U, C, D = envp
    return 3 if idx in U else 2 if idx in C else 1 if idx in D else 0


def join_envs(envs):
    """Componentwise union of a list of assumptions; None if the list is empty."""
    envs = [e for e in envs if e is not None]
    if not envs:
        return None
    U = frozenset().union(*(e[0] for e in envs))
    C = frozenset().union(*(e[1] for e in envs))
    D = frozenset().union(*(e[2] for e in envs))
    return (U, C, D)


def meet_envs(envs):
    """Componentwise intersection of a list of assumptions; None if the list is empty."""
    envs = [e for e in envs if e is not None]
    if not envs:
        return None
    U = frozenset(envs[0][0]).intersection(*(e[0] for e in envs[1:]))
    C = frozenset(envs[0][1]).intersection(*(e[1] for e in envs[1:]))
    D = frozenset(envs[0][2]).intersection(*(e[2] for e in envs[1:]))
    return (U, C, D)


# ---------- Validity ----------
def is_implementable(envp):
    """True iff the assumption is valid, i.e., every state has a non-dual-live outgoing edge."""
    U, C, D = envp

    dprint("[valid] Checking validity")

    for src, edges in edges_by_src.items():
        if all(e in D for e in edges):
            dprint(f"[valid] Invalid: state {src} has no non-dual-live outgoing edge.")
            return False
    dprint("[valid] Valid.")
    return True


# ---------- Robustness check ----------
def checkRobustness(Sys, Spec, envp):
    """True iff Sys satisfies the specification under envp (Spec is the negated specification)."""
    U, C, D = envp

    dprint("[check] Checking robustness")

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

    # --- Step 3. Streett encoding: one Fin set for co-live edges, one pair per source state of a dual-live edge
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
        raise RuntimeError(
            f"checkRobustness needs {total_sets} acceptance sets, but Spot's limit is 32. "
            f"This relaxation has dual-live transitions at {len(dl_srcs)} source state(s) "
            f"(two sets each){' plus a co-live set' if C else ''}. "
            f"Reduce the number of such source states (e.g., with --bound), "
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

    # --- Step 5. Add edges with proper acceptance marks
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

    return robust


# ---------- Top-Down algorithm (Algorithm 1) ----------
def leq_env(env1, env2):
    """True iff env1 is at least as relaxed as env2 (or either is None)."""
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
    return {envpp for envpp in Set if leq_env(envpp, env_max)}


def computeRobustness(Sys, Spec, env_max=None, env_min=None, max_size=None, include_invalid=False):
    """Compute the robustness Δ with the Top-Down algorithm (env_max: assumption, env_min: bound)."""
    return set(computeRobustness_iter(Sys, Spec, env_max, env_min,
                                      max_size=max_size, include_invalid=include_invalid))


def computeRobustness_iter(Sys, Spec, env_max=None, env_min=None, max_size=None,
                           include_invalid=False, label=""):
    """Generator version of computeRobustness that yields each maximal relaxation when it is found."""
    Delta = set()
    visited = set()

    start_env = env_min if env_min is not None else (frozenset(), frozenset(), frozenset())
    queue = deque([start_env])
    queued = {start_env}

    counter = 0
    while queue and (max_size is None or len(Delta) < max_size):
        envp = queue.popleft()
        if envp in visited:
            continue
        visited.add(envp)

        if DEBUG:
            dprint(f"\n[top-down] Popped relaxation: U={sorted(envp[0])}, C={sorted(envp[1])}, D={sorted(envp[2])}")
            print_env(envp, all_edges, Sys, log_file)

        if not include_invalid and not is_implementable(envp):
            counter += 1
            dprint(f"[top-down] {counter} relaxations explored, {len(Delta)} maximal relaxations found so far.")
            print(f"[top-down{label}] {counter} relaxations explored, {len(Delta)} maximal relaxations found so far.", end='\r', flush=True)
            continue

        # Dominance test: skip relaxations that are at most as relaxed as an element of Δ.
        if any(leq_env(d, envp) for d in Delta):
            dprint("[top-down] Dominated by an element of Δ; skipping the robustness check")
            counter += 1
            dprint(f"[top-down] {counter} relaxations explored, {len(Delta)} maximal relaxations found so far.")
            print(f"[top-down{label}] {counter} relaxations explored, {len(Delta)} maximal relaxations found so far.", end='\r', flush=True)
            continue

        found = None
        if checkRobustness(Sys, Spec, envp):
            Delta.add(envp)
            found = envp
            dprint("[top-down] Added the relaxation to Δ")
        else:
            # Enqueue the one-step less relaxed relaxations (OneStepTighten).
            new_envs = [e for e in onestepstrong(envp, env_max)
                        if e not in visited and e not in queued]
            queue.extend(new_envs)
            queued.update(new_envs)
            if DEBUG:
                dprint(f"[top-down] Enqueued {len(new_envs)} less relaxed relaxations: {[ (sorted(e[0]), sorted(e[1]), sorted(e[2])) for e in new_envs ]}")
        counter += 1
        dprint(f"[top-down] {counter} relaxations explored, {len(Delta)} maximal relaxations found so far.")
        print(f"[top-down{label}] {counter} relaxations explored, {len(Delta)} maximal relaxations found so far.", end='\r', flush=True)
        if found is not None:
            yield found
    print()


# ---------- Dualize algorithm (Algorithm 2) ----------
# Relaxations are handled as vectors of transition levels.

def env_to_levels(envp):
    """Level vector of a cumulative assumption (U, C, D)."""
    return tuple(env_level(idx, envp) for idx in range(len(all_edges)))


def levels_to_env(levels):
    """Inverse of env_to_levels: a level vector to a cumulative (U,C,D)."""
    U = frozenset(i for i, l in enumerate(levels) if l >= 3)
    C = frozenset(i for i, l in enumerate(levels) if l >= 2)
    D = frozenset(i for i, l in enumerate(levels) if l >= 1)
    return (U, C, D)


def _vec_leq(a, b):
    """Componentwise a <= b, i.e., a is at least as relaxed as b."""
    return all(x <= y for x, y in zip(a, b))


def computeRobustness_dualize(Sys, Spec, env_max=None, env_min=None, max_size=None, include_invalid=False):
    """Compute the robustness Δ with the Dualize algorithm (env_max: assumption, env_min: bound)."""
    Delta = set(computeRobustness_dualize_iter(
        Sys, Spec, env_max, env_min, max_size=max_size, include_invalid=include_invalid))
    if max_size is not None and len(Delta) > max_size:
        Delta = set(list(Delta)[:max_size])
    return Delta


def computeRobustness_dualize_iter(Sys, Spec, env_max=None, env_min=None, max_size=None,
                                   include_invalid=False, label=""):
    """Generator version of computeRobustness_dualize that yields each maximal relaxation when it is found."""
    n = len(all_edges)
    edges = range(n)
    hi = list(env_to_levels(env_max)) if env_max is not None else [3] * n
    lo = list(env_to_levels(env_min)) if env_min is not None else [0] * n
    lo = [min(lo[e], hi[e]) for e in edges]

    cache = {}

    def oracle(levels):
        """Memoized robustness check of a level vector."""
        v = cache.get(levels)
        if v is None:
            v = checkRobustness(Sys, Spec, levels_to_env(levels))
            cache[levels] = v
        return v

    def descend(u):
        """Relax u one transition at a time while it stays robust (Ascend)."""
        v = list(u)
        for e in edges:
            while v[e] > lo[e]:
                v[e] -= 1
                if not oracle(tuple(v)):
                    v[e] += 1
                    break
        return tuple(v)

    def maximal_uncovered(MIN):
        """Least relaxed level vectors in the box that are not covered by MIN (MinUncovered)."""
        if not MIN:
            return [tuple(hi)]
        cands = []

        def rec(idx, curhi):
            if idx == len(MIN):
                cands.append(tuple(curhi))
                return
            m = MIN[idx]
            for e in edges:
                if m[e] > lo[e]:  # make e less relaxed than in m
                    nh = list(curhi)
                    if m[e] - 1 < nh[e]:
                        nh[e] = m[e] - 1
                    rec(idx + 1, nh)

        rec(0, list(hi))
        cands = list(set(cands))
        return [c for c in cands if not any(d != c and _vec_leq(c, d) for d in cands)]

    MIN = []  # maximal robust relaxations found so far, valid or not
    counter = 0
    while max_size is None or len(MIN) < max_size:
        seeds = maximal_uncovered(MIN)
        advanced = False
        found = None
        for u in seeds:
            if oracle(u):
                m = descend(u)
                if m in MIN:  # guard against loops
                    continue
                MIN.append(m)
                advanced = True
                counter += 1
                dprint(f"[dualize] {counter} maximal robust relaxations found, "
                       f"{len(cache)} robustness checks so far.")
                print(f"[dualize{label}] {counter} maximal robust relaxations found, "
                      f"{len(cache)} robustness checks so far.", end='\r', flush=True)
                envp = levels_to_env(m)
                if include_invalid or is_implementable(envp):
                    found = envp
                break
        if found is not None:
            yield found
        if not advanced:
            break
    print()


# ---------- Printing ----------
def edge_to_str(idx, edges, aut):
    """Pretty-print a single edge with AP conditions."""
    _, src, dst, cond, _ = edges[idx]
    cond_str = spot.bdd_format_formula(aut.get_dict(), cond)
    return f"{src} --[{cond_str}]--> {dst}"

def env_changes(envp, env, edges):
    """Transitions whose level differs between envp and env, as (idx, level in env, level in envp)."""
    return [(idx, env_level(idx, env), env_level(idx, envp))
            for idx in range(len(edges))
            if env_level(idx, env) != env_level(idx, envp)]


def print_env(envp, edges, aut, file=sys.stdout, env=None):
    """Print an assumption as its sets S, C\\S, and L\\C, followed by its changes to env if given."""
    U, C, D = envp
    D = D - C
    C = C - U
    U_str = [edge_to_str(i, edges, aut) for i in sorted(U)]
    C_str = [edge_to_str(i, edges, aut) for i in sorted(C)]
    D_str = [edge_to_str(i, edges, aut) for i in sorted(D)]
    print("S:", "[{}]".format("; ".join(U_str)), file=file)
    print("C\\S:", "[{}]".format("; ".join(C_str)), file=file)
    print("L\\C:", "[{}]".format("; ".join(D_str)), file=file)
    if env is not None:
        changes = env_changes(envp, env, edges)
        if not changes:
            print("Changes to the assumption: none", file=file)
        else:
            print(f"Changes to the assumption ({len(changes)}):", file=file)
            rows = [(edge_to_str(i, edges, aut), _LEVEL_NAME[o], _LEVEL_NAME[n])
                    for i, o, n in changes]
            w_edge = max(len(r[0]) for r in rows)
            w_old = max(len(r[1]) for r in rows)
            for e_str, old, new in rows:
                print(f"  {e_str:<{w_edge}}  :  {old:>{w_old}} -> {new}", file=file)
    print("---", file=file)

def print_robustness(Delta, edges, aut, file=sys.stdout, env=None):
    """Print the robustness Δ, each maximal relaxation followed by its changes to env if given."""
    if env is not None:
        print("Robustness Δ (each maximal relaxation is followed by its changes to the "
              "assumption):", file=file)
    else:
        print("Robustness Δ:", file=file)
    for envp in Delta:
        print_env(envp, edges, aut, file=file, env=env)
    print(f"Number of maximal relaxations: {len(Delta)}", file=file)


# ---------- Assumption files ----------
# Edge marks in an assumption file: {0} = unsafe, {1} = co-live, {2} = dual-live.
_ENV_MARK_TO_BUCKET = {0: "U", 1: "C", 2: "D"}


def match_transition(src, dst, guard, Sys, edges):
    """Indices of the edges of Sys from src to dst whose label equals guard."""
    target = spot.formula_to_bdd(spot.formula(guard), Sys.get_dict(), Sys)
    return {idx for (idx, s, d, cond, acc) in edges
            if s == src and d == dst and cond == target}


def parse_env_hoa(path, Sys, edges):
    """Parse an assumption file into a cumulative triple (U, C, D); None if path is None."""
    if path is None:
        return None

    env_aut = next(iter(spot.automata(path)))
    buckets = {"U": set(), "C": set(), "D": set()}

    for src in range(env_aut.num_states()):
        for e in env_aut.out(src):
            marks = list(e.acc.sets())
            if not marks:
                continue  # unmarked edges are unconstrained
            guard = spot.bdd_format_formula(env_aut.get_dict(), e.cond)
            matched = match_transition(src, e.dst, guard, Sys, edges)
            if not matched:
                raise ValueError(
                    f"{path}: edge {src} --[{guard}]--> {e.dst} has no matching "
                    f"transition in the system."
                )
            for m in marks:
                bucket = _ENV_MARK_TO_BUCKET.get(m)
                if bucket is None:
                    raise ValueError(
                        f"{path}: edge {src} --[{guard}]--> {e.dst} uses mark "
                        f"{{{m}}}, but only {{0}} (unsafe), {{1}} (co-live), and "
                        f"{{2}} (dual-live) are defined."
                    )
                buckets[bucket] |= matched

    U = frozenset(buckets["U"])
    C = frozenset(buckets["C"]) | U
    D = frozenset(buckets["D"]) | C
    return (U, C, D)


def parse_env_hoas(paths, Sys, edges, combine):
    """Parse several assumption files and combine them; None if there are none."""
    if not paths:
        return None
    return combine([parse_env_hoa(p, Sys, edges) for p in paths])


def check_env_bounds(env_min, env_max, edges, aut):
    """Raise a ValueError if the bound is less relaxed than the assumption on some transition."""
    if env_min is None or env_max is None:
        return
    bad = [(idx, env_level(idx, env_min), env_level(idx, env_max))
           for idx in range(len(edges))
           if env_level(idx, env_min) > env_level(idx, env_max)]
    if not bad:
        return
    lines = [f"  {edge_to_str(idx, edges, aut)} : bound={_LEVEL_NAME[lo]}  but  "
             f"assumption={_LEVEL_NAME[hi]}" for idx, lo, hi in bad]
    raise ValueError(
        f"the relaxation bound is less relaxed than the assumption on {len(bad)} transition(s):\n"
        + "\n".join(lines)
        + "\nNo relaxation of the assumption is at most as relaxed as the bound; "
          "adjust --bound or --assumption."
    )


# ---------- Robustness comparison ----------
class ComparisonSide:
    """One side of a robustness comparison: its inputs and the part of its Δ found so far."""

    def __init__(self, name, desc, Sys, Spec, edges, search,
                 env=None, env_min=None, env_max=None, include_invalid=False):
        self.name = name              # short label used in the verdict lines
        self.desc = desc              # description for the legend
        self.Sys = Sys
        self.Spec = Spec
        self.edges = edges            # this system's edge enumeration
        self.by_src = build_edges_by_src(edges)
        self.search = search
        self.env = env                # assumption, for the change report
        self.env_min = env_min        # bound
        self.env_max = env_max
        self.include_invalid = include_invalid
        self.Delta = []               # elements of Δ found so far, in discovery order
        self.keyed = []               # the same, in the common transition vocabulary
        self.complete = False         # True once the search has been exhausted
        self.checks = 0               # robustness checks spent on the comparison
        self._gen = None
        self._index = None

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

    def key_index(self):
        """Transition key -> edge index in this system (built once)."""
        if self._index is None:
            self._index = {edge_key(idx, self.edges, self.Sys): idx
                           for idx in range(len(self.edges))}
        return self._index

    def translate(self, keyed):
        """A keyed assumption as a cumulative (U, C, D) over this system's edges."""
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
        """True iff envp lies between this side's assumption and bound and is valid."""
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
        """True iff a found element of this side's Δ is at least as relaxed as keyed."""
        return any(keyed_leq(mine, keyed) for mine in self.keyed)


class _Direction:
    """One direction of a comparison: is `tester` at least as robust as `source`?"""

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
            if self.tester.covers(keyed):        # covered by a found element
                self.deferred.discard(idx)
                continue
            if self.tester.complete:
                self.blocking.append((self.source.Delta[idx], keyed))
                self.verdict = False
                continue
            if idx in self.deferred:             # already known to be robust
                still.append(idx)
                continue
            if not self.tester.is_robust_against(keyed):   # not robust: refutes this direction
                self.blocking.append((self.source.Delta[idx], keyed))
                self.verdict = False
                continue
            if self.tester.in_box(self.tester.translate(keyed)):  # robust and in the box: covered
                continue
            self.deferred.add(idx)                # only a complete Δ can settle it
            still.append(idx)
        self.pending = still
        if self.verdict is None and self.source.complete and not self.pending:
            self.verdict = True


def compare_robustness(sideA, sideB, early=True):
    """Compare the robustness of two sides; with early, stop the searches once the verdict is settled."""
    dirs = (_Direction(sideA, sideB), _Direction(sideB, sideA))

    if not early:
        sideA.run_to_completion()
        sideB.run_to_completion()

    for d in dirs:
        d.pending = list(range(len(d.source.Delta)))
        d.classify()

    while any(d.verdict is None for d in dirs):
        advanced = False
        for side in (sideB, sideA):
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


# Result of a comparison.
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
    """Identity of transition idx independent of the edge enumeration: (source, label, destination)."""
    _, src, dst, cond, _ = edges[idx]
    return (src, spot.bdd_format_formula(aut.get_dict(), cond), dst)


def env_to_keyed(envp, edges, aut):
    """An assumption as {transition key: level}, without unconstrained transitions."""
    keyed = {}
    for idx in range(len(edges)):
        level = env_level(idx, envp)
        if level:
            keyed[edge_key(idx, edges, aut)] = level
    return keyed


def keyed_leq(a, b):
    """True iff the keyed assumption a is at least as relaxed as b."""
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
              "relaxation, so the comparison is vacuous.", file=file)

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
        # Relaxations the other side is robust against and this one is not.
        print(f"  {len(blocking)} relaxation(s) in Δ({other}) have no "
              f"at-least-as-relaxed counterpart in Δ({name}):", file=file)
        for _, keyed in blocking:
            for i, line in enumerate(keyed_env_lines(keyed)):
                print(f"  {'-' if i == 0 else ' '} {line}", file=file)

    print(f"\nVerdict: {cmp_result.verdict}.", file=file)
    print(f"(the comparison itself spent {cmp_result.checks} extra robustness "
          f"check(s))", file=file)
