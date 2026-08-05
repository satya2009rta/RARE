#!/bin/bash

#python ../../scripts/viz.py --sys sys.hoa --env env.hoa --ltl 'G(confirm_settings -> F(start_dispense))' --dualize --dot
python ../../scripts/viz.py --sys sys.hoa --env env.hoa --ltl 'G(lock_unit -> F(start_dispense))' --dualize --dot
