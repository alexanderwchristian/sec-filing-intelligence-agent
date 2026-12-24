"""Build the two public pages from saved results. No network and no model calls.

docs/index.html  the fund brief, from examples/fund_brief_snapshot.json
docs/evals.html  how it was tested, from evals/fund/*.json
"""
from __future__ import annotations

from collections import Counter
from difflib import SequenceMatcher
from html import escape
import json
from pathlib import Path
import re
from urllib.parse import quote as url_quote

from .fund_brief import CSS as BRIEF_CSS
from .model_eval import KEYWORD, PRICES
from .universe import load_snapshots

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = ROOT / "examples" / "fund_brief_snapshot.json"
FUND_EVALS = ROOT / "evals" / "fund"
REPO = "https://github.com/alexanderwchristian/sec-filing-intelligence-agent"
NAMES = {"claude-opus-5-6": "Claude Opus 5.6", "claude-sonnet-5-6": "Claude Sonnet 5.6",
         "claude-haiku-5-5": "Claude Haiku 5.5", "gpt-6.3-astra": "GPT-6.3 Astra", "gpt-6.2-sol": "GPT-6.2 Sol",
         "gpt-6-luna": "GPT-6 Luna", KEYWORD: "Keyword rules (no AI)"}
assert set(PRICES) < set(NAMES)

CSS = BRIEF_CSS + """
main{max-width:860px}nav{display:flex;gap:20px;flex-wrap:wrap;font-size:15px;font-weight:600;margin-bottom:34px}nav a{text-decoration:none}nav a[aria-current]{color:var(--ink)}
h1{font-size:clamp(28px,5vw,40px);letter-spacing:-.02em;margin-bottom:10px}.lede{font-size:18px;max-width:62ch}
.flow{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:24px 0}.flow div{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px;font-size:14px;color:var(--muted)}.flow b{display:block;font-size:30px;line-height:1.2;color:var(--ink)}
.flow div:last-child b{color:var(--hot)}.note{border-left:3px solid var(--accent);padding:2px 0 2px 14px;margin:18px 0;color:var(--muted);font-size:15px}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:15px;margin:12px 0}th,td{text-align:left;padding:9px 12px 9px 0;border-bottom:1px solid var(--line);vertical-align:top}td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
.prose p,.prose li{max-width:68ch}.prose h2{margin-top:40px}footer{margin-top:48px;padding-top:18px;border-top:1px solid var(--line);color:var(--muted);font-size:14px}
"""


def _page(title: str, current: str, body: str) -> str:
    links = "".join(f'<a href="{href}"{" aria-current=page" if href == current else ""}>{label}</a>'
                    for href, label in (("index.html", "Demo"), ("evals.html", "How I tested it"), (REPO, "Code on GitHub")))
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>{escape(title)}</title><style>{CSS}</style></head><body><main><nav>{links}</nav>{body}"
            "<footer>Independent personal project using public SEC filings. Not affiliated with the SEC or any fund company. "
            "Not investment advice.</footer></main></body></html>\n")


# Shown as adjustable estimates. Nothing here is a measured saving.
VALUE = {"hours": 3.5, "review": 0.5, "salary": 150_000}
WEEKS, WORK_HOURS, RUNS_PER_YEAR = 52, 2080, 260
TABS = (("now", "Needs attention", "Takes effect within 30 days, or took effect in the last 7."),
        ("new", "New", "Published in the last 30 days."),
        ("later", "Coming later", "Stays here until it takes effect."),
        ("noted", "Worth noting", "Lower priority. Useful as questions for the fund manager."),
        ("archive", "Past year", "Material changes that no longer need attention."))

