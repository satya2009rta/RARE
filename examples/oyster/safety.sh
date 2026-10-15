#!/bin/bash

python ../../scripts/viz.py --sys sys.hoa --assumption assumption.hoa --ltl 'G(!clashCharge.0 & !clashCharge.1)' --dualize --dot --bound bound.hoa
