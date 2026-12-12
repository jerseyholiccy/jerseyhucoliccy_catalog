"""
Δεύτερος προμηθευτής (enjoyfball.vip, πλατφόρμα Shoplazza).

Φέρνει τα προϊόντα του, καθαρίζει τους τίτλους, πετάει όσα υπάρχουν ήδη από τον
πρώτο προμηθευτή και τα επιστρέφει στη μορφή του products.json (με "s": "B").
Δοκιμάζει με τη σειρά: JSON feed → sitemap → σελίδες συλλογών.
Ό,τι κι αν γίνει, δεν σταματά ποτέ τον κύριο scraper.
Γράφει και ένα docs/ef_probe.json με το τι δούλεψε, για έλεγχο.
"""
import gzip
import hashlib
import json
import re
import time
from collections import Counter
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

_s = requests.Session()
_s.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0 Safari/537.36", "Accept-Language": "en-US,en;q=0.9"})


def fetch_xml(url):
    """Κατεβάζει sitemap (και .gz)."""
    for _ in range(3):
        try:
            r = _s.get(url, timeout=40)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            b = r.content
            if b[:2] == b"\x1f\x8b":
                b = gzip.decompress(b)
            return b.decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            time.sleep(3)
    return None

BASE = "https://www.enjoyfball.vip"
TIME_BUDGET = 40 * 60          # δευτερόλεπτα το πολύ
MAX_PAGES = 1500               # αιτήματα σελίδων το πολύ
PLACEHOLDER = ("b2f55490760ccb382f29dd8acbc6cd35", "data:image", "placeholder", "blank.gif", "loading")
SKIP = re.compile(r"\b(f1|racing|formula|helmet|cap|hat|bag|scarf|ball|socks|gloves|keychain|"
                  r"shipping|insurance|patch|badge|tip|gift card)\b", re.I)

probe = {"strategies": {}, "samples": [], "notes": []}


def _img(url):
    if not url:
        return None
    url = url.strip().split(" ")[0]
    if any(p in url for p in PLACEHOLDER):
        return None
    url = url.replace("{width}", "600").replace("%7Bwidth%7D", "600")
    if url.startswith("//"):
        url = "https:" + url
    return url


def clean_title(t):
    t = re.sub(r"\s+", " ", t or "").strip()
    t = re.sub(r"[$€£]\s?\d+[.,]?\d*", "", t)
    t = re.sub(r"\b1\s*:\s*1\b|\bthai quality\b|\baaa\+?\b|\btop quality\b|\bhigh quality\b", "", t, flags=re.I)
    t = re.sub(r"\b(20\d\d)\s*/\s*20(\d\d)\b", r"\1/\2", t)            # 2026/2027 → 2026/27
    t = re.sub(r"\bfootball shirt\b|\bsoccer shirt\b|\bsoccer jersey\b|\bfootball jersey\b", "Jersey", t, flags=re.I)
    t = re.sub(r"\bjersey\s+jersey\b", "Jersey", t, flags=re.I)
    t = re.sub(r"\bset\s+jersey\b", "Set", t, flags=re.I)
    m = re.match(r"^((?:\d{4}(?:/\d{2})?\s+)?)player version\s+(.*)$", t, flags=re.I)   # «Player Version X» → «X Player Version»
    if m:
        t = f"{m.group(1)}{m.group(2)} Player Version"
    return re.sub(r"\s{2,}", " ", t).strip(" -|,")


# ---------- 1) JSON feed (/products.json, συμβατό με Shopify) ----------
def via_json(get):
    out, st = [], {"tried": True}
    for page in range(1, 60):
        txt = get(f"{BASE}/products.json?limit=250&page={page}")
        if not txt:
            break
        try:
            prods = json.loads(txt).get("products", [])
        except ValueError:
            st["not_json"] = txt[:300]
            break
        if not prods:
            break
        for p in prods:
            imgs = p.get("images") or []
            src = imgs[0].get("src") if imgs and isinstance(imgs[0], dict) else (p.get("image") or {}).get("src")
            if p.get("title") and src and p.get("handle"):
                out.append({"url": f"{BASE}/products/{p['handle']}", "title": p["title"], "image": _img(src)})
        time.sleep(0.5)
    st["found"] = len(out)
    probe["strategies"]["json"] = st
    return [p for p in out if p["image"]]