DASHBOARD_CSS = """
main{max-width:1040px}.value{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 18px;margin:0 0 18px}.value p{margin:0;font-size:16px}.value label{font-size:14px;color:var(--muted);display:grid;gap:4px}
.value form{display:flex;gap:18px;flex-wrap:wrap;margin:12px 0}.value input{width:130px}input,select{font:inherit;font-size:15px;color:var(--ink);background:var(--card);border:1px solid var(--line);border-radius:7px;padding:8px 10px;min-height:40px}
.tabs{display:flex;gap:4px;overflow-x:auto;border-bottom:1px solid var(--line);margin-top:28px}.tabs button{font:inherit;font-weight:600;font-size:15px;white-space:nowrap;color:var(--muted);background:none;border:0;border-bottom:3px solid transparent;padding:10px 12px;cursor:pointer}
.tabs button[aria-selected=true]{color:var(--ink);border-color:var(--accent)}.count{font-weight:400;font-variant-numeric:tabular-nums}
.filters{display:flex;gap:10px;flex-wrap:wrap;margin:16px 0 8px}.filters select,.filters input{flex:1 1 150px;min-width:0}
.row{background:var(--card);border:1px solid var(--line);border-radius:9px;margin:8px 0}.row>button{all:unset;box-sizing:border-box;width:100%;display:grid;grid-template-columns:minmax(0,1fr) auto;gap:2px 14px;padding:12px 16px;cursor:pointer}
.row>button:hover{background:color-mix(in srgb,var(--accent) 6%,transparent)}.row strong{font-size:15.5px}.fund{display:flex;gap:6px 10px;align-items:center;flex-wrap:wrap}.ticker{font-size:12.5px;font-weight:700;letter-spacing:.03em;border:1px solid var(--line);border-radius:5px;padding:1px 6px;color:var(--muted)}
.tag{font-size:12.5px;font-weight:700;border-radius:5px;padding:2px 8px;background:var(--c-bg);color:var(--c-ink)}.banner{display:none;font-size:14px;font-weight:700;background:var(--c-bg);color:var(--c-ink);padding:8px 16px;border-radius:8px 8px 0 0}.open .banner{display:block}.open .tag{display:none}
[data-c]{--c-bg:#e6e9ea;--c-ink:#3b4a4e}[data-c=fees_expenses]{--c-bg:#fdebc8;--c-ink:#6e4700}[data-c=portfolio_manager],[data-c=adviser]{--c-bg:#d9e8fb;--c-ink:#174a86}[data-c=investment_strategy],[data-c=investment_objective]{--c-bg:#d5efe2;--c-ink:#0d553d}[data-c=benchmark]{--c-bg:#e8e0fa;--c-ink:#4d3394}[data-c=fund_lifecycle],[data-c=share_class]{--c-bg:#fbdcd6;--c-ink:#8a2a15}
@media(prefers-color-scheme:dark){[data-c]{--c-bg:#33444a;--c-ink:#dce5e6}[data-c=fees_expenses]{--c-bg:#4d3a12;--c-ink:#ffdf9e}[data-c=portfolio_manager],[data-c=adviser]{--c-bg:#1d3a5c;--c-ink:#c3dcfb}[data-c=investment_strategy],[data-c=investment_objective]{--c-bg:#174435;--c-ink:#b4ead2}[data-c=benchmark]{--c-bg:#3b2f63;--c-ink:#dccffb}[data-c=fund_lifecycle],[data-c=share_class]{--c-bg:#5a281d;--c-ink:#ffcabd}}
.pair del,.pair ins{text-decoration:none;border-radius:3px;background:#f8d9d3}.pair ins{background:#cdebd8}@media(prefers-color-scheme:dark){.pair del{background:#5e2c26}.pair ins{background:#1d4f3a}}.none{color:var(--muted);font-style:italic}
.evidence{border:1px solid var(--line);border-radius:8px;margin-top:10px}.evidence>summary{padding:10px 12px}.evidence .in{padding:0 12px 12px}.excerpt{background:var(--bg);border-radius:6px;padding:12px 14px;font-family:Georgia,"Times New Roman",serif;font-size:15.5px;line-height:1.6;white-space:pre-line;overflow-wrap:anywhere;color:var(--muted)}.excerpt mark{background:#ffe58a;color:#1c1c1c;border-radius:2px;padding:1px 0}
.go{display:inline-block;background:var(--accent);color:var(--card);font-weight:600;text-decoration:none;border-radius:7px;padding:9px 14px;margin:12px 0 6px}.brief{grid-column:1/-1;color:var(--muted);font-size:14.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.open{border-color:var(--accent)}.open .brief{white-space:normal;color:var(--ink);font-size:16px}.detail{padding:0 16px 16px}.pair{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin:8px 0}.pair div{border:1px solid var(--line);border-radius:8px;padding:10px 12px;font-size:14.5px;overflow-wrap:anywhere}.pair b{display:block;font-size:13px;color:var(--muted)}
.when{white-space:nowrap}.hot .when{color:var(--hot)}:is(button,input,select,a,summary):focus-visible{outline:3px solid #cc8d23;outline-offset:2px}td button{all:unset;color:var(--accent);font-weight:600;cursor:pointer}
@media(max-width:560px){.pair{grid-template-columns:1fr}.row>button{grid-template-columns:1fr}.when{white-space:normal}}
"""

