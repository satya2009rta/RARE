#!/bin/bash

#python ../../computeRobustness.py --sys sys.hoa --ltl 'G(leave.0 -> F(charge.0)) & G(leave.1 -> F(charge.1))' --assumption assumption.hoa --bound bound.hoa --method dualize
#python ../../computeRobustness.py --sys sys.hoa --ltl 'G(enter.0 -> F(charge.0)) & G(enter.1 -> F(charge.1))' --assumption assumption.hoa --bound bound.hoa --method dualize
#python ../../computeRobustness.py --sys sys.hoa --ltl 'G(enter.0 -> F(leave.0)) & G(enter.1 -> F(leave.1))' --assumption assumption.hoa --bound bound.hoa --method dualize

python ../../scripts/viz.py --sys sys.hoa --assumption assumption.hoa --ltl 'G(enter.0 -> F(leave.0)) & G(enter.1 -> F(leave.1))' --dualize --dot --bound bound.hoa
