#!/usr/bin/env python3
import json, os, html
from pathlib import Path
from datetime import date, timedelta
ROOT=Path(__file__).resolve().parents[1]; OUT=ROOT/'cards'; DATA=ROOT/'data/contributions.json'
OUT.mkdir(exist_ok=True); STATIC=os.getenv('STATIC','0')=='1'
BG='#f3f2ee'; INK='#111111'; MUTED='#77777b'; BLUE='#315bff'
SERIF="Georgia, 'Times New Roman', serif"; SANS='Arial, Helvetica, sans-serif'; MONO='ui-monospace, SFMono-Regular, Menlo, monospace'
def e(x): return html.escape(str(x))
def load(): return json.loads(DATA.read_text()) if DATA.exists() else {'total':None,'days':[]}
def start(w,h,title):
 return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img" aria-labelledby="title desc"><title id="title">{e(title)}</title><desc id="desc">Automatically generated GitHub profile activity card.</desc><defs><linearGradient id="shine"><stop offset="0" stop-color="#315bff" stop-opacity="0"/><stop offset=".5" stop-color="#fff" stop-opacity=".75"/><stop offset="1" stop-color="#315bff" stop-opacity="0"/></linearGradient><style>
.serif{{font-family:{SERIF}}}.sans{{font-family:{SANS}}}.mono{{font-family:{MONO}}}.ink{{fill:{INK}}}.muted{{fill:{MUTED}}}.blue{{fill:{BLUE}}}
.enter{{animation:enter .7s cubic-bezier(.2,.8,.2,1) both}}.rise{{transform-box:fill-box;transform-origin:center bottom;animation:rise .8s cubic-bezier(.2,.8,.2,1) both}}.tile{{transform-box:fill-box;transform-origin:center bottom;animation:tileIn .9s cubic-bezier(.18,.9,.25,1.2) both}}.sweep{{animation:sweep 5s ease-in-out infinite}}
@keyframes enter{{from{{opacity:0;transform:translateY(14px)}}to{{opacity:1;transform:translateY(0)}}}}@keyframes rise{{from{{transform:scaleY(.02);opacity:.35}}to{{transform:scaleY(1);opacity:1}}}}@keyframes tileIn{{0%{{opacity:0;transform:translateY(32px) rotate(2deg)}}70%{{opacity:1;transform:translateY(-4px) rotate(-.5deg)}}100%{{transform:translateY(0) rotate(0)}}}}@keyframes sweep{{0%,70%{{transform:translateX(-160%)}}100%{{transform:translateX(160%)}}}}@media(prefers-reduced-motion:reduce){{*,*::before,*::after{{animation:none!important;transition:none!important}}}}
</style></defs><rect width="{w}" height="{h}" rx="18" fill="{BG}"/>'''
def end(): return '</svg>'
def activity_labels(d):
 source=d.get('source','github_contributions')
 if source=='github_contributions': return 'GITHUB CONTRIBUTIONS','contributions'
 if source=='featured_public_repos': return 'FEATURED REPO COMMITS','commits'
 return 'PUBLIC COMMIT ESTIMATE','estimated commits'

def monthly_totals(days):
 totals={}
 for entry in sorted(days,key=lambda x:x['date']):
  month=entry['date'][:7]; totals[month]=totals.get(month,0)+entry['count']
 return sorted(totals.items())

def graph(d):
 days=sorted(d.get('days',[]),key=lambda x:x['date']); lookup={x['date']:x for x in days}
 first=date.fromisoformat(days[0]['date']) if days else None
 last=date.fromisoformat(days[-1]['date']) if days else None
 anchor=first-timedelta(days=(first.weekday()+1)%7) if first else None
 weeks=((last-anchor).days//7+1) if first else 53
 step=min(13,680/max(weeks,1)); size=min(10,step-2)
 colors=['#e4e4e1','#cbd5ff','#9db1ff','#6485ff',BLUE]
 cells=[]; labels=[]; month=None; last_label_x=-100
 for c in range(weeks):
  for r in range(7):
   day=anchor+timedelta(days=c*7+r) if anchor else None
   stamp=day.isoformat() if day else ''
   if days and stamp not in lookup: continue
   entry=lookup.get(stamp,{}); n=entry.get('count',0); level=0 if n==0 else 1 if n<=2 else 2 if n<=5 else 3 if n<=9 else 4
   if d.get('source')=='github_contributions':
    level={'NONE':0,'FIRST_QUARTILE':1,'SECOND_QUARTILE':2,'THIRD_QUARTILE':3,'FOURTH_QUARTILE':4}.get(entry.get('level'),level)
   x=35+c*step
   if day and day.strftime('%Y-%m')!=month:
    month=day.strftime('%Y-%m')
    if x-last_label_x>=28 and x<=725:
     labels.append(f'<text x="{x:.2f}" y="61" class="mono muted" font-size="9">{day.strftime("%b")}</text>'); last_label_x=x
   attr='' if STATIC else f'class="enter" style="animation-delay:{(c*7+r)*.006:.3f}s"'
   cells.append(f'<rect x="{x:.2f}" y="{70+r*15}" width="{size:.2f}" height="10" rx="2" fill="{colors[level]}" data-date="{stamp}" {attr}/>')
 source_label,_=activity_labels(d)
 out=start(760,215,'Every day, in blue — '+source_label)
 out+='<text x="35" y="39" class="serif ink" font-size="27">Every day, <tspan fill="#315bff" font-style="italic">in blue</tspan></text>'+f'<text x="725" y="38" text-anchor="end" class="mono muted" font-size="9" letter-spacing="1.1">{source_label}</text>'+''.join(labels)+''.join(cells)
 if not days:
  out+='<rect x="170" y="91" width="420" height="47" rx="9" fill="#f3f2ee" fill-opacity=".96" stroke="#d9d9d4"/><text x="380" y="110" text-anchor="middle" class="sans ink" font-size="13" font-weight="600">Awaiting public activity data</text><text x="380" y="127" text-anchor="middle" class="mono muted" font-size="9">CHECK PROFILE VISIBILITY TO ENABLE REFRESH</text>'
 if days: out+=f'<text x="35" y="190" class="mono muted" font-size="9">Through {e(last.isoformat())}</text>'
 out+='<text x="565" y="190" class="mono muted" font-size="9">less</text>'
 for i,c in enumerate(colors): out+=f'<rect x="{595+i*15}" y="180" width="11" height="11" rx="2" fill="{c}"/>'
 return out+'<text x="678" y="190" class="mono muted" font-size="9">more</text>'+end()

def day_label(n): return f'{n} day' + ('' if n==1 else 's')

def monthly(d):
 days=sorted(d.get('days',[]),key=lambda x:x['date']); months=monthly_totals(days)
 has=bool(days); official=d.get('source','github_contributions')=='github_contributions'; heading,noun=activity_labels(d)
 total=sum(x.get('count',0) for x in days) if has else None; active=sum(x.get('count',0)>0 for x in days); best=max((v for _,v in months),default=0); counts={x['date']:x.get('count',0) for x in days}
 cur=0; day=date.fromisoformat(days[-1]['date']) if has else date.min
 if has and counts.get(day.isoformat(),0)==0: day-=timedelta(days=1)
 while counts.get(day.isoformat(),0)>0: cur+=1; day-=timedelta(days=1)
 longest=run=0; prev=None
 for x in days:
  day=date.fromisoformat(x['date']); run=(run+1 if prev and day-prev==timedelta(days=1) else 1) if x.get('count',0)>0 else 0; longest=max(longest,run); prev=day
 busiest=max(days,key=lambda x:x.get('count',0),default={'count':0}).get('count',0)
 out=start(760,290,'Activity by month — '+noun)+f'<text x="34" y="38" class="mono muted" font-size="10" letter-spacing="1.1">{heading}</text>'
 out+=f'<text x="34" y="87" class="serif ink" font-size="35">{(format(total,",") if total is not None else "Awaiting data")} <tspan font-style="italic">{(noun if total is not None else "")}</tspan></text>'
 maxv=max(best,1); base=222; bh=105; step=450/max(len(months),1); bw=min(34,step-8)
 for i,(key,val) in enumerate(months):
  label=date.fromisoformat(key+'-01').strftime('%b'); h=max(3,bh*val/maxv); x=35+i*step; y=base-h; color=BLUE if val==best and val else INK; attr='' if STATIC else f'class="rise" style="animation-delay:{i*.07:.2f}s"'
  out+=f'<rect x="{x:.2f}" y="{y:.1f}" width="{bw:.2f}" height="{h:.1f}" rx="4" fill="{color}" data-month="{key}" data-count="{val}" {attr}/><text x="{x+bw/2:.2f}" y="244" text-anchor="middle" class="mono muted" font-size="9">{label}</text>'
  if val==best and val: out+=f'<text x="{x+bw/2:.2f}" y="{y-8:.1f}" text-anchor="middle" class="mono blue" font-size="10">{val:,}</text>'
 if has: out+=f'<text x="35" y="272" class="mono muted" font-size="9">{e(days[0]["date"])} to {e(days[-1]["date"])}</text>'
 out+='<path d="M500 28V263" stroke="#deded9"/>'
 if days:
  stats=[(day_label(cur),'current streak' if official else 'current commit streak'),(day_label(longest),'longest streak' if official else 'longest commit streak'),(day_label(active),'days with a contribution' if official else 'days with commits'),(str(busiest),'on the busiest day' if official else 'commits on the busiest day')]
 else:
  stats=[('—','current streak'),('—','longest streak'),('—','days with a contribution'),('—','on the busiest day')]
 for i,(v,lbl) in enumerate(stats):
  y=57+i*53; out+=f'<text x="525" y="{y}" class="serif ink" font-size="28">{e(v)}</text><text x="527" y="{y+17}" class="sans muted" font-size="11">{e(lbl)}</text>'
  if i<3: out+=f'<path d="M525 {y+28}H725" stroke="#deded9"/>'
 return out+end()

def tile(kicker,headline,body,color,fg,delay):
 attr='' if STATIC else f'class="tile" style="animation-delay:{delay}s"'
 return start(240,180,kicker)+f'''<g {attr}><rect width="240" height="180" rx="15" fill="{color}"/><text x="20" y="28" class="mono" fill="{fg}" font-size="10" letter-spacing="1.4">{e(kicker)}</text><text x="20" y="87" class="serif" fill="{fg}" font-size="30" font-style="italic">{e(headline)}</text><text x="20" y="119" class="sans" fill="{fg}" font-size="12">{e(body[0])}</text><text x="20" y="137" class="sans" fill="{fg}" font-size="12">{e(body[1])}</text><text x="214" y="28" class="sans" fill="{fg}" font-size="17">↗</text><rect width="240" height="180" rx="15" fill="url(#shine)" opacity=".24" class="sweep"/></g>'''+end()
def project(title,lines,meta,color,delay):
 attr='' if STATIC else f'class="enter" style="animation-delay:{delay}s"'
 return start(360,170,title)+f'''<g {attr}><rect width="360" height="170" rx="15" fill="{BG}" stroke="#deded9"/><rect x="20" y="22" width="7" height="7" rx="2" fill="{color}"/><text x="38" y="30" class="sans ink" font-size="16" font-weight="600">{title}</text><text x="20" y="69" class="sans" fill="#555" font-size="12">{lines[0]}</text><text x="20" y="87" class="sans" fill="#555" font-size="12">{lines[1]}</text><text x="20" y="143" class="mono muted" font-size="10">{meta}</text><path d="M320 24h12m-5 -5l5 5l-5 5" fill="none" stroke="{color}" stroke-width="1.4"/></g>'''+end()
def main():
 d=load(); (OUT/'contributions.svg').write_text(graph(d)); (OUT/'monthly.svg').write_text(monthly(d))
 (OUT/'build.svg').write_text(tile('BUILD','Software',['Products, apps &','useful tools',],BLUE,'#fff',.1))
 (OUT/'agents.svg').write_text(tile('AGENTS','Applied AI',['Agent workflows &','intelligent systems'],'#ef382c','#fff',.25))
 (OUT/'learn.svg').write_text(tile('LEARN','Engineering',['Fundamentals, craft','& constant learning'],'#ffc928','#151515',.4))
 (OUT/'auto.svg').write_text(project('AUTO — AI Orchestrator',['Task routing and structured','workflow orchestration.'],'Python · AI agents',BLUE,.1))
 (OUT/'campusresolve.svg').write_text(project('CampusResolve AI',['AI-assisted campus incident','triage and resolution workflows.'],'Applied AI · Product','#ef382c',.2))
 (OUT/'reprise.svg').write_text(project('RepRise',['Native Android habit tracker','built with modern Kotlin.'],'Kotlin · Android','#d6a800',.3))
if __name__=='__main__': main()