DASHBOARD_JS = r"""
const data=JSON.parse(document.getElementById('data').textContent),$=id=>document.getElementById(id);
let tab='now',open=0;
function el(tag,text,cls){const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n}
function matches(a){const q=$('search').value.trim().toLowerCase();
 return(!$('fund').value||a.tickers.includes($('fund').value))&&(!$('form').value||a.filings.some(f=>f.form===$('form').value))&&(!$('type').value||a.category===$('type').value)
  &&(!q||[a.title,a.description,a.old,a.new,a.context.quote].join(' ').toLowerCase().includes(q))}
function sorted(list){const by=$('sort').value,l=[...list];
 if(by==='newest')l.sort((a,b)=>b.published.localeCompare(a.published));if(by==='fund')l.sort((a,b)=>a.title.localeCompare(b.title));return l}
function side(label,parts,tag,empty){const c=el('div');c.append(el('b',label));if(parts.length===1&&!parts[0][0])c.append(el('span',empty,'none'));
 else for(const[t,changed]of parts)c.append(changed?el(tag,t):t);return c}
function detail(a){const d=el('div',null,'detail'),p=el('div',null,'pair');
 p.append(side('Before',a.before,'del',a.compared?'Not in the earlier filing':'The filing does not say what it was before'),
  side('After',a.after,'ins',a.compared?'No longer in the filing':'No longer applies'));d.append(p);
 const e=el('details',null,'evidence'),i=el('div',null,'in'),x=el('div',null,'excerpt');e.open=true;e.append(el('summary','Evidence: where this appears in the filing'));
 x.append(a.context.before,el('mark',a.context.quote),a.context.after);i.append(x);
 const l=el('a','Open the filing at this passage','go');l.href=a.source.url;l.target='_blank';l.rel='noopener';i.append(l);
 i.append(el('p','Opens '+(a.source.earlier?'the earlier filing, because this text was removed: ':'')+a.source.form+' filed '+a.source.filed+' on SEC.gov. Most browsers jump to the passage and highlight it. If yours does not, search the page for the highlighted words above.','muted'));
 const m=el('p',null,'muted');m.append('Published '+a.published+' · Effective '+(a.effective||'not stated')+(a.moved?' · Date changed from '+a.moved:''));
 if(a.filings.length>1){m.append(' · Identified in '+a.filings.length+' filings: ');a.filings.forEach((f,n)=>{const k=el('a',f.form+' filed '+f.filed);k.href=f.url;k.target='_blank';k.rel='noopener';if(n)m.append(', ');m.append(k)})}
 e.append(i);d.append(m,e);return d}
function rows(){const box=$('list');box.replaceChildren();const list=sorted(data.items[tab].filter(matches));
 if(!list.length){box.append(el('p','No changes match. Try another tab or clear the filters.','muted'));return}
 list.forEach((a,i)=>{const r=el('article',null,'row'+(i===open?' open':'')+(tab==='now'?' hot':'')),b=el('button'),f=el('span',null,'fund');r.dataset.c=a.category;r.append(el('div',a.label,'banner'));a.tickers.forEach((t,n)=>f.append(el('strong',a.names[n]),el('span',t,'ticker')));f.append(el('span',a.label,'tag'));b.type='button';b.setAttribute('aria-expanded',i===open);
  b.append(f,el('span',a.note,'when'),el('span',a.description,'brief'));
  b.onclick=()=>{open=open===i?-1:i;rows();box.querySelectorAll('.row>button')[i].focus()};r.append(b);if(i===open)r.append(detail(a));box.append(r)})}
function funds(){const box=$('list');box.replaceChildren();const wrap=el('div',null,'scroll'),t=el('table'),h=el('tr');['Fund','Needs attention','New','Coming later','Worth noting','Past year'].forEach((x,i)=>h.append(el('th',x,i?'n':'')));t.append(h);
 const n=(k,f)=>data.items[k].filter(a=>a.tickers.includes(f)).length;
 [...data.funds].sort((a,b)=>n('now',b[0])-n('now',a[0])||n('new',b[0])-n('new',a[0])||a[1].localeCompare(b[1])).forEach(([f,name])=>{const r=el('tr'),c=el('td');c.append(name+' ('+f+')');r.append(c);
  ['now','new','later','noted','archive'].forEach(k=>{const v=n(k,f),d=el('td',v?null:'–','n');if(v){const b=el('button',v);b.setAttribute('aria-label',v+' for '+name);b.onclick=()=>{clear();$('fund').value=f;show(k)};d.append(b)}r.append(d)});t.append(r)});wrap.append(t);box.append(wrap)}
function clear(){for(const id of['fund','form','type','search'])$(id).value=''}
function render(){const by=tab==='funds';$('filters').hidden=by;$('hint').textContent=by?'Select a number to see those changes.':data.hints[tab];
 document.querySelectorAll('[data-tab]').forEach(b=>{const k=b.dataset.tab;b.setAttribute('aria-selected',k===tab);b.tabIndex=k===tab?0:-1;if(k!=='funds')b.querySelector('.count').textContent=data.items[k].filter(matches).length});
 by?funds():rows()}
function show(k){tab=k;open=k==='now'||k==='later'?0:-1;render()}
document.querySelectorAll('[data-tab]').forEach((b,i,all)=>{b.onclick=()=>show(b.dataset.tab);b.onkeydown=e=>{const step={ArrowRight:1,ArrowLeft:-1}[e.key];if(step){const n=all[(i+step+all.length)%all.length];show(n.dataset.tab);n.focus()}}});
for(const id of['fund','form','type','sort'])$(id).onchange=()=>{open=-1;render()};$('search').oninput=()=>{open=-1;render()};$('clear').onclick=()=>{clear();show(tab)};
function worth(){const h=Math.max(0,(+$('hours').value||0)-(+$('review').value||0))*data.weeks,m=x=>'$'+Math.round(x).toLocaleString('en-US');
 $('saved').textContent=Math.round(h)+' hours';$('worth').textContent=m(h*(+$('salary').value||0)/data.workHours)}
for(const id of['hours','review','salary'])$(id).oninput=worth;$('assumptions').onsubmit=e=>e.preventDefault();worth();render();
"""


