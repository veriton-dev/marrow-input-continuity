"""Fatigue-robust scoring: every duration feature is divided by that session's own
pace (median inter-key interval, median move interval), so a globally slower day
moves all of them together instead of one at a time."""
import json, math, statistics as st, collections
import marrow as M
lr = M._logpos

FEAT = ('p_jitter','p_pause_frac','p_dirchange','p_path_eff','p_speed_cv','p_preclick_moves',
        't_hold_cv','t_iki_cv','t_iki_ac1','t_burst_rate','t_rhythm_entropy','t_inserted_share','t_corr_rate')

def derive(f):
    out = {}
    for n in FEAT:
        out[n] = f.get(n)
    for name, num, den in (('t_hold_cv','t_hold_mad','t_hold_med'),
                           ('t_iki_cv','t_iki_iqr','t_typed_iki_med'),
                           ('p_speed_cv','p_speed_iqr','p_speed_med')):
        a, b = f.get(num), f.get(den)
        out[name] = (a / b) if (a is not None and b) else None
    # fatigue-invariant: hold time relative to the same session's key rhythm
    hm, im = f.get('t_hold_med'), f.get('t_typed_iki_med')
    out['t_hold_over_iki'] = (hm / im) if (hm and im) else None
    # fatigue-invariant: dwell relative to move cadence
    dw, sp = f.get('p_click_dwell'), f.get('p_speed_med')
    out['t_dwell_times_speed'] = (dw * sp) if (dw and sp) else None
    return out

FEAT2 = FEAT + ('t_hold_over_iki', 't_dwell_times_speed')

def fit(recs, feat_fn=None):
    feat_fn = feat_fn or derive
    enroll = [r for r in recs if r['split'] == 'enroll']
    band = {}
    for style in {r['style'] for r in enroll}:
        rows = [r for r in enroll if r['style'] == style]
        cols = {}
        for name in FEAT2:
            by = collections.defaultdict(list)
            for r in rows:
                v = feat_fn(r['features']).get(name)
                if v is not None:
                    by[r['person']].append(lr(v))
            if len(by) < 4:
                continue
            w = st.median([st.pstdev(v) for v in by.values() if len(v) > 1] or [1e-9])
            b = st.pstdev([st.mean(v) for v in by.values()])
            cols[name] = (max(w, 1e-3), b / max(w, 1e-3))
        band[style] = cols
    return band

def center_of(rows, band, feat_fn=derive):
    style = rows[0]['style']
    acc = collections.defaultdict(list)
    for r in rows:
        f = feat_fn(r['features'])
        for n in band[style]:
            v = f.get(n)
            if v is not None:
                acc[n].append(lr(v))
    return style, {n: st.median(v) for n, v in acc.items() if len(v) >= 2}

def verdict(feat, style, c, band, k=2.5, frac=0.85, relmin=1.0):
    inside = tot = 0
    for n, cc in c.items():
        w, rel = band[style].get(n, (None, None))
        if w is None or rel < relmin:
            continue
        v = feat.get(n)
        if v is None:
            continue
        tot += 1
        if abs(lr(v) - cc) <= k * w:
            inside += 1
    if tot < 5:
        return None
    need = int(math.ceil(tot * frac))
    return {"accept": inside >= need, "in_band": inside, "features": tot, "need": need}