# ---------- 2) sitemap με εικόνες ----------
def via_sitemap(get):
    out, st = [], {}
    root = fetch_xml(f"{BASE}/sitemap.xml")
    st["root"] = (root or "")[:400]
    if not root:
        probe["strategies"]["sitemap"] = st
        return []
    maps = re.findall(r"<loc>\s*([^<]+?)\s*</loc>", root)
    prod_maps = [m for m in maps if "product" in m.lower()] or ([f"{BASE}/sitemap.xml"] if "/products/" in root else [])
    st["maps"] = prod_maps[:20]
    for sm in prod_maps[:30]:
        xml = root if sm == f"{BASE}/sitemap.xml" else fetch_xml(sm.replace("&amp;", "&"))
        if not xml:
            continue
        for block in re.findall(r"<url>(.*?)</url>", xml, re.S):
            loc = re.search(r"<loc>\s*([^<]+?)\s*</loc>", block)
            if not loc or "/products/" not in loc.group(1):
                continue
            img = re.search(r"<image:loc>\s*([^<]+?)\s*</image:loc>", block)
            ttl = re.search(r"<image:title>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</image:title>", block, re.S)
            if "first_sitemap_block" not in probe:
                probe["first_sitemap_block"] = block[:1500]
            out.append({"url": loc.group(1).split("?")[0], "image": _img(img.group(1)) if img else None,
                        "title": (ttl.group(1) if ttl else "")})
        time.sleep(0.5)
    st["found"] = len(out)
    st["with_image"] = sum(1 for p in out if p["image"])
    st["with_title"] = sum(1 for p in out if p["title"])
    probe["strategies"]["sitemap"] = st
    return out


# ---------- 3) σελίδες συλλογών ----------
def parse_cards(html, page_url):
    soup = BeautifulSoup(html, "lxml")
    found = {}
    for a in soup.find_all("a", href=True):
        if "/products/" not in a["href"]:
            continue
        url = urljoin(page_url, a["href"]).split("?")[0].split("#")[0]
        e = found.setdefault(url, {"url": url, "title": "", "image": None})
        img = a.find("img")
        node = a
        for _ in range(4):
            if img is not None:
                break
            node = node.parent
            if node is None:
                break
            links = {x["href"].split("?")[0] for x in node.find_all("a", href=True) if "/products/" in x["href"]}
            if len(links) > 1:
                break
            img = node.find("img")
        if img is not None and not e["image"]:
            for attr in ("data-src", "data-original", "data-lazy", "data-srcset", "srcset", "src"):
                v = img.get(attr)
                if v:
                    v = re.split(r",\s+", v.strip())[-1] if "srcset" in attr else v
                    v = _img(v)
                    if v:
                        e["image"] = urljoin(page_url, v)
                        break
        title = a.get("title") or (img.get("alt") if img is not None else "") or a.get_text(" ", strip=True)
        if title and len(title) > len(e["title"]) and len(title) < 200:
            e["title"] = title
    return list(found.values())


def via_collections(get, started):
    st, out, pages = {}, {}, 0
    home = get(BASE + "/") or ""
    handles = sorted(set(re.findall(r"/collections/([a-z0-9][a-z0-9\-_%]*)", home)))
    handles = ["all"] + [h for h in handles if h != "all"]
    st["handles"] = len(handles)
    for h in handles:
        for page in range(1, 40):
            if pages >= MAX_PAGES or time.time() - started > TIME_BUDGET:
                st["stopped_early"] = True
                break
            url = f"{BASE}/collections/{h}" + (f"?page={page}" if page > 1 else "")
            html = get(url)
            pages += 1
            if not html:
                break
            cards = parse_cards(html, url)
            if "first_collection_html" not in probe and "/products/" in html:
                i = html.find("/products/")
                probe["first_collection_html"] = html[max(0, i - 6000):i + 9000]
            new = [c for c in cards if c["url"] not in out]
            for c in cards:
                old = out.get(c["url"])
                if not old or (not old["image"] and c["image"]):
                    out[c["url"]] = c
            if not new:
                break
            time.sleep(0.4)
        if st.get("stopped_early"):
            break
    st["pages"] = pages
    st["found"] = len(out)
    st["with_image"] = sum(1 for p in out.values() if p["image"])
    probe["strategies"]["collections"] = st
    return list(out.values())


