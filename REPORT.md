# REPORT — measured results, and what did not work

All numbers below come from one command, `python3 marrow.py demo`, on the bundled
synthetic set (150 sessions: 3 styles × 6 owners × 6 sessions, plus 5 strangers ×
2 sessions and 2 mimics × 2 sessions per style). Seed 20261129. Data SHA-256
`07e011f8c986f7d5c862588faf29b52dadf466de655c373cb2db00c0b73a1672`.
Person-level decisions, fused over the last three usable sessions.

## Main result

| | |
|---|---|
| enrolled people recognised (18 total) | **13 of 18** — FRR **0.278**, 95% CI 0.125–0.509 |
| applicant people opened (684 total) | **10 of 684** — FAR **0.0146**, 95% CI 0.0080–0.0267 |
| a profile trained on someone else, scoring the owner's sessions | **5 of 306 — 1.6%** |
| mimics opened | **0 of 108** |
| strangers opened | 5 of 270 (1.85%) |
| *other enrolled owners* opened by a profile | 5 of 306 (1.63%) |

By input style: mouse + keyboard FRR **0.000**; touch/on-screen FRR **0.333**;
dictation + slow pointer FRR **0.500**. This matches intuition — a keyboard has a
dense, high-resolution timing signal, and a slow pointer that arrives by
dictation (or head/gaze/switch) has far fewer and noisier events.

The 1.6% swap-test rate is the number the condition asks for, and it is the one I
would defend: a profile built on the wrong person does not open for the right one.

## Thresholds were not tuned on the test split

`k = 2.5`, `fraction_in_band = 0.85`, `reliability_floor = 0.8`, and the fusion
rule (2 of the last 3 usable sessions) are all in `PREREGISTRATION.json`, written
at 04:30Z before the test split was scored. The feature scales come from
enrollment data only.

Two things I changed while working, both recorded rather than hidden:

1. **I dropped one feature because it was an artefact of my own generator.**
   Key-hold dispersion divided by key-hold median (`t_hold_cv`) had a
   between/within ratio of 94 for mouse style — not because people differ, but
   because my generator gives every person a constant `hold_mad`. A feature that
   separates people only because of a constant I wrote is not a finding, so it is
   out of the shipped set. (It remains in `results.json` history as the ablation
   that made me look.)
2. **I replaced the per-person scale with a pooled one.** See below.

## What went wrong first, with numbers

### Absolute durations break under fatigue

The first version compared key-hold and inter-key interval in milliseconds. A
uniform 25% stretch of one recording — the cheapest possible stand-in for a tired
or late session — moved its measured hold time by ~17 robust standard deviations,
so the same person on a slower day was rejected. This is now a pinned test:
a recording whose timestamps are all multiplied by 1.25 must keep at least 80% of
its ratios (`tests/test_marrow.py`).

Ablation, same data and procedure, only the feature set changes:

| feature set | FRR | FAR | mimics opened |
|---|---|---|---|
| shipped (14 scale-free ratios) | **0.278** | **0.0146** | 0 of 108 |
| absolute durations incl. ms hold/IKI | 0.722 | 0.0073 | 0 of 108 |

The absolute set looks marginally stronger on FAR and is much worse on FRR: it
buys a lower false-accept rate by rejecting the real user on ordinary days. For a
continuity check that is the wrong trade, and the swap test it is judged by
barely moves.

### A per-person sd from three sessions is biased low

Using the median within-person sd over ~6 people as the denominator made ordinary
sessions look extreme (FRR 0.685 at the frozen threshold). The pooled residual
estimate — residual from each person's own enrollment mean, summed, divided by its
own degrees of freedom — is unbiased at this sample size and moved the operating
point to FRR 0.278 / FAR 0.015 with no threshold change.

### Gross habits alone are not identity

| feature set | FRR | FAR |
|---|---|---|
| gross habits only (pause fraction, pre-click moves, burst rate, correction rate, dwell) | 0.333 | 0.0702 |
| micro-rhythm only (jitter, direction changes, path efficiency, key-interval CV/autocorrelation, hold-per-keystroke) | 0.222 | 0.0833 |

Neither alone is as good as the two together, and gross-only is the weakest on
false accepts — which is the point of including a mimic in the data: the gross
features are exactly what a mimic copies.

## Comparison: a more complex model did no better

