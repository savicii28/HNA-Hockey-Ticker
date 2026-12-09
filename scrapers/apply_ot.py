import json, os
D = os.path.dirname(os.path.abspath(__file__))
try:
    ot = json.load(open(os.path.join(D, "ot_losses.json")))
except Exception:
    ot = {}
p = os.path.join(D, "cards.json")
cards = json.load(open(p))
def fmt(team, rec):
    try:
        w, l, t = [int(x) for x in str(rec).split("-")]
    except Exception:
        return rec
    n = min(int(ot.get(team, 0) or 0), l)
    l -= n
    if t == 0 and n == 0:
        return "%d-%d" % (w, l)
    return "%d-%d-%d-%d" % (w, l, t, n)
for c in (cards if isinstance(cards, list) else cards.get("cards", [])):
    for side in ("away", "home"):
        r = c.get(side + "_record")
        if r:
            c[side + "_record"] = fmt(c[side], r)
json.dump(cards, open(p + ".tmp", "w"), indent=1)
os.replace(p + ".tmp", p)
print("records reformatted")
