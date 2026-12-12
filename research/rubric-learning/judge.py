"""Rubric-learning harness: can a learned rubric make a blind LLM judge prefer expert commentary
to a production AI writer's text for reasons of quality, not surface tells?

A small re-implementation of the rubric-learning step of Meta's "Unslopping AI" (RL-XAR) post,
https://facebookresearch.github.io/RAM/blogs/unslop/ , without the RL step.

Pieces: Claude API calls with a disk cache, the length-matched writer, the blind single-text judge
(3 runs averaged), the recognition check, gap / win-share metrics, the rubric linter, the optimizer
step, and the article-level train/validation split.

Inputs you supply (not included in this repo): data/items.json (expert passages, see README) and
data/writer_prompt.txt (your own writer prompt). Outputs go to runs/.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import statistics
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
RUNS = ROOT / "runs"
CACHE = RUNS / "cache"
CACHE.mkdir(parents=True, exist_ok=True)

WRITER_MODEL = os.environ.get("RL_WRITER_MODEL", "claude-sonnet-5-5")
JUDGE_MODEL = os.environ.get("RL_JUDGE_MODEL", "claude-opus-5-5")
OPTIMIZER_MODEL = os.environ.get("RL_OPTIMIZER_MODEL", "claude-opus-5-5")
JUDGE_RUNS = 3


def _key() -> str:
    key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not key:
        raise SystemExit("set ANTHROPIC_API_KEY")
    return key


def call(model: str, system: str, user: str, *, max_tokens: int = 1200, cache_tag: str = "") -> str:
    """One Claude call, cached on disk by (model, system, user, cache_tag)."""
    h = hashlib.sha256(json.dumps([model, system, user, cache_tag]).encode()).hexdigest()[:32]
    f = CACHE / f"{h}.json"
    if f.exists():
        return json.loads(f.read_text())["text"]
    body = {"model": model, "max_tokens": max_tokens, "system": system,
            "messages": [{"role": "user", "content": user}]}
    headers = {"x-api-key": _key(), "anthropic-version": "2023-06-01", "content-type": "application/json"}
    for attempt in range(6):
        try:
            req = urllib.request.Request("https://api.anthropic.com/v1/messages",
                                         data=json.dumps(body).encode(), headers=headers)
            with urllib.request.urlopen(req, timeout=180) as r:
                out = json.loads(r.read())
            text = "".join(b.get("text", "") for b in out["content"] if b.get("type") == "text")
            if not text.strip() and body["max_tokens"] < 16000:
                body["max_tokens"] *= 2   # reasoning used the budget; retry with more room
                continue
            f.write_text(json.dumps({"text": text, "usage": out.get("usage", {}), "model": model}))
            return text
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 529) and attempt < 5:
                time.sleep(3 * (attempt + 1))
                continue
            raise RuntimeError(f"{e.code} {e.read()[:300]!r}")
        except (TimeoutError, OSError) as e:
            if attempt < 5:
                time.sleep(5 * (attempt + 1))
                continue
            raise
    raise RuntimeError("unreachable")


def pmap(fn, items, workers=6):
    with ThreadPoolExecutor(workers) as ex:
        return list(ex.map(fn, items))


def words(t: str) -> int:
    return len(t.split())


def authors(items: list[dict]) -> list[str]:
    return sorted({it["author"] for it in items})


# ---------------------------------------------------------------------------
# Writer: your production prompt, with the length matched to the expert passage (±15 %).
# data/writer_prompt.txt must contain the placeholders {min_words} and {max_words}.
# ---------------------------------------------------------------------------
WRITER_BRIEF = "Editor's angle: choose the sharpest implication of this event for one specific reader at a US bank."


def writer_prompt(target_words: int) -> str:
    p = (DATA / "writer_prompt.txt").read_text()
    assert "{min_words}" in p and "{max_words}" in p, "writer_prompt.txt needs {min_words} and {max_words}"
    return p.replace("{min_words}", str(round(target_words * 0.85))).replace("{max_words}", str(round(target_words * 1.15)))


def write_take(context: str, target_words: int, variant: int = 0) -> str:
    user = f"{WRITER_BRIEF}\n\nArticle text:\n{context}"
    raw = call(WRITER_MODEL, writer_prompt(target_words), user, max_tokens=6000, cache_tag=f"writer-v{variant}")
    m = re.search(r"\{.*\}", raw, re.S)   # a JSON-returning prompt: take its "take" field
    try:
        return (json.loads(m.group(0))["take"] if m else raw).strip()
    except Exception:
        return raw.strip()


# ---------------------------------------------------------------------------
# Judge: rubric + context + one text, blind. Brief reasoning, then "SCORE: n".
# ---------------------------------------------------------------------------
JUDGE_SYSTEM = """You are grading one short piece of commentary written for a senior executive at a US bank, in reaction to a news event. You will be given the news context, a rubric, and the text. You do not know who wrote the text and must not guess. Judge the text on its own, against the rubric only. Write 3 to 6 sentences of reasoning that cite specific phrases of the text, then a final line exactly of the form "SCORE: n" where n is an integer from 0 to 10."""


def judge_once(rubric: str, context: str, text: str, run: int) -> tuple[float, str]:
    user = f"RUBRIC:\n{rubric}\n\nNEWS CONTEXT:\n{context}\n\nTEXT TO GRADE:\n{text}"
    raw = call(JUDGE_MODEL, JUDGE_SYSTEM, user, max_tokens=4000, cache_tag=f"judge-run{run}")
    m = re.findall(r"SCORE:\s*(\d+(?:\.\d+)?)", raw)
    return (float(m[-1]) if m else float("nan")), raw


def judge(rubric: str, context: str, text: str) -> dict:
    outs = [judge_once(rubric, context, text, r) for r in range(JUDGE_RUNS)]
    scores = [s for s, _ in outs if s == s]
    return {"score": statistics.mean(scores) if scores else float("nan"), "runs": [s for s, _ in outs],
            "reasoning": outs[0][1]}


def score_set(rubric: str, items: list[dict], tag: str) -> list[dict]:
    """Score the expert passage and the AI take for every item."""
    def one(it):
        e = judge(rubric, it["context"], it["text"])
        a = judge(rubric, it["context"], it["ai_take"])
        return {"id": it["id"], "author": it["author"], "article": it["source"], "expert": e["score"], "ai": a["score"],
                "expert_runs": e["runs"], "ai_runs": a["runs"], "expert_reasoning": e["reasoning"],
                "ai_reasoning": a["reasoning"], "recognised": it.get("recognised", False)}
    rows = pmap(one, items)
    (RUNS / f"scores_{tag}.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False))
    return rows


def metrics(rows: list[dict], exclude_recognised: bool = False) -> dict:
    rs = [r for r in rows if not (exclude_recognised and r["recognised"])]
    if not rs:
        return {"n": 0}
    per = {}
    for a in sorted({r["author"] for r in rs}):
        ar = [r for r in rs if r["author"] == a]
        per[a] = {"n": len(ar), "gap": round(statistics.mean(r["expert"] - r["ai"] for r in ar), 2),
                  "win": round(sum(r["expert"] > r["ai"] for r in ar) / len(ar), 2)}
    return {"n": len(rs), "gap": round(statistics.mean(r["expert"] - r["ai"] for r in rs), 2),
            "win": round(sum(r["expert"] > r["ai"] for r in rs) / len(rs), 2),
            "expert_mean": round(statistics.mean(r["expert"] for r in rs), 2),
            "ai_mean": round(statistics.mean(r["ai"] for r in rs), 2), "per_author": per}


# ---------------------------------------------------------------------------
# Recognition check (no rubric): can the judge name the author or the publication?
# Each item may carry "aliases": lowercase strings that count as a correct identification.
# ---------------------------------------------------------------------------
def recognise(text: str) -> str:
    sys_p = ("Answer in one line. If you can identify the author or the publication of the passage, name them; "
             "otherwise answer 'unknown'. Do not guess loosely: name someone only if you are fairly confident.")
    return call(JUDGE_MODEL, sys_p, f"PASSAGE:\n{text}", max_tokens=2000, cache_tag="recog").strip()


def recognised(answer: str, item: dict) -> bool:
    a = answer.lower()
    keys = [item["author"].lower()] + [k.lower() for k in item.get("aliases", [])]
    return any(k in a for k in keys)


# ---------------------------------------------------------------------------
# Rubric linter: the constraints on the optimizer, enforced mechanically.
# Pass the authors' names and aliases as `extra` so the rubric can never name them.
# ---------------------------------------------------------------------------
BANNED = ["footnote", "first person", "first-person", "sounds human", "human-sounding", "humor", "humour", "joke",
          "italic", "bold", "bullet", "formatting", "headline", "signature", "voice", "persona", "word count",
          "length", "longer", "shorter", "brevity", "concise", "paragraph", " i ", "we ", "my "]
EXTRA_BANNED = [b for b in os.environ.get("RL_EXTRA_BANNED", "").split("|") if b]


def lint(rubric: str, extra: tuple[str, ...] = ()) -> list[str]:
    probs = []
    if words(rubric) > 300:
        probs.append(f"{words(rubric)} words > 300")
    crit = re.findall(r"^\s*\d+[.)]\s+", rubric, re.M)   # numbered criteria; score-band bullets are not criteria
    if len(crit) > 6:
        probs.append(f"{len(crit)} criteria > 6")
    if not crit:
        probs.append("no numbered criteria found")
    low = " " + rubric.lower().replace("\n", " ") + " "
    for b in BANNED + EXTRA_BANNED:
        if b in low:
            probs.append(f"banned term: {b.strip()!r}")
    for name in extra:   # author names and aliases: whole words only
        if re.search(rf"\b{re.escape(name.lower())}\b", low):
            probs.append(f"names an author: {name!r}")
    for m_ in re.finditer(r"\b(not in|outside|beyond|absent from) the (context|source)\b", low):
        before = re.split(r"[.\n]", low[max(0, m_.start() - 60):m_.start()])[-1]
        after = re.split(r"[.\n]", low[m_.end():m_.end() + 50])[0]
        if not (re.search(r"\b(not|never|no|without|nothing|neither|nor|don't|do not|omit\w*|ignor\w*|lack\w*)\b", before)
                or re.search(r"\b(is not|are not|not a|no penalty|no credit|neither|nor|penali[sz]e|fabricat\w*)\b", after)):
            probs.append(f"rewards facts outside the context: ...{low[max(0, m_.start()-40):m_.end()+20].strip()}...")
    return probs


# ---------------------------------------------------------------------------
# Optimizer step: show the four worst training failures, ask for a better rubric, lint it.
# ---------------------------------------------------------------------------
OPT_SYSTEM = """You are improving a grading rubric. The rubric is used by a blind judge that scores short commentary pieces written for a senior bank executive about a news event, 0-10, one text at a time. The judge should score genuinely expert commentary above competent-but-generic AI commentary FOR REASONS OF QUALITY, never for superficial tells.

