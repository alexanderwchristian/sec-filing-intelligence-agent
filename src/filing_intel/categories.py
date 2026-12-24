"""Form-specific, evidence-grounded candidate detectors for US SEC fund and stock filings.

These deterministic detectors produce review candidates, NEVER verified material
events. Semantic LLM investigation is a separate stage.
"""
from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
import re

from bs4 import BeautifulSoup

from .intel_store import stable_id, utcnow


# The category registry makes each specialist detector independently testable.
FUND_DETECTORS = {
    "portfolio_manager": r"\b(?:portfolio managers?|portfolio management team|managed by)\b",
    "benchmark": r"\b(?:benchmarks?(?: index)?|performance index|tracking index|underlying index)\b",
    "fees_expenses": r"\b(?:management fees?|advisory fees?|net expenses?|gross expenses?|expense ratios?|annual fund operating expenses|fee waivers?)\b",
    "investment_objective": r"\b(?:investment objectives?|seeks to (?:achieve|provide|track)|investment goal)\b",
    "investment_strategy": r"\b(?:investment strateg(?:y|ies)|invests at least|principal risks?)\b",
    "fund_lifecycle": r"\b(?:liquidat(?:e|es|ed|ion|ing)|merg(?:e|er|ers|ed|ing)|reorganiz(?:e|ed|ing|ation|ations)|closed to new investors|terminate the fund|launch(?:es|ed)? the fund)\b",
    "share_class": r"\b(?:share class(?:es)?|class [A-Z] shares|institutional class|investor class|class-specific expense)\b",
}
STOCK_DETECTORS = {
    "financial_performance": r"\b(?:net sales|net revenue|total revenue|net income|earnings per share|operating income|gross margin|operating cash flow)\b",
    "risk_disclosure": r"\b(?:risk factors?|material risks?|cybersecurity|litigation|going concern|material weakness(?:es)?)\b",
    "management_governance": r"\b(?:chief executive officer|chief financial officer|board of directors|directors? resign(?:s|ed|ation)?|appointed as|executive officers?)\b",
    "liquidity_financing": r"\b(?:liquidity|credit facilit(?:y|ies)|senior notes|debt covenants?|convertible notes|equity offering|common stock offering)\b",
    "guidance": r"\b(?:financial guidance|full.year outlook|earnings guidance|revenue outlook|forward.guidance)\b",
    "corporate_event": r"\b(?:merger agreement|agreement and plan of merger|acquisition agreement|acquir(?:e|ed|ing) .* company|material definitive agreement|bankruptcy|restructur(?:e|ed|ing|ings))\b",
}
FORM_FAMILIES = {
    "10-K": "annual", "10-K/A": "annual_amendment",
    "10-Q": "quarterly", "10-Q/A": "quarterly_amendment",
    "8-K": "current", "8-K/A": "current_amendment",
    "N-1A": "fund_prospectus", "485APOS": "fund_prospectus",
    "485BPOS": "fund_prospectus", "497": "fund_supplement", "497K": "fund_supplement",
    "N-14": "fund_reorganization",
}
STOCK_FORMS = frozenset(k for k in FORM_FAMILIES if k.startswith(("10-","8-")))
FUND_FORMS = frozenset(FORM_FAMILIES) - STOCK_FORMS
HIGH_PRIORITY = frozenset({"fees_expenses","portfolio_manager","fund_lifecycle",
                          "financial_performance","corporate_event","liquidity_financing"})
MAX_MATCHES_PER_CATEGORY = 160
MAX_EVENTS_PER_DOCUMENT = 700


@dataclass(frozen=True)
class EvidenceSlice:
    quote: str
    offset: int


MIN_PASSAGE=28
_BLOCK_TAGS=("p","div","li","h1","h2","h3","h4","h5","h6","table")


