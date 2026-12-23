# Benchmarks

This folder contains the case studies of the paper and the scripts that reproduce its results. All commands
below are run from this folder.

```
benchmarks/
├── reproduce_table.py   reproduces Table 1
├── table.csv            Table 1 as a CSV file
├── therac25/            Therac-25 case study
├── voting/              voting case study
├── oyster/              Oyster case study
└── pump/                PCA pump case study
```

## Reproducing Table 1

`table.csv` contains Table 1 as a CSV file. To reproduce it, run the following, which overwrites
`table.csv` (expected run time: about five hours, most of which are timeouts of 20 minutes):

```
python3 reproduce_table.py
```

To reproduce it with a timeout of 40 seconds instead, run the following (expected run time: about 10 minutes):

```
python3 reproduce_table.py --timeout 40
```

## Reproducing the Robustness Comparisons

To reproduce the robustness comparisons of the Therac-25 case study, run the following:

```
bash therac25/comparisons.sh
```

To reproduce the robustness comparison of the voting case study, run the following:

```
bash voting/comparisons.sh
```
