"""Offline fitness analysis. No network access."""
import argparse
from collections import Counter
import json
import os
import re
from pathlib import Path
from datetime import date, timedelta
import numpy as np

REFERENCES = list(range(125, 191, 5))

def load(path):
    return json.loads(path.read_text())

def normalize_id(value):
    if type(value) is int:
        value = str(value)
    if not isinstance(value, str) or not re.fullmatch(r'[1-9][0-9]{0,18}', value) or int(value) > 9223372036854775807:
        raise ValueError('Invalid Strava identifier')
    return value

def activity_id(activity):
    return normalize_id(activity.get('id_str') if activity.get('id_str') is not None else activity['id'])

def segments(streams, warmup=600, duration=60, min_speed=1.8, diagnostics=None, walking=False):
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
        if not min_speed <= speed <= 6 or not (70 if walking else 100) <= h <= 200 or abs(g) > .15:
            counts['speed_hr_or_grade'] += 1
            continue
        if np.any((hr[sl] < (60 if walking else 80)) | (hr[sl] > 220)) or np.ptp(hr[sl]) > 20:
            counts['hr_anomaly'] += 1
            continue
        counts['accepted'] += 1
        # Minetti running energy cost approximation; flat equivalent speed.
        cost = 155.4*g**5 - 30.4*g**4 - 43.3*g**3 + 46.3*g**2 + 19.5*g + 3.6
        if walking:
            # Minetti walking cost polynomial, normalized to level walking.
            cost = (280.5*g**5 - 58.7*g**4 - 76.8*g**3 + 51.9*g**2 + 19.6*g + 2.5) * 3.6/2.5
        cad = float(np.median(cadence[sl])) if len(cadence) == len(t) else None
        rows.append(dict(start_seconds=float(start), hr=h, speed=float(speed),
                         grade=g, adjusted_speed=float(speed * cost / 3.6), cadence=cad if cad is not None and np.isfinite(cad) else None))
    return rows, None

def reference_estimates(rows, tolerance=3, minimum=3, references=REFERENCES):
    result = {}
    for ref in references:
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

