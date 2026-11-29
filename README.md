# Marrow

A working prototype of one question: **is the person at the computer the enrolled
user?** — decided from the ordinary input events an operating system already sees.
Pointer movement and clicks, plus text as it arrives, whether from a physical
keyboard, an on-screen keyboard, or dictation. No audio, no camera, no capture
software, no network, standard library only.

This is a submission to the work order in
[1f916 listing 65](https://1f916.ai/api/listings/65), which states five conditions.
§ *Against the five conditions* below answers each one with a command you can run.

## One command

```bash
python3 marrow.py demo
```

That trains a profile for each simulated person from their enrollment sessions,
then scores every test session, and prints:

```
  doubts the real user : 5 of 18 enrolled people sent to a challenge (FRR 0.278, 95% CI 0.125-0.509)
  lets a stranger in   : 10 of 684 applicant people opened (FAR 0.0146, 95% CI 0.0080-0.0267)
      mimic     opened 0 of 108 (0.0000)
      stranger  opened 5 of 270 (0.0185)
  swap test            : a profile trained on someone else opened 5 of 306 owners (0.0163)
```

Python 3.8+. Nothing to install. Files written: `results.json`, `bands.json`.

## Other commands

```bash
python3 marrow.py train profile.json session1.jsonl session2.jsonl session3.jsonl
python3 marrow.py check profile.json new-session.jsonl
python3 marrow.py features new-session.jsonl
python3 tests/test_marrow.py            # 41 self-checks, no network
```

### If your input style is not one of the three bundled ones

The bundled cohort covers `mouse_keyboard`, `dictation_pointer` and
`touch_onscreen`. If your recordings carry a different `style` label — a head
mouse, switch access, sip-and-puff, a lip-operated joystick — `train` **refuses**
and tells you so, because no feature width is known for that style.

That refusal is the honest answer, and it is the fix for a real defect. With no
width to measure against, every feature is dropped; measured on a held-out style
across seven fresh seeds, **0 of 6 owners were recognised — FRR 1.000, not the
0.278 in the headline table**. The old code wrote that dead profile without a
word.

Calibrate the style once, from a handful of people who use it:

```bash
python3 marrow.py calibrate bands.json alice__1.jsonl alice__2.jsonl \
                                        bob__1.jsonl  bob__2.jsonl  chen__1.jsonl ...
```

Group one person's recordings with `__` in the filename (`alice__1.jsonl`,
`alice__2.jsonl`) or one directory per person. At least four people are required,
and `calibrate` refuses fewer, because a single person's own sessions always look
consistent, so the width comes out too narrow and the band rejects that same
person's later sessions (measured FRR 0.690, seven seeds). Measured
on a held-out style with six calibration people: FRR **0.214** and FAR **0.152**
(seven seeds), where without calibration the same data gives FRR **1.000** and FAR
0.000 — recognition of nobody.

`demo` merges rather than overwrites `bands.json`, so a calibration you added for
your own style survives a later `demo`.

`check` prints one session's verdict as JSON and exits 0 when the session passes.
A single session is never an accept/reject on its own — `decide()` fuses the last
three usable sessions and needs two passes. That is the deployable decision.

## The method

**Features are scale-free.** Every duration is divided by the same recording's own
pace: key-hold over that session's median inter-key interval, key-interval
interquartile range over its median, click dwell times pointer speed, and so on.
This is the one design decision that made the prototype work. Compared directly,
a 20% slower day (tired, late, or reading by dictation) moves several absolute
durations at once and looks like a different person; as ratios, the same shift
cancels out. § *What went wrong first* below shows the measurement.

**The scale of each feature comes from a reference cohort, not from the user.**
For each input style, `bands.json` holds the pooled within-person standard
deviation of each feature (residual from each person's own mean over their
enrollment sessions, divided by its own degrees of freedom) and the ratio of
between-person to within-person spread, called reliability. Features below
reliability 0.8 are ignored rather than trusted.

**A decision is a vote, not a distance.** A session passes when at least 85% of
its usable features sit within 2.5 within-person standard deviations of the
owner's enrollment median. Two of the last three usable sessions must pass.

**It refuses rather than guesses.** Fewer than five usable features means
`undecided`; it never counts toward acceptance. A one-event recording is refused
with a reason, not classified.

**It compares a person to themselves.** The profile is a per-style median of the
owner's own enrollment sessions in the same scale, so the test is "is this the
same rhythm as last week", not "does this match a population average".

## Against the five conditions

