# RARE: Robustness Analysis under Relaxed Environments

RARE computes the robustness Δ of a system, i.e., the set of maximal relaxations of an assumption against
which the system satisfies its specification, and compares the robustness of two systems or two
specifications.

## Requirements

Python 3.9 or later and [Spot](https://spot.lre.epita.fr/) with its Python bindings, e.g., installed with
`conda install -c conda-forge spot`.

## Usage

```
python3 computeRobustness.py --sys SYS.hoa (--spec SPEC.hoa | --ltl FORMULA)
                             [--assumption ASSUMPTION.hoa] [--bound BOUND.hoa]
                             [--method {top-down,dualize}]
                             [--compare-sys SYS2.hoa | --compare-spec SPEC2.hoa | --compare-ltl FORMULA2]
```

* `--sys`: the system as a HOA file.
* `--spec`, `--ltl`: the specification as a HOA file or an LTL formula.
* `--assumption`: the assumption as a HOA file with the states and labels of the system, in which every
  constrained transition is marked `{0}` (unsafe), `{1}` (co-live), or `{2}` (dual-live). By default, every
  transition is unsafe.
* `--bound`: the relaxation bound in the same format. By default, every transition may become unconstrained.
* `--method`: `top-down` (Algorithm 1, default) or `dualize` (Algorithm 2).
* `--compare-sys`, `--compare-spec`, `--compare-ltl`: compare the robustness with that of a second system or
  specification.

The program prints every maximal relaxation in Δ by its unsafe transitions `S`, co-live transitions `C\S`, and
dual-live transitions `L\C`, followed by its changes to the assumption. `python3 computeRobustness.py --help`
lists all options.

For example, the robustness of the voting case study is computed by

```
cd benchmarks/voting
python3 ../../computeRobustness.py --sys sys.hoa --assumption assumption.hoa --ltl 'G(pass -> (!v.exit U cfm))' --method dualize
```

## Reproducing Table 1

`results.csv` contains Table 1 as reported in the paper. To reproduce it, run the following, which overwrites
`results.csv` (expected run time: about five hours, most of which are timeouts of 20 minutes; with the option
`--timeout 40`, which sets a timeout of 40 seconds, about 10 minutes):

```
python3 reproduce_table.py
```

## Reproducing the Robustness Comparisons

To reproduce the robustness comparisons of the Therac-25 case study, run the following:

```
bash benchmarks/therac25/comparisons.sh
```

To reproduce the robustness comparison of the voting case study, run the following:

```
bash benchmarks/voting/comparisons.sh
```
