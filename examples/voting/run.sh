#!/bin/bash

#python ../../computeRobustness.py --sys sys.hoa --spec p_cfm.hoa --env env.hoa
python ../../computeRobustness.py --sys sys.hoa --spec p_cfm.hoa --env env.hoa --method dualize

#python ../../computeRobustness.py --sys sys.hoa --ltl 'G(eo.enter -> (!cfm W eo.exit))' --env env.hoa
#python ../../computeRobustness.py --sys sys.hoa --ltl 'G(eo.enter -> (!cfm W eo.exit))' --env env.hoa --method dualize
