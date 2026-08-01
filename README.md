# Robustness Computation for Control Systems

This project provides Python code to **compute robustness** of a controller against a system and a specification using automata-theoretic methods.  
It builds on the [Spot](https://spot.lrde.epita.fr/) library for ω-automata manipulation.


## Requirements

- **Python 3.11+**
- [Spot](https://spot.lrde.epita.fr/) with Python bindings (tested with Spot 2.14)
  - Install via conda (recommended):

    ```bash
    conda install -c conda-forge spot
    ```

  - Or build from source if needed (see Spot docs).
- Standard Python libraries:
  - `collections`
  - `argparse`


## Command-line usage

```bash
python computeRobustness.py \
    --sys system1.hoa [system2.hoa ...] \
    [--spec spec.hoa | --ltl "formula"] \
    [--env env.hoa] \
    [--env-min env_min.hoa] \
    [--exclusive-ap] \
    [--max_size N] \
    [--include-invalid] \
    [--method {bfs,dualize}] \
    [--debug]
```

**Arguments:**

* `--sys system1.hoa [system2.hoa ...]` : One or more system automaton files in HOA format.
  If multiple files are given, they are composed with synchronous product.
* `--spec spec.hoa` : Specification automaton file in HOA format.
  The automaton is complemented before use.
* `--ltl "formula"` : LTL formula as the specification.
  The formula is **negated first**, then translated to an automaton.
* `--env env.hoa` : (optional) Original assumption that bounds the explored relaxations **from above**,
  given as an **environment HOA file** (see [Environment HOA files](#environment-hoa-files) below).
  If omitted, there is no upper bound (`env = None`).
  When given, the results are printed as the **changes to this assumption** rather than in
  absolute form (see [Output](#output) below).
* `--env-min env_min.hoa` : (optional) Minimum assumption that bounds the explored relaxations **from below**,
  in the same HOA format as `--env`. If omitted, the empty assumption is used (`env_min = None`).
* `--exclusive-ap` : (optional) Use the `exclusive-ap` option when composing multiple `--sys` automata.
  If omitted, a plain product is taken.
* `--max_size N` : (optional) Limit the size of Δ (robust assumption set) explored.
* `--include-invalid` : (optional) Include invalid (non-implementable) environments in the robustness set. By default, only implementable environments are included.
* `--method {bfs,dualize}` : (optional) Search strategy for computing Δ; defaults to `bfs`.
  Both strategies return the **same** robustness set Δ.
  * `bfs` : the bottom-up algorithm — starts from the minimum assumption and strengthens
    non-robust assumptions one transition at a time until all minimal robust assumptions are found.
  * `dualize` : an **output-sensitive** method that searches the robustness frontier directly
    via monotone dualization (it descends to minimal robust assumptions and regenerates the
    "uncovered" candidates until none is robust, then keeps the implementable ones). It avoids
    enumerating the whole non-robust region, so it is faster when the relaxation space is large
    but Δ is a small/thin frontier; on small or dense instances the default `bfs` is usually
    faster. See [Search strategies](#search-strategies) below.
* `--debug` : (optional) Enable debug printing of algorithm steps and HOA files to folder `log/`. (Creates `log` directory if it doesn't exist.)
* `--help` : Show help message and exit.

### Example usage

Run robustness analysis on a system and specification automaton:

```bash
python computeRobustness.py --sys examples/system.hoa --spec examples/spec.hoa
```

Run with multiple system components and a specification automaton:

```bash
python computeRobustness.py \
    --sys examples/sys1.hoa examples/sys2.hoa \
    --spec examples/spec.hoa 
```

Run with an LTL formula instead of a specification automaton:

```bash
python computeRobustness.py --sys examples/system.hoa --ltl "G(a -> Fb)"
```

Restrict to robustness set to at most size 10:

```bash
python computeRobustness.py --sys examples/system.hoa --spec examples/spec.hoa --max_size 10
```

Bound the explored relaxations with an original assumption `env` given as a HOA file
(see the format below; the example file makes the `b`-loop co-live and the `a`-loop dual-live):

```bash
python computeRobustness.py --sys examples/system.hoa --ltl "G(a -> Fb)" --env examples/env_system.hoa
```

Compose multiple system components using the `exclusive-ap` product option:

```bash
python computeRobustness.py --sys examples/sys1.hoa examples/sys2.hoa --spec examples/spec.hoa --exclusive-ap
```

Use the output-sensitive `dualize` strategy (same Δ, faster on large systems with a small robustness set):

```bash
python computeRobustness.py --sys examples/system.hoa --spec examples/spec.hoa --method dualize
```

### Environment HOA files

`--env` and `--env-min` take a **HOA file**. The env automaton uses the **same atomic propositions**
and the **same state numbering** as the system; you tag the transitions you want to constrain using
**acceptance-set marks** that name their category:

| Mark  | Category    | Meaning                                    |
| ----- | ----------- | ------------------------------------------ |
| `{0}` | unsafe (U)  | the transition cannot be taken |
| `{1}` | co-live (C) | the transition may be taken only finitely often |
| `{2}` | dual-live (D) | infinitely often the transition must not be taken |

* Each tagged edge is matched against the system automaton by its **source**, **destination**, and
  **label**.
* An edge may carry **several marks** at once (e.g. `{0 1}`).
* **Untagged edges are ignored**, so you only need to list the edges you care about. The env must
  still declare the **same states** as the system (same `States:` count and numbering); states with
  no tagged edges are just empty `State:` blocks. `Start:` is required by HOA but its value is ignored.
* The env automaton's **acceptance condition is not used** — only the marks are read. Declare any
  acceptance with at least 3 sets; `Acceptance: 3 t` is the simplest. (You only need to declare as
  many sets as the highest mark you use.)

The three sets are interpreted **cumulatively** (`U ⊆ C ⊆ D`): an unsafe transition is automatically
also co-live and dual-live, so any missing containment is closed for you.

Example (`examples/env_system.hoa`, for `examples/system.hoa` whose single state `0` has self-loops
labeled `a` and `b`):

```
HOA: v1
States: 1
Start: 0
AP: 2 "a" "b"
Acceptance: 3 t
--BODY--
State: 0
[1] 0 {1}    /* b-loop: co-live  (taken only finitely often) */
[0] 0 {2}    /* a-loop: dual-live (infinitely often must not be taken) */
--END--
```

### Output

The program prints the set of **robust assumptions Δ**. The form depends on whether an
original assumption was given with `--env`.

Each assumption is a triple `(U, C, D)` where:

* **U** (unsafe): transitions that are removed (cannot be taken).
* **C** (co-live): transitions that are constrained to occur only finitely often.
  Implemented as a **single** Streett pair `Fin(C)` (one acceptance set marking all
  co-live edges), so co-live edges are eventually never taken.
* **D** (dual-live): for each **source state** `u` that has an outgoing dual-live
  edge, if `u` is taken infinitely often then a non-dual-live edge of `u` must be
  taken infinitely often (i.e. `G F (not dual-live)` at `u`). Implemented as
  **one Streett pair per such source state**, `Fin(f_u) | Inf(g_u)`, where `f_u`
  marks every kept edge out of `u` (the guard "`u` taken i.o.") and `g_u` marks the
  non-dual-live edges out of `u`. This is one pair per state-action, independent of
  how many dual-live edges `u` has.

**Without `--env`** — each assumption is printed in absolute form, as a triple `(U, C, D)`:

```
[algo] 31 environments explored, 8 robust assumptions found so far.
Robust assumptions Δ:
U: [0 --[b]--> 1; 1 --[b]--> 0]
C\U: []
D\C: []
---
U: []
C\U: [1 --[a]--> 0]
...
...
...
---
Total robust assumptions found: 8
```

**With `--env`** — every robust assumption is a **weakening of `env`**, so only the
**changes to `env`** are printed. Each line lists the transitions that were **demoted**
to that category; transitions that keep their `env` category are omitted:

```
[algo] 31 environments explored, 8 robust assumptions found so far.
Robust assumptions Δ (changes to the original assumption --env; unchanged transitions omitted):
U -> C\U: [0 --[b]--> 1]
C -> D\C: [1 --[a]--> 0]
D -> unconstrained: []
---
...
---
Total robust assumptions found: 8
```

| Line                 | Lists the transitions that ...                                            |
| -------------------- | ------------------------------------------------------------------------- |
| `U -> C\U`           | were **unsafe** in `env` and are only **co-live** in the robust assumption |
| `C -> D\C`           | were **co-live** in `env` and are only **dual-live** in the robust assumption |
| `D -> unconstrained` | were **dual-live** in `env` and carry **no constraint** in the robust assumption |

Because the categories are cumulative (`U ⊆ C ⊆ D`), the "from" side is read cumulatively too:
a transition that was unsafe in `env` is also co-live and dual-live in `env`, so if it drops two
levels to dual-live it is listed under `C -> D\C`, and if it drops all the way it is listed under
`D -> unconstrained`. Every changed transition therefore appears **exactly once**, under the
category it landed in. There is no `-> U` line: unsafe is the strongest category, so nothing can
be demoted *to* it. All three lines empty means `env` itself is robust and needs no relaxation.

(Debug dumps in `log/debug.log` always show the absolute `(U, C, D)` form, since they trace the
raw assumptions the search visits; `log/robustness.txt` matches the console output.)


### Search strategies

Two strategies compute the **same** robustness set Δ; choose with `--method`.

* **`bfs`** (default): a bottom-up search — starting from the minimum assumption (`env_min`, or the
  empty assumption), it repeatedly strengthens non-robust assumptions (one transition at a time, up to
  `env`), skipping assumptions already dominated by a known robust one, until it finds all **minimal
  robust assumptions**.

* **`dualize`**: an **output-sensitive** alternative. It exploits two structural facts — robustness is
  *monotone* (an assumption that is robust stays robust when strengthened) and implementability is a
  *down-set* (an assumption that is valid stays valid when weakened) — so that
  Δ = (minimal robust assumptions) ∩ (implementable). It descends from the top of the search space to
  minimal robust assumptions and regenerates the maximal not-yet-covered candidates until none is
  robust, then keeps the implementable ones. This searches only the robustness *frontier* instead of
  the whole non-robust region.

**Which to use.** Both are exact. `dualize` does roughly `O(|Δ|·|R|)` robustness checks instead of one
per non-robust assumption, so it wins when the relaxation space is large but Δ is a small/thin frontier;
it pays a combinatorial overhead to regenerate candidates, so on small or dense instances the default
`bfs` is usually faster. When in doubt, use `bfs`.

## Notes

* All automata — including `--env`/`--env-min` — must be provided in **HOA format** unless using `--ltl`.
* Internally, transitions in `(U, C, D)` are stored as edge indices from the enumeration order of
  `enumerate_edges(Sys)`. 
* The algorithm may be expensive on large automata because it explores assumption sets systematically.
* Debug mode is intended for testing.