def quote_link(url: str, quote: str) -> str:
    """A link that opens the filing scrolled to the quote, in browsers that support text fragments.

    Others open the filing at the top. Only the first and last few words are used,
    because long exact matches break easily on a filing's formatting.
    """
    lines = [line for line in quote.split("\n") if line.strip()]
    first, last = lines[0].split(), lines[-1].split()

    def code(words):
        return url_quote(" ".join(words), safe="").replace("-", "%2D")
    if len(lines) == 1 and len(first) <= 3:
        return f"{url}#:~:text={code(first)}"
    link = f"{url}#:~:text={code(first[:4])},{code(last[-4:])}"
    if quote.rstrip()[-1] not in ".;:)\u201d\"":
        # Probably a table row. A match cannot start across two cells, so offer shorter ends too.
        link += f"&text={code(first[:2])},{code(last[-2:])}&text={code(first[:2])}"
    return link


def marked(old: str | None, new: str | None) -> tuple[list, list]:
    """Before and after as [text, is_changed] pieces. Unrelated texts are left unmarked."""
    a, b = (re.findall(r"\s+|[^\s]+", x or "") for x in (old, new))
    match = SequenceMatcher(None, a, b, autojunk=False)
    if not old or not new or match.ratio() < 0.35:
        return [[old or "", False]], [[new or "", False]]
    left, right = [], []
    for op, i, j, k, m in match.get_opcodes():
        if j > i:
            left.append(["".join(a[i:j]), op != "equal"])
        if m > k:
            right.append(["".join(b[k:m]), op != "equal"])
    return left, right


