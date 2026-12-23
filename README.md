# RARE: Robustness Analysis under Relaxed Environments

RARE computes the robustness Δ of a system, i.e., the set of maximal relaxations of an assumption against
which the system satisfies its specification, and compares the robustness of two systems or two
specifications. It builds on the [Spot](https://spot.lre.epita.fr/) library for ω-automata manipulation.

For the case studies of the paper and the reproduction of its results, see
[`benchmarks/README.md`](benchmarks/README.md).

## Requirements

* Python 3.9 or later.
* [Spot](https://spot.lre.epita.fr/) with its Python bindings (tested with Spot 2.11 and 2.14), e.g.,
  installed with `conda install -c conda-forge spot`.

## Files

| File          | Content                                                                                    |
| ------------- | ------------------------------------------------------------------------------------------ |
| `RARE.py`     | The command line tool.                                                                     |
| `library.py`  | The library: the robustness check, the Top-Down and Dualize algorithms, the parsing of assumption HOA files, and the robustness comparison. |
| `examples/`   | Small examples: the system `system.hoa`, its assumption `assumption_system.hoa`, and the specifications `spec.hoa`, `safety01.hoa`, and `streett01.hoa`. |
| `benchmarks/` | The case studies of the paper and the scripts that reproduce its results (see [`benchmarks/README.md`](benchmarks/README.md)). |

## Notation

* An **assumption** A = ⟨S, C, L⟩ consists of the **unsafe** transitions S, which are never taken, the
  **co-live** transitions C, which are taken only finitely often, and the **dual-live** transitions L,
  which may be taken infinitely often, but not forever, with S ⊆ C ⊆ L. All other transitions are
  **unconstrained**.
* Every transition is at one of four **levels**, ordered from the least relaxed to the most relaxed:
  unsafe, co-live, dual-live, and unconstrained.
* A **relaxation** of A is an assumption A′ = ⟨S′, C′, L′⟩ with S′ ⊆ S, C′ ⊆ C, and L′ ⊆ L, i.e., every
  transition is at a level that is at least as relaxed as in A. We write A ⪯ A′.
* The **relaxation bound** Â is the most relaxed assumption that is considered, i.e., only the relaxations
  A′ with A ⪯ A′ ⪯ Â are explored.
* A relaxation is **valid** if the environment can obey it, i.e., every state with an outgoing transition
  has an outgoing transition that is not dual-live.
* The **robustness** Δ is the set of **maximal relaxations**: the valid relaxations A′ ⪯ Â against which
  the system is robust, such that it is robust against no strictly more relaxed valid relaxation A″ ⪯ Â.

## Usage

Systems, specifications, assumptions, and relaxation bounds are given as files in the
[Hanoi Omega-Automata (HOA) format](https://adl.github.io/hoaf/); a specification may also be given as an LTL
formula.

```
python3 RARE.py --sys SYS.hoa [SYS.hoa ...]
                (--spec SPEC.hoa | --ltl FORMULA)
                [--assumption ASSUMPTION.hoa]
                [--bound BOUND.hoa [BOUND.hoa ...]]
                [--method {top-down,dualize}]
                [--compare-sys SYS2.hoa [SYS2.hoa ...] | --compare-spec SPEC2.hoa | --compare-ltl FORMULA2]
                [--compare-full]
                [--exclusive-ap]
                [--max-size N]
                [--include-invalid]
                [--debug]
```

* `--sys`: the system as one or more HOA files. Several files are composed by synchronous product.
* `--spec`, `--ltl`: the specification as a HOA file or an LTL formula.
* `--assumption`: the assumption A as an assumption HOA file (see [Assumption HOA Files](#assumption-hoa-files)).
  By default, every transition is unsafe.
* `--bound`: the relaxation bound Â as one or more assumption HOA files. Several files are combined by the
  union of their constraint sets, i.e., per transition, the least relaxed level among the files. By default,
  Â = ⟨∅, ∅, ∅⟩, i.e., every transition may become unconstrained. If Â is less relaxed than A on some
  transition, the program stops with an error that names these transitions.
* `--method`: the algorithm that computes Δ. Both algorithms return the same Δ.
  * `top-down` (default): Algorithm 1 of the paper, a breadth-first search that starts from Â and makes
    non-robust relaxations less relaxed, one transition and one level at a time.
  * `dualize`: Algorithm 2 of the paper, an output-sensitive method that searches the robustness frontier
    directly via monotone dualization. It is faster when the relaxation space is large but Δ is small; on
    small or dense instances, `top-down` is usually faster.
* `--compare-sys`: compare the robustness with that of a second system, given as one or more HOA files that
  are composed like `--sys` (see [Comparing Robustness](#comparing-robustness)).
* `--compare-spec`, `--compare-ltl`: compare the robustness with that of a second specification, given as a
  HOA file or an LTL formula.
* `--compare-full`: compute both robustness sets completely before comparing them.
* `--exclusive-ap`: compose several `--sys` files with the `exclusive-ap` option of Spot.
* `--max-size N`: stop once Δ contains N maximal relaxations.
* `--include-invalid`: also report invalid maximal relaxations.
* `--debug`: write debug information to the folder `log/`.

`python3 RARE.py --help` lists all options.

## Example

The system `examples/system.hoa` has a single state `0` with self-loops labeled `a` and `b`, and the
assumption `examples/assumption_system.hoa` makes the `b`-loop co-live and the `a`-loop dual-live. The
robustness of the system for the specification `G(a -> Fb)` is computed by

```
python3 RARE.py --sys examples/system.hoa --ltl 'G(a -> Fb)' --assumption examples/assumption_system.hoa
```

which prints, after the progress output,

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

That is, Δ consists of a single maximal relaxation, in which the `a`-loop is dual-live and the `b`-loop is
unconstrained.

## Assumption HOA Files

`--assumption` and `--bound` take HOA files with the same atomic propositions and the same state numbering as
the system, in which every constrained transition is tagged with an acceptance-set mark that names its level:

| Mark  | Level         | Meaning                                                        |
| ----- | ------------- | -------------------------------------------------------------- |
| `{0}` | unsafe (S)    | the transition is never taken                                  |
| `{1}` | co-live (C)   | the transition is taken only finitely often                    |
| `{2}` | dual-live (L) | the transition may be taken infinitely often, but not forever |

* Each tagged edge is matched against the system by its source, destination, and label. An edge may carry
  several marks.
* Untagged edges are unconstrained. The file must still declare the same states as the system; states with
  no tagged edges are empty `State:` blocks. The value of `Start:` is ignored.
* The acceptance condition is not used; any acceptance with at least 3 sets, e.g., `Acceptance: 3 t`,
  suffices.
* The three sets are interpreted cumulatively (S ⊆ C ⊆ L), and every missing containment is added
  automatically.

For example, the body of `examples/assumption_system.hoa` is

```
State: 0
[1] 0 {1}    /* b-loop: co-live */
[0] 0 {2}    /* a-loop: dual-live */
```

## Output

RARE prints every maximal relaxation in Δ by its unsafe transitions `S`, co-live transitions `C\S`, and
dual-live transitions `L\C`. With `--assumption`, every maximal relaxation is followed by its changes to the
assumption: one line per transition whose level differs from its level in A, naming the level in A and the
level in the maximal relaxation. `Changes to the assumption: none` means that the maximal relaxation is A
itself.

## Comparing Robustness

`--compare-sys` compares two systems for a fixed specification and assumption, and `--compare-spec` and
`--compare-ltl` compare two specifications for a fixed system and assumption. RARE computes Δ for both
sides, called `Sys1` and `Sys2`, or `Spec1` and `Spec2`, decides both directions of "is at least as robust
as", and reports one of four verdicts: equally robust, strictly more robust (in either direction), or
incomparably robust. For each negative direction, it lists the maximal relaxations that witness it.

By default, both searches stop as soon as the verdict is settled, so a printed Δ can be a subset of the full
one, in which case it is labeled `(partial)`; `--compare-full` computes both in full. When two systems are
compared, transitions are matched by source, label, and destination, and a transition that one system lacks
counts as unconstrained for that system.
