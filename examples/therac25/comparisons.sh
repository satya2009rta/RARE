#!/bin/bash

echo "A: sys"
echo "B: sys_naive_fix"
python ../../computeRobustness.py --sys sys.hoa --compareSys sys_naive_fix.hoa --spec p_all.hoa --method dualize --env env_fixes.hoa | grep 'Verdict:'
echo

echo "A: sys"
echo "B: sys_robust_fix"
python ../../computeRobustness.py --sys sys.hoa --compareSys sys_robust_fix.hoa --spec p_all.hoa --method dualize --env env_fixes.hoa | grep 'Verdict:'
echo

echo "A: sys_naive_fix"
echo "B: sys_robust_fix"
python ../../computeRobustness.py --sys sys_naive_fix.hoa --compareSys sys_robust_fix.hoa --spec p_all.hoa --method dualize --env env_fixes.hoa | grep 'Verdict:'
echo

#echo "A: sys_orig"
#echo "B: sys"
#python ../../computeRobustness.py --sys sys_orig.hoa --compareSys sys.hoa --spec p_all.hoa --method dualize --env env_fixes.hoa | grep 'Verdict:'
#echo

#echo "A: sys_orig"
#echo "B: sys_naive_fix"
#python ../../computeRobustness.py --sys sys_orig.hoa --compareSys sys_naive_fix.hoa --spec p_all.hoa --method dualize --env env_fixes.hoa | grep 'Verdict:'
#echo

echo "A: sys_orig"
echo "B: sys_robust_fix"
python ../../computeRobustness.py --sys sys_orig.hoa --compareSys sys_robust_fix.hoa --spec p_all.hoa --method dualize --env env_orig_robust.hoa | grep 'Verdict:'
echo
