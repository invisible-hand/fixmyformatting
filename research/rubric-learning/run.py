"""Steps 2-6: competing AI takes, recognition check, split, baseline, six optimization rounds,
best-rubric selection on validation, and best-of-4 examples.

Usage: python3 run.py [--tag NAME]
Reads data/items_ctx.json (from contexts.py). Writes runs/log_<tag>.json and runs/examples_<tag>.json.
For the constrained run, ban words through the environment, e.g.
  RL_EXTRA_BANNED="directive|instruction|advice|your bank|the reader" RL_OPT_EXTRA="..." python3 run.py --tag craft
"""
import json
import sys

import judge as J

TAG = sys.argv[sys.argv.index("--tag") + 1] if "--tag" in sys.argv else "full"
BASELINE = "Rate the quality of this take for a senior bank executive. Score 0-10, where 10 is the best commentary they could read on this news."


def step_takes(items):
    def one(p):
        p["ai_take"] = J.write_take(p["context"], p["words"])
        p["ai_words"] = J.words(p["ai_take"])
        return p
    items = J.pmap(one, items)
    # one retry with a different sample for takes outside ±15 % of the expert's length
    for p in items:
        if abs(p["ai_words"] - p["words"]) > 0.15 * p["words"]:
            alt = J.write_take(p["context"], p["words"], variant=1)
            if abs(J.words(alt) - p["words"]) < abs(p["ai_words"] - p["words"]):
                p["ai_take"], p["ai_words"] = alt, J.words(alt)
    return items


def step_recognition(items):
    for p in items:
        p["recog_answer"] = J.recognise(p["text"])
        p["recognised"] = J.recognised(p["recog_answer"], p)
    return items


def report(tag, rows):
    a, x = J.metrics(rows), J.metrics(rows, exclude_recognised=True)
    print(f"[{tag}] n={a['n']} gap={a['gap']} win={a['win']} (expert {a['expert_mean']} vs ai {a['ai_mean']}) | "
          f"excl. recognised: gap={x.get('gap')} win={x.get('win')} n={x['n']}")
    return {"all": a, "excl": x}


if __name__ == "__main__":
    items = json.load(open(J.DATA / "items_ctx.json"))
    names = tuple(sorted({n for p in items for n in [p["author"], *p.get("aliases", [])]}))
    items = step_recognition(step_takes(items))
    json.dump(items, open(J.DATA / f"items_{TAG}.json", "w"), ensure_ascii=False, indent=1)

    train, val = J.split(items)
    print("train", len(train), "val", len(val))
    by_id = {p["id"]: p for p in items}

    rubric = BASELINE
    tr, va = J.score_set(rubric, train, f"{TAG}_r0_train"), J.score_set(rubric, val, f"{TAG}_r0_val")
    log = [{"round": 0, "rubric": rubric, "train": report("r0 train", tr), "val": report("r0 val", va)}]
    for rnd in range(1, 7):
        rubric = J.optimize(rubric, tr, by_id, rnd, names)
        tr, va = J.score_set(rubric, train, f"{TAG}_r{rnd}_train"), J.score_set(rubric, val, f"{TAG}_r{rnd}_val")
        log.append({"round": rnd, "rubric": rubric, "train": report(f"r{rnd} train", tr),
                    "val": report(f"r{rnd} val", va), "lint": J.lint(rubric, names)})
        json.dump(log, open(J.RUNS / f"log_{TAG}.json", "w"), ensure_ascii=False, indent=1)
    best = max(log, key=lambda e: (e["val"]["all"]["gap"], -J.words(e["rubric"])))
    print("BEST round", best["round"], "val gap", best["val"]["all"]["gap"], "train gap", best["train"]["all"]["gap"])
    print(best["rubric"])

    # does the rubric rank drafts? five validation contexts, four fresh takes each
    examples = []
    for p in val[:5]:
        drafts = [J.write_take(p["context"], p["words"], variant=10 + k) for k in range(4)]
        scored = sorted(((J.judge(best["rubric"], p["context"], d)["score"], d) for d in drafts), key=lambda x: -x[0])
        examples.append({"id": p["id"], "context": p["context"], "best_of_4": scored[0][1],
                         "scores": [s for s, _ in scored]})
    json.dump(examples, open(J.RUNS / f"examples_{TAG}.json", "w"), ensure_ascii=False, indent=1)
