#!/bin/bash

#python ../../scripts/viz.py --sys sys.hoa --env env.hoa --ltl 'G(eo.enter -> (!cfm W eo.exit))' --dualize --dot
#python ../../scripts/viz.py --sys sys.hoa --env env.hoa --spec p_cfm.hoa --dualize --dot
python ../../scripts/viz.py --sys sys.hoa --env env.hoa --ltl 'G(pass -> (!v.exit W cfm))' --dualize --dot
