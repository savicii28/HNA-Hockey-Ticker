#!/bin/bash
cd /home/stevesavan/hna-feed
/usr/bin/python3 build_ot_losses.py >> refresh.log 2>&1
out=$(/usr/bin/python3 build_cards.py 2>&1); rc=$?
echo "$out" >> refresh.log
if [ $rc -ne 0 ] || echo "$out" | grep -q "keeping the"; then b=true; else b=false; fi
/usr/bin/python3 status_write.py "$b"
if [ "$b" = true ]; then touch cards.json standings.json; else /usr/bin/python3 apply_ot.py >> refresh.log 2>&1; fi
exit 0