Hard constraints on the rubric you return:
- At most 300 words and at most six numbered criteria. To add a criterion, merge or drop another.
- Every criterion describes what a bank executive gets from the text: e.g. the mechanism is explained; who gains and who carries the risk is named; claims are specific; the writer chose what to leave out; uncertainty is stated plainly; nothing is wasted.
- Nothing that identifies a person or publication, no author names, signature phrases, running jokes, first-person voice, footnotes, formatting, or 'sounds human'.
- Nothing that rewards facts absent from the context, and nothing about length (longer or shorter).
- Test for each criterion: could a careful AI writer satisfy it without imitating anyone? If not, leave it out.
- The rubric must tell the judge how to map the criteria to the 0-10 score.

Return ONLY the rubric text, no preamble.""" + os.environ.get("RL_OPT_EXTRA", "")


def optimize(rubric: str, train_rows: list[dict], items_by_id: dict, round_no: int, extra_banned: tuple[str, ...] = ()) -> str:
    m = metrics(train_rows)
    worst = sorted(train_rows, key=lambda r: r["expert"] - r["ai"])[:4]
    fails = []
    for r in worst:
        it = items_by_id[r["id"]]
        fails.append(f"--- item {r['id']} (expert {r['expert']:.1f} vs AI {r['ai']:.1f})\nCONTEXT: {it['context']}\n"
                     f"TEXT A (expert): {it['text']}\nJUDGE ON A: {r['expert_reasoning']}\n"
                     f"TEXT B (AI): {it['ai_take']}\nJUDGE ON B: {r['ai_reasoning']}")
    per = "\n".join(f"{r['id']}: expert {r['expert']:.1f}, ai {r['ai']:.1f}" for r in train_rows)
    user = (f"ROUND {round_no}\n\nCURRENT RUBRIC:\n{rubric}\n\nTRAIN GAP (expert minus AI, mean): {m['gap']} ; "
            f"expert wins {m['win']:.0%} of {m['n']} items\n\nPER-ITEM TRAIN SCORES:\n{per}\n\n"
            f"FOUR WORST FAILURES (the AI text scored at or above the expert):\n\n" + "\n\n".join(fails) +
            "\n\nRevise the rubric so the judge scores the expert texts higher for reasons of quality. "
            "Keep what works. Return only the new rubric.")
    probs: list[str] = []
    for attempt in range(6):
        new = call(OPTIMIZER_MODEL, OPT_SYSTEM, user, max_tokens=8000, cache_tag=f"opt-r{round_no}-a{attempt}").strip()
        probs = lint(new, extra_banned)
        if not probs:
            return new
        user += (f"\n\nYour previous attempt violated the constraints: {probs}. Fix and return only the rubric. "
                 f"Count words before returning (limit 300 including the scoring section). Never credit material that is "
                 f"not in the context; an expert text earns credit for explaining or diagnosing what the context contains.")
    raise RuntimeError(f"optimizer could not produce a valid rubric in round {round_no}: {probs}")


# ---------------------------------------------------------------------------
# Split: by article (never the same article on both sides), every author on both sides, ~60/40.
# ---------------------------------------------------------------------------
def split(items: list[dict], seed: int = 7) -> tuple[list[dict], list[dict]]:
    import random
    rnd = random.Random(seed)
    by_article: dict[str, list[dict]] = {}
    for it in items:
        by_article.setdefault(it["source"], []).append(it)
    train, val = [], []
    for author in authors(items):
        arts = [a for a, its in by_article.items() if its[0]["author"] == author]
        rnd.shuffle(arts)
        n = sum(len(by_article[a]) for a in arts)
        taken = 0
        for a in arts:
            if taken < 0.6 * n or (len(arts) == 1 and taken == 0):
                train += by_article[a]
                taken += len(by_article[a])
            else:
                val += by_article[a]
    # an author with a single article cannot be on both sides; split that article's items instead
    for author in authors(items):
        if not any(v["author"] == author for v in val) and any(t["author"] == author for t in train):
            own = [t for t in train if t["author"] == author]
            for mv in own[len(own) * 6 // 10:]:
                train.remove(mv)
                val.append(mv)
    return train, val


if __name__ == "__main__":
    print("harness ok; writer", WRITER_MODEL, "judge", JUDGE_MODEL)
    print("lint(sample):", lint("1. The mechanism is explained.\n2. Risk owners are named.\nScore 0-10."))
