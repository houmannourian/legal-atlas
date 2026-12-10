#!/usr/bin/env python3
"""Legal corpus harvester: OpenAlex + RSS/Atom feeds -> catalog JSON.

Runs without any paid API or secret. Merges live records into the existing
catalog, de-duplicates by DOI / title+year, and writes data/legal_catalog.json
plus (when --inject-html) rewrites the embedded <script id="catalog"> block in
index.html so the GitHub Pages site reflects the latest harvest.
"""
import argparse, datetime as dt, hashlib, json, os, re, sys, time
import urllib.parse, urllib.request, xml.etree.ElementTree as ET
from html import unescape

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "data")
HTML_PATH = os.path.join(ROOT, "index.html")
UA = "LegalAtlas/1.0 (legal bibliography harvester; GitHub Actions)"
RATE_DELAY = 2.0
NS_ATOM = {"a": "http://www.w3.org/2005/Atom"}


def get(url, params=None):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = resp.read()
        print(f"  GET {url[:90]}", flush=True)
        return data
    except Exception as e:
        print(f"  [warn] {url[:70]} -> {e}", file=sys.stderr, flush=True)
        time.sleep(RATE_DELAY)
        return None


def slug(s):
    s = re.sub(r"[^a-z0-9]+", "-", unescape(s).lower()).strip("-")
    return hashlib.md5(s.encode("utf-8")).hexdigest()[:12]


