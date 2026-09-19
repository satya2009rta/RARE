#!/bin/bash

# p_live.hoa is the ltl2tgba translation of liveness.sh:
#   G(lock_unit -> F(start_dispense))
autfilt p_safe.hoa --product p_live.hoa
