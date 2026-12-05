"""Offline exploratory timeline; no API calls or public data writes."""
import argparse
import importlib.util
from pathlib import Path
from datetime import date, timedelta
from collections import defaultdict
import os
import numpy as np
import plotly.graph_objects as go
from plotly.subplots import make_subplots

spec=importlib.util.spec_from_file_location("matched",Path(__file__).with_name("matched-activities.py"))
m=importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
f=m.fitness

def main():
    os.umask(0o077)
    p=argparse.ArgumentParser()
    p.add_argument("--from",dest="start",required=True)
    p.add_argument("--through",required=True)
    p.add_argument("--comparison-date",required=True)
    p.add_argument("--root",type=Path,default=Path.home()/"strava-fitness-analysis")
    args=p.parse_args()
    root=args.root
    data=root/"data"
    start,end=map(date.fromisoformat,(args.start,args.through))
    summaries=[f.load(x) for x in (data/"summaries").glob("*.json")]
    history=min(date.fromisoformat(a["start_date_local"][:10]) for a in summaries)
    days=[start+timedelta(days=i) for i in range((end-start).days+1)]
    daily=defaultdict(lambda: defaultdict(float))
    for a in summaries:
        d=date.fromisoformat(a["start_date_local"][:10])
        k=f.activity_kind(a)
        if m.is_run(a): k="run"
        daily[d][k]+=float(a.get("distance") or 0)/1609.344
        daily[d]["minutes"]+=float(a.get("moving_time") or 0)/60
        if a.get("average_heartrate") is not None:
            daily[d]["hr_minutes"]+=float(a.get("moving_time") or 0)/60
            daily[d]["hr_load"]+=float(a["average_heartrate"])*float(a.get("moving_time") or 0)/60
    def rolling(key,n):
        return [sum(daily[d-timedelta(days=i)][key] for i in range(1,n+1)) if d-timedelta(days=n)>=history else None for d in days]
    runs=[]
    for path in sorted((data/"details").glob("*.json")):
        a=f.load(path)
        d=date.fromisoformat(a["start_date_local"][:10])
        if not start<=d<=end or not m.is_run(a): continue
        sp=data/"streams"/path.name
        if not sp.exists(): continue
        rows,_=f.segments(f.load(sp))
        paired=[r for r in rows if r["cadence"] is not None]
        flag=bool(paired and sum(abs(r["hr"]-2*r["cadence"])<=5 for r in paired)/len(paired)>=.5)
        runs.append((d,a,rows,flag))
    runs.sort(key=lambda r:r[0])
    fig=make_subplots(rows=5,cols=1,shared_xaxes=True,vertical_spacing=.045,subplot_titles=("Prior running mileage","Prior 7-day activity load proxies","Level-equivalent pace at 150 bpm","HR at 8:30/mile on near-level segments","Matched HR difference versus earlier runs"))
    for n in (7,14,28,42):
        fig.add_trace(go.Scatter(x=days,y=rolling("run",n),name=f"{n}d running miles"),row=1,col=1)
    fig.add_trace(go.Scatter(x=days,y=rolling("minutes",7),name="7d activity minutes"),row=2,col=1)
    # Separate units: normalized HR exposure, not Strava Relative Effort.
    fig.add_trace(go.Scatter(x=days,y=[v/150 if v is not None else None for v in rolling("hr_load",7)],name="7d HR exposure / 150 bpm (minutes)"),row=2,col=1)
    rolling14=rolling("run",14); rolling28=rolling("run",28)
    xs=[]; pace=[]; hrs=[]; deltas=[]; counts=[]; names=[]
    print("Date | Miles | Prior 14d run miles | Prior 28d run miles | Matched HR delta | Baseline days | Flags")
    for d,a,rows,flag in runs:
        miles=(a.get("distance") or 0)/1609.344
        xs.append(d); names.append(a["name"])
        speeds=[r["adjusted_speed"] for r in rows if abs(r["hr"]-150)<=3]
        hs=[r["hr"] for r in rows if abs(r["speed"]-1609.344/510)<=.12 and abs(r["grade"])<=.015]
        pace.append(1609.344/60/float(np.median(speeds)) if len(speeds)>=3 and not flag else None)
        hrs.append(float(np.median(hs)) if len(hs)>=3 and not flag else None)
        matches=defaultdict(list)
        if not flag and miles and rows:
            for bd,b,br,bflag in runs:
                if bd>=d or bflag or not br or m.terrain(a)!=m.terrain(b): continue
                bm=(b.get("distance") or 0)/1609.344
                if not bm or not .65<=bm/miles<=1.5: continue
                if abs((a.get("total_elevation_gain") or 0)/miles-(b.get("total_elevation_gain") or 0)/bm)>15: continue
                arr=np.array([[s["speed"],s["grade"],s["start_seconds"],s["hr"]] for s in br])
                dif=[]
                for r in rows:
                    mask=(abs(arr[:,0]-r["speed"])<=.12)&(abs(arr[:,1]-r["grade"])<=.015)&(abs(arr[:,2]-r["start_seconds"])<=300)
                    if mask.any(): dif.append(r["hr"]-float(np.median(arr[mask,3])))
                if len(dif)>=max(3,.3*len(rows)): matches[bd].append(float(np.median(dif)))
        vals=[float(np.median(v)) for v in matches.values()]
        delta=float(np.median(vals)) if len(vals)>=3 else None
        deltas.append(delta); counts.append(len(vals))
        i=(d-start).days
        v14=rolling14[i]; v28=rolling28[i]
        print(f"{d} | {miles:.2f} | {v14 if v14 is not None else 'NA'} | {v28 if v28 is not None else 'NA'} | {round(delta,1) if delta is not None else 'NA'} | {len(vals)} | {'possible cadence lock' if flag else ''}")
    for row,values,label in [(3,pace,"min/mile at 150 bpm"),(4,hrs,"HR at 8:30/mile"),(5,deltas,"Matched HR delta (bpm)")]:
        fig.add_trace(go.Scatter(x=xs,y=values,mode="markers",name=label,text=names,customdata=counts,hovertemplate="%{x}<br>%{text}<br>%{y:.2f}<br>Matched days: %{customdata}<extra></extra>"),row=row,col=1)
    fig.update_yaxes(autorange="reversed",row=3,col=1)
    for row in range(1,6):
        fig.add_vline(x=args.comparison_date,line_dash="dash",row=row,col=1)
    fig.add_hline(y=0,row=5,col=1,line_dash="dot")
    fig.update_layout(height=1250,title="Historical running efficiency — exploratory, not medical assessment",hovermode="closest")
    out=root/"reports"
    out.mkdir(mode=0o700,exist_ok=True)
    if out.stat().st_uid!=os.getuid() or out.stat().st_mode&0o077: raise PermissionError("Reports directory must be private")
    path=out/f"timeline_{args.start}_{args.through}.html"
    tmp=path.with_suffix(".tmp")
    with tmp.open("x") as handle: handle.write(fig.to_html(include_plotlyjs=True,full_html=True))
    tmp.replace(path)
    print("Dashboard:",path)
    print("Caveats: title-based mileage, missing HR exposure, no weather or exact route control; expanding historical baseline, minimum three matched days; cadence proximity is only a screening heuristic.")
    
if __name__=="__main__":
    # Compute rolling volume inside main.
    main()
