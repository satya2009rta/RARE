#!/bin/bash

python ../../computeRobustness.py --sys gates.hoa --ltl 'G(!clashCharge.0 & !clashCharge.1)' --env human.hoa --env-min env_min_inthenout.hoa --method dualize
#python ../../computeRobustness.py --sys gates.hoa --ltl 'G(!clashCharge.0 & !clashCharge.1)' --env human.hoa --env-min env_min_inthenout.hoa
