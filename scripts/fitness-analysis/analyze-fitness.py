"""Offline fitness analysis. No network access."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
from datetime import date
import numpy as np

REFERENCES = [135, 140, 145, 150, 155, 160]

def load(path):
    return json.loads(path.read_text())

def segments(streams, warmup=600, duration=60, min_speed=1.8, diagnostics=None):
    counts = diagnostics if diagnostics is not None else Counter()
    keys = ['time', 'distance', 'heartrate', 'grade_smooth', 'moving']
    if any(k not in streams for k in keys):
        return [], 'missing required streams'
    arrays = [np.asarray(streams[k]['data'], dtype=float) for k in keys]
    if len({len(a) for a in arrays}) != 1 or len(arrays[0]) < 2:
        return [], 'invalid stream lengths'
    t, d, hr, grade, moving = arrays
    if not np.all(np.isfinite(t)) or np.any(np.diff(t) <= 0):
        return [], 'invalid timestamps'
    cadence = np.asarray(streams.get('cadence', {}).get('data', []), dtype=float)
    velocity = np.asarray(streams.get('velocity_smooth', {}).get('data', []), dtype=float)
    # Ten-second distance checks tolerate repeated GPS samples but detect sustained stops.
    left = np.searchsorted(t, t - 10)
    span = t - t[left]
    rolling_speed = np.divide(d - d[left], span, out=np.zeros_like(t), where=span > 0)
    stopped = (span >= 8) & (rolling_speed < .5)
    if len(velocity) == len(t):
        stopped &= (velocity < .8) | ~np.isfinite(velocity)
    gaps = np.r_[False, np.diff(t) > 5]
    events = t[stopped | gaps]
    rows = []
    for start in np.arange(t[0] + warmup, t[-1] - duration + 1, duration):
        i, j = np.searchsorted(t, [start, start + duration])
        if j >= len(t) or j <= i:
            continue
        sl = slice(i, j + 1)
        dt = np.diff(t[sl])
        dd = np.diff(d[sl])
        counts['candidate'] += 1
        if (t[j] - t[i] < duration * .9 or np.max(dt) > 5
                or np.any(dd < 0) or not np.all(np.isfinite(dd))
                or not np.all(np.isfinite(hr[sl])) or not np.all(np.isfinite(grade[sl]))):
            counts['invalid_samples_or_gap'] += 1
            continue
        if np.any((events >= t[i] - 60) & (events <= t[j])):
            counts['stop_or_post_pause'] += 1
            continue
        if not np.all(moving[sl] == 1):
            counts['moving_flag_disagreement'] += 1
        speed = (d[j] - d[i]) / (t[j] - t[i])
        h = float(np.average(hr[i:j], weights=dt))
        g = float(np.average(grade[i:j], weights=dt)) / 100
        if not min_speed <= speed <= 6 or not 100 <= h <= 200 or abs(g) > .15:
            counts['speed_hr_or_grade'] += 1
            continue
        if np.any((hr[sl] < 80) | (hr[sl] > 220)) or np.ptp(hr[sl]) > 20:
            counts['hr_anomaly'] += 1
            continue
        counts['accepted'] += 1
        # Minetti running energy cost approximation; flat equivalent speed.
        cost = 155.4*g**5 - 30.4*g**4 - 43.3*g**3 + 46.3*g**2 + 19.5*g + 3.6
        cad = float(np.median(cadence[sl])) if len(cadence) == len(t) else None
        rows.append(dict(start_seconds=float(start), hr=h, speed=float(speed),
                         grade=g, adjusted_speed=float(speed * cost / 3.6), cadence=cad if cad is not None and np.isfinite(cad) else None))
    return rows, None

def reference_estimates(rows, tolerance=3, minimum=3):
    result = {}
    for ref in REFERENCES:
        matched = [r['adjusted_speed'] for r in rows if abs(r['hr'] - ref) <= tolerance]
        if len(matched) >= minimum:
            result[str(ref)] = dict(speed=float(np.median(matched)), segments=len(matched))
    return result

def models(points):
    # One observation per calendar day; same-day activities are aggregated upstream.
    n = len(points)
    if n < 8:
        return {'status': 'insufficient independent days', 'n': n}
    x = np.array([(date.fromisoformat(p[0]) - date.fromisoformat(points[0][0])).days for p in points], float)
    y = np.array([p[1] for p in points], float)
    def fit(name, design, k, **extra):
        beta = np.linalg.lstsq(design, y, rcond=None)[0]
        rss = float(np.sum((y - design @ beta)**2))
        bic = n * np.log(max(rss/n, 1e-12)) + k*np.log(n)
        return dict(model=name, bic=float(bic), coefficients=beta.tolist(), **extra)
    constant = fit('constant', np.ones((n, 1)), 1)
    gradual = fit('gradual', np.column_stack([np.ones(n), x]), 2)
    steps = [fit('step', np.column_stack([np.ones(n), x >= x[i]]), 3,
                 between=[points[i-1][0], points[i][0]])
             for i in range(3, n-2)]
    step = min(steps, key=lambda m: m['bic'])
    ranked = sorted([constant, gradual, step], key=lambda m: m['bic'])
    return dict(status='exploratory', n=n, models=ranked,
                delta_bic=float(ranked[1]['bic']-ranked[0]['bic']),
                caveat='Model ranking is descriptive, not a significance test or proof of physiological change.')

def analyze(root, start, end, warmup=600, duration=60, min_speed=1.8):
    data = root / 'data'
    manifest = load(data / 'ranges' / f'{start}_{end}.json')
    summaries = [load(data / 'summaries' / f'{i}.json') for i in manifest['activityIds']]
    activities = []
    diagnostics = Counter()
    for ident in manifest['runIds']:
        detail = load(data / 'details' / f'{ident}.json')
        streams = load(data / 'streams' / f'{ident}.json')
        counts = Counter()
        rows, reason = segments(streams, warmup, duration, min_speed, counts)
        diagnostics.update(counts)
        estimates = reference_estimates(rows)
        day = detail['start_date_local'][:10]
        flags = []
        if reason: flags.append(reason)
        if not estimates: flags.append('insufficient comparable segments')
        if (detail.get('average_heartrate') or 999) < 130:
            flags.append('low average HR; inspect activity type or sensor')
        # Flag possible optical cadence lock, not a definitive sensor diagnosis.
        paired = [r for r in rows if r['cadence'] is not None and np.isfinite(r['cadence'])]
        if paired and sum(abs(r['hr'] - 2*r['cadence']) <= 5 for r in paired)/len(paired) >= .5:
            flags.append('possible cadence lock')
        load_minutes = {}
        for window in (7, 14, 28):
            load_minutes[str(window)] = sum(a.get('moving_time', 0)/60 for a in summaries
                if 0 < (date.fromisoformat(day)-date.fromisoformat(a['start_date_local'][:10])).days <= window)
        activities.append(dict(id=ident, date=day, name=detail.get('name', ''),
            miles=detail.get('distance', 0)/1609.344, average_hr=detail.get('average_heartrate'),
            segments=len(rows), diagnostics=dict(counts), references=estimates, flags=flags, prior_activity_minutes=load_minutes))
    activities.sort(key=lambda a: (a['date'], a['id']))
    trends = {}
    for ref in REFERENCES:
        grouped = {}
        for a in activities:
            if str(ref) in a['references'] and not any('cadence lock' in f or 'low average HR' in f for f in a['flags']):
                grouped.setdefault(a['date'], []).append(a['references'][str(ref)]['speed'])
        points = [(d, float(np.median(v))) for d,v in sorted(grouped.items())]
        trends[str(ref)] = dict(points=points, **models(points))
    return dict(from_date=start, through=end, settings=dict(warmup_seconds=warmup,
        segment_seconds=duration, min_speed=min_speed, hr_tolerance=3, min_segments=3),
        activities=activities, trends=trends, diagnostics=dict(diagnostics))

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--from', dest='start', required=True, type=date.fromisoformat)
    parser.add_argument('--through', required=True, type=date.fromisoformat)
    parser.add_argument('--warmup', type=int, default=600)
    parser.add_argument('--segment', type=int, default=60)
    parser.add_argument('--min-speed', type=float, default=1.8)
    args = parser.parse_args()
    if args.warmup < 0 or args.segment < 30 or not 0 < args.min_speed < 6 or args.start > args.through:
        parser.error('invalid analysis settings')
    os.umask(0o077)
    root = Path.home() / 'strava-fitness-analysis'
    result = analyze(root, str(args.start), str(args.through), args.warmup, args.segment, args.min_speed)
    out = root / 'reports'
    out.mkdir(mode=0o700, exist_ok=True)
    if out.is_symlink() or out.stat().st_uid != os.getuid() or out.stat().st_mode & 0o077:
        raise RuntimeError('Reports directory must be private')
    target = out / f'fitness_{args.start}_{args.through}.json'
    temp = target.with_suffix('.tmp')
    with temp.open('x') as f:
        json.dump(result, f, indent=2, allow_nan=False)
    temp.replace(target)
    print('Activities:', len(result['activities']))
    print('Segment diagnostics:', result['diagnostics'])
    for ref, trend in result['trends'].items():
        print(ref, 'bpm:', trend['n'], 'independent days;', trend['status'])
        if 'models' in trend:
            print('  Best:', trend['models'][0]['model'], 'delta BIC:', round(trend['delta_bic'], 2))
    print('Report:', target)

if __name__ == '__main__':
    main()
