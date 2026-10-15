#!/bin/bash
# Robustness comparison of the voting case study.
cd "$(dirname "$0")"

python3 ../../computeRobustness.py --sys sys.hoa --assumption assumption.hoa --ltl 'G(pass -> (!v.exit W cfm))' --compare-ltl 'G(pass -> (!v.exit U cfm))' --method dualize | grep -E "^(Spec[12] =|Verdict:)"
