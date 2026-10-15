#!/bin/bash

python ../../scripts/viz.py --sys sys.hoa --assumption assumption.hoa --ltl 'G(pass -> (!v.exit W cfm)) & G(pass -> (!v.exit U cfm)) & G(v.enter -> F(v.exit))' --dualize --dot
