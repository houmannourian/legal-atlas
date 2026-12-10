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
        params = {"search": q, "per_page": per_page}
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


FA_RE = re.compile(r"[؀-ۿ]")


def has_persian(text):
    return bool(FA_RE.search(text or ""))


def lang_from_openalex(r):
    """Pick best ISO language code from an OpenAlex work record."""
    pl = (r.get("primary_language") or "")
    if isinstance(pl, str) and re.fullmatch(r"[a-z]{2,7}(-[A-Z]{2})?", pl):
        return pl.lower()
    langs = r.get("languages") or {}
    if isinstance(langs, dict) and langs:
        best = max(langs.items(), key=lambda kv: (kv[1], len(kv[0])))
        code = str(best[0]).lower()
        return code.split("-")[0] if re.fullmatch(r"[a-z]{2}", code) else code
    return ""


def tag_language(p):
    """Ensure every paper carries a language; backfill where missing."""
    lang = (p.get("language") or "").strip().lower()
    if lang and lang not in ("", "und"):
        return p["language"]
    blob = " ".join([p.get("title") or "", p.get("abstract") or "",
                     *(a for a in p.get("authors") or [])])
    if has_persian(blob):
        return "fa"
    srcs = " ".join(p.get("sources") or [])
    if "OpenAlex" in srcs:
        return "en"          # English-harvested corpus default; UI allows override
    return "und"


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
                    "judicial review", "civil liberties", "human rights",
                    "separation of powers", "rule of law", "sovereignty"]),
    ("قراردادها", ["contract law", "contracts", "agreement", "obligation",
                   "enforcement of contracts", "consumer contract", "unconscionability",
                   "misrepresentation", "smart contract", "warranties"]),
    ("مسئولیت مدنی", ["tort law", "tort", "negligence", "liability", "damage",
                      "punitive damages", "harm", "injury", "defamation"]),
    ("تفسیر قانون", ["statutory interpretation", "legislation", "law-making",
                     "legal interpretation", "regulation", "statute", "law reform",
                     "codification"]),
    ("حقوق بین‌الملل", ["international law", "international legal", "treaty",
                        "diplomatic", "cross-border", "sanctions", "trade law",
                        "global governance", "extraterritorial"]),
    ("آراء قضایی", ["case law", "judgments", "jurisprudence", "litigation",
                    "court decision", "judicial system", "precedent", "appeal",
                    "dispute resolution", "arbitration", "adjudication"]),
    ("ملکیت فکری", ["intellectual property", "patent law", "copyright",
                     "trademark", "trade secret", "innovation policy"]),
    ("حقوق کار", ["labour law", "labor law", "employment", "workers rights",
                   "wages", "collective bargaining", "workplace"]),
    ("حریم خصوصی و داده", ["privacy law", "data protection", "information privacy",
                           "confidentiality", "gdpr", "surveillance", "personal data"]),
    ("حقوق خانواده", ["family law", "marriage", "divorce", "child custody",
                       "parental responsibility", "adoption"]),
]

NEW_TOPIC_KEYWORDS = [
    ("Cryptocurrency", ["cryptocurrency", "bitcoin", "blockchain", "digital currency"]),
    ("Property Rights", ["property rights", "ownership", "land use", "real estate",
                          "eminent domain"]),
    ("Criminal Law", ["criminal law", "crime", "penal code", "offence", "sentencing"]),
]


def _norm(s):
    return str(s).lower().strip()


def map_topics(concepts):
    """Map OpenAlex concepts onto topic buckets; returns (mapped, auto_added)."""
    blob = " ".join(_norm(c) for c in concepts)
    hits = [n for n, kws in TOPIC_MAP if any(k in blob for k in kws)]
    added = [n for n, kws in NEW_TOPIC_KEYWORDS if any(k in blob for k in kws)]
    return sorted(set(hits)), sorted(set(added))


def load_topic_registry():
    """Persisted list of topics: the built-ins plus any auto-added ones."""
    path = os.path.join(DATA_DIR, "topics.json")
    builtin = [n for n, _ in TOPIC_MAP] + [n for n, _ in NEW_TOPIC_KEYWORDS]
    if os.path.exists(path):
        try:
            saved = json.load(open(path, encoding="utf-8"))
            merged = list(builtin)
            for t in saved.get("auto", []):
                if t not in merged:
                    merged.append(t)
            return merged
        except Exception:
            pass
    return builtin


def save_topic_registry(auto_only):
    try:
        json.dump({"auto": sorted(set(auto_only))},
                  open(os.path.join(DATA_DIR, "topics.json"), "w", encoding="utf-8"),
                  ensure_ascii=False)
    except Exception as e:
        print(f"  [warn] topics registry save failed: {e}", file=sys.stderr, flush=True)


