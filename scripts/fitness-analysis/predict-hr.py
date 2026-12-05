"""Exploratory personal HR prediction; not a causal detraining or medical model."""
import argparse
import importlib.util
from pathlib import Path
from datetime import date,timedelta
from collections import defaultdict
import numpy as np

spec=importlib.util.spec_from_file_location("matched",Path(__file__).with_name("matched-activities.py"))
m=importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
f=m.fitness

def fit(x,y,days,volume=True):
    x=x if volume else x[:,:4]
    mu=x.mean(axis=0); sd=x.std(axis=0); sd[sd<1e-8]=1
    z=np.column_stack([np.ones(len(x)),(x-mu)/sd])
    counts=defaultdict(int)
    for d in days: counts[d]+=1
    w=np.sqrt([1/counts[d] for d in days])
    penalty=np.eye(z.shape[1])*2; penalty[0,0]=0
    beta=np.linalg.solve((z*w[:,None]).T@(z*w[:,None])+penalty,(z*w[:,None]).T@(y*w))
    def predict(a):
        a=a if volume else a[:,:4]
        return np.column_stack([np.ones(len(a)),(a-mu)/sd])@beta
    return predict

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--from",dest="start",required=True)
    p.add_argument("--through",required=True)
    p.add_argument("--comparison-date",required=True)
    p.add_argument("--root",type=Path,default=Path.home()/"strava-fitness-analysis")
    args=p.parse_args()
    start,end,cut=map(date.fromisoformat,(args.start,args.through,args.comparison_date))
    data=args.root/"data"
    sums=[f.load(p) for p in (data/"summaries").glob("*.json")]
    history=min(date.fromisoformat(a["start_date_local"][:10]) for a in sums)
    daily=defaultdict(lambda:np.zeros(3))
    for a in sums:
        d=date.fromisoformat(a["start_date_local"][:10])
        daily[d]+=np.array([(a.get("distance") or 0)/1609.344 if m.is_run(a) else 0,(a.get("moving_time") or 0)/60 if not m.is_run(a) else 0,(a.get("moving_time") or 0)/60])
    def vol(d,n): return sum((daily[d-timedelta(days=i)] for i in range(1,n+1)),np.zeros(3))
    records=[]
    for path in sorted((data/"details").glob("*.json")):
        a=f.load(path); d=date.fromisoformat(a["start_date_local"][:10])
        if not start<=d<=end or d-timedelta(days=42)<history or not m.is_run(a): continue
        if m.terrain(a)!="other": continue
        sp=data/"streams"/path.name
        if not sp.exists(): continue
        rows,_=f.segments(f.load(sp))
        paired=[r for r in rows if r["cadence"] is not None]
        flag=bool(paired and sum(abs(r["hr"]-2*r["cadence"])<=5 for r in paired)/len(paired)>=.5)
        if len(rows)<3: continue
        v7,v14,v42=(vol(d,n) for n in (7,14,42))
        for r in rows:
            if abs(r["grade"])>.05: continue
            x=[r["speed"],r["grade"],r["grade"]**2,r["start_seconds"]/60,v7[0],v14[0]-v7[0],v42[0]-v14[0],v7[1],v7[2]]
            records.append((d,a["name"],x,r["hr"],flag))
    if not records: raise SystemExit("No eligible segments")
    ds=np.array([r[0] for r in records]); x=np.array([r[2] for r in records]); y=np.array([r[3] for r in records])
    flags=np.array([r[4] for r in records])
    train=(ds<cut)&~flags
    unique=sorted(set(ds[train]))
    if len(unique)<25: raise SystemExit("Insufficient pre-cutoff training days")
    print("Training days:",len(unique),"segments:",train.sum())
    errors={True:[],False:[]}
    # Forward validation: train only on earlier dates, with a seven-day gap.
    for block in np.array_split(np.array(unique,dtype=object),6)[2:]:
        if not len(block): continue
        tr=train&(ds<block[0]-timedelta(days=7))
        te=train&np.isin(ds,block)
        if len(set(ds[tr]))<15: continue
        print("Validation block",block[0],block[-1])
        for use in (False,True):
            pred=fit(x[tr],y[tr],ds[tr],use)(x[te])
            dd=ds[te]; err=y[te]-pred
            vals=[float(np.median(err[dd==d])) for d in sorted(set(dd))]
            errors[use].extend(vals)
            print("  volume" if use else "  workload only","daily MAE",round(float(np.mean(np.abs(vals))),2),"bias",round(float(np.median(vals)),2),"days",len(vals))
    for use in (False,True):
        e=errors[use]
        print("Overall", "volume" if use else "workload only","MAE",round(float(np.mean(np.abs(e))),2) if e else "NA","validation days",len(e))
    base=fit(x[train],y[train],ds[train],False)
    model=fit(x[train],y[train],ds[train],True)
    band=np.percentile(errors[True],[5,95]) if len(errors[True])>=20 else None
    print("Empirical validation daily residual 5th/95th percentiles:",band)
    print("Date | Activity | Segments | Observed HR | Workload-only HR | Volume-adjusted HR | Residual | Prior 7/14/42d miles | Flags")
    for d,name in sorted(set((r[0],r[1]) for r in records if r[0]>cut)):
        mask=np.array([r[0]==d and r[1]==name for r in records])
        xx=x[mask]; yy=y[mask]
        # Avoid predictions outside observed marginal training support.
        lo=x[train].min(axis=0); hi=x[train].max(axis=0)
        supported=np.all((xx>=lo)&(xx<=hi),axis=1)
        notes=[]
        if flags[mask].any(): notes.append("possible cadence lock")
        if supported.mean()<.7: notes.append("limited training support")
        if supported.sum()<3:
            print(d,name,"insufficient supported segments",supported.sum(),"/",len(xx),"; ".join(notes)); continue
        xx=xx[supported]; yy=yy[supported]
        b=base(xx); pred=model(xx); residual=float(np.median(yy-pred))
        if band is not None and (residual<band[0] or residual>band[1]): notes.append("outside empirical validation range")
        print(f"{d} | {name} | {len(xx)}/{mask.sum()} | {np.median(yy):.1f} | {np.median(b):.1f} | {np.median(pred):.1f} | {residual:+.1f} | {vol(d,7)[0]:.1f}/{vol(d,14)[0]:.1f}/{vol(d,42)[0]:.1f} | {'; '.join(notes)}")
    print("Limitations: marginal support is not joint support; empirical residual range is not a calibrated prediction interval. Volume association is not causal. Terrain inferred from titles; no weather, exact route or altitude control. Flagged target predictions are sensitivity observations only. Missing summaries and mixed running mileage may bias volume.")

if __name__=="__main__":
    main()
