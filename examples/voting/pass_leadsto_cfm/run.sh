#!/bin/bash

#python ../../../computeRobustness.py --sys sys.hoa --ltl 'G(pass -> F(cfm))' --env env.hoa --method dualize --max_size 3
#python ../../../computeRobustness.py --sys sys.hoa --spec p_cfm_live.hoa --env env.hoa --method dualize

#python ../../../computeRobustness.py --sys sys.hoa --ltl 'G(pass -> F(cfm))' --env env.hoa --env-min env_min.hoa --method dualize
python ../../../computeRobustness.py --sys sys.hoa --spec p_cfm_live.hoa --env env.hoa --env-min env_min.hoa --method dualize