def canonical_text(value: str) -> str:
    """Normalize SEC HTML for stable, inspectable character offsets.

    Block elements end with a newline, so a table or heading without closing
    punctuation stays apart from the next passage. Everything inside a table
    stays on one line, which keeps each fee label beside its value.
    """
    from .parser import as_plain_text
    if re.search(r"<html|<body|</p>",value,re.I):
        soup=BeautifulSoup(value,"html.parser")
        for tag in soup.find_all(_BLOCK_TAGS):
            if tag.find_parent("table") is None:
                tag.insert_before("\x1e")
                tag.insert_after("\x1e")
        value=str(soup)
    blocks=as_plain_text(value).split("\x1e")
    clean=(re.sub(r"\s+"," ",re.sub(r"[\x00-\x1f]"," ",b)).strip() for b in blocks)
    return "\n".join(b for b in clean if b)


_TITLE_BEFORE=re.compile(r"\b(?:Mr|Ms|Mrs|Dr)\.$")


def _sentences(text: str) -> list[EvidenceSlice]:
    """Bound passage size while preserving exact spans in normalized source."""
    if not text:
        return []
    # Long SEC paragraphs contain many sentences; derive offsets from regex
    # boundaries instead of a lossy normalized rejoin.
    bounds = [0]
    for m in re.finditer(r"\n|(?<=[.!?])\s+(?=[A-Z(0-9])", text):
        # A very short line stays attached to its neighbour instead of being dropped.
        if m[0]=="\n" and min(m.start()-bounds[-1],len(text)-m.end())<MIN_PASSAGE:
            continue
        if m[0]!="\n" and _TITLE_BEFORE.search(text,max(0,m.start()-5),m.start()):
            continue  # "Mr. Lee" is one name, not the end of a sentence.
        bounds.append(m.end())
    bounds.append(len(text))
    result = []
    for a,b in zip(bounds,bounds[1:]):
        chunk = text[a:b].strip()
        if len(chunk)<MIN_PASSAGE:
            continue
        if len(chunk)<=1100:
            result.append(EvidenceSlice(chunk,text.find(chunk,a,b)))
        else:
            # A long sentence is split by stable source offsets, not truncated.
            for pos in range(a,b,850):
                part=text[pos:min(pos+850,b)].strip()
                if len(part)>=MIN_PASSAGE:
                    result.append(EvidenceSlice(part,text.find(part,pos,b)))
    return result


_TYPOGRAPHY=str.maketrans({**dict.fromkeys("\u2018\u2019\u201b\u2032","'"),
                           **dict.fromkeys("\u201c\u201d\u201f\u2033",'"'),
                           **dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2212","-"),
                           "\u00ad":None})


def comparison_key(quote:str)->str:
    """Ignore case, spacing and quote/dash styling; keep every digit and symbol.

    Markup alone can turn '0.50%' into '0.50 %'. Punctuation is kept because
    dropping it would make 1.05 and 10.5 look the same.
    """
    return re.sub(r"\s+","",quote.translate(_TYPOGRAPHY)).casefold()


def relevant_slices(text: str, category: str, kind: str) -> list[EvidenceSlice]:
    patterns=FUND_DETECTORS if kind=="fund" else STOCK_DETECTORS
    pattern=re.compile(patterns[category],re.IGNORECASE)
    result=[]
    seen=set()
    for s in _sentences(text):
        if pattern.search(s.quote):
            identity=comparison_key(s.quote)
            if identity not in seen:
                result.append(s)
                seen.add(identity)
    if len(result)>MAX_MATCHES_PER_CATEGORY:
        raise ValueError("Detector budget exceeded for "+category+"; results not silently truncated")
    return result


def _match_score(a: str,b: str)->float:
    a_words=set(re.findall(r"[a-z0-9]+",a.lower()))
    b_words=set(re.findall(r"[a-z0-9]+",b.lower()))
    overlap=len(a_words&b_words)/max(1,len(a_words|b_words))
    return 0.6*SequenceMatcher(None,a[:1000],b[:1000]).ratio()+0.4*overlap


