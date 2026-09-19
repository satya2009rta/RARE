#!/bin/bash

python ../../scripts/viz.py --sys sys.hoa --env env.hoa --ltl 'G(v.enter -> F(v.exit))' --dualize --dot
