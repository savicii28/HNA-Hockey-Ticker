import json, sys, datetime
p = "/home/stevesavan/hna-feed/status.json"
blocked = sys.argv[1] == "true"
try:
    old = json.load(open(p))
except Exception:
    old = {}
now = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
last = old.get("last_ok") if blocked else now
d = {"blocked": blocked, "checked": now}
if last:
    d["last_ok"] = last
json.dump(d, open(p, "w"))
