"""Exploratory workload matching using private cached activity streams."""
import argparse
import importlib.util
from pathlib import Path
from collections import defaultdict
import numpy as np

spec = importlib.util.spec_from_file_location("fitness", Path(__file__).with_name("analyze-fitness.py"))
fitness = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fitness)

def terrain(a):
    name = a.get("name", "").lower()
    if "chuckwalla" in name: return "chuckwalla"
    if "rancho" in name: return "rancho"
    if "trail" in name or a.get("sport_type") == "TrailRun": return "trail"
    if "downhill" in name: return "downhill"
    return "other"

def is_run(a):
    name = a.get("name", "").lower()
    return fitness.activity_kind(a) == "run" or (
        fitness.activity_kind(a) == "unknown" and
        any(x in name for x in ("chuckwalla", "progression", "hills workout", "aerobic workout")))

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--from", dest="start", required=True)
    p.add_argument("--through", required=True)
    p.add_argument("--baseline-from", required=True)
    p.add_argument("--baseline-through", required=True)
    p.add_argument("--root", type=Path, default=Path.home()/"strava-fitness-analysis")
    args = p.parse_args()
    data = args.root/"data"
    pre, post = [], []
    for path in sorted((data/"details").glob("*.json")):
        a = fitness.load(path)
        day = a["start_date_local"][:10]
        if not is_run(a): continue
        group = pre if args.baseline_from <= day <= args.baseline_through else post if args.start <= day <= args.through else None
        if group is None: continue
        sp = data/"streams"/path.name
        rows, reason = fitness.segments(fitness.load(sp)) if sp.exists() else ([], "missing streams")
        group.append((day,a,rows,reason))
    print("Baseline runs:", len(pre), "Target runs:", len(post))
    for day,a,rows,reason in sorted(post,key=lambda x:x[0]):
        miles = a.get("distance",0)/1609.344
        print("\n",day,a.get("name"),"miles",round(miles,2),"avg HR",a.get("average_heartrate"),"max HR",a.get("max_heartrate"))
        print("Accepted target segments:",len(rows))
        candidates=[]
        for bd,b,br,_ in pre:
            bm=b.get("distance",0)/1609.344
            if not br or not rows or not miles or not bm: continue
            if terrain(a)!=terrain(b) or not .65 <= bm/miles <= 1.5: continue
            if abs(a.get("total_elevation_gain",0)/miles-b.get("total_elevation_gain",0)/bm)>15: continue
            differences=[]
            for r in rows:
                hrs=[s["hr"] for s in br if abs(s["speed"]-r["speed"])<=.12 and abs(s["grade"]-r["grade"])<=.015 and abs(s["start_seconds"]-r["start_seconds"])<=300]
                if hrs: differences.append(r["hr"]-float(np.median(hrs)))
            if len(differences)>=max(3,len(rows)*.3):
                candidates.append((bd,b["name"],len(differences),float(np.median(differences))))
        if not candidates:
            print("Insufficient matched workload coverage:",reason or "no qualifying baseline")
            continue
        byday=defaultdict(list)
        for bd,bn,n,delta in candidates:
            byday[bd].append(delta)
        vals=[float(np.median(v)) for v in byday.values()]
        print("Matched baseline days:",len(vals),"median HR difference (bpm):",round(float(np.median(vals)),1),"IQR:",np.round(np.percentile(vals,[25,75]),1).tolist())
        for bd,bn,n,delta in sorted(candidates,key=lambda x:(-x[2],x[0]))[:10]:
            print(f"  {bd} | {n:3} segments | {delta:+.1f} bpm | {bn}")
    print("\nExploratory only: terrain labels are not GPS route matches; weather, sensor artifacts and training load are not controlled. IQR is descriptive, not a confidence interval.")

if __name__ == "__main__":
    main()