def combined_models(rows):
    # Restrict to HR support shared by early and late halves, and weight each day equally.
    days = sorted({r[0] for r in rows})
    if len(days) < 8:
        return dict(status='insufficient days', n=len(days))
    middle = days[len(days)//2]
    early = [r[1] for r in rows if r[0] < middle]
    late = [r[1] for r in rows if r[0] >= middle]
    lo = max(np.percentile(early, 10), np.percentile(late, 10))
    hi = min(np.percentile(early, 90), np.percentile(late, 90))
    if hi-lo < 5:
        return dict(status='insufficient overlapping HR support', n=len(days))
    rows = [r for r in rows if lo <= r[1] <= hi]
    days = sorted({r[0] for r in rows})
    n = len(days)
    if n < 8:
        return dict(status='insufficient overlapping days', n=n)
    ref = float((lo+hi)/2)
    x = np.array([(date.fromisoformat(r[0])-date.fromisoformat(days[0])).days for r in rows], float)
    h = np.array([r[1]-ref for r in rows])
    y = np.log([r[2] for r in rows])
    counts = Counter(r[0] for r in rows)
    w = np.sqrt([1/counts[r[0]] for r in rows])
    base = np.column_stack([np.ones(len(rows)), h])
    def fit(name, design, k, span=0, **extra):
        beta = np.linalg.lstsq(design*w[:,None], y*w, rcond=None)[0]
        rss = float(np.sum(((y-design@beta)*w)**2))
        return dict(model=name, score=float(n*np.log(max(rss/n,1e-12))+k*np.log(n)),
                    speed_change_pct=float(100*np.expm1(beta[-1]*span)) if span else 0., **extra)
    fits = [fit('constant', base, 2), fit('gradual', np.column_stack([base,x]),3,float(x.max()))]
    steps = []
    for i in range(3,n-2):
        cut = (date.fromisoformat(days[i])-date.fromisoformat(days[0])).days
        steps.append(fit('step', np.column_stack([base,x>=cut]),4,1,between=days[i-1:i+1]))
    fits.append(min(steps,key=lambda m:m['score']))
    return dict(status='exploratory', n=n, segments=len(rows), hr_support=[float(lo),float(hi)],
                reference_hr=ref, models=sorted(fits,key=lambda m:m['score']),
                caveat='Day-weighted descriptive score, not calibrated BIC or significance; unclassified terrain only.')

def activity_kind(a):
    name = a.get('name', '').lower()
    walk = bool(re.search(r'\bwalk(?:s|ing)?\b', name))
    run = bool(re.search(r'\brun(?:s|ning)?\b', name))
    if walk and run:
        return 'mixed'
    if re.search(r'\bhik(?:e|es|ing)\b', name):
        return 'hike'
    if walk:
        return 'walk'
    if re.search(r'\bstairs?\b', name):
        return 'stairs'
    if run or re.search(r'\b(easy|recovery|tempo|intervals?|marathon|jog|race|long)\b', name):
        return 'run'
    return 'unknown'

def training_volume(summaries, day, history_start):
    result = {}
    for window in (3, 7, 14, 28, 42, 56):
        first = day - timedelta(days=window)
        totals = {kind+'_'+unit: 0. for kind in ('run','walk','hike','mixed','stairs','unknown') for unit in ('miles','minutes')}
        for a in summaries:
            d = date.fromisoformat(a['start_date_local'][:10])
            if not first <= d < day:
                continue
            kind = activity_kind(a)
            totals[kind+'_miles'] += (a.get('distance') or 0)/1609.344
            totals[kind+'_minutes'] += (a.get('moving_time') or 0)/60
        result[str(window)] = dict(complete=first >= history_start, **totals)
    return result

def fixed_change(rows, cutoff):
    # Compare common HR support on both sides; equal total weight per day.
    before = [r for r in rows if r[0] < cutoff]
    after = [r for r in rows if r[0] > cutoff]
    if min(len({r[0] for r in before}), len({r[0] for r in after})) < 4:
        return dict(status='insufficient days on either side')
    lo = max(np.percentile([r[1] for r in group],10) for group in (before,after))
    hi = min(np.percentile([r[1] for r in group],90) for group in (before,after))
    rows = [r for r in before+after if lo <= r[1] <= hi]
    days = sorted({r[0] for r in rows})
    pre = [d for d in days if d < cutoff]
    post = [d for d in days if d > cutoff]
    if hi-lo < 5 or min(len(pre),len(post)) < 4:
        return dict(status='insufficient common HR support')
    x = np.array([(date.fromisoformat(r[0])-date.fromisoformat(cutoff)).days for r in rows],float)
    h = np.array([r[1]-(lo+hi)/2 for r in rows])
    y = np.log([r[2] for r in rows])
    counts = Counter(r[0] for r in rows)
    w = np.sqrt([1/counts[r[0]] for r in rows])
    base = np.column_stack([np.ones(len(rows)),h])
    designs = [('constant',base),('continuous_trend',np.column_stack([base,x])),
               ('trend_plus_step',np.column_stack([base,x,x>0])),
               ('separate_trends',np.column_stack([base,x,x>0,np.maximum(x,0)]))]
    fits = []
    for name, design in designs:
        if np.linalg.matrix_rank(design*w[:,None]) < design.shape[1]:
            continue
        beta = np.linalg.lstsq(design*w[:,None],y*w,rcond=None)[0]
        rss = float(np.sum(((y-design@beta)*w)**2))
        slope = beta[2] if len(beta)>2 else 0.
        step = beta[3] if len(beta)>3 else 0.
        post_slope = slope+(beta[4] if len(beta)>4 else 0.)
        fits.append(dict(model=name,score=float(len(days)*np.log(max(rss/len(days),1e-12))+len(beta)*np.log(len(days))),
                         pre_change_pct=float(100*np.expm1(-x.min()*slope)),
                         step_pct=float(100*np.expm1(step)),
                         post_change_pct=float(100*np.expm1(x.max()*post_slope))))
    return dict(status='exploratory', cutoff=cutoff, pre_days=len(pre), post_days=len(post),
                last_pre=pre[-1], first_post=post[0], hr_support=[float(lo),float(hi)],
                models=sorted(fits,key=lambda m:m['score']),
                caveat='Step is extrapolated across any observation gap; descriptive, not causal or significant.')

def analyze(root, start, end, warmup=600, duration=60, min_speed=1.8, references=REFERENCES, cutoff=None, cached_only=False):
    data = root / 'data'
    if cached_only:
        cached = [load(p) for p in (data / 'summaries').glob('*.json')]
        cached = [dict(a, id=activity_id(a)) for a in cached]
        history = min(a['start_date_local'][:10] for a in cached)
        candidates = [a for a in cached if start <= a['start_date_local'][:10] <= end and (a.get('sport_type') or a.get('type')) in ('Run','TrailRun','VirtualRun')]
        ids = [a['id'] for a in candidates if all((data / folder / f"{a['id']}.json").is_file() for folder in ('details','streams'))]
        manifest = dict(activityIds=[a['id'] for a in cached], runIds=ids, summaryFrom=history)
        coverage = dict(mode='cached_only', expected=len(candidates), available=len(ids), missing_ids=sorted(set(a['id'] for a in candidates)-set(ids), key=int), history_verified=False)
    else:
        manifest = load(data / 'ranges' / f'{start}_{end}.json')
        coverage = dict(mode='manifest', expected=len(manifest['runIds']), available=len(manifest['runIds']))
    for key in ('activityIds', 'runIds'):
        manifest[key] = list(dict.fromkeys(normalize_id(i) for i in manifest[key]))
    summaries = [load(data / 'summaries' / f'{i}.json') for i in manifest['activityIds']]
    history_start = date.fromisoformat(manifest['summaryFrom'])
    activities = []
    diagnostics = Counter()
    regression_rows = []
    pedestrian_rows = {'walk': [], 'hike': []}
    pedestrian_activities = []
    for ident in manifest['runIds']:
        detail = load(data / 'details' / f'{ident}.json')
        streams = load(data / 'streams' / f'{ident}.json')
        counts = Counter()
        kind = activity_kind(detail)
        rows, reason = segments(streams, warmup, duration, min_speed, counts) if kind == 'run' else ([], 'excluded from running model: '+kind)
        diagnostics.update(counts)
        estimates = reference_estimates(rows, references=references)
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
        name = detail.get('name', '').lower()
        terrain = ('stairs' if 'stairs' in name else 'downhill' if 'downhill' in name
                   else 'trail' if detail.get('sport_type') == 'TrailRun' or any(k in name for k in ('trail', 'chuckwalla', 'rancho'))
                   else 'mixed' if 'walk' in name or 'hike' in name else 'unclassified')
        if terrain == 'unclassified' and not any('cadence lock' in f or 'low average HR' in f for f in flags):
            regression_rows.extend((day, row['hr'], row['adjusted_speed']) for row in rows)
        load_minutes = {}
        for window in (7, 14, 28):
            load_minutes[str(window)] = sum(a.get('moving_time', 0)/60 for a in summaries
                if 0 < (date.fromisoformat(day)-date.fromisoformat(a['start_date_local'][:10])).days <= window)
        if kind in pedestrian_rows:
            ped, ped_reason = segments(streams, 300, duration, .6, walking=True)
            # Restrict to near-level segments to reduce grade and terrain confounding.
            fast = [r['start_seconds'] for r in ped if r['speed'] >= 2.5]
            level = [r for r in ped if abs(r['grade']) <= .03 and r['speed'] <= 2.2
                     and not any(0 <= r['start_seconds']-t <= 300 for t in fast)]
            pedestrian_rows[kind].extend((day,r['hr'],r['adjusted_speed']) for r in level)
            pedestrian_activities.append(dict(id=ident,date=day,name=detail.get('name',''),kind=kind,
                segments=len(level), reason=ped_reason,
                average_hr=detail.get('average_heartrate'),max_hr=detail.get('max_heartrate'),
                miles=detail.get('distance',0)/1609.344,
                minutes=detail.get('moving_time',0)/60,
                elevation_gain_m=detail.get('total_elevation_gain'),
                level_median_hr=float(np.median([r['hr'] for r in level])) if level else None,
                level_median_speed=float(np.median([r['speed'] for r in level])) if level else None))
        hr_samples = np.asarray(streams.get('heartrate', {}).get('data', []), dtype=float)
        valid_hr = hr_samples[np.isfinite(hr_samples) & (hr_samples > 0)]
        stream_max_hr = float(np.max(valid_hr)) if len(valid_hr) else None
        activities.append(dict(id=ident, date=day, name=detail.get('name', ''),
            miles=detail.get('distance', 0)/1609.344, average_hr=detail.get('average_heartrate'),
            max_hr=detail.get('max_heartrate') if detail.get('max_heartrate') is not None else stream_max_hr,
            max_hr_source='strava' if detail.get('max_heartrate') is not None else 'stream' if stream_max_hr is not None else None,
            stream_max_hr=stream_max_hr,
            kind=kind, terrain=terrain, segments=len(rows), diagnostics=dict(counts), references=estimates, flags=flags, prior_activity_minutes=load_minutes, training_volume=training_volume(summaries,date.fromisoformat(day),history_start)))
    activities.sort(key=lambda a: (a['date'], int(a['id'])))
    trends = {}
    for ref in references:
        grouped = {}
        for a in activities:
            if str(ref) in a['references'] and not any('cadence lock' in f or 'low average HR' in f for f in a['flags']):
                grouped.setdefault(a['date'], []).append(a['references'][str(ref)]['speed'])
        points = [(d, float(np.median(v))) for d,v in sorted(grouped.items())]
        trends[str(ref)] = dict(points=points, **models(points))
    return dict(from_date=start, through=end, coverage=coverage, settings=dict(warmup_seconds=warmup,
        segment_seconds=duration, min_speed=min_speed, hr_tolerance=3, min_segments=3, references=references),
        activities=activities, pedestrian_activities=pedestrian_activities, pedestrian_models={kind: dict(combined=combined_models(rows), comparison=fixed_change(rows,cutoff) if cutoff else None) for kind,rows in pedestrian_rows.items()}, trends=trends, diagnostics=dict(diagnostics), combined=combined_models(regression_rows), comparison=fixed_change(regression_rows,cutoff) if cutoff else None, comparison_volume=training_volume(summaries,date.fromisoformat(cutoff),history_start) if cutoff else None)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--from', dest='start', required=True, type=date.fromisoformat)
    parser.add_argument('--through', required=True, type=date.fromisoformat)
    parser.add_argument('--cached-only', action='store_true', help='Analyze local cache without completed manifest; coverage is provisional')
    parser.add_argument('--comparison-date', type=date.fromisoformat)
    parser.add_argument('--hr-min', type=int, default=125)
    parser.add_argument('--hr-max', type=int, default=190)
    parser.add_argument('--hr-step', type=int, default=5)
    parser.add_argument('--warmup', type=int, default=600)
    parser.add_argument('--segment', type=int, default=60)
    parser.add_argument('--min-speed', type=float, default=1.8)
    args = parser.parse_args()
    if args.warmup < 0 or args.segment < 30 or not 0 < args.min_speed < 6 or args.start > args.through:
        parser.error('invalid analysis settings')
    if not 100 <= args.hr_min <= args.hr_max <= 200 or args.hr_step < 1:
        parser.error('invalid HR reference range')
    if args.comparison_date and not args.start < args.comparison_date < args.through:
        parser.error('comparison date must be inside analysis range')
    os.umask(0o077)
    root = Path.home() / 'strava-fitness-analysis'
    result = analyze(root, str(args.start), str(args.through), args.warmup, args.segment, args.min_speed, list(range(args.hr_min, args.hr_max+1, args.hr_step)), str(args.comparison_date) if args.comparison_date else None, args.cached_only)
    out = root / 'reports'
    out.mkdir(mode=0o700, exist_ok=True)
    if out.is_symlink() or out.stat().st_uid != os.getuid() or out.stat().st_mode & 0o077:
        raise RuntimeError('Reports directory must be private')
    target = out / f'fitness_{args.start}_{args.through}.json'
    temp = target.with_suffix('.tmp')
    with temp.open('x') as f:
        json.dump(result, f, indent=2, allow_nan=False)
    temp.replace(target)
    print('Coverage:', json.dumps(result['coverage']))
    print('Activities:', len(result['activities']))
    print('Activity classifications:', dict(Counter(a['kind'] for a in result['activities'])))
    print('Unclassified titles:', sorted({a['name'] for a in result['activities'] if a['kind']=='unknown'}))
    print('Segment diagnostics:', result['diagnostics'])
    for ref, trend in result['trends'].items():
        print(ref, 'bpm:', trend['n'], 'independent days;', trend['status'])
        if 'models' in trend:
            print('  Best:', trend['models'][0]['model'], 'delta BIC:', round(trend['delta_bic'], 2))
    print('Combined HR model:', json.dumps(result['combined']))
    if result['comparison'] is not None:
        print('Fixed comparison:', json.dumps(result['comparison']))
        print('Prior training volume:', json.dumps(result['comparison_volume']))
    print('Walking and hiking models:', json.dumps(result['pedestrian_models']))
    print('Walking and hiking activity observations:')
    for a in result['pedestrian_activities']:
        if not args.comparison_date or abs((date.fromisoformat(a['date'])-args.comparison_date).days)<=28:
            print(json.dumps(a))
    print('Report:', target)

if __name__ == '__main__':
    main()