def _item(a: dict, names: dict) -> dict:
    before, after = marked(a["old_value"], a["new_value"])
    source = a["quote_source"]
    return {"before": before, "after": after, "compared": a["compared_with"], "context": a["context"],
            "source": {**source, "url": quote_link(source["url"], a["context"]["quote"])}, "names": [names[t] for t in a["tickers"]],
            "tickers": a["tickers"], "title": "; ".join(f"{names[t]} ({t})" for t in a["tickers"]),
            "category": a["category"], "label": a["category"].replace("_", " ").capitalize(), "note": a["note"],
            "description": a["description"], "old": a["old_value"], "new": a["new_value"],
            "published": a["first_published"], "effective": a["effective_date"], "moved": a["previous_date"],
            "filings": [{"form": f["form"], "filed": f["filed"], "url": f["source_url"]} for f in a["filings"]]}


def yearly_value(hours: float, review: float, salary: float) -> tuple[float, float]:
    saved = max(0, hours - review) * WEEKS
    return saved, saved * salary / WORK_HOURS


def brief_page(report: dict) -> str:
    sections, funds = report["sections"], report["funds"]
    names = {f["ticker"]: f["name"] for f in load_snapshots()[1]}
    items = {k: [_item(a, names) for a in sections[k] if k != "archive" or a["significance"] == "material"] for k, _, _ in TABS}
    everything = [i for group in items.values() for i in group]
    filings = sum(f["filings_read"] for f in funds.values())
    found = sum(f["changes_found"] for f in funds.values())
    saved, worth = yearly_value(**VALUE)
    payload = json.dumps({"items": items, "hints": {k: h for k, _, h in TABS}, "funds": [[t, names[t]] for t in funds],
                          "weeks": WEEKS, "workHours": WORK_HOURS}, ensure_ascii=False).replace("</", "<\\/")

    def options(first, pairs):
        return f'<option value="">{first}</option>' + "".join(f'<option value="{escape(v)}">{escape(t)}</option>' for v, t in pairs)
    tabs = "".join(f'<button role="tab" type="button" data-tab="{k}" aria-controls="list" aria-selected="{str(k == "now").lower()}">{t} '
                   f'<span class="count">{len(items[k])}</span></button>' for k, t, _ in TABS)
    gaps = [f"{names.get(t, t)}: {p}" for t, f in funds.items() for p in f["problems"]]
    gaps.append(f"{sum(f['out_of_scope'] for f in funds.values())} changes to risk wording were found and left out, because risk is out of scope")
    gaps.append(f"{sum(f['partly_read'] for f in funds.values())} long filings were read only where they name the fund")
    body = f"""<style>{DASHBOARD_CSS}</style>
<h1>What changed in these funds, and what needs attention now?</h1>
<p class="lede">Important fund changes are easy to miss in long SEC filings. This tool reads the filings, finds what changed, and puts what matters today first, with a quote for every claim.</p>
<div class="flow"><div><b>{len(funds)}</b>funds covered</div><div><b>{filings}</b>filings read</div><div><b>{found}</b>changes found</div><div><b>{len(items["now"])}</b>need attention now</div></div>
<section class="value" aria-label="Estimated value"><p>Estimated value per analyst: <strong id="saved">{saved:.0f} hours</strong> and <strong id="worth">${worth:,.0f}</strong> a year, for about ${report["cost_usd"] * RUNS_PER_YEAR:.0f} in model costs.</p>
<details><summary>Change the assumptions</summary><form id="assumptions"><label>Hours a week today<input id="hours" type="number" min="0" max="60" step="0.5" value="{VALUE["hours"]}"></label>
<label>Hours a week with the tool<input id="review" type="number" min="0" max="60" step="0.5" value="{VALUE["review"]}"></label><label>Analyst salary ($)<input id="salary" type="number" min="0" step="5000" value="{VALUE["salary"]}"></label></form>
<p class="muted">These are my estimates, not measured savings. Model cost assumes one ${report["cost_usd"]:.2f} run each weekday for {len(funds)} funds. Salary excludes benefits.</p></details></section>
<p class="note">Saved run on real SEC filings from {report["today"]}, so timing is as of that date. Found by {escape(NAMES[report["model"]])}. Code checks each quote against the filing. An analyst should still confirm each change.</p>
<div class="tabs" role="tablist" aria-label="Changes by priority">{tabs}<button role="tab" type="button" data-tab="funds" aria-controls="list" aria-selected="false">By fund</button></div>
<div class="filters" id="filters"><select id="fund" aria-label="Fund">{options("All funds", sorted(((t, f"{names[t]} ({t})") for t in funds), key=lambda x: x[1]))}</select>
<select id="type" aria-label="Change type">{options("All change types", sorted({(i["category"], i["label"]) for i in everything}))}</select>
<select id="form" aria-label="Filing type">{options("All filing types", [(f, {"497K": "Summary prospectus (497K)", "497": "Supplement (497)"}.get(f, f)) for f in sorted({x["form"] for i in everything for x in i["filings"]})])}</select>
<select id="sort" aria-label="Sort"><option value="">Sort by priority</option><option value="newest">Newest first</option><option value="fund">Fund name</option></select>
<input id="search" type="search" placeholder="Search" aria-label="Search changes"><button type="button" id="clear" style="font:inherit;background:none;border:0;color:var(--accent);cursor:pointer">Clear</button></div>
<p class="muted" id="hint"></p><div id="list" role="tabpanel" aria-live="polite"></div>
<details style="margin-top:28px"><summary>What this may have missed</summary><ul>{"".join(f"<li>{escape(g)}</li>" for g in gaps)}</ul></details>
<noscript><p>This dashboard needs JavaScript.</p></noscript><script id="data" type="application/json">{payload}</script><script>{DASHBOARD_JS}</script>"""
    return _page("Fund changes from SEC filings", "index.html", body)


