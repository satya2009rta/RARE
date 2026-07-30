#!/bin/bash

#python ../../computeRobustness.py --sys sys.hoa --ltl 'G(confirm_settings -> F(start_dispense))' --env env.hoa --method dualize
python ../../computeRobustness.py --sys sys.hoa --ltl 'G(confirm_settings -> F(start_dispense))' --env env.hoa --method dualize --env-min env_min_line.hoa --env-min env_min_req_order.hoa
