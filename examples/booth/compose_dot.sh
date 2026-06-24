#!/bin/bash

autfilt booth.hoa --product mutex.hoa -d --exclusive-ap="pass,select,vote,cfm,back,v.enter,v.exit,eo.enter,eo.exit" | sed 's/[ ]*![^ ]* & //g' | sed 's/[ ]*&[ ]*![^ "]*//g'
