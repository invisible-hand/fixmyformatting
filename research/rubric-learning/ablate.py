"""Ablation: rescore validation with a learned rubric minus one criterion (and any score caps that
depend on it). Shows how much of the expert-vs-AI gap that one criterion carries.

Usage: python3 ablate.py <tag> <round> "<criterion heading>"
  e.g. python3 ablate.py full 6 "Analysis, not instruction"
"""
import json
import re
import sys

import judge as J

tag, rnd, heading = sys.argv[1], int(sys.argv[2]), sys.argv[3]
log = json.load(open(J.RUNS / f"log_{tag}.json"))
rubric = next(e["rubric"] for e in log if e["round"] == rnd)
abl = re.sub(rf"\n\d+\. {re.escape(heading)}.*?(?=\n\n\d+\.|\n\n[A-Z])", "", rubric, flags=re.S)
abl = re.sub(r"\n\nCaps:.*$", "", abl, flags=re.S)
assert abl != rubric, "criterion not found"
items = json.load(open(J.DATA / f"items_{tag}.json"))
_, val = J.split(items)
m = J.metrics(J.score_set(abl, val, f"{tag}_r{rnd}_ablated_val"))
print(f"ablated r{rnd} val: gap {m['gap']} win {m['win']} (expert {m['expert_mean']} / AI {m['ai_mean']})")
json.dump({"round": rnd, "removed": heading, "ablated_rubric": abl, "val": m},
          open(J.RUNS / f"ablation_{tag}_r{rnd}.json", "w"), indent=1)