def _percent(value) -> str:
    return "n/a" if value is None else f"{value:.0%}"


def evals_page(results: dict, disagreements: list[dict], agreed: list[dict]) -> str:
    rows = "".join(
        f'<tr><td>{escape(NAMES[m["model"]])}</td><td class="n">{_percent(m["recall"])}</td><td class="n">{_percent(m["precision"])}</td>'
        f'<td class="n">{_percent(m["upcoming_recall"])}</td><td class="n">{m["median_seconds"]:.1f}s</td><td class="n">${m["cost_usd"]:.2f}</td></tr>'
        for m in sorted(results["models"], key=lambda m: (m["model"] == KEYWORD, -(m["recall"] or 0), -(m["precision"] or 0), m["cost_usd"])))
    keyword = next(m for m in results["models"] if m["model"] == KEYWORD)
    scored = [d for d in disagreements if not d["risk_text"]]
    verdicts = Counter(d["verdict"] for d in scored)
    labeled = [a for a in agreed if a["verdict"]]
    if labeled:
        ok = Counter(a["verdict"] for a in labeled)
        both = (f"<p><strong>When both models flagged a change, I agreed it was material {ok['material']} of {len(labeled)} times</strong> "
                f"({ok['material'] / len(labeled):.0%}). I marked {ok['worth_noting']} more as worth noting. "
                "I reviewed a varied selection of these, not a random sample.</p>"
                "<p>So agreement between two models is a useful signal, and a change only one model reports deserves more doubt.</p>")
    else:
        both = f"<p>I am still reviewing {len(agreed)} changes that both models flagged.</p>"
    body = f"""<div class="prose"><h1>How I tested it</h1>
<p class="lede">For a fund analyst, missing a real change costs far more than reading one extra line. So I put recall first: of the changes that matter, how many does the tool catch?</p>
<h2>1. Decide what counts</h2>
<p>AI drafted the practice cases and their labels. I reviewed every one, changed the ones I disagreed with, and wrote down what counts:</p>
<div class="scroll"><table><tr><th>Material</th><td>Fees, waivers ending, managers, strategy, limits, index, minimum investment, fund name, closing or merging</td></tr>
<tr><th>Worth noting</th><td>Very small expense moves, routine waiver extensions, updated returns, board changes</td></tr>
<tr><th>Leave out</th><td>Rewording, broker-specific sales charge rules, index brand renames</td></tr>
<tr><th>Out of scope</th><td>Risk wording. It can matter, but I kept this proof of concept focused</td></tr></table></div>
<h2>2. Compare models on the same practice cases</h2>
<p>{results['cases']} fictional cases, {results['repeats']} runs each, with the same prompt, output format and effort for every model. Code does the scoring, so no AI grades another AI.</p>
<div class="scroll"><table><thead><tr><th>Model</th><th class="n">Recall</th><th class="n">Precision</th><th class="n">Upcoming changes caught</th><th class="n">Median time</th><th class="n">Total cost</th></tr></thead><tbody>{rows}</tbody></table></div>
<p>The rules-only version caught {_percent(keyword['recall'])} of material changes, which is why the tool uses a model. The AI models score close together because these cases are short and the prompt was written with their rules in mind. This shows the approach works. It does not predict results on real filings.</p>
<p>The demo uses Claude Haiku 5.5, a low-cost model that caught every material practice case. The gap to GPT-6 Luna is a single case, so I would not call it a clear winner.</p>
<h2>3. Check it on real filings</h2>
<p>I ran two low-cost models on real filings for 20 funds and reviewed what they flagged.</p>
<p><strong>When only one model flagged a change, I agreed it was material {verdicts['material']} of {len(scored)} times.</strong> I left out {verdicts['leave_out']}. Most were fine print, so I turned those verdicts into rules.</p>
{both}
<h2>What testing changed</h2>
<ul><li><strong>The answer key was wrong once.</strong> The models flagged a new high-yield bond allowance that the draft labels had missed. I agreed with them, and the label was corrected.</li>
<li><strong>The scoring was unfair once.</strong> It penalized models for reporting that total expenses rose along with the management fee. That was true, so the scoring was fixed.</li>
<li><strong>Real filings exposed noise that practice cases did not.</strong> One Vanguard board notice appeared separately for five funds. It now appears once.</li>
<li><strong>Dates needed their own logic.</strong> An upcoming change stays visible until a week after it takes effect, however old the filing is.</li></ul>
<h2>What I have not proven</h2>
<ul><li>Recall on real filings. That needs someone to read whole filings and list every change.</li>
<li>That the labels hold up with other analysts. One person reviewed them.</li>
<li>That it covers everything. It reads summary prospectuses and supplements, not full prospectuses.</li></ul>
<h2>What I would build next</h2>
<ul><li><strong>Feedback in the product.</strong> Let analysts open the filing, challenge the evidence, and mark a change material, worth noting or leave out. Each verdict becomes a new test case.</li>
<li><strong>Checks that run by themselves.</strong> Rescore the tool on a schedule and whenever a model or filing format changes, and raise an alert if recall drops.</li>
<li><strong>Define your own change type.</strong> Describe something new to look for, label a few examples, and see its recall, precision and cost before turning it on.</li>
<li><strong>Ask a question.</strong> Chat about a fund, filing or change, with every answer quoting the filing.</li></ul>
<p><a href="{REPO}/tree/main/evals/fund">See the cases, labels and results</a></p></div>"""
    return _page("How I tested the fund brief", "evals.html", body)


def build(out: Path = ROOT / "docs") -> None:
    def load(path):
        return json.loads(path.read_text(encoding="utf-8"))
    (out / "index.html").write_text(brief_page(load(SNAPSHOT)), encoding="utf-8")
    (out / "evals.html").write_text(evals_page(load(FUND_EVALS / "results.json"),
                                               load(FUND_EVALS / "real_disagreements.json")["items"],
                                               load(FUND_EVALS / "real_agreed.json")["items"]), encoding="utf-8")


if __name__ == "__main__":
    build()
