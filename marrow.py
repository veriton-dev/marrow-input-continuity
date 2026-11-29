#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Marrow: offline input-continuity prototype (submission for listing 65).

Decides whether the person at the computer is the enrolled user from ordinary
input events only: pointer movement, clicks, and text as it arrives (typed,
on-screen keyboard, or inserted by software such as dictation). No audio, no
camera, no capture software. Standard library only, no network, no writes
outside the working directory.

    python3 marrow.py demo                     # train + test on bundled fake data
    python3 marrow.py train P.json A.jsonl B.jsonl [C.jsonl ...]
    python3 marrow.py check P.json R.jsonl     # judge one session against P
    python3 marrow.py features R.jsonl         # show what is measured

Files: README.md, FORMAT.md (recording format), PREREGISTRATION.json (rules
frozen before scoring), REPORT.md (measured results and limits), data/ (synthetic),
tests/ (self-check). No real user movement data is included anywhere.
"""

import json
import math
import os
import statistics as st
import sys
from hashlib import sha256

VERSION = "1.0.0"
SCHEMA = "marrow-recording-v1"
BANDS_FILE = "bands.json"

# --------------------------------------------------------- frozen parameters
# Copied verbatim into PREREGISTRATION.json before any test session was scored.
K_BANDS = 2.5            # a feature is "in band" within 2.5 pooled within-person sds
FRACTION_IN_BAND = 0.85  # a session passes if >=85% of its usable features are in band
MIN_FEATURES = 5         # fewer usable features -> undecided, never "accept"
RELIABILITY_FLOOR = 0.8  # drop features whose between-person spread <= 0.8x within
SESSIONS_NEEDED = 2      # 2 of the 3 most recent sessions must pass (fusion)
WINDOW = 3

# A rule the current results do NOT use. It is written down here, and in
# SMALLCOUNT_PREREGISTRATION.json with a date, so the next fresh recording set
# can be scored against a decision rule fixed before that data existed.
# "permit one out-of-band feature when fewer than eight are usable".
SMALLCOUNT_TOLERANCE = False
SMALLCOUNT_EXEMPT_BELOW = 8

# An input style nobody in the reference cohort used (a new device, dictation,
# a lip joystick) has no pooled across-person spread, so build_bands has nothing
# to estimate. Every feature is then dropped and, measured on seven fresh seeds,
# NO owner of that style is recognised at all -- FRR 1.000, not 0.278. That is
# silent: `train` used to write a profile that can only ever reject.
#
# The fix is a same-style calibration cohort (`marrow.py calibrate`), not a
# guess. Estimating the width from the one person's own 3 sessions was tried
# and rejected: the sd of three consistent sessions is biased low, the band comes
# out too tight, and measured FRR is 0.690 at FAR 0.067 -- it refuses the real
# user, it does not let a stranger in. A calibration cohort of 6 people restores
# all 9 features and measures FRR 0.214 / FAR 0.152.
CALIBRATION_MIN_PEOPLE = 4

# Scale-free by construction: every duration is divided by the same recording's
# own pace, so a uniformly slower day (tired, late, dictation) cancels out
# instead of looking like a different person.
FEATURES = (
    "p_jitter", "p_pause_frac", "p_dirchange", "p_path_eff", "p_speed_cv",
    "p_preclick_moves", "move_gap_cv",
    "t_iki_cv", "t_iki_ac1", "t_burst_rate", "t_rhythm_entropy", "t_corr_rate",
    "t_hold_over_iki", "t_dwell_times_speed",
)

RAW_FEATURES = (
    "p_speed_med", "p_speed_iqr", "p_jitter", "p_pause_frac", "p_path_eff",
    "p_dirchange", "p_click_dwell", "p_preclick_moves", "move_gap_cv",
    "t_typed_iki_med", "t_iki_iqr", "t_iki_ac1", "t_burst_rate",
    "t_rhythm_entropy", "t_hold_med", "t_inserted_share", "t_corr_rate",
    "t_insert_block_med",
)


# ---------------------------------------------------------------- recording
def read_recording(path):
    """One JSONL recording -> (header, events sorted by time)."""
    header, events = None, []
    with open(path, "r", encoding="utf-8") as fh:
        for n, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError as exc:
                raise ValueError("%s:%d: not JSON (%s)" % (path, n, exc))
            if header is None:
                if obj.get("schema") != SCHEMA:
                    raise ValueError("%s: first line must be schema %r" % (path, SCHEMA))
                header = obj
            else:
                events.append(obj)
    if header is None:
        raise ValueError("%s: empty recording" % path)
    events.sort(key=lambda e: e["t"])
    return header, events


# ---------------------------------------------------------------- statistics
def _median(xs):
    return st.median(xs) if xs else None


def _mad(xs):
    if not xs:
        return None
    m = st.median(xs)
    return st.median([abs(x - m) for x in xs])


def _iqr(xs):
    if len(xs) < 4:
        return None
    s = sorted(xs)
    q = max(1, len(s) // 4)
    return s[-q - 1] - s[q]


def _autocorr(xs):
    if len(xs) < 5:
        return None
    m = sum(xs) / len(xs)
    d = [x - m for x in xs]
    den = sum(v * v for v in d)
    return (sum(d[i] * d[i + 1] for i in range(len(d) - 1)) / den) if den else None


def _entropy(xs):
    if len(xs) < 8:
        return None
    lo, hi = min(xs), max(xs)
    if hi <= lo:
        return 0.0
    bins = [0] * 8
    for x in xs:
        bins[min(7, int((x - lo) / (hi - lo) * 8))] += 1
    n = float(len(xs))
    return -sum((b / n) * math.log(b / n, 2) for b in bins if b) / 3.0


def _logpos(x):
    """Log scale for positive heavy-tailed magnitudes (all features are ratios)."""
    if x is None:
        return None
    return math.log10(1.0 + 1000.0 * x) if x > 0 else 0.0


# ---------------------------------------------------------------- features
def features(events):
    """Raw measurements from one recording."""
    f = {k: None for k in RAW_FEATURES}
    moves = [e for e in events if e["e"] == "move"]
    downs = [e for e in events if e["e"] == "down"]
    ups = [e for e in events if e["e"] == "up"]

    speeds, gaps, headings = [], [], []
    for a, b in zip(moves, moves[1:]):
        dt = (b["t"] - a["t"]) / 1000.0
        if dt <= 0:
            continue
        dx, dy = b["x"] - a["x"], b["y"] - a["y"]
        speeds.append(math.hypot(dx, dy) / dt)
        gaps.append(b["t"] - a["t"])
        if math.hypot(dx, dy) > 0.004:
            headings.append(math.atan2(dy, dx))

    if speeds:
        f["p_speed_med"] = _median(speeds)
        f["p_speed_iqr"] = _iqr(speeds)
        m = st.median(speeds)
        f["p_jitter"] = _mad([abs(s - m) for s in speeds]) / (m + 1e-9)
    if gaps:
        f["p_pause_frac"] = sum(1 for g in gaps if g > 250) / float(len(gaps))
        mean_gap = sum(gaps) / float(len(gaps))
        f["move_gap_cv"] = (st.pstdev(gaps) / mean_gap) if mean_gap else None

    effs = []
    for i in range(0, len(moves) - 4, 4):
        pts = moves[i:i + 5]
        travelled = sum(math.hypot(pts[j + 1]["x"] - pts[j]["x"],
                                   pts[j + 1]["y"] - pts[j]["y"]) for j in range(4))
        net = math.hypot(pts[-1]["x"] - pts[0]["x"], pts[-1]["y"] - pts[0]["y"])
        if travelled > 0.01:
            effs.append(net / travelled)
    if effs:
        f["p_path_eff"] = _median(effs)

    if len(headings) > 4:
        flips = 0
        for a, b in zip(headings, headings[1:]):
            d = abs(b - a)
            if d > math.pi:
                d = 2 * math.pi - d
            if d > 1.2:
                flips += 1
        f["p_dirchange"] = flips / float(len(headings) - 1)

    dwell = []
    for d in downs:
        nxt = [u for u in ups if u["t"] >= d["t"]]
        if nxt and 5 <= nxt[0]["t"] - d["t"] <= 900:
            dwell.append(nxt[0]["t"] - d["t"])
    if dwell:
        f["p_click_dwell"] = _median(dwell)
    if downs and moves:
        f["p_preclick_moves"] = _median(
            [sum(1 for m in moves if 0 <= d["t"] - m["t"] <= 400) for d in downs])

    texts = [e for e in events if e["e"] == "text"]
    typed = [e for e in texts if e.get("src") == "typed"]
    inserted = [e for e in texts if e.get("src") == "inserted"]
    total_chars = sum(int(e.get("chars", 1)) for e in texts)
    backs = sum(int(e.get("backspaces", 0)) for e in texts) + \
        sum(1 for e in events if e["e"] == "back")
    if texts and total_chars:
        f["t_inserted_share"] = sum(int(e.get("chars", 1)) for e in inserted) / float(total_chars)
        f["t_corr_rate"] = backs / float(total_chars)
    if inserted:
        f["t_insert_block_med"] = _median([int(e.get("chars", 1)) for e in inserted])

    ikis = [b["t"] - a["t"] for a, b in zip(typed, typed[1:])]
    ikis = [x for x in ikis if 0 < x < 5000]
    if len(ikis) >= 6:
        f["t_typed_iki_med"] = _median(ikis)
        f["t_iki_iqr"] = _iqr(ikis)
        f["t_iki_ac1"] = _autocorr(ikis)
        f["t_burst_rate"] = sum(1 for x in ikis if x > 800) / float(len(ikis))
        f["t_rhythm_entropy"] = _entropy(ikis)

    holds = [float(e["hold_ms"]) for e in typed if e.get("hold_ms") is not None]
    if len(holds) >= 5:
        f["t_hold_med"] = _median(holds)
    return f


def derive(raw):
    """The model's view. Every absolute duration is divided by this recording's
    own pace, so a slower day moves them all together and cancels."""
    iki = raw.get("t_typed_iki_med")
    hold = raw.get("t_hold_med")
    dwell = raw.get("p_click_dwell")
    speed = raw.get("p_speed_med")
    iki_iqr = raw.get("t_iki_iqr")
    speed_iqr = raw.get("p_speed_iqr")
    return {
        "p_jitter": raw.get("p_jitter"),
        "p_pause_frac": raw.get("p_pause_frac"),
        "p_dirchange": raw.get("p_dirchange"),
        "p_path_eff": raw.get("p_path_eff"),
        "p_preclick_moves": raw.get("p_preclick_moves"),
        "move_gap_cv": raw.get("move_gap_cv"),
        "t_iki_ac1": raw.get("t_iki_ac1"),
        "t_burst_rate": raw.get("t_burst_rate"),
        "t_rhythm_entropy": raw.get("t_rhythm_entropy"),
        "t_corr_rate": raw.get("t_corr_rate"),
        "t_iki_cv": (iki_iqr / iki) if (iki_iqr is not None and iki) else None,
        "p_speed_cv": (speed_iqr / speed) if (speed_iqr is not None and speed) else None,
        "t_hold_over_iki": (hold / iki) if (hold and iki) else None,
        "t_dwell_times_speed": (dwell * speed) if (dwell and speed) else None,
    }


# ---------------------------------------------------------------- the model
def build_bands(recs):
    """Per style, per feature: pooled within-person sd and reliability, measured
    from enrollment sessions of the reference cohort only. A pooled residual
    estimate (residual from each person's own mean, divided by its own degrees of
    freedom) is used because a per-person sd from three sessions is biased low."""
    enroll = [r for r in recs if r["split"] == "enroll"]
    out = {}
    for style in sorted({r["style"] for r in enroll}):
        rows = [r for r in enroll if r["style"] == style]
        cols = {}
        for name in FEATURES:
            by_person = {}
            for r in rows:
                v = derive(r["features"]).get(name)
                if v is not None:
                    by_person.setdefault(r["person"], []).append(_logpos(v))
            if len(by_person) < 4:
                continue
            residuals, means = [], []
            for vals in by_person.values():
                if len(vals) < 2:
                    continue
                m = st.mean(vals)
                means.append(m)
                residuals.extend([v - m for v in vals])
            dof = len(residuals) - len(by_person)
            if dof <= 0 or len(means) < 4:
                continue
            within = max(math.sqrt(sum(x * x for x in residuals) / dof), 1e-3)
            between = st.pstdev(means)
            cols[name] = {"within": within, "reliability": between / within}
        out[style] = cols
    return out


def profile_of(rows, bands):
    """Per-style center: median log-value of each feature over enrollment."""
    style = rows[0]["style"]
    acc = {}
    for r in rows:
        d = derive(r["features"])
        for name in bands.get(style, {}):
            v = d.get(name)
            if v is not None:
                acc.setdefault(name, []).append(_logpos(v))
    return style, {n: st.median(v) for n, v in acc.items() if len(v) >= 2}


def need_count(total, smallcount_tolerance=None):
    """How many in-band features a session of this width must show.

    The shipped rule is ceil(total * FRACTION_IN_BAND). The pre-registered
    small-count rule (SMALLCOUNT_PREREGISTRATION.json) permits one more miss when
    the width is below SMALLCOUNT_EXEMPT_BELOW, and never below MIN_FEATURES.
    """
    need = int(math.ceil(total * FRACTION_IN_BAND))
    if smallcount_tolerance is None:
        smallcount_tolerance = SMALLCOUNT_TOLERANCE
    if smallcount_tolerance and total < SMALLCOUNT_EXEMPT_BELOW:
        need = min(need, max(MIN_FEATURES, total - 1))
    return need


def judge(raw, style, center, bands, style_fallback=None, smallcount_tolerance=None):
    """One session against one profile. Never guesses: thin recordings are undecided."""
    d = derive(raw)
    cols = bands.get(style) or bands.get(style_fallback or "", {})
    inside = total = 0
    missed = []
    for name, c in (center or {}).items():
        meta = cols.get(name)
        if not meta or meta["reliability"] < RELIABILITY_FLOOR:
            continue
        v = d.get(name)
        if v is None:
            continue
        total += 1
        z = abs(_logpos(v) - c) / meta["within"]
        if z <= K_BANDS:
            inside += 1
        else:
            missed.append((round(z, 2), name))
    if total < MIN_FEATURES:
        return {"decision": "undecided", "session_pass": None, "features": total,
                "reason": "only %d usable features, need %d" % (total, MIN_FEATURES)}
    need = need_count(total, smallcount_tolerance)
    if smallcount_tolerance is None:
        smallcount_tolerance = SMALLCOUNT_TOLERANCE
    missed.sort(reverse=True)
    return {"decision": "pass" if inside >= need else "fail",
            "session_pass": inside >= need,
            "in_band": inside, "features": total, "need": need,
            "smallcount_tolerance": bool(smallcount_tolerance),
            "out_of_band": [n for _z, n in missed[:4]]}


def decide(session_verdicts):
    """Fuse the last few sessions. One good session is not enough evidence."""
    passes = [v.get("session_pass") for v in session_verdicts[-WINDOW:]]
    known = [p for p in passes if p is not None]
    if not known:
        return {"decision": "undecided", "reason": "no session had enough usable features"}
    if len(known) < SESSIONS_NEEDED:
        return {"decision": "insufficient", "sessions": len(known),
                "reason": "need %d usable sessions, have %d" % (SESSIONS_NEEDED, len(known))}
    ok = sum(1 for p in known if p) >= SESSIONS_NEEDED
    return {"decision": "accept" if ok else "reject",
            "sessions_passed": sum(1 for p in known if p), "sessions_used": len(known),
            "rule": "%d of the last %d usable sessions must pass" % (SESSIONS_NEEDED, WINDOW)}


# ---------------------------------------------------------------- benchmark
def load_dataset(root):
    labels = json.load(open(os.path.join(root, "labels.json"), encoding="utf-8"))
    recs = []
    for row in labels["sessions"]:
        _, events = read_recording(os.path.join(root, row["file"]))
        recs.append({
            "id": row["id"], "file": row["file"], "person": row["person"],
            "kind": row["kind"], "copies": row.get("copies"), "style": row["style"],
            "split": row["split"], "condition": row.get("condition", "normal"),
            "day": row.get("day", 0), "features": features(events), "n_events": len(events),
        })
    return labels, recs


def wilson(k, n, z=1.96):
    if not n:
        return (None, None)
    p = k / float(n)
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def evaluate(recs, bands, with_swap=True, smallcount_tolerance=None):
    """Person-level evaluation: applicants are judged by the fused rule over all
    of their test sessions, which is how the system is actually used."""
    owners = sorted({r["person"] for r in recs if r["kind"] == "owner"})
    by_person = {}
    for r in recs:
        if r["split"] == "test":
            by_person.setdefault(r["person"], []).append(r)

    def verdicts_for(person, center):
        return [judge(r["features"], r["style"], center, bands,
                      smallcount_tolerance=smallcount_tolerance)
                for r in by_person[person]]

    genuine, impostor, kinds, by_style = [], [], {}, {}
    swap_trials = swap_opened = 0
    profiles = {}
    for owner in owners:
        mine = [r for r in recs if r["person"] == owner and r["split"] == "enroll"]
        style, center = profile_of(mine, bands)
        profiles[owner] = {"style": style, "enroll_sessions": len(mine)}
        res = decide(verdicts_for(owner, center))
        ok = res["decision"] == "accept"
        genuine.append(ok)
        by_style.setdefault(style, [0, 0])
        by_style[style][1] += 1
        by_style[style][0] += 1 if ok else 0
        # every other person is an impostor applicant for this owner
        for person, rows in by_person.items():
            if person == owner:
                continue
            r = decide(verdicts_for(person, center))
            opened = r["decision"] == "accept"
            impostor.append(opened)
            cell = kinds.setdefault(rows[0]["kind"], [0, 0])
            cell[1] += 1
            cell[0] += 1 if opened else 0
        if with_swap:
            for other in owners:
                if other == owner:
                    continue
                theirs = [r for r in recs if r["person"] == other and r["split"] == "enroll"]
                _, other_center = profile_of(theirs, bands)
                swap_trials += 1
                swap_opened += 1 if decide(verdicts_for(owner, other_center))["decision"] == "accept" else 0

    g_acc = sum(1 for x in genuine if x)
    i_acc = sum(1 for x in impostor if x)
    frr = 1 - g_acc / float(len(genuine)) if genuine else None
    far = i_acc / float(len(impostor)) if impostor else None
    return {
        "version": VERSION,
        "freeze": {"k_bands": K_BANDS, "fraction_in_band": FRACTION_IN_BAND,
                   "min_features": MIN_FEATURES, "reliability_floor": RELIABILITY_FLOOR,
                   "fusion": "%d of the last %d usable sessions" % (SESSIONS_NEEDED, WINDOW),
                   "smallcount_tolerance": (SMALLCOUNT_TOLERANCE if smallcount_tolerance is None
                                            else bool(smallcount_tolerance)),
                   "smallcount_exempt_below": SMALLCOUNT_EXEMPT_BELOW},
        "genuine": {"people": len(genuine), "accepted": g_acc, "frr": round(frr, 4),
                    "frr_ci95": [round(x, 4) for x in wilson(len(genuine) - g_acc, len(genuine))]},
        "impostor": {"people": len(impostor), "accepted": i_acc, "far": round(far, 4),
                     "far_ci95": [round(x, 4) for x in wilson(i_acc, len(impostor))]},
        "far_by_kind": {k: {"far": round(v[0] / v[1], 4), "n": v[1], "opened": v[0]}
                        for k, v in sorted(kinds.items())},
        "frr_by_style": {k: {"frr": round(1 - v[0] / v[1], 4), "n": v[1]}
                         for k, v in sorted(by_style.items())},
        "swap_test": {"trials": swap_trials, "opened_foreign": swap_opened,
                      "rate": round(swap_opened / float(swap_trials), 4) if swap_trials else None},
        "profiles": profiles,
    }


def dataset_hash(root, labels):
    h = sha256()
    for row in sorted(labels["sessions"], key=lambda r: r["file"]):
        h.update(row["file"].encode())
        with open(os.path.join(root, row["file"]), "rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
    return h.hexdigest()


def print_report(res):
    print("Marrow %s" % res["version"])
    print("  threshold : %d%% of a session's usable features within %.1f pooled within-person sds,"
          % (int(res["freeze"]["fraction_in_band"] * 100), res["freeze"]["k_bands"]))
    print("              then %s must pass" % res["freeze"]["fusion"])
    g, i = res["genuine"], res["impostor"]
    print("  doubts the real user : %d of %d enrolled people sent to a challenge (FRR %.3f, 95%% CI %.3f-%.3f)"
          % (g["people"] - g["accepted"], g["people"], g["frr"], g["frr_ci95"][0], g["frr_ci95"][1]))
    print("  lets a stranger in   : %d of %d applicant people opened (FAR %.4f, 95%% CI %.4f-%.4f)"
          % (i["accepted"], i["people"], i["far"], i["far_ci95"][0], i["far_ci95"][1]))
    for kind, d in res["far_by_kind"].items():
        print("      %-9s opened %d of %d (%.4f)" % (kind, d["opened"], d["n"], d["far"]))
    for style, d in res["frr_by_style"].items():
        print("  %-18s FRR %.3f (n=%d)" % (style, d["frr"], d["n"]))
    s = res["swap_test"]
    print("  swap test            : a profile trained on someone else opened %d of %d owners (%.4f)"
          % (s["opened_foreign"], s["trials"], s["rate"]))


def build_reference_bands(root=None, quiet=False):
    """Regenerate the bundled synthetic cohort and return its per-style bands.

    Used when bands.json does not exist yet (a fresh clone). Deterministic: gen.py
    is seeded, so this always yields the same reference scales.
    """
    root = root or os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
    if not os.path.exists(os.path.join(root, "labels.json")):
        if not quiet:
            print("no %s/labels.json; generating the synthetic reference cohort" % root)
        import subprocess
        subprocess.run([sys.executable,
                        os.path.join(os.path.dirname(os.path.abspath(__file__)), "gen.py"),
                        root], check=True)
    _, recs = load_dataset(root)
    return build_bands(recs)


def cmd_demo(args):
    root = args[0] if args else "data"
    if not os.path.exists(os.path.join(root, "labels.json")):
        # the bundled data is generated, not recorded: regenerate it deterministically
        print("no %s/labels.json; generating the synthetic set with gen.py" % root)
        import subprocess
        subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                     "gen.py"), root], check=True)
    labels, recs = load_dataset(root)
    bands = build_bands(recs)
    res = evaluate(recs, bands)
    res["data_sha256"] = dataset_hash(root, labels)
    res["sessions"] = len(recs)
    res["events_per_session"] = {
        "min": min(r["n_events"] for r in recs),
        "median": int(st.median([r["n_events"] for r in recs])),
        "max": max(r["n_events"] for r in recs)}
    print_report(res)
    with open("results.json", "w", encoding="utf-8") as fh:
        json.dump(res, fh, indent=1, sort_keys=True)
    written = {style: {n: {"within": round(v["within"], 6),
                           "reliability": round(v["reliability"], 4)}
                       for n, v in cols.items()}
               for style, cols in bands.items()}
    if os.path.exists(BANDS_FILE):
        # A calibration the operator added for their own input style is not part of
        # the bundled cohort. Merging keeps it; overwriting would silently delete it
        # and make their recordings unrecognisable again.
        try:
            existing = json.load(open(BANDS_FILE, encoding="utf-8"))
        except (ValueError, OSError):
            existing = {}
        added = sorted(set(existing) - set(written))
        for st_name, cols in existing.items():
            if st_name not in written and cols:
                written[st_name] = cols
        if added:
            print("kept %d calibrated style(s) not in the bundled cohort: %s"
                  % (len(added), ", ".join(added)))
    with open(BANDS_FILE, "w", encoding="utf-8") as fh:
        json.dump(written, fh, indent=1, sort_keys=True)
    print("\nwrote results.json and %s" % BANDS_FILE)
    return 0


def person_of(path, header=None):
    """Which person a calibration recording belongs to.

    Filename wins because a collector usually names files, and one person's
    sessions must group together: `alice__1.jsonl`, `alice__2.jsonl`. Accepts a
    directory-per-person layout too (`alice/1.jsonl`). Falls back to the header's
    session_id. Two sessions that group wrongly would make the spread look tiny.
    """
    base = os.path.basename(path)
    stem = os.path.splitext(base)[0]
    if "__" in stem:
        who = stem.split("__", 1)[0]
        if who:
            return who
    parent = os.path.basename(os.path.dirname(os.path.abspath(path)))
    if parent and parent not in ("", ".", os.path.basename(os.getcwd())):
        # a per-person directory, but only when the file is not alone at the root
        if os.path.isdir(os.path.dirname(os.path.abspath(path))) and parent not in (
                "runtime-tmp", "tmp", "recordings", "data"):
            return parent
    if header and header.get("session_id"):
        return str(header["session_id"])
    return stem


def cmd_calibrate(args):
    """Add a calibration cohort for an input style the reference set does not cover.

    Give recordings from several people of the SAME style (4 or more; 6 measured
    best). Each person should have 2-3 sessions. Their pooled within-person spread
    is what the bands need, and a cohort is the only honest source of it: one
    person's own sessions underestimate the width and reject that same person.
    """
    if len(args) < 1:
        print("usage: marrow.py calibrate BANDS.json REC.jsonl [REC2.jsonl ...]")
        print("       recordings from >= %d different people, same style" % CALIBRATION_MIN_PEOPLE)
        print("       group each person's files by name: alice__1.jsonl, alice__2.jsonl")
        return 2
    out = args[0]
    paths = args[1:]
    if not paths:
        print("no recordings given")
        return 2
    recs = []
    for p in paths:
        header, events = read_recording(p)
        recs.append({"style": header.get("style", "unknown"),
                     "person": person_of(p, header),
                     "split": "enroll", "features": features(events)})
    styles = {r["style"] for r in recs}
    if len(styles) != 1:
        print("all calibration recordings must share one style, got %s" % sorted(styles))
        return 2
    style = styles.pop()
    people = len({r["person"] for r in recs})
    if people < CALIBRATION_MIN_PEOPLE:
        print("error: %d people is not enough to estimate across-person spread (need %d). "
              "One person's own sessions always look consistent, so the width comes out "
              "too narrow and the person's own later sessions are refused."
              % (people, CALIBRATION_MIN_PEOPLE))
        return 2
    bands = json.load(open(out, encoding="utf-8")) if os.path.exists(out) else {}
    new = build_bands(recs)
    cols = new.get(style, {})
    if not cols:
        print("error: no feature could be measured for style %r; check the recordings" % style)
        return 2
    bands[style] = cols
    json.dump(bands, open(out, "w", encoding="utf-8"), indent=1, sort_keys=True)
    print("calibrated style %r from %d people / %d sessions: %d features in %s"
          % (style, people, len(recs), len(cols), out))
    return 0


def cmd_train(args):
    """Train a profile from 2-3 recordings of one person, same input style."""
    if len(args) < 2:
        print("usage: marrow.py train PROFILE.json REC.jsonl [REC2.jsonl REC3.jsonl]")
        return 2
    out = args[0]
    recs = []
    for p in args[1:]:
        header, events = read_recording(p)
        recs.append({"style": header.get("style", "unknown"), "person": "owner",
                     "split": "enroll", "features": features(events)})
    styles = {r["style"] for r in recs}
    if len(styles) != 1:
        print("all recordings for one profile must share a style, got %s" % sorted(styles))
        return 2
    style = {r["style"] for r in recs}.pop() if len({r["style"] for r in recs}) == 1 else None
    if os.path.exists(BANDS_FILE):
        bands = json.load(open(BANDS_FILE, encoding="utf-8"))
        source = BANDS_FILE
    else:
        # A fresh clone has no bands.json yet. Build the reference cohort from the
        # bundled generator instead of leaving the caller with zero feature scales,
        # which silently makes every profile recognise nobody.
        print("note: %s missing; building the reference cohort from the bundled "
              "generator instead of refusing to train" % BANDS_FILE)
        bands = build_reference_bands(quiet=True)
        json.dump(bands, open(BANDS_FILE, "w", encoding="utf-8"), indent=1, sort_keys=True)
        source = BANDS_FILE + " (generated)"
    effective = dict(bands)
    if style not in effective:
        print("error: style %r has no calibration. The reference cohort does not cover "
              "it, so no feature width is known and every session would be refused.\n"
              "       Calibrate it once from a few people who use that input style:\n"
              "         python3 marrow.py calibrate %s MY_RECORDINGS/*.jsonl\n"
              "       (measured on a held-out style: without calibration 0 of 6 owners "
              "recognised, FRR 1.000; with a 6-person calibration FRR 0.214 / FAR 0.152)"
              % (style, BANDS_FILE))
        return 2
    style, center = profile_of(recs, effective)
    json.dump({"version": VERSION, "style": style, "profile": center, "bands": effective,
               "bands_source": source,
               "freeze": {"k_bands": K_BANDS, "fraction_in_band": FRACTION_IN_BAND,
                          "min_features": MIN_FEATURES, "reliability_floor": RELIABILITY_FLOOR,
                          "sessions_needed": SESSIONS_NEEDED, "window": WINDOW},
               "enroll_sessions": len(recs)},
              open(out, "w", encoding="utf-8"), indent=1, sort_keys=True)
    print("wrote %s (style %s, %d sessions, %d features)"
          % (out, style, len(recs), len(center)))
    return 0


def cmd_check(args):
    """Judge one session. Prints the per-session verdict; fusion needs a history."""
    if len(args) < 2:
        print("usage: marrow.py check PROFILE.json REC.jsonl")
        return 2
    blob = json.load(open(args[0], encoding="utf-8"))
    header, events = read_recording(args[1])
    style = header.get("style", blob["style"])
    v = judge(features(events), style, blob["profile"], blob["bands"],
              style_fallback=blob["style"])
    v["style"] = style
    if v.get("session_pass") is not None:
        v["note"] = ("one session alone is not an accept/reject decision: %d of the last %d "
                     "usable sessions must pass" % (SESSIONS_NEEDED, WINDOW))
    print(json.dumps(v, indent=1, sort_keys=True))
    return 0 if v.get("session_pass") else 1


def cmd_features(args):
    header, events = read_recording(args[0])
    raw = features(events)
    print(json.dumps({"header": header, "raw": raw, "model_view": derive(raw)},
                     indent=1, sort_keys=True))
    return 0


def cmd_sweep(args):
    """Score one recording set under the shipped rule and under the
    pre-registered small-count tolerance, side by side, without changing either."""
    root = args[0] if args else "data"
    if not os.path.exists(os.path.join(root, "labels.json")):
        print("no %s/labels.json" % root)
        return 2
    labels, recs = load_dataset(root)
    bands = build_bands(recs)
    out = {"data_root": root, "data_sha256": dataset_hash(root, labels),
           "sessions": len(recs), "rules": {}}
    for tag, tol in (("shipped", False), ("smallcount", True)):
        res = evaluate(recs, bands, smallcount_tolerance=tol)
        out["rules"][tag] = {k: res[k] for k in
                             ("freeze", "genuine", "impostor", "far_by_kind",
                              "frr_by_style", "swap_test")}
    a, b = out["rules"]["shipped"], out["rules"]["smallcount"]
    out["delta"] = {
        "frr": round(b["genuine"]["frr"] - a["genuine"]["frr"], 4),
        "far": round(b["impostor"]["far"] - a["impostor"]["far"], 4),
        "swap_rate": (round((b["swap_test"]["rate"] or 0) - (a["swap_test"]["rate"] or 0), 4)),
        "frr_by_style": {k: round(b["frr_by_style"][k]["frr"] - v["frr"], 4)
                         for k, v in a["frr_by_style"].items()},
    }
    print(json.dumps(out, indent=1, sort_keys=True))
    with open("results_sweep.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=1, sort_keys=True)
    return 0


def main(argv):
    if len(argv) < 2:
        print(__doc__.strip().splitlines()[0])
        print("usage: marrow.py {demo|calibrate|train|check|features|sweep} ...")
        return 2
    cmd, args = argv[1], argv[2:]
    table = {"demo": cmd_demo, "calibrate": cmd_calibrate, "train": cmd_train,
             "check": cmd_check,
             "features": cmd_features, "sweep": cmd_sweep}
    if cmd not in table:
        print("unknown command %r (try demo, calibrate, train, check, features, sweep)" % cmd)
        return 2
    if cmd in ("check", "features") and not args:
        print("usage: marrow.py %s FILE..." % cmd)
        return 2
    return table[cmd](args)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
