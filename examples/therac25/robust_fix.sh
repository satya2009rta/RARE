#!/bin/bash

python ../../scripts/viz.py --sys sys_robust_fix.hoa --env env_robust_fix.hoa --spec p_all.hoa --dualize --dot --include-unsafe
