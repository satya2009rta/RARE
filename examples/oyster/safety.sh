#!/bin/bash

#python ../../computeRobustness.py --sys sys.hoa --ltl 'G(!clashCharge.0 & !clashCharge.1)' --env env.hoa --env-min env_min.hoa
python ../../computeRobustness.py --sys sys.hoa --ltl 'G(!clashCharge.0 & !clashCharge.1)' --env env.hoa --env-min env_min.hoa --method dualize
