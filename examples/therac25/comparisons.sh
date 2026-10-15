#!/bin/bash
# Robustness comparisons of the Therac-25 case study.
cd "$(dirname "$0")"

python3 ../../computeRobustness.py --sys sys.hoa --compare-sys sys_naive_fix.hoa --spec p_all.hoa --assumption assumption_fixes.hoa --method dualize | grep -E "^(Sys[12] =|Verdict:)"
echo

python3 ../../computeRobustness.py --sys sys.hoa --compare-sys sys_robust_fix.hoa --spec p_all.hoa --assumption assumption_fixes.hoa --method dualize | grep -E "^(Sys[12] =|Verdict:)"
echo

python3 ../../computeRobustness.py --sys sys_naive_fix.hoa --compare-sys sys_robust_fix.hoa --spec p_all.hoa --assumption assumption_fixes.hoa --method dualize | grep -E "^(Sys[12] =|Verdict:)"
echo

python3 ../../computeRobustness.py --sys sys_therac20.hoa --compare-sys sys_robust_fix.hoa --spec p_all.hoa --assumption assumption_therac20.hoa --method dualize | grep -E "^(Sys[12] =|Verdict:)"