def _match_pairs(old:list[EvidenceSlice],new:list[EvidenceSlice]):
    """One-to-one within category: exact matches first, then best scores first.

    Pairing in document order would let an inserted sentence claim the baseline
    of an unchanged neighbour, reporting two wrong changes instead of one.
    """
    old_by_key={comparison_key(s.quote):i for i,s in enumerate(old)}
    used_old,used_new=set(),set()
    for j,s in enumerate(new):
        i=old_by_key.get(comparison_key(s.quote))
        if i is not None:
            used_old.add(i)
            used_new.add(j)
    scored=sorted(((_match_score(o.quote,n.quote),i,j)
                   for i,o in enumerate(old) if i not in used_old
                   for j,n in enumerate(new) if j not in used_new),
                  key=lambda x:(-x[0],x[1],x[2]))
    partner={}
    for score,i,j in scored:
        if score<0.60:
            break
        if i not in used_old and j not in used_new:
            used_old.add(i)
            used_new.add(j)
            partner[j]=i
    pairs=[]
    for j,s in enumerate(new):
        if j in partner:
            pairs.append(("revised",old[partner[j]],s))
        elif j not in used_new:
            pairs.append(("added",None,s))
    for i,s in enumerate(old):
        if i not in used_old:
            pairs.append(("removed",s,None))
    return pairs


_MONTHS={m:i for i,m in enumerate(("jan","feb","mar","apr","may","jun","jul",
                                   "aug","sep","oct","nov","dec"),1)}
_EFFECTIVE=re.compile(
    r"\b(?:effective(?:\s+date\s+of)?|(?<!year )(?<!period )(?<!quarter )beginning|commencing)"
    r"(?:\s+as\s+of)?(?P<about>\s+on\s+or\s+(?:about|around))?(?:\s+on)?\s+"
    r"(?:(?P<iso>20\d{2}-\d\d-\d\d)|(?P<month>Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
    r"[a-z]*\.?\s+(?P<day>\d{1,2}),?\s+(?P<year>20\d{2}))\b",re.I)


def effective_date(quote:str)->tuple[str|None,str]:
    """Read a stated effective date and say how it was stated.

    A bare 'as of' date is a measurement date, so it never counts. Two different
    dates in one passage are ambiguous and stay null rather than being guessed.
    """
    from datetime import date
    found={}
    for m in _EFFECTIVE.finditer(quote):
        try:
            value=(date.fromisoformat(m["iso"]) if m["iso"] else
                   date(int(m["year"]),_MONTHS[m["month"].lower()],int(m["day"])))
        except ValueError:
            continue
        found[value.isoformat()]=("approximate_source_text" if m["about"] else
                                  "explicit_iso_source_text" if m["iso"] else
                                  "explicit_source_text")
    if len(found)==1:
        return next(iter(found.items()))
    return None,"ambiguous_multiple_dates" if found else "not_determined"


_AMOUNT=re.compile(r"\$\s?(\d[\d,]*(?:\.\d+)?)(?:\s?(thousand|million|billion|trillion)\b)?"
                   r"|(\d[\d,]*(?:\.\d+)?)\s?%",re.I)
_SCALE={"":1,"thousand":1e3,"million":1e6,"billion":1e9,"trillion":1e12}


def _amounts(quote:str)->list[tuple[str,str,float]]:
    result=[]
    for m in _AMOUNT.finditer(quote):
        if m[1]:
            result.append(("usd",m[0].strip(),
                           float(m[1].replace(",",""))*_SCALE[(m[2] or "").lower()]))
        else:
            result.append(("percent",re.sub(r"\s","",m[0]),float(m[3].replace(",",""))))
    return result


def value_changes(old:str|None,new:str|None)->list[dict]:
    """Dollar and percent figures that differ between paired passages.

    Only computed when both passages hold the same kinds of figures in the same
    order. Otherwise pairing would be a guess, so nothing is returned.
    """
    before,after=_amounts(old or ""),_amounts(new or "")
    if not before or [x[0] for x in before]!=[x[0] for x in after]:
        return []
    result=[]
    for (unit,old_text,a),(_,new_text,b) in zip(before,after):
        if a==b:
            continue
        if unit=="percent":
            delta=f"{round(b-a,4):+g} pts"
        else:
            delta=f"{(b-a)/a:+.1%}" if a else "n/a"
        result.append({"unit":unit,"old":old_text,"new":new_text,"change":delta})
    return result


