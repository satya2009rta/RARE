#!/bin/bash

#python ../../scripts/viz.py --sys sys.hoa --env env.hoa --spec p_cfm_live.hoa --dualize --dot
#python ../../scripts/viz.py --sys sys.hoa --env env.hoa --ltl 'G(pass -> F(cfm))' --dualize --dot

python ../../scripts/viz.py --sys sys.hoa --env env.hoa --ltl 'G(pass -> (!v.exit U cfm))' --dualize --dot
