#!/bin/bash

#python ../../scripts/viz.py --sys sys.hoa --assumption assumption.hoa --ltl 'G(eo.enter -> (!cfm W eo.exit))' --dualize --dot
#python ../../scripts/viz.py --sys sys.hoa --assumption assumption.hoa --spec p_cfm.hoa --dualize --dot
python ../../scripts/viz.py --sys sys.hoa --assumption assumption.hoa --ltl 'G(pass -> (!v.exit W cfm))' --dualize --dot