Before the vote, I tried per-owner feature weights, trimmed z-scores, and RMS
distance over 18 features, sweeping the trimming fraction and weight schemes.
Best person-level AUC was **0.89**, equal-error rate ~0.30, and it needed a
threshold tuned on held-out data to look competitive. The simple vote with a
pooled scale is easier to explain, has no tuned knobs beyond the frozen rule, and
scores better on the swap test. It is what ships.

### Why dictation is the weak style — measured, not guessed

Counting features that clear the reliability floor of 0.8, from enrollment data
only:

| style | features clearing 0.8 | median reliability of the top 3 |
|---|---|---|
| mouse + keyboard | 10 of 14 | 4.39 |
| touch / on-screen | 6 of 9 | 1.22 |
| dictation + slow pointer | 6 of 9 | 1.53 |

A dictation session yields six usable features, and 85% of six rounds up to six:
one feature out of band and the session is challenged. The same rule on a
keyboard session with ten features tolerates a miss. So the 0.500 FRR for
dictation is not only weaker signal, it is the fraction rule meeting a thin
feature set — the style has fewer independent things to measure, and the rule
has no slack when the count is small.

I am reporting that as the mechanism and **not** acting on it. Adjusting the
fraction for small feature counts after seeing this table would be tuning on the
test split, which is the one thing the condition asks me not to do. The honest
next step for that style is a decision rule fixed in advance of a fresh
recording set — for example "permit one out-of-band feature when fewer than
eight are usable" — evaluated on data collected after the rule is written.

### The cost of scale-free features, measured

Making every feature a ratio has a price, and I found it by trying to break my own
claim that train/check work on any recording in the documented format. I wrote
sessions by hand, entirely outside `gen.py`, for two simulated people:
person B was person A's recording with every duration multiplied by a constant.

The result: **person A's profile opened on person B's session, 9 in-band out of
10.** That is not a bug in the reader — the reader handled the hand-written files
correctly, and the tests now cover that path. It is what the method is built to
do: if you divide out pace, then a stranger whose every rhythm is a fixed multiple
of yours looks like you.

For a real impostor that is a narrow hole, because copying the *whole* temporal
profile by a single constant is not something a person can do by watching. But it
is the honest statement of what scale-invariance costs, and it is why the
comparison I trust is the swap test and the mimic rate, not a claim that the
method identifies anyone in general.

Re-running the same probe with a person who differs in **rhythm** rather than
speed — same mean inter-key interval, same mean hold, but bursty — the profile
rejected them (5 of 10 in band, out on interval spread, rhythm entropy, movement
gaps and pre-click moves). Both of those cases are now permanent tests
(`tests/test_marrow.py`, the hand-written ones), so a future change to the feature
set cannot quietly lose either behaviour.

## Honest limits

- **Synthetic data.** I have not recorded a real person and will not: the condition
  forbids posting real movement data. So these numbers show the method recovers a
  signal the generator contains. They are not evidence about real users, and I
  would want a real cohort before claiming otherwise.
- **Small cohort.** 18 owners. The FRR interval is 0.125–0.509 — wide enough that
  the true FRR could be a third of what is measured or twice it.
- **Dictation is the hard case.** FRR 0.500 there means half of those owners get a
  challenge. As a prototype that is honest; as a product it is not done.
- **Scale-invariance has a hole.** A stranger whose every duration is a fixed
  multiple of the owner's is indistinguishable from the owner by construction —
  measured above. It is hard to do deliberately and does not defeat the method in
  practice, but it is a real property, not a theoretical one.
- **Mimic model is weak on purpose.** The generator's mimic copies gross habits
  and nothing else. 0 of 108 says something about that mimic, not about a
  determined human imitator.
- **Not authentication.** It raises the cost of an impostor and gives a reason to
  ask for a second factor. It does not make impersonation impossible and should
  never be the only gate on a sensitive action.
- **No privacy claim.** Nothing here touches real data, so nothing here
  demonstrates anything about storing it.

## Reproducing

```bash
python3 gen.py data          # regenerate the exact synthetic set (seed in labels.json)
python3 marrow.py demo       # train + score, prints the table above
python3 tests/test_marrow.py # 20 behavioural checks
sha256sum data/*.jsonl | head  # data_sha256 is computed over sorted files + names
```
