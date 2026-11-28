#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Generate the synthetic recordings Marrow's demo trains and tests on.

Every number here is invented. Three input styles are covered:

  mouse_keyboard    standard mouse, physical keyboard
  dictation_pointer slow pointer (head/gaze/switch-like), text inserted by
                    dictation with typed corrections
  touch_onscreen    tapping a touch screen, text typed on an on-screen keyboard

Per style we draw several owners, strangers, and mimics. A mimic copies the
owner's gross habits (average speeds, dwell, how much is dictated) but keeps
its own micro-rhythm (jitter, pause pattern, key-interval autocorrelation),
which is exactly the split the report measures.

Run: python3 gen.py [OUTDIR] [SEED] -> writes OUTDIR/*.jsonl, labels.json, seed.json
"""

import json
import math
import os
import random
import sys

SCHEMA = "marrow-recording-v1"

STYLES = {
    # dwell_ms, move interval ms, pointer speed (screen fractions/s)
    "mouse_keyboard":   dict(dwell=85,  move_ms=16, speed=0.55),
    "dictation_pointer": dict(dwell=180, move_ms=90, speed=0.045),
    "touch_onscreen":   dict(dwell=120, move_ms=33, speed=0.18),
}

WORDS = ("the quick brown fox jumps over a lazy dog while two agents wait for "
         "the next receipt and one of them writes down the number").split()


def draw_person(rng, style):
    """A person's parameters. `fine` cannot be copied by watching."""
    base = STYLES[style]
    if style == "mouse_keyboard":
        gross = dict(speed_med=base["speed"] * rng.uniform(0.6, 1.6),
                     dwell=base["dwell"] * rng.uniform(0.7, 1.4),
                     hold_ms=rng.uniform(55, 110),
                     iki_med=rng.uniform(95, 210),
                     insert_share=0.0,
                     corr_rate=rng.uniform(0.01, 0.05))
        fine = dict(jitter=rng.uniform(0.05, 0.35),
                    pause_frac=rng.uniform(0.05, 0.30),
                    dirchange=rng.uniform(0.10, 0.35),
                    path_eff=rng.uniform(0.55, 0.92),
                    iki_iqr=rng.uniform(30, 120),
                    iki_ac1=rng.uniform(0.0, 0.35),
                    burst_rate=rng.uniform(0.02, 0.15),
                    hold_mad=rng.uniform(8, 30))
    elif style == "dictation_pointer":
        gross = dict(speed_med=base["speed"] * rng.uniform(0.5, 1.8),
                     dwell=base["dwell"] * rng.uniform(0.75, 1.35),
                     hold_ms=rng.uniform(80, 160),          # on-screen key taps
                     iki_med=rng.uniform(300, 900),         # slow tapping
                     insert_share=rng.uniform(0.55, 0.92),
                     corr_rate=rng.uniform(0.02, 0.12))
        fine = dict(jitter=rng.uniform(0.10, 0.55),
                    pause_frac=rng.uniform(0.30, 0.75),
                    dirchange=rng.uniform(0.03, 0.18),
                    path_eff=rng.uniform(0.30, 0.75),
                    iki_iqr=rng.uniform(60, 260),
                    iki_ac1=rng.uniform(0.05, 0.45),
                    burst_rate=rng.uniform(0.05, 0.30),
                    hold_mad=rng.uniform(12, 45))
    else:  # touch_onscreen
        gross = dict(speed_med=base["speed"] * rng.uniform(0.6, 1.5),
                     dwell=base["dwell"] * rng.uniform(0.7, 1.3),
                     hold_ms=rng.uniform(60, 130),
                     iki_med=rng.uniform(140, 330),
                     insert_share=0.0,
                     corr_rate=rng.uniform(0.02, 0.08))
        fine = dict(jitter=rng.uniform(0.08, 0.40),
                    pause_frac=rng.uniform(0.10, 0.45),
                    dirchange=rng.uniform(0.05, 0.25),
                    path_eff=rng.uniform(0.40, 0.85),
                    iki_iqr=rng.uniform(40, 150),
                    iki_ac1=rng.uniform(0.0, 0.30),
                    burst_rate=rng.uniform(0.03, 0.20),
                    hold_mad=rng.uniform(10, 35))
    return {"gross": gross, "fine": fine}


def mimic_of(rng, owner, pop_fine):
    """Copy the owner's gross habits, keep an unrelated micro-rhythm."""
    g = dict(owner["gross"])
    for k in ("speed_med", "dwell", "hold_ms", "iki_med", "insert_share", "corr_rate"):
        sd = abs(g[k]) * 0.06
        g[k] = max(0.0, g[k] + rng.gauss(0, sd))
    return {"gross": g, "fine": dict(pop_fine)}


def session(rng, style, p, condition="normal", day=0):
    """Render one recording. Fatigue shifts timing without changing habits."""
    fatigue = {"normal": 1.0, "tired": 1.22, "late": 1.12}.get(condition, 1.0)
    g, f = p["gross"], p["fine"]
    t = 0
    ev = []
    n_moves = rng.randint(350, 650)
    x, y = rng.random(), rng.random()
    target = (rng.random(), rng.random())
    speed = g["speed_med"] / fatigue
    for i in range(n_moves):
        dt = max(4, int(rng.gauss(STYLES[style]["move_ms"], 6)))
        t += dt
        # pull toward target with noise; sometimes re-aim (that is the jitter)
        x += (target[0] - x) * min(1.0, speed * dt / 1000.0 * 6) + rng.gauss(0, f["jitter"] * 0.01)
        y += (target[1] - y) * min(1.0, speed * dt / 1000.0 * 6) + rng.gauss(0, f["jitter"] * 0.01)
        x = min(1.0, max(0.0, x))
        y = min(1.0, max(0.0, y))
        ev.append({"t": t, "e": "move", "x": round(x, 5), "y": round(y, 5)})
        if rng.random() < f["pause_frac"] * 0.08:
            t += int(rng.expovariate(1 / 400.0))            # a hesitation
        if i and i % rng.randint(30, 60) == 0:
            # a click; dwell is the person's own, stretched by fatigue
            ev.append({"t": t + rng.randint(20, 60), "e": "down", "button": 1})
            dwell = max(8, int(rng.gauss(g["dwell"] * fatigue, g["dwell"] * 0.18)))
            t += dwell
            ev.append({"t": t, "e": "up", "button": 1})
            target = (rng.random(), rng.random())
            if rng.random() < f["dirchange"]:
                target = (rng.random(), rng.random())

    # text: typed / on-screen / inserted, in the person's own mix
    n_chars = rng.randint(350, 700)
    produced = 0
    src = "typed" if style == "mouse_keyboard" else ("inserted" if style == "dictation_pointer" else "onscreen")
    while produced < n_chars:
        role = rng.random()
        if src == "inserted" and role < g["insert_share"]:
            n = rng.randint(8, 42)                          # a dictated clause
            t += int(rng.gauss(700, 300) * fatigue)
            t = max(t, 0)
            ev.append({"t": t, "e": "text", "src": "inserted", "chars": n})
            produced += n
        else:
            n = 1
            iki = max(20, rng.gauss(g["iki_med"] * fatigue, f["iki_iqr"] * 0.5))
            if rng.random() < f["burst_rate"]:
                iki *= 0.45                                  # burst of fast keys
            iki *= 1.0 + f["iki_ac1"] * (1 if produced % 2 else -1) * 0.4
            t += int(iki)
            hold = max(8, int(rng.gauss(g["hold_ms"] * fatigue, f["hold_mad"] * 0.6)))
            ev.append({"t": t, "e": "text", "src": src, "chars": n, "hold_ms": hold})
            t += hold
            produced += n
            if rng.random() < g["corr_rate"]:
                t += int(rng.gauss(400, 150) * fatigue)
                ev.append({"t": max(t, 0), "e": "back"})
                produced = max(0, produced - 1)
    ev.sort(key=lambda e: e["t"])
    header = {"schema": SCHEMA, "session_id": "", "style": style, "capture": "synthetic",
              "screen": "fraction", "tz": "UTC", "condition": condition, "day": day,
              "note": "fake data; no real user was recorded"}
    return header, ev


def main(argv):
    out = argv[1] if len(argv) > 1 else "data"
    seed = int(argv[2]) if len(argv) > 2 else 20261129
    os.makedirs(out, exist_ok=True)
    rng = random.Random(seed)
    labels = {"schema": SCHEMA + "-labels", "seed": seed,
              "styles": sorted(STYLES), "sessions": []}
    people = {}
    idx = 0
    for style in sorted(STYLES):
        owners = ["owner-%s-%d" % (style.split("_")[0], i) for i in range(1, 7)]
        strangers = ["stranger-%s-%d" % (style.split("_")[0], i) for i in range(1, 6)]
        peoples = {}
        for name in owners + strangers:
            peoples[name] = draw_person(rng, style)
        # population micro-rhythm, for mimics (a stranger's fine features)
        pop_fine = draw_person(rng, style)["fine"]
        for name in owners:
            for k in range(1, 4):
                h, ev = session(rng, style, peoples[name], "normal", 0)
                idx += 1
                h["session_id"] = "S%04d" % idx
                path = "s%04d.jsonl" % idx
                with open(os.path.join(out, path), "w", encoding="utf-8") as fh:
                    fh.write(json.dumps(h, sort_keys=True) + "\n")
                    for e in ev:
                        fh.write(json.dumps(e, sort_keys=True) + "\n")
                labels["sessions"].append(dict(id=h["session_id"], file=path, person=name,
                                               kind="owner", style=style, split="enroll",
                                               condition="normal", day=0))
            for cond, day in (("normal", 3), ("tired", 5), ("late", 9)):
                h, ev = session(rng, style, peoples[name], cond, day)
                idx += 1
                h["session_id"] = "S%04d" % idx
                path = "s%04d.jsonl" % idx
                with open(os.path.join(out, path), "w", encoding="utf-8") as fh:
                    fh.write(json.dumps(h, sort_keys=True) + "\n")
                    for e in ev:
                        fh.write(json.dumps(e, sort_keys=True) + "\n")
                labels["sessions"].append(dict(id=h["session_id"], file=path, person=name,
                                               kind="owner", style=style, split="test",
                                               condition=cond, day=day))
        for name in strangers:
            for k in range(2):
                h, ev = session(rng, style, peoples[name], "normal", 4)
                idx += 1
                h["session_id"] = "S%04d" % idx
                path = "s%04d.jsonl" % idx
                with open(os.path.join(out, path), "w", encoding="utf-8") as fh:
                    fh.write(json.dumps(h, sort_keys=True) + "\n")
                    for e in ev:
                        fh.write(json.dumps(e, sort_keys=True) + "\n")
                labels["sessions"].append(dict(id=h["session_id"], file=path, person=name,
                                               kind="stranger", style=style, split="test",
                                               condition="normal", day=4))
        # mimics: two per style, each copying one owner of that style
        for j, target in enumerate(owners[:2]):
            mimic = "mimic-%s-%d" % (style.split("_")[0], j + 1)
            p = mimic_of(rng, peoples[target], pop_fine)
            for k in range(2):
                h, ev = session(rng, style, p, "normal", 6)
                idx += 1
                h["session_id"] = "S%04d" % idx
                path = "s%04d.jsonl" % idx
                with open(os.path.join(out, path), "w", encoding="utf-8") as fh:
                    fh.write(json.dumps(h, sort_keys=True) + "\n")
                    for e in ev:
                        fh.write(json.dumps(e, sort_keys=True) + "\n")
                labels["sessions"].append(dict(id=h["session_id"], file=path, person=mimic,
                                               kind="mimic", copies=target, style=style,
                                               split="test", condition="normal", day=6))
    with open(os.path.join(out, "labels.json"), "w", encoding="utf-8") as fh:
        json.dump(labels, fh, indent=1, sort_keys=True)
    with open(os.path.join(out, "seed.json"), "w", encoding="utf-8") as fh:
        json.dump({"seed": seed, "generator": "gen.py " + "1.0.0",
                   "sessions": len(labels["sessions"])}, fh, indent=1)
    print("wrote %d sessions to %s" % (len(labels["sessions"]), out))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
