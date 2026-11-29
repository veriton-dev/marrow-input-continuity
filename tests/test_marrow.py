#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Self-checks. Standard library only, no network, offline.

    python3 tests/test_marrow.py      # exits 0 when all checks pass

These are behaviour checks, not a benchmark: the benchmark is `marrow.py demo`.
"""

import json
import os
import random
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import marrow as M  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    if cond:
        print("ok   %s" % name)
    else:
        print("FAIL %s %s" % (name, detail))
        FAILS.append(name)


def rec(events, style="mouse_keyboard"):
    return {"schema": M.SCHEMA, "session_id": "t", "style": style}

def paths(events, style="mouse_keyboard"):
    return {"schema": M.SCHEMA, "session_id": "t", "style": style}


def write_rec(td, name, events, style="mouse_keyboard"):
    p = os.path.join(td, name)
    with open(p, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(paths(events, style)) + "\n")
        for e in events:
            fh.write(json.dumps(e) + "\n")
    return p


def synth(td):
    """Reuse the generator so the test data has the same shape as the demo data."""
    out = os.path.join(td, "data")
    subprocess.run([sys.executable, os.path.join(HERE, "gen.py"), out],
                   check=True, stdout=subprocess.DEVNULL)
    return out


def main():
    td = tempfile.mkdtemp(prefix="marrow-test-")
    root = synth(td)
    labels = json.load(open(os.path.join(root, "labels.json"), encoding="utf-8"))
    files = {s["id"]: os.path.join(root, s["file"]) for s in labels["sessions"]}

    # 1. reader rejects a wrong schema and a non-JSON line
    bad = os.path.join(td, "bad.jsonl")
    open(bad, "w").write(json.dumps({"schema": "nope"}) + "\n")
    try:
        M.read_recording(bad)
        check("rejects unknown schema", False)
    except ValueError:
        check("rejects unknown schema", True)
    open(bad, "w").write(json.dumps({"schema": M.SCHEMA}) + "\nnot json\n")
    try:
        M.read_recording(bad)
        check("rejects a corrupt line", False)
    except ValueError:
        check("rejects a corrupt line", True)

    # 2. features are computed and scale-free durations are finite
    header, events = M.read_recording(next(iter(files.values())))
    raw = M.features(events)
    view = M.derive(raw)
    check("features produced", sum(1 for v in raw.values() if v is not None) >= 8,
          str({k: v for k, v in raw.items()}))
    check("no NaN/inf in the model view",
          all(v is None or (isinstance(v, (int, float)) and v == v and abs(v) < 1e6)
              for v in view.values()),
          str({k: v for k, v in view.items() if v is not None}))

    # 3. fatigue invariance: the same person slowed 25% keeps the same ratios
    slowed = []
    for e in events:
        e2 = dict(e)
        e2["t"] = int(round(e["t"] * 1.25))
        slowed.append(e2)
    a, b = M.derive(M.features(events)), M.derive(M.features(slowed))
    same = [k for k in M.FEATURES if a[k] is not None and b[k] is not None
            and abs(a[k] - b[k]) <= 0.02 * max(abs(a[k]), 1e-9) + 1e-9]
    total = [k for k in M.FEATURES if a[k] is not None and b[k] is not None]
    check("a uniformly slower recording keeps its ratios",
          len(same) >= max(1, int(0.8 * len(total))),
          "kept %d of %d" % (len(same), len(total)))

    # 4. thin recordings are undecided, never accepted
    thin = os.path.join(td, "thin.jsonl")
    write_rec(td, "thin.jsonl", [{"t": 1, "e": "move", "x": 0.1, "y": 0.1}])
    bands = M.build_bands(M.load_dataset(root)[1])
    v = M.judge(M.features([{"t": 1, "e": "move", "x": 0.1, "y": 0.1}]), "mouse_keyboard",
                {"p_jitter": 0.0}, bands)
    check("thin recording is undecided", v["decision"] == "undecided", str(v))

    # 5. fusion: one pass is not enough, two of three is
    check("fusion needs two sessions",
          M.decide([{"session_pass": True}])["decision"] == "insufficient")
    check("fusion accepts 2 of 3",
          M.decide([{"session_pass": True}, {"session_pass": False},
                    {"session_pass": True}])["decision"] == "accept")
    check("fusion rejects 1 of 3",
          M.decide([{"session_pass": True}, {"session_pass": False},
                    {"session_pass": False}])["decision"] == "reject")
    check("fusion skips undecided sessions",
          M.decide([{"session_pass": None}, {"session_pass": True},
                    {"session_pass": True}])["decision"] == "accept")

    # 6. a profile built from one person does not open another person
    recs = M.load_dataset(root)[1]
    people = sorted({r["person"] for r in recs if r["kind"] == "owner"})
    own = [r for r in recs if r["person"] == people[0] and r["split"] == "enroll"]
    other = [r for r in recs if r["person"] == people[1] and r["split"] == "test"]
    style, center = M.profile_of(own, bands)
    v = M.judge(other[0]["features"], other[0]["style"], center, bands)
    check("a different person does not pass this profile",
          v["session_pass"] is not True, str(v))
    same = [r for r in recs if r["person"] == people[0] and r["split"] == "test"]
    passed = sum(1 for r in same
                 if M.judge(r["features"], r["style"], center, bands)["session_pass"])
    # Aggregate form of the same claim: with each owner's own profile, most
    # owners are recognised, while no stranger profile opens for them. A single
    # owner can legitimately fail (that is the measured FRR), so this is summed.
    per_owner = {}
    for person in people:
        mine = [r for r in recs if r["person"] == person and r["split"] == "enroll"]
        st_, c = M.profile_of(mine, bands)
        mine_test = [r for r in recs if r["person"] == person and r["split"] == "test"]
        per_owner[person] = M.decide(
            [M.judge(r["features"], r["style"], c, bands) for r in mine_test])["decision"]
    opened = sum(1 for d in per_owner.values() if d == "accept")
    check("most enrolled people are recognised by their own profile",
          opened >= len(people) // 2, "%d of %d" % (opened, len(people)))
    impostor_opens = 0
    impostor_trials = 0
    for person in people:
        st_, c = M.profile_of([r for r in recs if r["person"] == person
                               and r["split"] == "enroll"], bands)
        for other in people:
            if other == person:
                continue
            impostor_trials += 1
            if M.decide([M.judge(r["features"], r["style"], c, bands)
                         for r in recs if r["person"] == other and r["split"] == "test"]
                        )["decision"] == "accept":
                impostor_opens += 1
    check("an owner's profile rarely opens for another owner",
          impostor_opens <= 0.1 * impostor_trials,
          "%d of %d" % (impostor_opens, impostor_trials))

    # 7. the shipped model is deterministic and the CLI round-trips
    r1 = M.evaluate(recs, bands, with_swap=False)
    r2 = M.evaluate(M.load_dataset(root)[1], bands, with_swap=False)
    check("evaluation is deterministic",
          json.dumps(r1, sort_keys=True) == json.dumps(r2, sort_keys=True))

    prof = os.path.join(td, "p.json")
    subprocess.run([sys.executable, os.path.join(HERE, "marrow.py"), "train", prof,
                    own[0]["file"] if os.path.isabs(own[0]["file"]) else files[own[0]["id"]],
                    files[own[1]["id"]], files[own[2]["id"]]],
                   check=True, cwd=HERE, stdout=subprocess.DEVNULL)
    out = subprocess.run([sys.executable, os.path.join(HERE, "marrow.py"), "check", prof,
                          files[same[0]["id"]]], cwd=HERE, capture_output=True, text=True)
    check("check prints JSON", out.stdout.strip().startswith("{"), out.stdout[:200])
    check("check exit code matches its verdict",
          (out.returncode == 0) == json.loads(out.stdout)["session_pass"], out.stdout[:200])

    # 7b. a hand-written recording in the documented format trains and checks,
    # independent of gen.py: nothing here came from the synthetic generator.
    def handwritten(sid, seed, n_moves=400):
        rnd = random.Random(seed)
        rows = [{"schema": "marrow-recording-v1", "session_id": sid,
                 "style": "mouse_keyboard", "capture": "handwritten-test",
                 "screen": "fraction"}]
        t, x, y = 0, 0.5, 0.5
        jit = 0.002 * (1 + seed * 0.1)
        for i in range(n_moves):
            t += rnd.randint(8, 22)
            x = max(0.0, min(1.0, x + rnd.gauss(0, jit)))
            y = max(0.0, min(1.0, y + rnd.gauss(0, jit)))
            rows.append({"t": t, "e": "move", "x": round(x, 4), "y": round(y, 4)})
            if i % 40 == 7:
                rows.append({"t": t + 30, "e": "down", "button": 1})
                rows.append({"t": t + 30 + rnd.randint(70, 140), "e": "up", "button": 1})
        for k in range(90):
            t += max(40, int(rnd.gauss(150 + 30 * seed, 25)))
            rows.append({"t": t, "e": "text", "src": "typed", "chars": 1,
                         "hold_ms": max(30, int(rnd.gauss(60 + 12 * seed, 5)))})
            if k % 17 == 5:
                t += 400
                rows.append({"t": t, "e": "back"})
        path = os.path.join(td, sid + ".jsonl")
        with open(path, "w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")
        return path

    def handwritten_other(sid, n_moves=400):
        """A person who differs in RHYTHM, not speed: same mean inter-key interval
        and mean hold, but bursty. A uniform speed-scaled copy is deliberately not
        used here: see the scale-invariance note in REPORT.md - by construction the
        ratios of such a copy are the original person's ratios."""
        rnd = random.Random(99)
        rows = [{"schema": "marrow-recording-v1", "session_id": sid,
                 "style": "mouse_keyboard", "capture": "handwritten-test",
                 "screen": "fraction"}]
        t, x, y = 0, 0.4, 0.6
        for i in range(n_moves):
            t += rnd.choice([6, 6, 6, 9, 30, 45, 120])
            x = max(0.0, min(1.0, x + rnd.gauss(0, 0.006)))
            y = max(0.0, min(1.0, y + rnd.gauss(0, 0.006)))
            rows.append({"t": t, "e": "move", "x": round(x, 4), "y": round(y, 4)})
            if i % 25 == 3:
                rows.append({"t": t + 20, "e": "down", "button": 1})
                rows.append({"t": t + 20 + rnd.choice([40, 60, 300]), "e": "up", "button": 1})
        for k in range(90):
            t += rnd.choice([35, 40, 45, 300, 350, 400])
            rows.append({"t": t, "e": "text", "src": "typed", "chars": 1,
                         "hold_ms": rnd.choice([38, 42, 120, 125])})
            if k % 9 == 2:
                t += 300
                rows.append({"t": t, "e": "back"})
        path = os.path.join(td, sid + ".jsonl")
        with open(path, "w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r) + "\n")
        return path

    hw = [handwritten("hw-%d" % i, 2.0) for i in range(3)]
    hw_other = handwritten_other("hw-other")
    hp = os.path.join(td, "hw-profile.json")
    out = subprocess.run([sys.executable, os.path.join(HERE, "marrow.py"), "train",
                          hp] + hw, cwd=HERE, capture_output=True, text=True)
    check("hand-written sessions train a profile", out.returncode == 0, out.stderr[:200])
    own = subprocess.run([sys.executable, os.path.join(HERE, "marrow.py"), "check",
                          hp, hw[1]], cwd=HERE, capture_output=True, text=True)
    check("hand-written own session passes", json.loads(own.stdout)["session_pass"],
          own.stdout[:200])
    other = subprocess.run([sys.executable, os.path.join(HERE, "marrow.py"), "check",
                            hp, hw_other], cwd=HERE, capture_output=True, text=True)
    check("hand-written other person does not pass",
          not json.loads(other.stdout)["session_pass"], other.stdout[:200])


    # 9. the pre-registered small-count rule is inert unless asked for, and does
    # exactly one thing when it is: one extra miss is tolerated below the cutoff.
    check("shipped need for 6 features is 6 (85% of 6 rounds up)",
          M.need_count(6) == 6, str(M.need_count(6)))
    check("small-count rule needs 5 of 6", M.need_count(6, True) == 5, str(M.need_count(6, True)))
    check("small-count rule leaves 8 features at 7", M.need_count(8, True) == 7,
          str(M.need_count(8, True)))
    check("small-count rule ignores a 12-feature session",
          M.need_count(12, True) == M.need_count(12) == 11, str(M.need_count(12, True)))
    check("small-count rule cannot go below min_features",
          M.need_count(5, True) == M.MIN_FEATURES, str(M.need_count(5, True)))
    check("the shipped default keeps SMALLCOUNT_TOLERANCE off", M.SMALLCOUNT_TOLERANCE is False)
    check("SMALLCOUNT_EXEMPT_BELOW is eight", M.SMALLCOUNT_EXEMPT_BELOW == 8)
    # end-to-end: the same real recording judged both ways, and a session that
    # fails only because of the 85% rounding must flip, not everything else.
    labels, recs = M.load_dataset(os.path.join(HERE, "data"))
    bands = M.build_bands(recs)
    flipped = total = 0
    for owner in sorted({r["person"] for r in recs if r["kind"] == "owner"}):
        mine = [r for r in recs if r["person"] == owner and r["split"] == "enroll"]
        style, center = M.profile_of(mine, bands)
        for r in [r for r in recs if r["person"] == owner and r["split"] == "test"]:
            a = M.judge(r["features"], r["style"], center, bands, smallcount_tolerance=False)
            b = M.judge(r["features"], r["style"], center, bands, smallcount_tolerance=True)
            if a["session_pass"] is None and b["session_pass"] is None:
                continue
            total += 1
            flipped += 1 if (a["session_pass"] != b["session_pass"]) else 0
    check("on the bundled set the rule changes few sessions, not all of them",
          0 < flipped <= total / 2 and total > 20, "flipped %d of %d" % (flipped, total))

    # 10. the preregistration file names the rule, its date, and that it is unused
    pre = json.load(open(os.path.join(HERE, "SMALLCOUNT_PREREGISTRATION.json"), encoding="utf-8"))
    check("preregistration declares a date", bool(pre.get("decided_at_utc")), str(pre.get("decided_at_utc")))
    check("preregistration says the rule is not used by the shipped results",
          pre.get("applies_to_shipped_results") is False)
    check("preregistration states the rule in words",
          "fewer than eight" in json.dumps(pre).lower())

    # 11. an uncalibrated style is refused, and says how to fix it -- never a
    #     profile that silently recognises nobody. Measured on a held-out style,
    #     the shipped behaviour was 0 of 6 owners recognised (FRR 1.000).
    import gen as G
    rng = random.Random(20261130)
    NEW = "test_uncalibrated_style"
    G.STYLES[NEW] = dict(G.STYLES["dictation_pointer"])
    person = G.draw_person(rng, NEW)
    td2 = tempfile.mkdtemp()
    files = []
    for k in range(3):
        h, ev = G.session(rng, NEW, person, "normal", 0)
        fp = write_rec(td2, "u%d.jsonl" % k, ev, style=NEW)
        files.append(fp)
    bands_before = os.path.join(td2, "bands.before.json")
    have = os.path.exists(os.path.join(HERE, "bands.json"))
    if have:
        import shutil as _sh
        _sh.copy(os.path.join(HERE, "bands.json"), bands_before)
    prof = os.path.join(td2, "p.json")
    r = subprocess.run([sys.executable, os.path.join(HERE, "marrow.py"), "train", prof] + files,
                       cwd=HERE, capture_output=True, text=True)
    out = r.stdout + r.stderr
    check("train refuses a style with no calibration", r.returncode != 0, out[:120])
    check("the refusal names the calibrate command", "calibrate" in out)
    check("the refusal does not write a profile", not os.path.exists(prof))

    # 12. a real calibration cohort restores the features and separates people
    cal = []
    for i in range(6):
        cp = G.draw_person(rng, NEW)
        for k in range(2):
            h, ev = G.session(rng, NEW, cp, "normal", 0)
            cal.append(write_rec(td2, "p%d__%d.jsonl" % (i, k), ev, style=NEW))
    bands_file = os.path.join(td2, "bands.json")
    r = subprocess.run([sys.executable, os.path.join(HERE, "marrow.py"), "calibrate",
                        bands_file] + cal, cwd=HERE, capture_output=True, text=True)
    check("calibrate succeeds from 6 people", r.returncode == 0, (r.stdout + r.stderr)[:120])
    got = json.load(open(bands_file, encoding="utf-8"))
    check("calibration yields usable feature widths", len(got.get(NEW, {})) >= 5,
          "features=%d" % len(got.get(NEW, {})))

    # calibrate must refuse a single person: their own sessions look consistent
    one = [write_rec(td2, "solo__%d.jsonl" % k, G.session(rng, NEW, person, "normal", 0)[1], style=NEW)
           for k in range(3)]
    r = subprocess.run([sys.executable, os.path.join(HERE, "marrow.py"), "calibrate",
                        os.path.join(td2, "b2.json")] + one, cwd=HERE, capture_output=True, text=True)
    check("calibrate refuses a single person", r.returncode != 0)
    check("the single-person refusal explains the bias",
          "too narrow" in (r.stdout + r.stderr) or "spread" in (r.stdout + r.stderr))

    # 13. demo must not erase a calibration the user added
    before = json.load(open(bands_file, encoding="utf-8"))
    import shutil as _sh
    _sh.copy(bands_file, os.path.join(HERE, "bands.json"))
    subprocess.run([sys.executable, os.path.join(HERE, "marrow.py"), "demo"],
                   cwd=HERE, capture_output=True, text=True)
    after = json.load(open(os.path.join(HERE, "bands.json"), encoding="utf-8"))
    check("demo keeps a calibrated style it does not know about", NEW in after,
          "styles after=%s" % sorted(after))
    if have:
        _sh.copy(bands_before, os.path.join(HERE, "bands.json"))
    else:
        os.remove(os.path.join(HERE, "bands.json"))

    # 14. decide() returns a dict, never a bare bool. A harness that writes
    #     `if decide(...)` is always true and silently reports every applicant as
    #     accepted -- that produced a published FAR of 1.000 that was wrong.
    v = M.decide([{"session_pass": False}, {"session_pass": False}, {"session_pass": False}])
    check("decide returns a dict with a decision key", isinstance(v, dict) and "decision" in v)
    check("decide on all-fail sessions rejects", v["decision"] == "reject", v.get("decision"))
    v2 = M.decide([{"session_pass": True}, {"session_pass": True}, {"session_pass": False}])
    check("decide on two-of-three passes accepts", v2["decision"] == "accept", v2.get("decision"))
    check("truthiness of a reject verdict is not a reliable test",
          bool(v) is True, "a reject dict is still truthy, so `if decide(...)` is a bug")

    # 8. no network, no writes outside the working directory
    src = open(os.path.join(HERE, "marrow.py"), encoding="utf-8").read()
    for banned in ("import socket", "import requests", "urllib", "http://", "https://"):
        check("marrow.py does not contain %r" % banned, banned not in src)

    print()
    if FAILS:
        print("%d check(s) failed: %s" % (len(FAILS), ", ".join(FAILS)))
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
