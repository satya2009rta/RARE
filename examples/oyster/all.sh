#!/bin/bash

python ../../scripts/viz.py --sys sys.hoa --env env.hoa --ltl 'G(!clashCharge.0 & !clashCharge.1) & G(enter.0 -> F(leave.0)) & G(enter.1 -> F(leave.1))' --dualize --dot --env-min env_min.hoa