# ---------------- OpenAlex (works API, public) -----------------------------
def fetch_openalex(queries):
    out = []
    per_page = max(10, 40 // max(1, len(queries)))
    for q in queries:
        params = {"search": q, "per_page": per_page,
                  "select": "id,title,doi,authorships,publication_year,"
                            "publication_date,abstract_inverted_index,primary_location,"
                            "cited_by_count,concepts"}
        data = get("https://api.openalex.org/works", params)
        if not data:
            continue
        try:
            results = json.loads(data)["results"]
        except Exception as e:
            print(f"  [warn] openalex parse: {e}", file=sys.stderr, flush=True)
            continue
        out.extend(results)
        time.sleep(RATE_DELAY)
    return out


def _reconstruct_abstract(inv):
    """Rebuild plain-text abstract from OpenAlex inverted-index form."""
    if not isinstance(inv, dict) or not inv:
        return ""
    pairs = [(p, w) for w, poses in inv.items() if isinstance(poses, list)
             for p in poses]
    pairs.sort()
    return " ".join(w for _, w in pairs)[:600]


# ---------------- curated Persian topics -> OpenAlex concept keywords ------
TOPIC_MAP = [
    ("حقوق اساسی", ["constitutional law", "constitution", "fundamental rights",
                    "judicial review", "civil liberties", "human rights"]),
    ("قراردادها", ["contract law", "contracts", "agreement", "obligation",
                   "enforcement of contracts", "consumer contract"]),
    ("مسئولیت مدنی", ["tort law", "tort", "negligence", "liability", "damage",
                      "wrongful"], ),
    ("تفسیر قانون", ["statutory interpretation", "legislation", "law-making",
                     "legal interpretation", "regulation", "rule of law"]),
    ("حقوق بین‌الملل", ["international law", "international legal", "treaty",
                        "sovereignty", "diplomatic", "cross-border"]),
    ("آراء قضایی", ["case law", "judgments", "jurisprudence", "litigation",
                    "court decision", "judicial system", "precedent"]),
]

def map_topics(concepts):
    """Map harvested OpenAlex concepts onto the 6 curated Persian topics."""
    blob = " ".join(str(c).lower() for c in concepts)
    hits = []
    for name, kws in TOPIC_MAP:
        if any(k in blob for k in kws):
            hits.append(name)
    return hits[:3]



def openalex_record(r):
    doi = (r.get("doi") or "").strip().lower()
    year = r.get("publication_year") or 0
    if not year:
        d = (r.get("publication_date") or "")[:4]
        year = int(d) if d.isdigit() else 0
    authors = []
    for a in (r.get("authorships") or [])[:12]:
        name = (a.get("raw_author_name")
                or a.get("author", {}).get("display_name", "")
               ).strip()
        if name and name not in authors:
            authors.append(name)
    concepts = [c["display_name"] for c in (r.get("concepts") or [])[:4]]
    src = r.get("primary_location") or {}
    venue = ((src.get("source") or {}).get("display_name") or "")[:120]
    raw_abs = r.get("abstract") or ""
    abs_txt = _reconstruct_abstract(r.get("abstract_inverted_index") or {})
    if not abs_txt:
        abs_txt = re.sub(r"\s+", " ", raw_abs.strip())[:600] if isinstance(raw_abs, str) else ""
    oid = r["id"] if isinstance(r.get("id"), str) else str(r.get("id", ""))
    mapped_topics = map_topics(concepts)
    return {
        "id": f"openalex:{doi}" if doi else f"openalex:{slug(r['title'])}",
        "title": unescape(r["title"] or "")[:300],
        "year": year, "date": r.get("publication_date") or "",
        "authors": authors,
        "ids": {"openalex": oid.replace("https://api.openalex.org/works/", "")},
        "sources": ["OpenAlex works API (live)"],
        "links": {"paper": src.get("landing_url") or oid},
        "review": "Harvested live from OpenAlex metadata",
        "claims": [{"bound": "", "statement": abs_txt or "Abstract not available",
                    "model": "OpenAlex record", "source": oid,
                    "status": "Metadata only; not peer-verified here"}],
        "venue": venue, "deps": [], "abstract": abs_txt,
        "refs": [], "lean": "", "leanNote": "",
        "repos": [], "type": "Paper", "citationCount": r.get("cited_by_count") or 0,
        "topics": mapped_topics or concepts[:2], "candidates": [],
    }


# ---------------- RSS / Atom feeds (SSRN and any legal feed) ----------------
def rss_record(title, link_url, date_str, author, desc):
    year = 0
    d = re.search(r"\d{4}", date_str or "")
    if d:
        year = int(d.group(0))
    abs_txt = re.sub(r"<[^>]+>", " ", unescape(desc or ""))[:600]
    return {
        "id": f"rss:{slug(title + (date_str or ''))}",
        "title": title[:300], "year": year, "date": date_str or "",
        "authors": [author] if author else [],
        "ids": {"feed_slug": slug(link_url)[:16]},
        "sources": ["RSS/Atom feed (live)"],
        "links": {"paper": link_url or ""},
        "review": "Harvested live from RSS/Atom feed",
        "claims": [{"bound": "", "statement": abs_txt,
                    "model": "feed metadata", "source": link_url or "",
                    "status": "Metadata only; not peer-verified here"}],
        "venue": "", "deps": [], "abstract": abs_txt,
        "refs": [], "lean": "", "leanNote": "",
        "repos": [], "type": "Paper", "citationCount": None,
        "topics": ["Law / legal research"], "candidates": [],
    }


def fetch_rss_feeds(feeds):
    out = []
    for url in feeds:
        data = get(url)
        if not data:
            continue
        try:
            root = ET.fromstring(data)
        except Exception as e:
            print(f"  [warn] rss parse {url[:60]}: {e}", file=sys.stderr, flush=True)
            continue
        # --- Atom entries ---
        for entry in root.iter("{http://www.w3.org/2005/Atom}entry"):
            title = (entry.findtext("a:title", namespaces=NS_ATOM) or "").strip()
            if not title:
                continue
            link = ""
            lnk = entry.find("a:link[@rel='alternate']", NS_ATOM)
            if lnk is None:
                lnk = entry.find("a:link", NS_ATOM)
            if lnk is not None and (lnk.get("href") or ""):
                link = lnk.get("href")
            dt_txt = (entry.findtext("a:published", namespaces=NS_ATOM)
                      or entry.findtext("a:updated", namespaces=NS_ATOM) or "")
            abs_tag = (entry.find("a:summary", NS_ATOM)
                       or entry.find("a:description", NS_ATOM))
            abs_txt = unescape(abs_tag.text) if abs_tag is not None else ""
            auth = (entry.findtext("a:author/a:name", namespaces=NS_ATOM) or "")[:200]
            out.append(rss_record(title, link, dt_txt, auth.strip(), abs_txt))
        # --- RSS 2.0 items ---
        for item in root.iter("item"):
            title = (item.findtext("title") or "").strip()
            if not title:
                continue
            link = (item.findtext("link") or "").strip()
            pub = (item.findtext("pubDate") or "").strip()
            desc = (item.findtext("description") or "")
            auth = ((item.findtext("dc:creator") or item.findtext("creator") or ""))[:200]
            out.append(rss_record(title, link, pub, auth.strip(), desc))
        time.sleep(RATE_DELAY)
    return out


# ---------------- config (loaded from data/config.json) ---------------------
def load_config():
    path = os.path.join(DATA_DIR, "config.json")
    default = {
        "openalex_queries": [
            "contract law", "tort law", "constitutional review",
            "legal ethics", "intellectual property law",
            "labor law", "international commercial arbitration",
            "family law", "property rights law",
        ],
        "rss_feeds": [],   # e.g. SSRN abstract feeds or any legal RSS/Atom
    }
    if os.path.exists(path):
        try:
            user_cfg = json.load(open(path, encoding="utf-8"))
        except Exception as e:
            print(f"  [warn] config.json unreadable: {e}", file=sys.stderr, flush=True)
            user_cfg = {}
        for k in ("openalex_queries", "rss_feeds"):
            if isinstance(user_cfg.get(k), list) and user_cfg[k]:
                default[k] = user_cfg[k]
    return default


# ---------------- merge / deduplicate ---------------------------------------
def dedupe_key(p):
    doi = (p.get("ids", {}) or {}).get("doi")
    if doi:
        return "doi:" + doi.lower()
    return f"title:{slug(p['title'])[:20]}:{p.get('year') or ''}".lower()


def merge(existing, new):
    seen = {}
    for p in list(existing) + list(new):
        k = dedupe_key(p)
        if k not in seen:
            seen[k] = p
    return list(seen.values())


# ---------------- main -------------------------------------------------------
def fill_catalog_completeness(catalog_obj):
    """The page JS expects: schema, topics, papers, edges, problems, status,
    config{literature_queries,...}. Fill any missing keys from legal_seed.json."""
    seed_path = os.path.join(DATA_DIR, "legal_seed.json")
    if os.path.exists(seed_path):
        try:
            seed = json.load(open(seed_path, encoding="utf-8"))
        except Exception:
            seed = {}
    else:
        seed = {}
    for key, default in (("topics", []), ("edges", []), ("problems", {})):
        if not catalog_obj.get(key):
            catalog_obj[key] = seed.get(key) or default
    cfg = catalog_obj.get("config") or {}
    seed_cfg = (seed.get("config") or {}) if isinstance(seed, dict) else {}
    merged_cfg = {**seed_cfg, **{k: v for k, v in cfg.items() if v}}
    merged_cfg.setdefault("literature_queries", seed_cfg.get("literature_queries", []))
    merged_cfg.setdefault("arxiv_queries", [])
    merged_cfg.setdefault("venues", seed_cfg.get("venues", []))
    catalog_obj["config"] = merged_cfg
    return catalog_obj


def inject_into_html(catalog_obj):
    """Rewrite the embedded catalog JSON inside index.html (schema v3)."""
    if not os.path.exists(HTML_PATH):
        print("  [warn] index.html missing; skipping HTML injection",
              file=sys.stderr, flush=True)
        return False
    catalog_obj = fill_catalog_completeness(catalog_obj)
    html = open(HTML_PATH, encoding="utf-8").read()
    new_json = json.dumps(catalog_obj, ensure_ascii=False)
    pat = re.compile(
        r'(<script type="application/json" id="catalog">)(.*?)(</script>)',
        re.S,
    )
    m = pat.search(html)
    if not m:
        print("  [warn] catalog block not found in index.html",
              file=sys.stderr, flush=True)
        return False
    html = (html[:m.start(1)] + m.group(0)[:len(m.group(1))] + new_json +
            m.group(3) + html[m.end():])
    open(HTML_PATH, "w", encoding="utf-8").write(html)
    print("  injected catalog into index.html")
    return True


# ---------------- run --------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="Legal corpus harvester (OpenAlex + RSS/Atom)")
    ap.add_argument("--mode", default="daily", help="run tag recorded in status.json")
    ap.add_argument("--queries", nargs="*", default=[], help="override OpenAlex search terms")
    ap.add_argument("--feeds", nargs="*", default=[], help="extra RSS/Atom feed URLs")
    ap.add_argument("--max-records", type=int, default=60,
                    help="hard cap on total merged records")
    ap.add_argument("--no-inject-html", action="store_true",
                    help="write data/legal_catalog.json only, skip index.html injection")
    args = ap.parse_args()

    cfg = load_config()
    if args.queries:
        cfg["openalex_queries"] = list(args.queries)
    if args.feeds:
        cfg["rss_feeds"] = list(cfg["rss_feeds"]) + list(args.feeds)

    print("Legal Atlas harvester")
    print(f"  mode: {args.mode} | queries: {len(cfg['openalex_queries'])} | feeds: {len(cfg['rss_feeds'])}")

    papers = []
    if cfg["openalex_queries"]:
        raw = fetch_openalex(cfg["openalex_queries"])
        for r in raw:
            try:
                papers.append(openalex_record(r))
            except Exception as e:
                print(f"  [warn] openalex record: {e}", file=sys.stderr, flush=True)
    if cfg["rss_feeds"]:
        papers.extend(fetch_rss_feeds(cfg["rss_feeds"]))

    # merge with existing catalog
    path = os.path.join(DATA_DIR, "legal_catalog.json")
    existing = []
    prev_status = {"lastSuccessfulSource": None}
    if os.path.exists(path):
        try:
            old = json.load(open(path, encoding="utf-8"))
            existing = old.get("papers", [])
            prev_status = old.get("status", {}) or {}
        except Exception as e:
            print(f"  [warn] legal_catalog.json unreadable: {e}", file=sys.stderr, flush=True)
    fresh = len(papers)
    merged = merge(existing, papers)
    if not fresh and existing:
        print(f"  [guard] harvested 0 new records; keeping existing {len(existing)} papers untouched")
        ok_html = True   # never wipe a good catalog with an empty harvest
    else:
        if args.max_records and len(merged) > args.max_records:
            merged = sorted(merged, key=lambda p: (p.get("year") or 0, str(p.get("date") or "")), reverse=True)[:args.max_records]
        ok_html = True

    catalog_obj = {
        "schema": 3,
        "papers": merged,
        "edges": [],
        "problems": {},
        "status": {
            "lastSuccessfulSource": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "note": (f"Harvested live ({args.mode}); {len(papers)} new records merged into "
                     f"{len(existing)} existing."),
        },
        "config": cfg,
    }
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(catalog_obj, f, ensure_ascii=False, indent=1)
    print(f"  wrote data/legal_catalog.json ({len(merged)} papers total)")

    if not args.no_inject_html:
        inject_into_html({k: catalog_obj[k] for k in ("schema", "papers", "status", "config")})
    else:
        print("  HTML injection skipped (--no-inject-html)")


if __name__ == "__main__":
    main()
