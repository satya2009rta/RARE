#!/bin/bash

python ../../../computeRobustness.py --sys sys.hoa --ltl 'G(v.enter -> F(v.exit))' --env env.hoa --method dualize