def apply_mapping_to_all(papers):
    """Re-map existing papers' topics; returns (new_auto_topics)."""
    discovered = set()
    for p in papers:
        raw = p.get("topics") or []
        blob = " ".join(_norm(t) for t in raw + [p.get("title") or "", p.get("abstract") or ""])
        hits, added = map_topics([*raw])
        if not hits:  # fall back to scanning title+abstract words so nothing is lost
            hits, added2 = map_topics(raw + re.findall(r"[a-zÀ-ſ]+", _norm(p.get("title") or "") + " " + _norm(p.get("abstract") or ""))[:80])
            added = sorted(set(added + added2))
        known = [t for t in hits if t in load_topic_registry()]
        p["topics"] = list(dict.fromkeys(known + [a for a in added])) or raw
        discovered.update(added)
    return papers, discovered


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
    mapped, auto_added = map_topics(concepts)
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
        "language": lang_from_openalex(r),
        "topics": mapped or concepts[:2], "candidates": [],
    }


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
        "language": "fa" if has_persian(title + (desc or "")) else "",
        "topics": ["Law / legal research"], "candidates": [],
    }


def fetch_rss_feeds(feeds):
    out = []
    for feed in feeds:
        try:
            xml = get(feed)
            if not xml:
                continue
        except Exception as e:
            print(f"  [warn] rss {feed[:60]}: {e}", file=sys.stderr, flush=True)
            continue
        try:
            root = ET.fromstring(xml)
        except ET.ParseError:
            ns = "http://purl.org/atom/syndication#"
            root = ET.fromstring(xml)
        for item in root.iter("item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub = (item.findtext("pubDate") or "").strip()
            desc = (item.findtext("description") or "")
            auth = ((item.findtext("dc:creator") or item.findtext("creator") or ""))[:200]
            if title:
                out.append(rss_record(title, link, pub, auth.strip(), desc))
        time.sleep(RATE_DELAY)
    return out


def load_config():
    # User-added sources: root of repo (exported from the settings UI) OR data/settings.json
    candidates = [
        os.path.join(ROOT, "settings.json"),
        os.path.join(DATA_DIR, "settings.json"),
        os.path.join(DATA_DIR, "config.json"),
    ]
    path = next((p for p in candidates if os.path.exists(p)), candidates[0])
    default = {
        "openalex_queries": [
            "contract law", "tort law", "constitutional review",
            "legal ethics", "intellectual property law",
            "labor law", "international commercial arbitration",
            "family law", "property rights law",
        ],
        "rss_feeds": [],
    }
    if os.path.exists(path):
        try:
            user_cfg = json.load(open(path, encoding="utf-8"))
        except Exception as e:
            print(f"  [warn] config.json unreadable: {e}", file=sys.stderr, flush=True)
            user_cfg = {}
        # Support both _usage nested structure (older) and root-level keys (new UI export)
        cfg_data = user_cfg
        if isinstance(cfg_data.get("_usage"), dict):
            cfg_data = cfg_data["_usage"]

        for k in ("openalex_queries", "rss_feeds"):
            val = cfg_data.get(k) or user_cfg.get(k)
            if isinstance(val, list) and val:
                default[k] = val
        # Newer format: openalex_queries_extra is ADDED to the base query list
        extra_q = (cfg_data.get("openalex_queries_extra") or user_cfg.get("openalex_queries_extra"))
        if isinstance(extra_q, list) and extra_q:
            default["openalex_queries"] = default["openalex_queries"] + [str(q).strip() for q in extra_q if str(q).strip()]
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

    for paper in catalog_obj["papers"]:
        paper["language"] = tag_language(paper)
    # dropdown should list every topic actually present in the corpus
    present = {t for p in catalog_obj["papers"] for t in (p.get("topics") or [])}
    merged_topics = list(load_topic_registry())
    for t in sorted(present):
        if t not in merged_topics:
            merged_topics.append(t)
    catalog_obj["topics"] = merged_topics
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
    # map every paper onto curated Persian topic buckets; auto-add new topics
    papers, discovered_new = apply_mapping_to_all(papers)
    if existing:
        _, discovered_old = apply_mapping_to_all(existing)
        known_builtin = [n for n, _ in TOPIC_MAP] + [n for n, _ in NEW_TOPIC_KEYWORDS]
        all_names = {t for topics in (discovered_new | discovered_old) for t in topics}
        extra = sorted({t for t in all_names
                         if len(t) > 2 and (any(ord(c) > 127 for c in t) or len(t.split()) >= 2)})
    else:
        extra = []
    save_topic_registry(extra)
    if extra:
        print(f"  [info] auto-added {len(extra)} new topic(s): {', '.join(extra[:6])}")

    for paper in [*papers, *existing]:
        paper["language"] = tag_language(paper)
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
