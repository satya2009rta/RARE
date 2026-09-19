#!/bin/bash

python ../../scripts/viz.py --sys sys.hoa --env env.hoa --ltl 'G(pass -> (!v.exit W cfm)) & G(pass -> (!v.exit U cfm)) & G(v.enter -> F(v.exit))' --dualize --dot
