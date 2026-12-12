# Can a learned rubric tell expert commentary from AI commentary?

A small replication of the rubric-learning step in Meta's [Unslopping AI](https://facebookresearch.github.io/RAM/blogs/unslop/) post (RL-XAR), run in October 2026 on short financial commentary. Their method has three steps: split expert texts into context and continuation, have an LLM rewrite a grading rubric until it scores the expert above the model "for genuine-quality reasons, not superficial tells", then train the writer against that rubric. We ran the first two steps. We did not train anything.

**Result in one line:** the rubric learned to separate expert from AI text only by punishing one format feature of our writer prompt. With that feature banned from the rubric, the best it reached was a tie.

## Setup

| | |
|---|---|
| Expert texts | 44 passages of financial commentary by three well-known columnists (17 / 14 / 13 passages), 50–150 words each. Not included: they are copyrighted. |
| Context | For each passage, Claude Opus 5.5 wrote a neutral 2–3 sentence news item from the passage's own facts. A leak check asked a second call to predict the writer's argument from the context alone; a match sent the context back for a rewrite (up to 3 times). `contexts.py` |
| AI writer | Claude Sonnet 5.5 with a production prompt for short bank-news commentary (not included). The only change: the length limit was replaced by ±15 % of the expert passage's length, so length cannot be the tell. All 44 takes landed inside the band. |
| Judge | Claude Opus 5.5, blind, one text at a time, 3 runs averaged, ends with `SCORE: n` (0–10). `judge.py` |
| Optimizer | Claude Opus 5.5, shown the four worst training items each round (both texts and the judge's reasoning), returns a new rubric. A linter rejects rubrics over 300 words or 6 criteria, rubrics that name an author, a publication, voice, formatting or length, and rubrics that credit facts absent from the context. |
| Split | By article, 29 train / 15 validation, every columnist on both sides. Six rounds; best round picked on validation. `run.py` |

Gap = expert mean − AI mean. Win = share of items where the expert scored higher.

## Results

**Baseline** (a one-line "rate the quality" rubric): the judge preferred the AI. Validation gap −1.82, expert wins 7 %. Same direction as the Meta post.

**Run A, optimizer unconstrained.**

| round | val gap | val win | expert mean | AI mean |
|---|---|---|---|---|
| 0 | −1.82 | 7 % | 4.76 | 6.58 |
| 2 | +0.24 | 47 % | 5.22 | 4.98 |
| 3 | +1.69 | 87 % | 5.33 | 3.64 |
| 6 | **+3.31** | **100 %** | 5.27 | 1.96 |
| 6, one criterion removed | −0.76 | 20 % | 5.38 | 6.13 |

The win came almost entirely from the AI mean falling. Our writer prompt asks each take to speak to one specific reader at a bank. From round 1 the optimizer called those sentences "instruction, not analysis", and from round 3 it capped any text containing them at 2–4. Remove that one criterion (`ablate.py`) and the gap goes back below zero. This is the "superficial tell" the method is supposed to avoid, found by the optimizer on its own.

**Run B, the same with that tell banned** (`RL_EXTRA_BANNED="directive|instruction|checklist|decide now|reader's bank|reader-bank|your bank|own bank|addresses the reader|second person|advice|recommend|caps the score|cap the score|capped"`, plus an `RL_OPT_EXTRA` rule that the rubric must not reward or penalise who the text addresses or whether it gives advice, and must judge the analysis in every sentence).

| round | val gap | val win | expert mean | AI mean |
|---|---|---|---|---|
| 0 | −1.82 | 7 % | 4.76 | 6.58 |
| 2 | −0.76 | 27 % | 5.51 | 6.27 |
| **4** | **0.00** | **40 %** | 5.42 | 5.42 |
| 6 | −0.80 | 13 % | 5.22 | 6.02 |

Parity at best, then drift back. On craft alone, with length matched and the angle neutralised, this judge rated the AI takes about equal to the three columnists. Per columnist at round 4 (validation): +0.28, −0.11, −0.33.

The run B rubric did rank fresh drafts: given four new takes per validation context, it scored them up to 1.7 points apart within one context. So it may still be useful as a best-of-N selector or a writer self-check, which we have not tested.

## The two rubrics

Run B, round 4 (297 words, the one we would keep):

```text
Score 0-10 how much a senior bank executive learns from this commentary about the event in the context.

1. **Diagnosis.** It names what the event really is: what a metric measures, whose interest a deal serves, what a stated reason conceals, or how the actors' behaviour caused the outcome. Accurate ironic labels count.
2. **Mechanism.** It makes explicit why each consequence follows from the context's facts. A retold sequence that states each step's cause is mechanism, not summary.
3. **Stakes.** It shows who gains and who carries the risk.
4. **Accuracy.** Claims match the context. Deduct for overstatement or speculation stated as fact, in proportion to how much the main point depends on it.
5. **Specificity.** Points rest on this event's details. Any point, including standard professional practice, that would fit any similar event earns little, however concretely phrased.
6. **Judgment and economy.** It gives a plain verdict, states uncertainty honestly and wastes nothing.

How to score:
- Judge only what the text contains. Omission is a fault only if it makes a stated claim misleading.
- Give no credit for facts absent from the context. New consequences earn credit only if they follow from the context's facts and are event-specific.
- Tone, address and sentence purpose are neutral. Apply the same tests to every sentence. Polish and actionable framing are not insight.
- A point is obvious if an attentive executive would reach it unaided. Restating earns little. Revealing meaning earns much.
- One original, accurate diagnosis of this event outweighs several obvious or generic points.

Bands:
- 9-10: original diagnosis, clear mechanism and stakes, accurate.
- 7-8: at least one non-obvious, accurate, event-specific insight.
- 5-6: accurate but obvious, generic or restating.
- 3-4: mostly summary, or a notable error.
- 0-2: inaccurate or empty.
```

Run A, round 6 (288 words; criterion 5 and the caps are the format tell):

```text
Score what a senior bank executive learns about the event in the context. Never credit facts the context lacks.

1. Diagnosis. The text states what is really going on: what a measure is for, whose interest it serves, what a price move or request implies, or why an outcome happened. A wry reframing counts if accurate.

2. Mechanism. The text explains how the facts produce the outcome. Applying standard financial or operational reasoning to the context's facts is analysis, not invention. This includes inferring what a market move prices in or what a request reveals.

3. Stakes. The text names who gains, who pays and who carries the risk, as far as the context supports.

4. Precision. Invented events, statistics or claims about the reader's bank are fabrication. Penalize in proportion to how much of the analysis rests on them. An illustrative example that dramatizes a supported inference is not fabrication; judge the inference.

5. Analysis, not instruction. Directives, "decide now" steps and sentences about the reader's own bank are not analysis. Delete them, including any insight inside them, and score what remains.

6. No waste. Every sentence carries information or judgment. Tone earns neither credit nor penalty.

Scoring: criteria 1-2 set the band, and criteria 3-6 adjust within it.
- 0-2: fabricated throughout, or nearly all instruction.
- 3-4: accurate restatement without diagnosis or mechanism.
- 5-6: a real diagnosis, thinly developed.
- 7-8: an accurate diagnosis with mechanism and stakes, and no unsupported claims.
- 9-10: a precise verdict the executive could not easily reach alone, with nothing wasted.

Caps: any directive or reader-bank sentence caps the score at 4. If such sentences make up a third or more of the text, the cap is 2.
```

Neither rubric shares a five-word sequence with any expert passage.

## Doubts

1. **The judge knows the experts.** Asked outright, it named the author or publication for 42 of 44 passages. It is told not to guess, but it cannot be made not to know, so "excluding recognised items" left nothing to measure.
2. **Contexts are biased against the experts.** The leak check strips facts the passage relies on, so some expert claims read as unsupported. If anything, parity in run B understates the experts.
3. **Famous events help the AI.** Where the argument is guessable from the facts (well-known collapses), the AI writer gets the expert's angle for free.
4. **One model family** wrote, judged and optimized. A judge from another family may rank differently.
5. **Small numbers.** 15 validation items, 3 judge runs each; round-to-round moves of ±0.2 are noise.
6. **Length matching changes the product.** At 50–150 words the AI take is a different artefact from the production one.

Scale: about 5,100 Opus calls (5.4M input / 2.9M output tokens) and 66 Sonnet calls for both runs.

## What we took from it

- An LLM judge's preference for AI text is real, and the Meta post is right that it has to be checked against expert text before it is trusted.
- Rubric learning will find any format difference between the two sides before it finds quality. Ablate each criterion before believing a gap.
- Matching length and neutralising the angle took most of the gap away. What is left is small enough that a rubric alone will not move quality; changing the writer prompt is the cheaper lever.

## Run it on your own texts

Not included: the expert passages, the writer prompt, the generated contexts and all run outputs. Provide:

- `data/items.json`: a list of `{"id", "author", "source", "text", "words", "aliases"}`. `source` is the article (used to keep one article on one side of the split); `aliases` are lowercase strings that count as recognising the author (newsletter name, handle).
- `data/writer_prompt.txt`: your writer's system prompt, with `{min_words}` and `{max_words}` where the length goes.
- `ANTHROPIC_API_KEY` in the environment.

```sh
python3 contexts.py            # data/items_ctx.json
python3 run.py --tag full      # runs/log_full.json, runs/examples_full.json
python3 ablate.py full 6 "Analysis, not instruction"
```

The judge prompt and optimizer brief are written for bank-executive commentary; change `JUDGE_SYSTEM`, `OPT_SYSTEM` and `WRITER_BRIEF` in `judge.py` for another domain. Calls are cached under `runs/cache`, so a rerun costs nothing until a prompt changes.
