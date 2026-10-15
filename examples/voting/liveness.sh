#!/bin/bash

#python ../../scripts/viz.py --sys sys.hoa --assumption assumption.hoa --spec p_cfm_live.hoa --dualize --dot
#python ../../scripts/viz.py --sys sys.hoa --assumption assumption.hoa --ltl 'G(pass -> F(cfm))' --dualize --dot

python ../../scripts/viz.py --sys sys.hoa --assumption assumption.hoa --ltl 'G(pass -> (!v.exit U cfm))' --dualize --dot
