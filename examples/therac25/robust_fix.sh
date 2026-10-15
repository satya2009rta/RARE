#!/bin/bash

python ../../scripts/viz.py --sys sys_robust_fix.hoa --assumption assumption_robust_fix.hoa --spec p_all.hoa --dualize --dot --include-unsafe
