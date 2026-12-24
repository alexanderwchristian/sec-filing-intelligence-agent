"""Open every evidence link on the dashboard in Chrome and check it lands on the quote.

    python -m filing_intel.link_check

Needs Playwright, Google Chrome and SEC_USER_AGENT. Uses no model calls. Each filing is
fetched once and replayed to the browser with the headers SEC.gov sent.
"""
import json
import os
import time
from urllib.request import Request, urlopen

from .site import SNAPSHOT, quote_link

# Finds the quote in the page's own text, ignoring spacing and case, and asks whether it is on screen.
VISIBLE = """quote => {
  const key = c => c.replace(/\\s/g, '').toLowerCase().replace(/[\u2018\u2019]/g, "'").replace(/[\u201c\u201d]/g, '"');
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT), at = []; let text = '';
  while (walk.nextNode()) { const n = walk.currentNode;
    for (let i = 0; i < n.data.length; i++) for (const c of key(n.data[i])) { text += c; at.push([n, i]); } }
  const want = [...quote].map(key).join(''); let found = 0;
  for (let i = text.indexOf(want); i >= 0; i = text.indexOf(want, i + 1)) { found++;
    const r = document.createRange(); r.setStart(...at[i]); r.setEnd(at[i][0], at[i][1] + 1);
    const box = r.getBoundingClientRect(); if (box.top >= 0 && box.bottom <= innerHeight) return 'on screen'; }
  return found ? 'off screen' : 'not found in page'; }"""


def main():
    from playwright.sync_api import sync_playwright
    snapshot = json.loads(SNAPSHOT.read_text())
    links = {(a["quote_source"]["url"], a["context"]["quote"]) for v in snapshot["sections"].values() for a in v}
    pages, good = {}, 0
    with sync_playwright() as p:
        page = p.chromium.launch(channel="chrome").new_page(viewport={"width": 1200, "height": 900})

        def serve(route):
            url = route.request.url.split("#")[0]
            if url in pages:
                body, headers = pages[url]
                route.fulfill(status=200, body=body, headers=headers)
            else:
                route.abort()
        page.route("**/*", serve)
        for url, quote in sorted(links):
            if url not in pages:
                with urlopen(Request(url, headers={"User-Agent": os.environ["SEC_USER_AGENT"]}), timeout=60) as r:
                    keep = {k: v for k, v in r.headers.items() if k.lower() in ("content-type", "document-policy", "content-security-policy")}
                    pages[url] = (r.read(), keep)
                time.sleep(0.3)
            page.goto("about:blank")
            page.goto(quote_link(url, quote), wait_until="load")
            page.wait_for_timeout(500)
            where = page.evaluate(VISIBLE, quote)
            good += where == "on screen"
            if where != "on screen":
                print("MISS", where, json.dumps({"url": quote_link(url, quote), "quote": quote[:160]}))
    print("policies", sorted({h.get("Document-Policy", "none") for _, h in pages.values()}))
    print(f"LINKS {good} of {len(links)} open with the quote on screen")


if __name__ == "__main__":
    main()
