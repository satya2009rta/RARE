#!/bin/bash

#python ../../computeRobustness.py --sys sys.hoa --spec p_safe.hoa --env env.hoa --method dualize
python ../../computeRobustness.py --sys sys.hoa --spec p_safe.hoa --env env.hoa --method dualize --env-min env_min_line.hoa --env-min env_min_req_order.hoa