def identity_status(watch:dict,text:str)->str:
    if watch["kind"]=="stock":
        return "registrant_only"
    # For multi-fund registrants, CIK alone never establishes the fund identity.
    # Even an exact name match needs human verification of series/class coverage.
    name=watch["name"].lower().strip()
    if not name or name not in text.lower():
        return "unresolved"
    series=watch.get("series_id")
    class_id=watch.get("class_id")
    if class_id:
        if class_id not in text or (series and series not in text):
            return "unconfirmed_share_class"
        return "source_mentions_class_and_series"
    if series:
        return "source_mentions_series" if series in text else "unconfirmed_series"
    return "name_mentioned_only"


def detect_events(watch:dict,current:dict,previous:dict|None=None)->list[dict]:
    kind=watch["kind"]
    if kind not in {"fund","stock"}:
        raise ValueError("Unsupported watch kind")
    if current["form"] not in (FUND_FORMS if kind=="fund" else STOCK_FORMS):
        raise ValueError("Unsupported SEC form for this watch kind")
    newtext=current["normalized_text"]
    oldtext=previous["normalized_text"] if previous else ""
    status=identity_status(watch,newtext)
    categories=FUND_DETECTORS if kind=="fund" else STOCK_DETECTORS
    results=[]
    for category in categories:
        older=relevant_slices(oldtext,category,kind)
        newer=relevant_slices(newtext,category,kind)
        if not previous:
            pairs=[("first_observed",None,s) for s in newer]
        else:
            pairs=_match_pairs(older,newer)
        for change,old,new in pairs:
            oldquote=old.quote if old else None
            newquote=new.quote if new else None
            # Evidence must be a verbatim span in this normalized document.
            if oldquote and (not previous or oldtext.find(oldquote)!=old.offset):
                raise ValueError("Old evidence source mismatch")
            if newquote and newtext.find(newquote)!=new.offset:
                raise ValueError("New evidence source mismatch")
            event_id=stable_id(kind,watch["watch_id"],current["accession"],
                               previous["accession"] if previous else None,
                               category,change,oldquote,newquote)
            extracted,date_basis=effective_date(newquote or oldquote or "")
            results.append({
                "event_id":event_id,"watch_id":watch["watch_id"],
                "kind":kind,"name":watch["name"],"cik":watch["cik"],
                "series_id":watch.get("series_id"),"class_id":watch.get("class_id"),
                "identity_status":status,"accession":current["accession"],
                "baseline_accession":previous["accession"] if previous else None,
                "form":current["form"],"filing_date":current["filed"],
                "source_url":current["source_url"],
                "baseline_url":previous["source_url"] if previous else None,
                "document_hash":current["content_hash"],
                "category":category,"change_type":change,
                "priority":"high" if category in HIGH_PRIORITY else "medium",
                "status":"needs_review" if kind=="fund" and status not in
                         {"source_mentions_class_and_series","source_mentions_series"} else "candidate",
                "effective_date":extracted,"effective_date_basis":date_basis,
                "value_changes":value_changes(oldquote,newquote),
                "detected_at":utcnow(),
                "old_evidence":{"quote":oldquote,"offset":old.offset,
                                "source_url":previous["source_url"],
                                "accession":previous["accession"]} if old else None,
                "new_evidence":{"quote":newquote,"offset":new.offset,
                                "source_url":current["source_url"],
                                "accession":current["accession"]} if new else None,
                "uncertainties":[
                    "Lexical change candidate, not verified economic materiality",
                    "Identity attribution requires review" if kind=="fund"
                    else "Regulatory disclosure may not reflect current market impact",
                    "Effective date unknown" if not extracted else "Effective date from source text"
                ],
            })
            if len(results)>MAX_EVENTS_PER_DOCUMENT:
                raise ValueError("Detector event limit exceeded; filing remains incomplete, not truncated")
    return results