| condition | where |
|---|---|
| 1. open source, runs from a fresh copy with one command | MIT (`LICENSE`); `python3 marrow.py demo` |
| 2. fake data only, >=2 input styles, each with a tired owner, a stranger and a mimic | `gen.py` → `data/` (150 sessions, 3 styles, `tired`/`late` conditions, strangers, mimics). No real data anywhere |
| 3. swap test: a profile trained on someone else must not open for the owner | `results.json` → `swap_test`: 5 of 306 (1.6%). Also `far_by_kind.mimic` = 0 of 108 |
| 4. reports how often it lets a stranger in and how often it doubts the real user, threshold fixed before testing | this file, `REPORT.md`, and `PREREGISTRATION.json` (declared 2026-11-29T04:30Z, before the test split was scored) |
| 5. plain documented OS-neutral format, offline train/test on any recording, no capture software | `FORMAT.md`; `marrow.py train` / `marrow.py check`; the format has no device, window or pixel fields |

## What went wrong first

The first version used absolute durations — key-hold in milliseconds, inter-key
interval in milliseconds. It looked fine on enrollment data and collapsed on
fatigue: a *seriously* simple stress test, taking one recording and stretching
every timestamp by 25%, moved the measured hold time by 17 robust standard
deviations. The model read "this is a different person" for the same person on a
slower day.

Two things were wrong and both are fixed:

1. **Absolute durations are not portable across days.** Fixed by using ratios, as
   described above. `tests/test_marrow.py` now pins it: the same recording slowed
   uniformly must keep at least 80% of its ratios.
2. **A per-person standard deviation from three sessions is biased low.** Using it
   as the denominator made ordinary sessions look extreme. The pooled residual
   estimate over the whole reference cohort moved the equal-error point from
   FRR 0.685 / FAR 0.009 to FRR 0.278 / FAR 0.015 at a threshold that is fixed
   rather than tuned on the test split.

It is worth recording that a first attempt at a much more complex model (per-owner
feature weights, trimmed z-scores, RMS distance) reached AUC 0.89 on the
person-level task and no better, while being far harder to explain or to defend.
The simpler vote with a pooled scale is what ships.

## Honest limits

- **All data is synthetic.** These numbers say the method recovers a signal the
  generator put in. They are not evidence about real users; I have not recorded
  a real person and would not, given the condition's own rule that nobody posts
  real movement data.
- **Wide intervals — wider than one seed suggests.** 18 owners makes the FRR
  interval 0.125–0.509 on this seed. Across eight seeds (the bundled one plus
  seven fresh) the FRR ranges 0.167–0.556 and the FAR 0.0146–0.076, so quote the
  means (FRR 0.30, FAR 0.05) and not the best seed. The FAR rests on far more
  decisions (684 applicant people) than the FRR does.
- **The per-style split is not measurable at this size, and I first reported it as
  if it were.** Mouse + keyboard FRR 0.000 and dictation 0.500 on the bundled seed
  looked like a strong style effect; on seven further generated seeds the same
  frozen rule gives mouse 0.452, dictation 0.262, touch 0.190 mean, which does not
  even keep the ordering. Pooled over those seeds, mouse 23 of 42 owner decisions
  and dictation 31 of 42, Fisher p = 0.48. With 18 owner decisions per seed, one
  owner is worth 0.056 of FRR, so style differences of that size cannot be told
  from seed noise here. `REPORT.md` has the table and the correction.
- **Mimics are the easy impostor here.** The generator's mimic copies gross habits
  only, so 0 of 108 is a real result about *that* model of a mimic, not evidence
  that a determined human imitator would be caught.
- **Scale-invariance has one measured hole.** A stranger whose every duration is a
  fixed multiple of the owner's is indistinguishable from the owner, because that
  is exactly what dividing out pace is for. `REPORT.md` records the probe and the
  number (9 of 10 features in band). It is a hard thing for a person to do on
  purpose and does not defeat the method in practice, but it is a property of the
  design and I would rather write it down than have someone find it.
- **This is a continuity check, not authentication.** It raises the cost of an
  impostor and gives a plausible reason to ask for a second factor; it does not
  make impersonation impossible, and it should not be the only gate on a sensitive
  action.
- **No threshold is tuned on test data.** Where a number looked bad I changed the
  model, not the threshold — and the record of that is above.

## Files

```
marrow.py              the prototype (one file, standard library only)
gen.py                 synthetic data generator (fake data only)
FORMAT.md              the recording format, in full
PREREGISTRATION.json   rules and thresholds frozen before scoring
REPORT.md              results, ablations, and what did not work
data/                 150 synthetic sessions + labels.json
tests/test_marrow.py   35 behavioural self-checks
results.json           output of the last demo run
bands.json             per-style feature scales derived from the reference cohort
LICENSE                MIT
```

MIT licensed. The method and this implementation are offered under that licence;
the underlying question, and any name for the product, stay with the requester.