# ---------- σύγκριση με τον πρώτο προμηθευτή ----------
KIND = ["home", "away", "third", "fourth", "goalkeeper", "training", "pre-match", "prematch",
        "windbreaker", "jacket", "hoodie", "tracksuit", "shorts", "polo", "vest", "long sleeve",
        "special", "anniversary", "concept", "retro", "player", "kids", "women", "set", "kit"]
COLORS = ["black", "white", "red", "blue", "green", "pink", "yellow", "purple", "grey", "gray", "navy", "gold", "orange"]


def key_of(title, team):
    t = title.lower().replace("pre match", "pre-match")
    m = re.search(r"\b(19|20)(\d\d)\b", t)
    season = m.group(2) if m else ""
    kinds = sorted({k for k in KIND if re.search(rf"\b{re.escape(k)}\b", t)})
    cols = sorted({c for c in COLORS if re.search(rf"\b{c}\b", t)})
    return "|".join([team.lower(), season, ",".join(kinds), ",".join(cols)])


def collect(get, existing, guess_team, guess_version):
    """Επιστρέφει νέα προϊόντα του enjoyfball που δεν υπάρχουν ήδη."""
    started = time.time()
    raw = []
    try:
        raw = [p for p in via_json(get) if p.get("title") and p.get("image")]
    except Exception as e:  # noqa: BLE001
        probe["strategies"].setdefault("json", {})["error"] = repr(e)[:300]
    if len(raw) >= 50:
        probe["used"] = "json"
    else:
        merged = {}
        for name, fn in (("sitemap", lambda: via_sitemap(get)), ("collections", lambda: via_collections(get, started))):
            try:
                got = fn()
            except Exception as e:  # noqa: BLE001
                probe["strategies"].setdefault(name, {})["error"] = repr(e)[:300]
                got = []
            for p in got:
                m = merged.setdefault(p["url"], {"url": p["url"], "title": "", "image": None})
                if p.get("image") and not m["image"]:
                    m["image"] = p["image"]
                t = (p.get("title") or "").strip()
                if t and (not m["title"] or name == "collections"):
                    m["title"] = t
        raw = [p for p in merged.values() if p["title"] and p["image"]]
        probe["used"] = "sitemap+collections"
        probe["merged"] = len(merged)

    # ομάδα → πρωτάθλημα από τον πρώτο προμηθευτή
    league_of = {}
    for team, rows in _group(existing).items():
        c = Counter(r["league"] for r in rows if r["league"] not in ("Retro", "Παιδικά", "Γυναικεία"))
        if c:
            league_of[team.lower()] = c.most_common(1)[0][0]
    known_keys = {key_of(i["title"], i["team"]) for i in existing}
    canon = {i["team"].lower(): i["team"] for i in existing}

    out, dup, skipped = [], 0, 0
    for p in raw:
        title = clean_title(p["title"])
        if not title or SKIP.search(title):
            skipped += 1
            continue
        team = guess_team(title)
        team = canon.get(team.lower(), team)
        if team.lower() not in league_of:
            hits = [n for n in canon.values() if n.lower() in league_of and len(n) > 3
                    and re.search(rf"\b{re.escape(n)}\b", title, re.I)]
            if hits:
                team = max(hits, key=len)
        if key_of(title, team) in known_keys:
            dup += 1
            continue
        known_keys.add(key_of(title, team))
        out.append({"id": hashlib.md5(p["url"].encode()).hexdigest()[:12], "title": title, "team": team,
                    "league": league_of.get(team.lower(), "Άλλες ομάδες"),
                    "version": guess_version(title), "image": p["image"], "s": "B"})
    probe.update({"raw": len(raw), "added": len(out), "duplicates": dup, "skipped": skipped,
                  "seconds": int(time.time() - started)})
    probe["samples"] = [{"title": p["title"], "image": p["image"]} for p in raw[:8]]
    probe["added_samples"] = out[:8]
    return out


def _group(items):
    g = {}
    for i in items:
        g.setdefault(i["team"], []).append(i)
    return g
