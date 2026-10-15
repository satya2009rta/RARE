# RARE: Robustness Analysis under Relaxed Environments

This project provides Python code to **compute the robustness** of a controller against relaxations of an
environmental assumption, for a given system and specification, using automata-theoretic methods.
It builds on the [Spot](https://spot.lre.epita.fr/) library for ω-automata manipulation.

The folder [`artifact/`](artifact/) contains the minimal version of this code that accompanies the paper.


## Requirements

- **Python 3.9+**
- [Spot](https://spot.lre.epita.fr/) with Python bindings (tested with Spot 2.11 and 2.14)
  - Install via conda (recommended):

    ```bash
    conda install -c conda-forge spot
    ```

  - Or build from source if needed (see Spot docs).


## Notation

This README follows the notation of the paper.

* An **assumption** A = ⟨S, C, L⟩ consists of the **unsafe** transitions S, which are never taken, the
  **co-live** transitions C, which are taken only finitely often, and the **dual-live** transitions L,
  which may be taken infinitely often, but not forever, with S ⊆ C ⊆ L. All other transitions are
  **unconstrained**. The code stores an assumption as the triple `(U, C, D)`, where `U` is S, `C` is C,
  and `D` is L.
* Every transition is at one of four **levels**, ordered from the **least relaxed** to the **most
  relaxed**: unsafe, co-live, dual-live, and unconstrained.
* A **relaxation** of A is an assumption A′ = ⟨S′, C′, L′⟩ with S′ ⊆ S, C′ ⊆ C, and L′ ⊆ L, i.e., every
  transition is at a level that is at least as relaxed as in A. The **relaxation order** A ⪯ A′ means
  that A′ is at least as relaxed as A.
* The **relaxation bound** Â is the most relaxed assumption that is considered: the search explores the
  relaxations A′ with A ⪯ A′ ⪯ Â. By default, Â = ⟨∅, ∅, ∅⟩, i.e., every transition may become
  unconstrained.
* A relaxation is **valid** if the environment can obey it, i.e., every state with an outgoing transition
  has an outgoing transition that is not dual-live. Every relaxation of a valid assumption is valid.
* Robustness is **monotone**: a controller that is robust against a relaxation is also robust against
  every less relaxed one.
* The **robustness** Δ is the set of **maximal relaxations**: the valid relaxations A′ ⪯ Â against which
  the controller is robust, such that it is robust against no strictly more relaxed valid relaxation
  A″ ⪯ Â.


## Files

| File                   | Role                                                                       |
| ---------------------- | -------------------------------------------------------------------------- |
| `robustness.py`        | The **library**: assumption levels, robustness check, the Δ searches, printing, assumption HOA parsing, robustness comparison. |
| `computeRobustness.py` | The **command line front end**.                                            |
| `reproduce_table.py`   | Reproduces Table 1 of the paper as a CSV file (see [Reproducing Table 1](#reproducing-table-1)). |
| `scripts/`             | Helper tools (`viz.py`, `delta_to_env_hoa.py`, `lift_env_hoa.py`, `hoa_to_lts_dot.py`, `run_experiments.py`). |
| `examples/`            | Small examples and the case studies (`oyster`, `pump`, `therac25`, `voting`). |
| `artifact/`            | The minimal version of this code that accompanies the paper.               |

The library works on **one system at a time**: `set_system(Sys)` installs a system and builds the
edge enumeration that assumptions index into.

## Command-line usage

```bash
python computeRobustness.py \
    --sys system1.hoa [system2.hoa ...] \
    [--spec spec.hoa | --ltl "formula"] \
    [--assumption assumption.hoa] \
    [--bound bound1.hoa [bound2.hoa ...]] \
    [--compare-sys sysB1.hoa [sysB2.hoa ...]] \
    [--compare-spec specB.hoa | --compare-ltl "formula"] \
    [--compare-full] \
    [--exclusive-ap] \
    [--max-size N] \
    [--include-invalid] \
    [--method {top-down,dualize}] \
    [--debug]
```

**Arguments:**

* `--sys system1.hoa [system2.hoa ...]` : One or more system automaton files in HOA format.
  If multiple files are given, they are composed with synchronous product.
* `--spec spec.hoa` : Specification automaton file in HOA format.
  The automaton is complemented before use.
* `--ltl "formula"` : LTL formula as the specification.
  The formula is **negated first**, then translated to an automaton.
* `--assumption assumption.hoa` : (optional) The assumption A, given as an **assumption HOA file** (see
  [Assumption HOA files](#assumption-hoa-files) below). Every explored relaxation is at least as relaxed
  as A, and each maximal relaxation is also reported as its **changes to A** (see [Output](#output)
  below). If omitted, A declares every transition unsafe, so every assumption up to the relaxation bound
  is explored.
* `--bound bound1.hoa [bound2.hoa ...]` : (optional) One or more relaxation bounds, in the same HOA format
  as `--assumption`; every explored relaxation is at most as relaxed as each of them. Several files are
  combined by the **union** of their constraint sets into a single relaxation bound Â, i.e., per
  transition the least relaxed level among the files. If omitted, Â = ⟨∅, ∅, ∅⟩, i.e., every transition
  may become unconstrained.
* `--compare-sys sysB1.hoa [sysB2.hoa ...]` : (optional) Compare the robustness of **two systems**,
  holding the specification and the assumption fixed. Takes the second system as one or more HOA
  files, composed exactly like `--sys`. See [Comparing robustness](#comparing-robustness).
* `--compare-spec specB.hoa` : (optional) Compare the robustness of **two specifications**, holding the
  system and the assumption fixed. Takes the second specification as a HOA file.
* `--compare-ltl "formula"` : (optional) Like `--compare-spec`, but gives the second specification as an
  LTL formula. At most one of `--compare-sys`, `--compare-spec`, and `--compare-ltl` may be used at a
  time.
* `--compare-full` : (optional) In comparison mode, compute both robustness sets **completely** before
  comparing. By default, the two searches are stopped as soon as the verdict is settled, which is faster
  but can leave the printed robustness sets partial. The verdict is the same either way.
* `--exclusive-ap` : (optional) Use the `exclusive-ap` option when composing multiple `--sys` automata.
  If omitted, a plain product is taken.
* `--max-size N` : (optional) Stop the search once Δ contains N maximal relaxations.
* `--include-invalid` : (optional) Include invalid relaxations, which the environment cannot obey, in the
  robustness set. By default, only valid relaxations are included.
* `--method {top-down,dualize}` : (optional) Algorithm for computing Δ; defaults to `top-down`.
  Both algorithms return the **same** robustness Δ.
  * `top-down` : Algorithm 1 of the paper, a **top-down** breadth-first search. It starts from the
    relaxation bound Â and makes non-robust relaxations less relaxed, one transition and one level at a
    time, until all maximal relaxations are found.
  * `dualize` : Algorithm 2 of the paper, an **output-sensitive** method that searches the robustness
    frontier directly via monotone dualization. Starting from A, it relaxes robust candidates greedily
    to maximal robust relaxations and regenerates the least relaxed candidates that are not yet covered,
    until none of them is robust, and then keeps the valid ones. It avoids enumerating the whole
    non-robust region, so it is faster when the relaxation space is large but Δ is small; on small or
    dense instances, `top-down` is usually faster. See [Search strategies](#search-strategies) below.
* `--debug` : (optional) Enable debug printing of algorithm steps and HOA files to folder `log/`. (Creates `log` directory if it does not exist.)
* `--help` : Show help message and exit.

### Example usage

Run robustness analysis on a system and specification automaton:

```bash
python computeRobustness.py --sys examples/system.hoa --spec examples/spec.hoa
```

Run with multiple system components and a specification automaton:

```bash
python computeRobustness.py \
    --sys comp1.hoa comp2.hoa \
    --spec spec.hoa
```

Run with an LTL formula instead of a specification automaton:

```bash
python computeRobustness.py --sys examples/system.hoa --ltl "G(a -> Fb)"
```

Stop after at most 10 maximal relaxations have been found:

```bash
python computeRobustness.py --sys examples/system.hoa --spec examples/spec.hoa --max-size 10
```

Relax an assumption A given as a HOA file (see the format below; the example file makes the `b`-loop
co-live and the `a`-loop dual-live):

```bash
python computeRobustness.py --sys examples/system.hoa --ltl "G(a -> Fb)" --assumption examples/assumption_system.hoa
```

Limit the search with a relaxation bound given by several files (combined as described in
[Combining several bounds](#combining-several-bounds)):

```bash
python computeRobustness.py --sys examples/system.hoa --ltl "G(a -> Fb)" \
    --assumption examples/assumption_system.hoa --bound bound1.hoa bound2.hoa
```

Compare the robustness of two specifications (`--compare-sys` does the same for two systems; see
[Comparing robustness](#comparing-robustness)):

```bash
python computeRobustness.py --sys examples/system.hoa --ltl "G F a" --compare-ltl "G F b"
```

Compose multiple system components using the `exclusive-ap` product option:

```bash
python computeRobustness.py --sys comp1.hoa comp2.hoa --spec spec.hoa --exclusive-ap
```

Use the output-sensitive `dualize` algorithm (the same Δ, faster on large systems with a small robustness Δ):

```bash
python computeRobustness.py --sys examples/system.hoa --spec examples/spec.hoa --method dualize
```

### Assumption HOA files

`--assumption` and `--bound` take **HOA files**. The automaton uses the **same atomic propositions** and
the **same state numbering** as the system, and the transitions to constrain are tagged with
**acceptance-set marks** that name their level:

| Mark  | Level         | Meaning                                    |
| ----- | ------------- | ------------------------------------------ |
| `{0}` | unsafe (S)    | the transition is never taken |
| `{1}` | co-live (C)   | the transition is taken only finitely often |
| `{2}` | dual-live (L) | the transition may be taken infinitely often, but not forever |

* Each tagged edge is matched against the system automaton by its **source**, **destination**, and
  **label**.
* An edge may carry **several marks** at once (e.g., `{0 1}`).
* **Untagged edges are unconstrained**, so only the constrained edges need to be listed. The automaton
  must still declare the **same states** as the system (the same `States:` count and numbering); states
  with no tagged edges are just empty `State:` blocks. `Start:` is required by HOA, but its value is
  ignored.
* The **acceptance condition** of the automaton is not used; only the marks are read. Declare any
  acceptance with at least 3 sets; `Acceptance: 3 t` is the simplest. (It suffices to declare as many
  sets as the highest mark used.)

The three sets are interpreted **cumulatively** (S ⊆ C ⊆ L): an unsafe transition is also co-live and
dual-live, and every missing containment is added automatically.

Example (`examples/assumption_system.hoa`, for `examples/system.hoa`, whose single state `0` has
self-loops labeled `a` and `b`):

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

> **Untagged edges in the assumption.** Untagged means *unconstrained*, the most relaxed level. Since
> every explored relaxation is at least as relaxed as `--assumption`, a transition left untagged there
> stays unconstrained in every relaxation. Tag it `{0}` (unsafe, the least relaxed level) to let the
> search consider every level for it.

### Combining several bounds

`--bound` accepts several files. Before the search starts, they are folded into a **single** relaxation
bound Â by the **union** of their constraint sets, i.e., per transition the least relaxed level among
the files; the search then explores the relaxations A′ with A ⪯ A′ ⪯ Â. An extra `--bound` file
therefore only ever **shrinks** the search space.

If the relaxation bound is less relaxed than A on some transition, no relaxation lies between them, and
the program stops with an error that names the transitions:

```
error: the relaxation bound is less relaxed than the assumption on 1 transition(s):
  0 --[a]--> 0 : bound=unsafe  but  assumption=dual-live
No relaxation of the assumption is at most as relaxed as the bound; adjust --bound or --assumption.
```

With `--debug`, the assumption and the relaxation bound are dumped to `log/debug.log`.

### Output

The program prints the robustness **Δ**, i.e., the set of maximal relaxations. Each maximal relaxation
is printed by its sets of transitions at each level:

* **S**: unsafe transitions, which are removed (never taken).
* **C\S**: co-live transitions, which are taken only finitely often.
  Implemented as a **single** Streett pair `Fin(C)` (one acceptance set marking all
  co-live edges), so co-live edges are eventually never taken.
* **L\C**: dual-live transitions. For each **source state** `u` that has an outgoing dual-live
  edge, if `u` is visited infinitely often, then a non-dual-live edge of `u` must be
  taken infinitely often (i.e., `G F (not dual-live)` at `u`). Implemented as
  **one Streett pair per such source state**, `Fin(f_u) | Inf(g_u)`, where `f_u`
  marks every kept edge out of `u` (the guard "`u` is visited infinitely often") and `g_u` marks the
  non-dual-live edges out of `u`. This is one pair per state-action pair, independent of
  how many dual-live edges `u` has.

**Without `--assumption`**, each maximal relaxation is printed in absolute form:

```
[top-down] 2 relaxations explored, 1 maximal relaxations found so far.
Robustness Δ:
S: []
C\S: []
L\C: [0 --[a]--> 0]
---
Number of maximal relaxations: 1
```

**With `--assumption`**, the same sets are printed, followed by a **`Changes to the assumption`** block:
one line per transition whose level differs from its level in A, naming the level that it is relaxed
**from** and the level that it is relaxed **to**. Transitions that keep their level in A are not listed,
so the block is exactly the relaxation of A against which the controller is robust:

```
Robustness Δ (each maximal relaxation is followed by its changes to the assumption):
S: []
C\S: []
L\C: [0 --[a]--> 0]
Changes to the assumption (1):
  0 --[b]--> 0  :  co-live -> unconstrained
---
Number of maximal relaxations: 1
```

`Changes to the assumption: none` means that this maximal relaxation is A itself, i.e., A cannot be
relaxed without losing robustness.

### Comparing robustness

`--compare-sys` compares **two systems** against a fixed specification and assumption;
`--compare-spec` and `--compare-ltl` compare **two specifications** against a fixed system and
assumption. The robustness Δ is computed for each side, and both directions of "is at least as robust
as" are reported, giving one of four verdicts: **equally robust**, **strictly more robust** (in either
direction), or **incomparably robust**. The two sides are called `Sys1` and `Sys2` for systems and
`Spec1` and `Spec2` for specifications.

```bash
python computeRobustness.py --sys examples/system.hoa --ltl "G F a" --compare-ltl "G F b"
```

The output prints Δ for each side (as usual, with the changes to `--assumption`), then both directions,
with the maximal relaxations that witness a negative answer, and then the verdict:

```
===== Robustness comparison =====
Spec1 = specification 'G F a' (--ltl)
Spec2 = specification 'G F b' (--compare-ltl)

Spec1 is at least as robust as Spec2: no
  1 relaxation(s) in Δ(Spec2) have no at-least-as-relaxed counterpart in Δ(Spec1):
  - 0 --[a]--> 0 : dual-live

Spec2 is at least as robust as Spec1: no
  1 relaxation(s) in Δ(Spec1) have no at-least-as-relaxed counterpart in Δ(Spec2):
  - 0 --[b]--> 0 : dual-live

Verdict: Spec1 and Spec2 are incomparably robust (neither is at least as robust as the other).
```

By default, the two searches are stopped as soon as the verdict is fixed, so a printed Δ can be a
subset of the full one; it is then labeled `(partial)`. Pass `--compare-full` to compute both in
full instead.

When **two systems** are compared, their edge indices are unrelated, so transitions are matched by
**source, label, and destination** (as in assumption files); a transition that one side lacks counts as
unconstrained for that side, and the output notes differing transition sets. `--assumption` and
`--bound` are matched against each system, so a file that names a transition that one side lacks is an
error naming that side.

### Search strategies

Two algorithms compute the **same** robustness Δ; choose one with `--method`.

* **`top-down`** (default): Algorithm 1 of the paper, a **top-down** breadth-first search. Starting from
  the relaxation bound Â (⟨∅, ∅, ∅⟩ by default), it repeatedly makes non-robust relaxations less relaxed,
  one transition and one level at a time and never below A, and it skips every relaxation that is at
  most as relaxed as an already found robust one, until it has found all **maximal relaxations**.

* **`dualize`**: Algorithm 2 of the paper, an **output-sensitive** alternative. It exploits two facts:
  robustness is *monotone* (a controller that is robust against a relaxation stays robust against every
  less relaxed one), and validity is *preserved under relaxation* (every relaxation of a valid assumption
  is valid). Hence, Δ = (maximal robust relaxations) ∩ (valid relaxations). Starting from A, it relaxes
  robust candidates greedily to maximal robust relaxations and regenerates the least relaxed candidates
  that are not yet covered, until none of them is robust, and then keeps the valid ones. This searches
  only the robustness *frontier* instead of the whole non-robust region.

**Which to use.** Both are exact. `dualize` does roughly `O(|Δ|·|R|)` robustness checks instead of one
per non-robust relaxation, so it wins when the relaxation space is large but Δ is a small frontier;
it pays a combinatorial overhead to regenerate candidates, so on small or dense instances, `top-down` is
usually faster.

## Reproducing Table 1

`results.csv` contains Table 1 as reported in the paper. To reproduce it, run the following, which overwrites
`results.csv` (expected run time: about five hours, most of which are timeouts of 20 minutes; with the option
`--timeout 30`, which sets a timeout of 30 seconds, about 8 minutes):

```bash
python reproduce_table.py
```

## Reproducing the Robustness Comparisons

To reproduce the robustness comparisons of the Therac-25 case study, run the following:

```bash
bash examples/therac25/comparisons.sh
```

To reproduce the robustness comparison of the voting case study, run the following:

```bash
bash examples/voting/comparisons.sh
```

## Notes

* All automata, including `--assumption` and `--bound`, must be provided in **HOA format** unless
  using `--ltl`.
* In comparison mode, the two searches for Δ are stopped as soon as the verdict is settled;
  `--compare-full` disables that.
* `scripts/viz.py` does not forward the comparison flags; run `computeRobustness.py` directly for
  `--compare-sys` and `--compare-spec`.
* Internally, the transitions in `(U, C, D)` are stored as edge indices from the enumeration order of
  `enumerate_edges(Sys)`.
* The search may be expensive on large automata, since the number of relaxations grows exponentially in
  the number of transitions that A constrains.
* Debug mode is intended for testing.
