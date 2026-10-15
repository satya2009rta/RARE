#!/bin/bash

python ../../scripts/viz.py --sys sys.hoa --assumption assumption.hoa --ltl 'G(v.enter -> F(v.exit))' --dualize --dot
