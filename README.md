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
    [--env-min min1.hoa [min2.hoa ...]] \
    [--env-max max1.hoa [max2.hoa ...]] \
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
  When given, each robust assumption is also reported as the **changes to this assumption**
  (see [Output](#output) below).
* `--env-min min1.hoa [min2.hoa ...]` : (optional) One or more minimum assumptions, each bounding the
  explored relaxations **from below**, in the same HOA format as `--env`. Several files are combined by
  **union** into a single `env_min` (see [Combining several bounds](#combining-several-bounds) below).
  If omitted, the empty assumption is used (`env_min = None`).
* `--env-max max1.hoa [max2.hoa ...]` : (optional) One or more maximum assumptions, each bounding the
  explored relaxations **from above** just like `--env`. Several files — **together with `--env`** if it is
  given — are combined by **intersection** into a single `env_max`. Unlike `--env`, these only bound the
  search: they are never used as the reference for the printed changes. If omitted, only `--env` bounds
  from above.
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

Bound the search with **several** assumptions at once — the `--env-min` files are **unioned** into one
lower bound, the `--env-max` files are **intersected** with `--env` into one upper bound
(see [Combining several bounds](#combining-several-bounds)):

```bash
python computeRobustness.py \
    --sys examples/system.hoa --ltl "G(a -> Fb)" \
    --env examples/env_system.hoa \
    --env-min floor1.hoa floor2.hoa \
    --env-max ceiling1.hoa ceiling2.hoa
```

Cap the search from above without asking for the change report (`--env-max` bounds the search but is
not used as the reference for the printed changes, so the output stays in plain `(U, C, D)` form):

```bash
python computeRobustness.py --sys examples/system.hoa --ltl "G(a -> Fb)" --env-max examples/env_system.hoa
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

`--env`, `--env-min` and `--env-max` take **HOA files**. The env automaton uses the **same atomic propositions**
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

> **Note on untagged edges in an upper bound.** Untagged means **unconstrained**, and an upper bound
> caps every transition at its category in the file. So a transition left untagged in an `--env` /
> `--env-max` file may not be constrained *at all* by any explored assumption. If you want a
> transition to stay freely explorable, tag it `{0}` (unsafe = the weakest cap, i.e. no cap) in that
> file.

### Combining several bounds

`--env-min` and `--env-max` accept **several files**, which are folded into a **single** lower bound
`env_min` and a **single** upper bound `env_max` before the search starts. Think of each transition as
sitting at one level of the strengthening chain

```
unconstrained  <  dual-live  <  co-live  <  unsafe
```

Then, per transition:

| Combination                            | Rule                                       | Level-wise |
| -------------------------------------- | ------------------------------------------ | ---------- |
| `env_min` = union of the `--env-min` files | componentwise `U₁∪U₂`, `C₁∪C₂`, `D₁∪D₂` | **max** of the levels |
| `env_max` = intersection of the `--env-max` files **and `--env`** | componentwise `U₁∩U₂`, `C₁∩C₂`, `D₁∩D₂` | **min** of the levels |

This is the only combination that preserves what each file means:

* each `--env-min` file is a constraint the assumption must **contain**, so all of them hold iff the
  assumption is ⪰ their **union** (the weakest assumption above all of them);
* each `--env-max` file is a ceiling the assumption must stay **under**, so all of them hold iff the
  assumption is ⪯ their **intersection** (the strongest assumption below all of them).

Both operations keep the cumulative invariant `U ⊆ C ⊆ D`, so the result is again a valid assumption.
The search then explores exactly the box `env_min ⪯ · ⪯ env_max`.

**Note the asymmetry:** upper-bound files are *intersected*, so adding another `--env-max` file only
ever **shrinks** the search space. If you instead want to describe one assumption spread over several
files (e.g. one per `--sys` component), merge them into a single file first — `--env` is deliberately
single-file, since it is also the reference for the printed changes.

If the bounds **cross** — some transition is constrained more strongly by `env_min` than `env_max`
allows — the search box is empty and the program stops with an error naming the offending transitions:

```
error: the lower bound is stronger than the upper bound on 1 transition(s):
  0 --[a]--> 0 : env_min=unsafe  but  env_max=co-live
The search box is empty; relax --env-min or the upper bound (--env-max / --env).
```

With `--debug`, the combined `env`, `env_min` and `env_max` are dumped to `log/debug.log`.

### Output

The program prints the set of **robust assumptions Δ**. Each assumption is always printed in
full; with `--env` it is additionally summarized as its **changes** to the original assumption.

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

**With `--env`** — the same triple is printed, followed by a **`Changes w.r.t. env`** block.
Every robust assumption is a **weakening of `env`**, so the block lists, one line per transition,
the category that transition **moved from** and the category it **moved to**. Transitions that
keep their `env` category are not listed, so the block is exactly the relaxation of the original
assumption that makes the controller robust:

```
[algo] 28 environments explored, 2 robust assumptions found so far.
Robust assumptions Δ (each followed by its changes w.r.t. the original assumption --env):
U: [0 --[b]--> 1]
C\U: []
D\C: []
Changes w.r.t. env (3):
  0 --[a]--> 0  :    co-live -> unconstrained
  1 --[a]--> 0  :  dual-live -> unconstrained
  1 --[b]--> 1  :     unsafe -> unconstrained
---
U: []
C\U: []
D\C: [1 --[b]--> 1]
Changes w.r.t. env (4):
  0 --[a]--> 0  :    co-live -> unconstrained
  0 --[b]--> 1  :     unsafe -> unconstrained
  1 --[a]--> 0  :  dual-live -> unconstrained
  1 --[b]--> 1  :     unsafe -> dual-live
---
Total robust assumptions found: 2
```


### Search strategies

Two strategies compute the **same** robustness set Δ; choose with `--method`.

* **`bfs`** (default): a bottom-up search — starting from the minimum assumption (`env_min`, or the
  empty assumption), it repeatedly strengthens non-robust assumptions (one transition at a time, up to
  `env_max`), skipping assumptions already dominated by a known robust one, until it finds all **minimal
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

* All automata — including `--env`/`--env-min`/`--env-max` — must be provided in **HOA format** unless using `--ltl`.
* Both search strategies take the same bounds: a single lower bound `env_min` and a single upper bound
  `env_max`, obtained from the CLI files as described in
  [Combining several bounds](#combining-several-bounds).
* Internally, transitions in `(U, C, D)` are stored as edge indices from the enumeration order of
  `enumerate_edges(Sys)`. 
* The algorithm may be expensive on large automata because it explores assumption sets systematically.
* Debug mode is intended for testing.