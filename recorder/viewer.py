"""Build a standalone, offline run viewer. All media links stay relative to the run."""

import argparse
import json
import math
from pathlib import Path
from urllib.parse import quote


def _link(root, path):
    if not isinstance(path, str) or not path or "\\" in path or ":" in path:
        return None
    rel = Path(path)
    if rel.is_absolute() or ".." in rel.parts:
        return None
    try:
        src = root / rel
        if src.resolve().is_relative_to(root) and src.exists():
            return quote(rel.as_posix()) + ("/" if src.is_dir() else "")
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def build(out: Path, summary: dict):
    """Write index.html with local media controls and a searchable event log."""
    out = Path(out).resolve()
    viewer = out / "index.html"
    links = {
        label: url for label, path in (summary.get("links") or {}).items() if (url := _link(out, path))
    }
    for name, label in [
        ("summary.json", "Summary"),
        ("timeline.jsonl", "Event log"),
        ("simulator/videos/index.json", "Video index"),
    ]:
        url = _link(out, name)
        if url and url not in links.values():
            links.setdefault(label, url)
    events = []
    warnings = list(summary.get("errors") or [])
    manifest = out / "timeline.jsonl"
    if manifest.is_file():
        with manifest.open(encoding="utf-8") as rows:
            for n, line in enumerate(rows, 1):
                try:
                    row = json.loads(line)
                    offset = float(row["seconds"])
                    if not math.isfinite(offset):
                        raise ValueError
                    kind = str(row["kind"])
                    title = "Reasoning trace" if kind == "reasoning" else str(row["title"])
                    sim = row.get("sim_seconds")
                    if sim is not None:
                        sim = float(sim)
                        if not math.isfinite(sim):
                            raise ValueError
                    events.append([offset, kind, title, _link(out, row.get("path")), row.get("time"), sim])
                except (KeyError, ValueError, TypeError):
                    warnings.append(f"Unreadable event at timeline row {n}.")
    events.sort(key=lambda row: row[0])
    video = out / "simulator/videos/index.json"
    chunks = {}
    clock = "agent"
    duration = None
    if video.is_file():
        try:
            index = json.loads(video.read_text(encoding="utf-8"))
            if index.get("clock") == "simulation":
                clock = "simulation"
            duration = index.get("duration_seconds")
            for item in index["segments"]:
                n = item["number"]
                chunk = chunks.setdefault(
                    n,
                    {
                        "offset": item["offset_seconds"],
                        "duration": item["duration_seconds"],
                        "clips": {},
                    },
                )
                path = item.get("path")
                url = _link(out, "simulator/" + path) if path else None
                chunk["clips"][item["camera"]] = [url, item.get("leading_gap_seconds", 0)]
                if not url:
                    warnings.append(f"Missing {item['camera']} footage in segment {n}.")
            warnings.extend(index.get("errors", []))
        except (ValueError, OSError, KeyError, TypeError) as exc:
            warnings.append(f"Could not read the video index. {exc}")
            chunks.clear()
    keys = (
        "task version model seed effort started_at agent_seconds budget_seconds status valid_run "
        "reward completed target actions rejected sim_seconds ticks frames requests model_requests "
        "input_tokens cached_tokens output_tokens reasoning_tokens tool_calls videos exception reason reasoning_records unreturned_tool_calls messages cost_usd"
    )
    payload = {
        "summary": {key: summary.get(key) for key in keys.split()},
        "links": links,
        "events": events,
        "clock": clock,
        "duration_seconds": duration,
        "chunks": [chunks[k] for k in sorted(chunks)],
        "warnings": warnings,
    }
    data = json.dumps(payload, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
    viewer.write_text(PAGE.replace("DATA_HERE", data.replace("<", "\\u003c")), encoding="utf-8")
    return viewer


PAGE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; media-src 'self' file:; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'">
<title>Evaluation record</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f3f5f5;color:#192c33;font:15px/1.45 system-ui,sans-serif;--soft:#54686e;--line:#d6e0e1;--green:#00675f}
main{max-width:1260px;padding:24px 32px 50px;margin:auto}
header,.row,.toolbar,.caption,nav{display:flex;align-items:center;gap:12px;flex-wrap:wrap}
header,.row,.caption{justify-content:space-between}
header{border-bottom:1px solid var(--line);padding-bottom:16px}.brand{font:700 13px ui-monospace,monospace;letter-spacing:.12em;color:var(--green)}
a{color:var(--green);text-underline-offset:3px;overflow-wrap:anywhere}
h1,h2,p{margin:0}h1{font-size:clamp(25px,4vw,38px);letter-spacing:-.045em;line-height:1.2;text-transform:capitalize}
h2{font-size:21px;letter-spacing:-.025em}.row{margin:22px 0 12px}
#subtitle,.note,dt{color:var(--soft);font-size:13px}#subtitle{margin-top:5px}
#status{font-weight:650;color:#88420c}#status.ok{color:var(--green)}
main>*{min-width:0}section{margin-top:26px}button,select,input{font:inherit;color:inherit}
button,select,input[type=search]{background:white;border:1px solid #bac9ca;border-radius:7px;padding:8px 11px;max-width:100%}
button,select,input[type=range]{cursor:pointer}button:hover{background:#edf7f6}
button:focus-visible,select:focus-visible,input:focus-visible{outline:3px solid #3887cd;outline-offset:2px}
#play{color:white;background:var(--green);font-weight:600;border-color:var(--green);min-width:82px}
.metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(152px,1fr));gap:1px;border-radius:10px;overflow:hidden;background:var(--line);border:1px solid var(--line)}
.metrics div{background:#fff;padding:12px 15px}
dl{margin:0}dd{margin:2px 0 0;font-size:21px;font-weight:600;font-variant-numeric:tabular-nums}
#views{display:grid;grid-template-columns:repeat(4,1fr);gap:8px;background:#15262c;padding:9px;border-radius:12px}
#views button{position:relative;border:0;padding:0;display:block;overflow:hidden;background:#20363e;aspect-ratio:4/3;color:#fff;width:100%}
#views button[aria-pressed=true]{grid-column:span 2;grid-row:span 2;order:-1}
#views button:only-child{grid-column:1/-1;max-width:750px;justify-self:center}
#views button:focus-visible{outline-offset:-3px}#views video{width:100%;height:100%;display:block;object-fit:contain;pointer-events:none}
#views label{position:absolute;bottom:8px;left:8px;background:#102328dd;color:white;border-radius:4px;padding:3px 8px;font-size:13px;pointer-events:none}
#views small{position:absolute;inset:35% 0 auto;font-size:13px}
.toolbar{margin-top:11px;gap:9px}.toolbar input[type=range]{flex:1;min-width:100px;accent-color:var(--green)}
output,.mono{font:14px ui-monospace,monospace;font-variant-numeric:tabular-nums}
#filters{margin-bottom:10px}#search{flex:1;min-width:145px}
#events{max-height:520px;overflow:auto;border:1px solid var(--line);border-radius:10px;background:white}
.event{display:grid;grid-template-columns:105px 92px 1fr auto;padding:11px 15px;align-items:baseline;gap:12px}
#events.dual .event{grid-template-columns:105px 105px 92px 1fr auto}
.event.legend{position:sticky;top:0;background:#edf2f2;font-size:13px;font-weight:600;color:var(--soft);z-index:1}
.event .repeat{color:var(--soft);text-decoration:none}
.event+.event{border-top:1px solid #e5ebed}.event p{overflow-wrap:anywhere;white-space:pre-wrap}
.event button{padding:0;border:0;color:var(--green);font:14px ui-monospace,monospace;text-align:left;text-decoration:underline;text-underline-offset:3px}
.event .kind{font-size:12px;text-transform:uppercase;letter-spacing:.06em;color:var(--soft);font-weight:650}
.event .robot{color:#7f4916}.event .message,.event .model{color:var(--green)}
.event.active{background:#e6f5f1}.event button{background:none}
#files{display:flex;flex-wrap:wrap;gap:8px}
#files a{background:#fff;border-radius:7px;border:1px solid var(--line);padding:8px 12px}
#notice:not(:empty){margin:12px 0;padding:12px;background:#fff2d8;color:#77440e;overflow-wrap:anywhere}
#more{margin-top:8px}#issue{color:#834208}#clips{margin-top:8px;font-size:13px}#clips a{margin-right:14px}#summaryText{margin-top:9px;font-size:14px}
[hidden]{display:none!important}
@media(max-width:740px){main{padding:16px}.metrics{grid-template-columns:repeat(2,1fr)}
#views{grid-template-columns:repeat(2,1fr)}.event,#events.dual .event{grid-template-columns:1fr 1fr auto;gap:7px;padding:9px 10px}
.event p{grid-column:1/-1;grid-row:3}.event .kind{grid-column:1/3;grid-row:2}.event a{grid-column:3;grid-row:2}
.event.legend span:nth-last-child(-n+2){display:none}
.toolbar input[type=range]{order:-1;flex-basis:100%}.event button{padding:5px 0}#views label{font-size:11px;bottom:4px;left:4px}}
</style></head>
<body>
<main>
<header><span class="brand">HARBOR / RUN RECORD</span><nav><a id="watch" href="#playback">Cameras</a><a href="#activity">Timeline</a><a href="#raw">Files</a></nav></header>
<div class="row"><div><h1 id="heading"></h1><p id="subtitle"></p></div><div id="status"></div></div>
<dl class="metrics" id="stats"></dl><p id="summaryText"></p><div id="notice" role="status"></div>
<section id="playback">
<div class="row"><h2 id="player-title">Camera playback</h2><select id="segment" aria-label="Five-minute segment"></select></div>
<div id="views"></div>
<div class="toolbar"><button id="play">Play</button><input type="range" id="seek" min="0" step="0.001" value="0" aria-label="Agent time">
<output id="clock"></output><select id="speed" aria-label="Playback speed"><option value=".5">0.5×</option><option value="1" selected>1×</option><option value="2">2×</option><option value="4">4×</option><option value="8">8×</option></select></div>
<p id="issue" role="alert"></p><p class="note" id="videoNote"></p><div id="clips"></div>
</section>
<section id="activity"><div class="row"><h2>Event timeline</h2><span class="note" id="count" aria-live="polite"></span></div>
<p class="note" id="eventNote"></p>
<div id="filters" class="toolbar"><input type="search" id="search" aria-label="Search events" placeholder="Search events"><select id="kind" aria-label="Event type"><option value="">All events</option></select><button id="now">Find current time</button></div>
<div id="events"></div><button id="more" hidden>Show more events</button>
</section>
<section><div class="row"><h2>Run details</h2></div><dl class="metrics" id="details"></dl></section>
<section id="raw"><div class="row"><h2>Files</h2></div><div id="files"></div></section>
</main>
<script type="application/json" id="payload">DATA_HERE</script>
<script>
'use strict';
const $=id=>document.getElementById(id);
const {summary:s,links,events,chunks,warnings,clock:mode,duration_seconds:duration}=JSON.parse($('payload').textContent);
const simulation=mode==='simulation';
const eventTime=e=>e[simulation?5:0];
const make=(tag,text)=>{const el=document.createElement(tag);if(text!=null)el.textContent=text;return el};
const fmt=n=>typeof n==='number'?n.toLocaleString('en-US',{maximumFractionDigits:3}):n??'—';
const readable=v=>String(v).replaceAll('_',' ').replace(/^./,c=>c.toUpperCase());
const clock=seconds=>{
  if(seconds==null)return '—';
  const ms=Math.round(Math.abs(seconds)*1000);
  const n=Math.floor(ms/1000);
  return (seconds<0?'−':'')+[Math.floor(n/60),n%60].map(x=>String(x).padStart(2,'0')).join(':')+'.'+String(ms%1000).padStart(3,'0');
};
const metrics=(id,items)=>{for(const [name,value] of items){if(value==null)continue;const box=make('div');box.append(make('dt',name),make('dd',fmt(value)));$(id).append(box)}};
const anchor=(text,url)=>{const a=make('a',text);a.href=url;a.target='_blank';a.rel='noopener';return a};
$('heading').textContent=readable(s.task||'Evaluation');
document.title=$('heading').textContent+' · '+(s.model||'Harbor');
$('subtitle').textContent=[s.version?'v'+s.version:null,s.model,s.effort?s.effort+' effort':null,s.seed==null?null:'Seed '+s.seed,s.started_at].filter(Boolean).join('  ·  ');
$('status').textContent=[s.status?readable(s.status):null,s.valid_run===false?'Invalid trial':s.valid_run===true?'Valid trial':null].filter(Boolean).join('  ·  ');
$('status').classList.toggle('ok',s.status==='succeeded'&&s.valid_run!==false);
metrics('stats',[['Reward',s.reward??'Unscored'],['Parts completed',s.target!=null?fmt(s.completed)+' / '+fmt(s.target):s.completed],['Robot actions',s.actions],['Agent elapsed',s.agent_seconds==null?null:clock(s.agent_seconds)],['Simulated time',s.sim_seconds==null?null:clock(s.sim_seconds)],['Model requests',s.model_requests]]);
metrics('details',[['Time limit',s.budget_seconds==null?null:clock(s.budget_seconds)],['Tool calls',s.tool_calls],['Agent messages',s.messages],['Reasoning records',s.reasoning_records],['Cost (USD)',s.cost_usd],['Input tokens',s.input_tokens],['Cached input',s.cached_tokens],['Output tokens',s.output_tokens],['Reasoning tokens',s.reasoning_tokens],['Simulator requests',s.requests],['Rejected actions',s.rejected],['Physics ticks',s.ticks],['Observations',s.frames],['Video files',s.videos]]);
$('summaryText').textContent=s.reason?readable(s.reason):'';
if(s.exception==='AgentTimeoutError')warnings.unshift('Harbor stopped the agent at the configured time limit. The verifier then scored the simulator state.');
else if(s.exception)warnings.unshift(String(s.exception));
if(s.unreturned_tool_calls?.length)warnings.push('The agent stopped with '+s.unreturned_tool_calls.length+' tool call(s) still awaiting a reply. See the tool and action logs below.');
for(const text of warnings.slice(0,6))$('notice').append(make('p',text));
if(warnings.length>6)$('notice').append(make('p',(warnings.length-6)+' additional warnings in the run files.'));
for(const [name,url] of Object.entries(links))$('files').append(anchor(name,url));
if(!Object.keys(links).length)$('files').textContent='No linked files.';
const total=duration??(chunks.length?chunks.at(-1).offset+chunks.at(-1).duration:0);
const available=total>0&&chunks.some(c=>Object.values(c.clips).some(([src])=>src));
for(const id of ['playback','watch','now'])$(id).hidden=!available;
const axis=simulation?'Simulation time':'Agent elapsed time';
$('seek').setAttribute('aria-label',axis);
$('player-title').textContent='Camera playback · '+axis.toLowerCase();
$('videoNote').textContent='Select a camera to enlarge it. '+(simulation?'Playback skips pauses while the agent plans.':'The views hold the last recorded image during pauses.');
$('eventNote').textContent=simulation?(total===0?'The simulation clock did not advance. Events are ordered by agent time.':'Events follow the agent clock. Several events can share a simulation time while the robot is paused.'):'Events follow the agent clock.';
$('events').classList.toggle('dual',simulation);
const players=[];
let part=-1,at=0,playing=false,prev=0,rate=1,raf=0;
function focusAngle(target){
  for(const p of players)p.button.setAttribute('aria-pressed',String(p===target));
}
function sync(p,force=false){
  const v=p.video,t=at-p.start;
  if(!p.src||t<0||v.error){
    v.pause();v.style.visibility='hidden';p.message.textContent=t<0?'Waiting for first image':'View unavailable';return;
  }
  v.style.visibility='visible';p.message.textContent='';
  if(v.readyState===0)return;
  if(force||Math.abs(v.currentTime-t)>.15)v.currentTime=Math.min(t,Math.max(0,v.duration-.000001));
  v.playbackRate=rate;
  if(playing&&v.paused&&!v.ended){
    v.play().catch(e=>{if(e.name!=='AbortError')$('issue').textContent='Playback is unavailable in this browser. Open the local MP4s in a video player.'});
  }else if(!playing&&!v.paused)v.pause();
}
function show(t,seek=false){
  at=Math.max(0,Math.min(t,total));
  const next=Math.max(0,chunks.findLastIndex(c=>c.offset<=at));
  if(next!==part){
    part=next;$('segment').value=part;$('clips').textContent='Open MP4 · ';
    for(const p of players){
      const [src,gap]=chunks[part].clips[p.camera]||[null,0];
      p.start=chunks[part].offset+gap;p.src=src;
      if(src)$('clips').append(anchor(readable(p.camera),src));
      p.video.pause();if(src)p.video.src=src;else p.video.removeAttribute('src');
      p.video.load();
    }
  }
  for(const p of players)sync(p,seek);
  $('seek').value=at;$('clock').textContent=clock(at)+' / '+clock(total);
  $('seek').setAttribute('aria-valuetext',axis+' '+clock(at));
}
function pause(){cancelAnimationFrame(raf);playing=false;$('play').textContent='Play';for(const p of players)p.video.pause()}
function update(ts){
  if(!playing)return;
  const next=at+(ts-prev)*rate/1000;prev=ts;
  if(next>=total)pause();
  show(next);
  if(playing)raf=requestAnimationFrame(update);
}
if(available){
  for(const [i,c] of chunks.entries())$('segment').add(new Option('Part '+(i+1)+'  ·  '+clock(c.offset)+' – '+clock(c.offset+c.duration),i));
  const cameras=[...new Set(chunks.flatMap(c=>Object.keys(c.clips)))];
  for(const camera of cameras){
    const button=make('button'),video=make('video'),message=make('small');
    video.muted=true;video.playsInline=true;video.preload='auto';
    button.setAttribute('aria-label','Enlarge '+readable(camera));
    button.append(video,make('label',readable(camera)),message);$('views').append(button);
    const p={camera,button,video,message};players.push(p);
    button.onclick=()=>focusAngle(p);
    video.onloadedmetadata=()=>sync(p,true);video.onerror=()=>sync(p);
  }
  focusAngle(players.find(p=>p.camera==='oblique')||players[0]);
  $('seek').max=total;$('seek').oninput=e=>show(Number(e.target.value),true);
  $('segment').onchange=e=>show(chunks[e.target.value].offset,true);
  $('speed').onchange=e=>{rate=Number(e.target.value);show(at)};
  $('play').onclick=()=>{if(playing){pause();return}playing=true;prev=performance.now();$('play').textContent='Pause';show(at>=total?0:at,true);raf=requestAnimationFrame(update)};
  show(0,true);
}
const kinds=[...new Set(events.map(e=>e[1]))].sort();
for(const k of kinds)$('kind').add(new Option(readable(k),k));
let filtered=[],shown=0;
function render(target=-1){
  const box=$('events');const stop=Math.min(filtered.length,Math.max(shown+100,target+1));
  for(;shown<stop;shown++){
    const [wall,kind,title,url,time]=filtered[shown],line=make('div');
    const t=eventTime(filtered[shown]);
    line.className='event';
    const seekable=available&&t!=null;
    const repeat=simulation&&t!=null&&shown>0&&eventTime(filtered[shown-1])===t;
    const ts=make(seekable?'button':'span',repeat?'↳':clock(t));
    ts.className=repeat?'mono repeat':'mono';
    ts.title=axis+' '+clock(t);
    ts.setAttribute('aria-label',(seekable?'Seek to ':'')+ts.title+' · '+(time||clock(wall)));
    if(seekable)ts.onclick=()=>{pause();show(t,true);select(line);$('playback').scrollIntoView({block:'start'})};
    line.append(ts);
    if(simulation){
      const real=make('span',clock(wall));real.className='mono';real.title=time||'';line.append(real);
    }
    const tag=make('span',kind);tag.className='kind '+kind;
    line.append(tag,make('p',title));if(url)line.append(anchor('Trace ↗',url));box.append(line);
  }
  $('more').hidden=shown>=filtered.length;
  $('count').textContent=fmt(shown)+' of '+fmt(filtered.length)+' events';
}
function select(line){$('events').querySelector('.active')?.classList.remove('active');line.classList.add('active')}
function filter(){
  const term=$('search').value.trim().toLowerCase(),kind=$('kind').value;
  filtered=events.filter(e=>(!kind||kind===e[1])&&e[2].toLowerCase().includes(term));
  const legend=make('div');legend.className='event legend';
  for(const label of [...(simulation?['Simulation']:[]),'Agent elapsed','Type','Event'])legend.append(make('span',label));
  $('events').replaceChildren(legend);$('events').scrollTop=0;shown=0;render();
  if(!filtered.length)$('events').textContent='No matching events.';
}
$('more').onclick=()=>render();$('search').oninput=filter;$('kind').onchange=filter;
$('now').onclick=()=>{
  if(!filtered.length)return;
  const near=filtered.findLastIndex(e=>eventTime(e)!=null&&eventTime(e)<=at);
  const index=near<0?0:filtered.findIndex(e=>eventTime(e)===eventTime(filtered[near]));
  if(index>=shown)render(index);
  const line=$('events').children[index+1];select(line);line.scrollIntoView({block:'center'});
};
filter();
</script></body></html>"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    run = parser.parse_args().directory
    print(build(run, json.loads((run / "summary.json").read_text(encoding="utf-8"))))
