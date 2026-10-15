#!/bin/bash

python ../../scripts/viz.py --sys sys.hoa --assumption assumption.hoa --ltl 'G(!clashCharge.0 & !clashCharge.1) & G(enter.0 -> F(leave.0)) & G(enter.1 -> F(leave.1))' --dualize --dot --bound bound.hoa
