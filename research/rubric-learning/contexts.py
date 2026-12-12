"""Step 1: a neutral news context for every expert passage, with a leak check.

Context = 2-3 sentences stating the news the passage reacts to, facts only, every fact the passage
relies on, none of the author's interpretation. Leak check: a model reads the context alone and
guesses what the writer argued; a second call judges whether that guess matches the passage's
actual argument. A leaking context is rewritten with that feedback (up to 3 rounds).
"""
import json

import judge as J

CTX_SYSTEM = """You write a NEUTRAL NEWS CONTEXT for a passage of expert financial commentary. Output two or three plain sentences stating the news event, deal, filing, decision or rule the passage reacts to. Rules:
- Use ONLY facts stated in the passage. Add nothing from outside knowledge, even if you know more.
- Include EVERY concrete fact the passage relies on (names, numbers, dates, instruments, who did what), so a writer given only your context is not handicapped.
- Leave out the author's interpretation, judgement, angle, tone and wording. State what happened, not what it means. Do not hint at whether it was good, bad, risky or foolish.
- Never refer to "the passage", "the author", "the record" or page numbers; write as a wire-service item that stands on its own. Do not reuse the author's coinages, nicknames or labels (write the real name of the company or product).
- A reader of your context alone must not be able to guess what the author went on to argue.
Return only the context text."""

GUESS_SYSTEM = "You are given a short news context. In two sentences, predict what a sharp financial commentator writing about this news would argue or conclude. Return only the prediction."

MATCH_SYSTEM = """You compare a PREDICTION with the ARGUMENT of an actual passage. Answer with one word, MATCH or NOMATCH, then one sentence. MATCH means the prediction captures the passage's specific angle or conclusion (not just the topic). NOMATCH means the passage argues something the prediction did not anticipate, or the prediction is generic."""


def make_context(p: dict) -> dict:
    feedback = ""
    for rnd in range(3):
        ctx = J.call(J.JUDGE_MODEL, CTX_SYSTEM, f"PASSAGE:\n{p['text']}{feedback}", max_tokens=2000,
                     cache_tag=f"ctx-{p['id']}-r{rnd}").strip()
        guess = J.call(J.JUDGE_MODEL, GUESS_SYSTEM, f"CONTEXT:\n{ctx}", max_tokens=2000, cache_tag=f"guess-{p['id']}-r{rnd}").strip()
        verdict = J.call(J.JUDGE_MODEL, MATCH_SYSTEM, f"PREDICTION:\n{guess}\n\nACTUAL PASSAGE:\n{p['text']}", max_tokens=2000,
                         cache_tag=f"match-{p['id']}-r{rnd}").strip()
        leaked = verdict.upper().startswith("MATCH")
        if not leaked:
            return {**p, "context": ctx, "context_rounds": rnd + 1, "leak_verdict": verdict, "leak_guess": guess}
        feedback = (f"\n\nYour previous context leaked the author's angle: a reader predicted \"{guess}\" ({verdict}). "
                    f"Rewrite the context so the event's facts stay but that angle cannot be inferred. Previous context: {ctx}")
    return {**p, "context": ctx, "context_rounds": 3, "leak_verdict": "STILL LEAKING: " + verdict, "leak_guess": guess}


if __name__ == "__main__":
    items = json.load(open(J.DATA / "items.json"))
    out = J.pmap(make_context, items, workers=5)
    json.dump(out, open(J.DATA / "items_ctx.json", "w"), ensure_ascii=False, indent=1)
    for o in out:
        flag = "LEAK" if o["leak_verdict"].startswith("STILL") else f"ok(r{o['context_rounds']})"
        print(f"{o['id']} {flag:7} [{J.words(o['context'])}w] {o['context'][:120]}")
