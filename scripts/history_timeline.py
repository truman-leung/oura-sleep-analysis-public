"""Multi-year history timeline across wearables, with within-device change detection.

    uv run python scripts/history_timeline.py            # writes reports/history_timeline.html, prints changepoints

Panels (small multiples, one y-axis each): sleeping HR (5-min-binned median), respiratory rate, total sleep,
weight. Each device is its own series (never pooled). A device's series is shown on the reference (Oura)
scale only where device_bridge says the metric is bridgeable; otherwise it stays on its own scale.

Change detection runs WITHIN one device only (binary segmentation on nightly values: best Mann-Whitney
split, minimum segment length, p and effect-size floors), so a device switch can never be reported as a
physiological change. Regime windows and life events come from the subject config (`windows`, `events`).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import mannwhitneyu

sys.path.insert(0, str(Path(__file__).resolve().parent))
from subject import CFG, ROOT  # noqa: E402

OUT = ROOT / "reports" / "history_timeline.html"
DEVICES = ("garmin", "watch", "oura")  # chronological; fixed colour order
ROLL = 30
MIN_SEG = 30
ALPHA = 1e-4
MAX_SPLITS = 3
# metric -> (label, unit, minimum median shift worth reporting)
PANELS = {
    "hr5_median": ("Sleeping heart rate (median of 5-min bins)", "bpm", 2.0),
    "resp_median": ("Respiratory rate", "/min", 0.5),
    "asleep_min": ("Total sleep", "min", 20.0),
}
WEIGHT_MIN_SHIFT = 3.0  # lb


def changepoints(s: pd.Series, min_seg: int = MIN_SEG, alpha: float = ALPHA, min_effect: float = 0.0,
                 max_splits: int = MAX_SPLITS) -> list[dict]:
    """Binary segmentation of one device's nightly series (DatetimeIndex). Each split is the date that
    minimises the Mann-Whitney p between the two sides; kept only if p < alpha and the median shift is at
    least min_effect. Returns splits sorted by date with before/after medians."""
    s = s.dropna().sort_index()
    found: list[dict] = []

    def best_split(seg: pd.Series):
        v = seg.values
        best = None
        for i in range(min_seg, len(v) - min_seg + 1):
            p = mannwhitneyu(v[:i], v[i:]).pvalue
            if best is None or p < best[1]:
                best = (i, p)
        return best

    queue = [s]
    while queue and len(found) < max_splits:
        seg = queue.pop(0)
        if len(seg) < 2 * min_seg:
            continue
        b = best_split(seg)
        if b is None:
            continue
        i, p = b
        left, right = seg.iloc[:i], seg.iloc[i:]
        shift = right.median() - left.median()
        if p < alpha and abs(shift) >= min_effect:
            found.append(dict(date=right.index[0], p=p, before=left.median(), after=right.median(), shift=shift,
                              n_before=len(left), n_after=len(right)))
            queue += [left, right]
    return sorted(found, key=lambda d: d["date"])


def rolling_median(s: pd.Series, window: int = ROLL, min_n: int | None = None) -> pd.Series:
    """Centred median over a calendar window of `window` days, so sparse stretches don't borrow nights
    from months away. Needs at least a third of the window (min 5) nights present."""
    s = s.dropna().sort_index()
    return s.rolling(f"{window}D", min_periods=min_n or max(5, window // 3), center=True).median()


def _events(cfg: dict) -> tuple[list[dict], list[dict]]:
    bands = [dict(name=k, start=a, end=b) for k, (a, b) in cfg.get("windows", {}).items()]
    marks = [dict(date=e["date"], label=e["label"]) for e in cfg.get("events", [])]
    return bands, marks


def build(cfg: dict | None = None) -> dict:
    import device_bridge as DB
    import load_apple_health as A

    cfg = cfg or CFG
    raw = A.load()
    n = A.nightly(raw)
    n = n[(n.asleep_min >= DB.MIN_ASLEEP_MIN) & n.device.isin(DEVICES)]
    offsets = {}
    for dev in DEVICES:
        if dev == DB.REFERENCE:
            continue
        ag = DB.agreement(n, dev).set_index("metric")
        offsets[dev] = {m: float(ag.loc[m, "median_diff"]) for m in PANELS if m in ag.index and ag.loc[m, "bridgeable"]}

    panels, cps = {}, []
    for m, (label, unit, eff) in PANELS.items():
        series = {}
        for dev in DEVICES:
            s = n[n.device == dev].set_index("night")[m].dropna().sort_index()
            if s.empty:
                continue
            r = rolling_median(s)
            series[dev] = dict(nights=[[d.strftime("%Y-%m-%d"), round(float(v), 2)] for d, v in s.items()],
                               roll=[[d.strftime("%Y-%m-%d"), round(float(v), 2)] for d, v in r.dropna().items()],
                               offset=offsets.get(dev, {}).get(m))
            for c in changepoints(s, min_effect=eff):
                cps.append(dict(metric=m, label=label, unit=unit, device=dev, date=c["date"].strftime("%Y-%m-%d"),
                                before=round(c["before"], 1), after=round(c["after"], 1), shift=round(c["shift"], 1),
                                p=float(f"{c['p']:.1e}"), n_before=c["n_before"], n_after=c["n_after"]))
        panels[m] = dict(label=label, unit=unit, series=series)

    w = A.weight(raw).set_index("day").lb.sort_index()
    w = w[w.between(80, 400)]
    panels["weight"] = dict(label="Weight (smart scale)", unit="lb", series={"scale": dict(
        nights=[[d.strftime("%Y-%m-%d"), round(float(v), 1)] for d, v in w.items()],
        roll=[[d.strftime("%Y-%m-%d"), round(float(v), 1)] for d, v in rolling_median(w, 90, min_n=3).dropna().items()],
        offset=None)})
    for c in changepoints(w, min_seg=15, min_effect=WEIGHT_MIN_SHIFT):
        cps.append(dict(metric="weight", label="Weight", unit="lb", device="scale", date=c["date"].strftime("%Y-%m-%d"),
                        before=round(c["before"], 1), after=round(c["after"], 1), shift=round(c["shift"], 1),
                        p=float(f"{c['p']:.1e}"), n_before=c["n_before"], n_after=c["n_after"]))

    sw = DB.switches(n, devices=DEVICES)
    sw = sw[sw.overlap_nights == 0]
    switches = sorted({(r.from_device, r.to_device, str(r.first_night)) for r in sw.itertuples()}, key=lambda x: x[2])
    bands, marks = _events(cfg)
    return dict(panels=panels, changepoints=sorted(cps, key=lambda c: (c["metric"], c["date"])), offsets=offsets,
                switches=[dict(from_device=a, to_device=b, date=d) for a, b, d in switches], bands=bands, events=marks)


def render(data: dict) -> str:
    # "<" is escaped so no label can close the <script> block
    return HTML.replace("__DATA__", json.dumps(data).replace("<", "\\u003c"))


def main() -> None:
    data = build()
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(render(data))
    print(f"wrote {OUT.relative_to(ROOT)}")
    print("\nWithin-device changepoints (binary segmentation, Mann-Whitney):")
    cp = pd.DataFrame(data["changepoints"])
    if len(cp):
        print(cp[["metric", "device", "date", "before", "after", "shift", "p", "n_before", "n_after"]].to_string(index=False))
    print("\nBridged offsets onto the Oura scale:", data["offsets"])
    print("Device switches without overlap (not bridgeable):", data["switches"])


HTML = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Sleep history across devices</title>
<style>
:root{--surface:#fff;--ink:#1f1f1f;--ink2:#6b6b6b;--grid:#ececec;--band:rgba(0,0,0,.05);
--garmin:#257de0;--watch:#f47230;--oura:#00b894;--scale:#6b6b6b;color-scheme:light}
@media (prefers-color-scheme:dark){:root{--surface:#191919;--ink:#efefef;--ink2:#9c9c9c;--grid:#2c2c2c;
--band:rgba(255,255,255,.06);--garmin:#338ced;--watch:#e76624;--oura:#00a888;--scale:#9c9c9c;color-scheme:dark}}
body{margin:0;background:var(--surface);color:var(--ink);font:14px/1.45 system-ui,-apple-system,sans-serif}
main{max-width:1100px;margin:0 auto;padding:24px 20px 60px}
h1{font-size:20px;margin:0 0 4px}p.sub{color:var(--ink2);margin:0 0 16px}
.controls{display:flex;gap:18px;align-items:center;flex-wrap:wrap;margin:0 0 12px;color:var(--ink2)}
.legend{display:flex;gap:14px}.legend span{display:inline-flex;align-items:center;gap:6px;color:var(--ink)}
.sw{width:14px;height:3px;border-radius:2px;display:inline-block}
.panel{margin:4px 0 2px}.panel h2{font-size:13px;font-weight:600;margin:10px 0 0}
svg{display:block;width:100%;height:auto;overflow:visible}
.axis text{fill:var(--ink2);font-size:11px}.axis line,.gridline{stroke:var(--grid)}
.tip{position:fixed;pointer-events:none;background:var(--surface);border:1px solid var(--grid);border-radius:6px;
padding:8px 10px;font-size:12px;box-shadow:0 2px 10px rgba(0,0,0,.15);display:none;min-width:180px}
.tip b{display:block;margin-bottom:4px}.tip .row{display:flex;justify-content:space-between;gap:12px}
table{border-collapse:collapse;width:100%;font-size:12.5px;margin-top:8px}
th,td{text-align:left;padding:5px 8px;border-bottom:1px solid var(--grid)}th{color:var(--ink2);font-weight:600}
td.num{text-align:right;font-variant-numeric:tabular-nums}
h3{font-size:15px;margin:28px 0 4px}.note{color:var(--ink2);font-size:12.5px}
</style></head><body><main>
<h1>Sleep history across devices</h1>
<p class="sub">Dots are nights (weigh-ins for weight); lines are 30-night rolling medians (90 days for weight), broken where a device has a gap of more than 45 days. Each device is its own series. Shaded bands are regime windows; dashed lines are events and device switches; triangles mark changes detected within one device.</p>
<div class="controls"><div class="legend" id="legend"></div>
<label><input type="checkbox" id="bridge"> Show bridged devices on the Oura scale</label></div>
<div id="panels"></div><div class="tip" id="tip"></div>
<h3>Changes detected within one device</h3>
<p class="note">Binary segmentation of nightly values (Mann-Whitney, p &lt; 1e-4, minimum 30 nights per side, minimum shift per metric). A change is never searched for across a device switch.</p>
<table id="cps"></table>
<h3>Cross-device scale</h3><p class="note" id="bridgenote"></p>
</main><script>
const D=__DATA__;
const css=n=>getComputedStyle(document.documentElement).getPropertyValue(n).trim();
const NAMES={garmin:"Garmin",watch:"Apple Watch",oura:"Oura",scale:"Scale"};
const P=Object.keys(D.panels),W=1060,H=150,M={l:46,r:90,t:8,b:20};
const all=P.filter(k=>k!="weight").flatMap(k=>Object.values(D.panels[k].series).flatMap(s=>s.nights.map(x=>+new Date(x[0]))));
const x0=Math.min(...all),x1=Math.max(...all),X=t=>M.l+(t-x0)/((x1-x0)||1)*(W-M.l-M.r);
const ns="http://www.w3.org/2000/svg",el=(t,a,p)=>{const e=document.createElementNS(ns,t);for(const k in a)e.setAttribute(k,a[k]);p&&p.appendChild(e);return e};
const devs=[...new Set(P.flatMap(k=>Object.keys(D.panels[k].series)))];
document.getElementById("legend").innerHTML=devs.map(d=>`<span><i class="sw" style="background:var(--${d})"></i>${NAMES[d]}</span>`).join("");
const bridge=document.getElementById("bridge");
function draw(){
 const root=document.getElementById("panels");root.innerHTML="";const scales={};
 P.forEach((k,pi)=>{
  const p=D.panels[k],div=document.createElement("div");div.className="panel";
  div.innerHTML=`<h2>${p.label} (${p.unit})</h2>`;root.appendChild(div);
  const svg=el("svg",{viewBox:`0 0 ${W} ${H}`},div);
  const shift=(dev,v)=>bridge.checked&&p.series[dev].offset!=null?v-p.series[dev].offset:v;
  const inX=x=>{const t=+new Date(x[0]);return t>=x0&&t<=x1};
  const vals=Object.entries(p.series).flatMap(([d,s])=>s.nights.filter(inX).map(x=>shift(d,x[1])));
  if(!vals.length)return;
  vals.sort((a,b)=>a-b);const lo=vals[Math.floor(vals.length*.01)],hi=vals[Math.ceil(vals.length*.99)-1];
  const pad=(hi-lo)*.08||1,y0=lo-pad,y1=hi+pad,Y=v=>M.t+(1-(v-y0)/(y1-y0))*(H-M.t-M.b);scales[k]={Y,shift};
  const g=el("g",{class:"axis"},svg);
  for(let i=0;i<=3;i++){const v=y0+(y1-y0)*i/3;el("line",{class:"gridline",x1:M.l,x2:W-M.r,y1:Y(v),y2:Y(v)},g);
   el("text",{x:M.l-6,y:Y(v)+4,"text-anchor":"end"},g).textContent=v.toFixed(k=="asleep_min"?0:1)}
  if(pi==P.length-1)for(let yr=new Date(x0).getFullYear()+1;yr<=new Date(x1).getFullYear();yr++){const t=+new Date(`${yr}-01-01`);
   el("text",{x:X(t),y:H-4,"text-anchor":"middle"},g).textContent=yr}
  D.bands.forEach(b=>el("rect",{x:X(+new Date(b.start)),y:M.t,width:Math.max(1,X(+new Date(b.end))-X(+new Date(b.start))),height:H-M.t-M.b,fill:css("--band")},svg));
  [...D.events.map(e=>[e.date,e.label]),...D.switches.map(s=>[s.date,`${NAMES[s.from_device]} → ${NAMES[s.to_device]} (no overlap)`])].forEach(([d,l])=>{
   const xx=X(+new Date(d));el("line",{x1:xx,x2:xx,y1:M.t,y2:H-M.b,stroke:css("--ink2"),"stroke-dasharray":"3 3","stroke-width":1},svg);
   if(pi==0)el("text",{x:xx+4,y:M.t+10,fill:css("--ink2"),"font-size":11},svg).textContent=l});
  Object.entries(p.series).forEach(([d,s])=>{const c=css(`--${d}`);
   s.nights.filter(inX).forEach(x=>el("circle",{cx:X(+new Date(x[0])),cy:Y(shift(d,x[1])),r:1.4,fill:c,opacity:.22},svg));
   const rr=s.roll.filter(inX);const path=rr.map((x,i)=>`${i&&(+new Date(x[0])-+new Date(rr[i-1][0]))<45*864e5?"L":"M"}${X(+new Date(x[0])).toFixed(1)},${Y(shift(d,x[1])).toFixed(1)}`).join("");
   el("path",{d:path,fill:"none",stroke:css("--surface"),"stroke-width":4},svg);
   el("path",{d:path,fill:"none",stroke:c,"stroke-width":2,"stroke-dasharray":bridge.checked&&s.offset!=null?"6 3":""},svg);
   const last=rr[rr.length-1];if(last){const t=el("text",{x:X(+new Date(last[0]))+6,y:Y(shift(d,last[1]))+4,fill:css("--ink"),"font-size":11},svg);
    t.textContent=NAMES[d]+(bridge.checked&&s.offset!=null?" (bridged)":"")}});
  D.changepoints.filter(c=>c.metric==k).forEach(c=>{const xx=X(+new Date(c.date)),yy=Y(scales[k].shift(c.device,c.after));
   el("path",{d:`M${xx-5},${H-M.b} L${xx+5},${H-M.b} L${xx},${H-M.b-8}Z`,fill:css(`--${c.device}`),stroke:css("--surface"),"stroke-width":2},svg)});
  const cross=el("line",{y1:M.t,y2:H-M.b,stroke:css("--ink2"),"stroke-width":1,visibility:"hidden"},svg);
  const hit=el("rect",{x:M.l,y:0,width:W-M.l-M.r,height:H,fill:"transparent"},svg);
  hit.addEventListener("mousemove",ev=>hover(ev,svg));hit.addEventListener("mouseleave",()=>{tip.style.display="none";document.querySelectorAll(".xh").forEach(l=>l.setAttribute("visibility","hidden"))});
  cross.classList.add("xh");
 });
}
const tip=document.getElementById("tip");
function near(arr,t){let b=null,bd=1e18;for(const x of arr){const d=Math.abs(+new Date(x[0])-t);if(d<bd){bd=d;b=x}}return bd<20*864e5?b:null}
function hover(ev,svg){const r=svg.getBoundingClientRect(),px=(ev.clientX-r.left)/r.width*W,t=x0+(px-M.l)/(W-M.l-M.r)*(x1-x0);
 document.querySelectorAll(".xh").forEach(l=>{l.setAttribute("x1",px);l.setAttribute("x2",px);l.setAttribute("visibility","visible")});
 let h=`<b>${new Date(t).toISOString().slice(0,10)}</b>`;
 P.forEach(k=>{const p=D.panels[k];Object.entries(p.series).forEach(([d,s])=>{const v=near(s.roll,t);if(v){
  const val=bridge.checked&&s.offset!=null?v[1]-s.offset:v[1];h+=`<div class="row"><span>${NAMES[d]} · ${p.label.split(" (")[0]}</span><span>${val.toFixed(1)} ${p.unit}</span></div>`}})});
 tip.innerHTML=h;tip.style.display="block";tip.style.left=Math.min(ev.clientX+14,innerWidth-300)+"px";tip.style.top=(ev.clientY+14)+"px"}
bridge.addEventListener("change",draw);draw();
document.getElementById("cps").innerHTML="<tr><th>Metric</th><th>Device</th><th>From night</th><th class=num>Before</th><th class=num>After</th><th class=num>Shift</th><th class=num>p</th><th class=num>Nights</th></tr>"+
 D.changepoints.map(c=>`<tr><td>${c.label}</td><td>${NAMES[c.device]}</td><td>${c.date}</td><td class=num>${c.before}</td><td class=num>${c.after}</td><td class=num>${c.shift>0?"+":""}${c.shift} ${c.unit}</td><td class=num>${c.p}</td><td class=num>${c.n_before} / ${c.n_after}</td></tr>`).join("");
const off=Object.entries(D.offsets).flatMap(([d,o])=>Object.entries(o).map(([m,v])=>`${NAMES[d]} ${D.panels[m].label.toLowerCase()}: ${v>0?"+":""}${v.toFixed(1)} ${D.panels[m].unit} vs Oura`));
document.getElementById("bridgenote").textContent=(off.length?"Bridged (median difference on nights worn with both): "+off.join("; ")+". ":"No bridgeable metrics. ")+
 (D.switches.length?"Not bridgeable (no overlap nights): "+D.switches.map(s=>`${NAMES[s.from_device]} → ${NAMES[s.to_device]} on ${s.date}`).join("; ")+", so levels before and after a switch can't be compared.":"");
</script></body></html>"""


if __name__ == "__main__":
    main()
