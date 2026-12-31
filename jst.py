"""
Τέταρτος προμηθευτής (jerseystonker.com, WooCommerce) — πηγή «D».

ΠΟΛΥ ΗΠΙΑ λειτουργία, γιατί το site έχει anti-scraping (IP με πολλά γρήγορα requests μπαίνει σε blacklist):
  • 1 request ανά 3–5 δευτερόλεπτα (τυχαία καθυστέρηση), ένα μόνο session, ανώτατο όριο requests ανά εκτέλεση.
  • Μόνο WooCommerce Store API με 100 προϊόντα ανά σελίδα (λίγα requests)· HTML μόνο ως εφεδρικό.
  • Cache στο docs/jst_cache.json: ξανακατεβάζει το πολύ κάθε JST_REFRESH_DAYS ημέρες (προεπιλογή 7).
    Τις υπόλοιπες μέρες δεν κάνει ΚΑΝΕΝΑ request στο site.
  • Με το πρώτο 403/429/503 ή σελίδα «ελέγχου» σταματά αμέσως (καμία επανάληψη) και κρατά την παλιά cache.
Δεν σταματά ποτέ τον κύριο scraper. Γράφει docs/jst_probe.json για έλεγχο.
"""
import hashlib
import json
import random
import re
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import requests
from bs4 import BeautifulSoup

import enjoyfball as ef

BASE = "https://jerseystonker.com"
CACHE = Path(__file__).parent / "docs" / "jst_cache.json"
MAX_REQUESTS = 140            # σκληρό όριο ανά εκτέλεση
DELAY = (3.0, 5.0)            # δευτερόλεπτα μεταξύ requests
COLLECTIONS = ["club", "national-team", "nba"]   # εφεδρικό HTML (όχι F1, όχι παπούτσια)
BLOCK_WORDS = ("captcha", "access denied", "too many requests", "temporarily blocked", "cloudflare", "are you a robot")
SKIP = re.compile(r"\b(cleats?|boots?|f1|racing|formula|helmet|cap|hat|bag|scarf|ball|socks|gloves|keychain|"
                  r"shipping|insurance|patch|badge|gift card|custom\w*|personali[sz]ed|wholesale)\b", re.I)

probe = {"requests": 0, "strategy": None, "blocked": None, "cache": None, "notes": []}

_s = requests.Session()
_s.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
                   "Accept": "application/json, text/html;q=0.9,*/*;q=0.8", "Accept-Language": "en-US,en;q=0.9"})


class Blocked(Exception):
    pass


def _polite_get(url, **kw):
    """Ένα request, με όριο και καθυστέρηση. Επιστρέφει response ή None· σηκώνει Blocked αν μας μπλοκάρει."""
    if probe["requests"] >= MAX_REQUESTS:
        probe["notes"].append("έφτασε το όριο requests")
        raise Blocked("request budget")
    if probe["requests"]:
        time.sleep(random.uniform(*DELAY))
    probe["requests"] += 1
    try:
        r = _s.get(url, timeout=40, **kw)
    except requests.RequestException as e:  # ένα δίκτυο-σφάλμα: ΜΙΑ επανάληψη μετά από ανάπαυλα
        time.sleep(15)
        probe["requests"] += 1
        try:
            r = _s.get(url, timeout=40, **kw)
        except requests.RequestException as e2:
            probe["notes"].append(f"network: {e2!r}"[:200])
            return None
    if r.status_code in (403, 429, 503) or "retry-after" in {k.lower() for k in r.headers}:
        probe["blocked"] = {"status": r.status_code, "url": url, "retry_after": r.headers.get("Retry-After")}
        raise Blocked(f"HTTP {r.status_code}")
    if r.status_code != 200:
        probe["notes"].append(f"{r.status_code} {url}"[:200])
        return None
    head = r.text[:3000].lower() if "text/html" in r.headers.get("content-type", "") else ""
    if head and any(w in head for w in BLOCK_WORDS) and "li class=\"product" not in head:
        probe["blocked"] = {"status": 200, "url": url, "note": "σελίδα ελέγχου"}
        raise Blocked("challenge page")
    return r


def fix_years(t):
    """«26/27» → «2026/27» (όπως τα γράφει ο προμηθευτής A), για να πιάνεται η αντιστοίχιση/διπλότυπα."""
    def f(m):
        a, b = int(m.group(1)), int(m.group(2))
        if b == (a + 1) % 100:
            return f"{2000 + a if a <= 40 else 1900 + a}/{m.group(2)}"
        return m.group(0)
    return re.sub(r"\b(\d{2})/(\d{2})\b", f, t)


JST_ALIASES = {"man city": "Manchester City", "man utd": "Manchester United", "man united": "Manchester United",
               "manchester utd": "Manchester United", "spurs": "Tottenham Hotspur", "tottenham": "Tottenham Hotspur",
               "wolves": "Wolverhampton Wanderers", "newcastle": "Newcastle United", "west ham": "West Ham United",
               "leicester": "Leicester City", "brighton": "Brighton & Hove Albion", "atletico": "Atletico Madrid",
               "atletico de madrid": "Atletico Madrid", "fc barcelona": "Barcelona", "barca": "Barcelona",
               "inter": "Inter Milan", "milan": "AC Milan", "bayern": "Bayern Munich", "napoli": "Napoli"}
COLOR_TAIL = re.compile(r"\s+(red|orange|grey|gray|maroon|burgundy|sky|light|dark|royal)$", re.I)


def _srcset_pick(srcset, target=600):
    best, bw = None, None
    for part in re.split(r",\s+", srcset or ""):
        bits = part.strip().split()
        if len(bits) == 2 and bits[1].endswith("w") and bits[1][:-1].isdigit():
            w = int(bits[1][:-1])
            if w >= 450 and (bw is None or abs(w - target) < abs(bw - target)):
                best, bw = bits[0], w
    return best


def via_api():
    out, page, total_pages = [], 1, None
    while True:
        r = _polite_get(f"{BASE}/wp-json/wc/store/v1/products",
                        params={"per_page": 100, "page": page, "orderby": "date", "order": "desc"})
        if r is None:
            probe["notes"].append(f"api page {page}: κανένα αποτέλεσμα")
            break
        try:
            data = r.json()
        except ValueError:
            probe["notes"].append("api: όχι JSON")
            break
        if not isinstance(data, list):
            probe["notes"].append("api: μη αναμενόμενη μορφή")
            break
        total_pages = int(r.headers.get("X-WP-TotalPages") or 0) or total_pages
        for p in data:
            imgs = p.get("images") or []
            im = imgs[0] if imgs else {}
            image = _srcset_pick(im.get("srcset")) or im.get("src") or ""
            out.append({"title": p.get("name") or "", "url": p.get("permalink") or "", "image": image,
                        "in_stock": p.get("is_in_stock", True)})
        if len(data) < 100 or (total_pages and page >= total_pages):
            probe["complete"] = True
            break
        page += 1
    probe["api_total_pages"] = total_pages
    return out


def via_html():
    out, seen = [], set()
    for col in COLLECTIONS:
        url = f"{BASE}/collections/{col}/"
        for _ in range(80):
            r = _polite_get(url)
            if r is None:
                break
            soup = BeautifulSoup(r.text, "lxml")
            cards = soup.select("li.product")
            if not cards:
                break
            for li in cards:
                a = li.select_one("a.woocommerce-LoopProduct-link, a[href*='/product/']")
                h = li.select_one(".woocommerce-loop-product__title, h2, h3")
                im = li.select_one("img")
                if not (a and h and im) or a["href"] in seen:
                    continue
                seen.add(a["href"])
                src = _srcset_pick(im.get("data-srcset") or im.get("srcset")) or im.get("data-src") or im.get("src") or ""
                out.append({"title": h.get_text(" ", strip=True), "url": a["href"], "image": src,
                            "in_stock": "outofstock" not in " ".join(li.get("class", []))})
            nxt = soup.select_one("a.next.page-numbers")
            if not nxt or not nxt.get("href"):
                break
            url = nxt["href"]
    probe["complete"] = bool(out)   # το HTML δεν μπορεί να αποδείξει πληρότητα· θα ξαναδοκιμαστεί στην επόμενη κανονική ανανέωση
    return out


def _load_cache():
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def _save_cache(rows, complete):
    try:
        CACHE.parent.mkdir(exist_ok=True)
        CACHE.write_text(json.dumps({"fetched": datetime.now(timezone.utc).isoformat(timespec="minutes"),
                                     "complete": complete, "rows": rows}, ensure_ascii=False, separators=(",", ":")),
                         encoding="utf-8")
    except Exception as e:  # noqa: BLE001
        probe["notes"].append(f"cache save: {e!r}"[:200])


def _age_days(c):
    try:
        return (datetime.now(timezone.utc) - datetime.fromisoformat(c["fetched"])).total_seconds() / 86400
    except Exception:  # noqa: BLE001
        return 9999


def get_raw(refresh_days=7):
    c = _load_cache()
    fresh_enough = c and c.get("rows") and _age_days(c) < (refresh_days if c.get("complete") else 1)
    if fresh_enough:
        probe["cache"] = f"χρησιμοποιήθηκε cache ({_age_days(c):.1f} ημερών), 0 requests"
        return c["rows"]
    rows = []
    try:
        rows = via_api()
        probe["strategy"] = "store-api"
        if len(rows) < 20:
            probe["notes"].append(f"api έδωσε μόνο {len(rows)} → δοκιμή HTML")
            rows = via_html()
            probe["strategy"] = "html"
    except Blocked as e:
        probe["notes"].append(f"σταμάτησε: {e}")
    except Exception as e:  # noqa: BLE001
        probe["notes"].append(f"σφάλμα: {e!r}"[:300])
    rows = [r for r in rows if r.get("title") and r.get("url") and r.get("image")]
    if rows and (not c or len(rows) >= 0.8 * len(c.get("rows", [])) or probe.get("complete")):
        _save_cache(rows, bool(probe.get("complete")))
        probe["cache"] = f"νέα cache: {len(rows)} προϊόντα"
        return rows
    if c and c.get("rows"):
        probe["cache"] = "το site δεν απάντησε πλήρως → παλιά cache"
        return c["rows"]
    return rows


def collect(existing, guess_team, guess_version, refresh_days=7):
    """Επιστρέφει ΜΟΝΟ τα προϊόντα του D που δεν υπάρχουν ήδη στον κατάλογο (s = «D»)."""
    started = time.time()
    raw = get_raw(refresh_days)
    league_of = {}
    for team, rows in ef._group(existing).items():
        c = Counter(r["league"] for r in rows if r["league"] not in ("Retro", "Παιδικά", "Γυναικεία"))
        if c:
            league_of[team.lower()] = c.most_common(1)[0][0]
    known_keys = {ef.key_of(i["title"], i["team"]) for i in existing}
    canon = {i["team"].lower(): i["team"] for i in existing}
    out, dup, skipped = [], 0, 0
    for p in raw:
        if p.get("in_stock") is False:
            skipped += 1
            continue
        title = ef.clean_title(fix_years(p["title"]))
        if not title or SKIP.search(title) or not p["image"].startswith("https://"):
            skipped += 1
            continue
        team = COLOR_TAIL.sub("", guess_team(title)).strip()
        team = JST_ALIASES.get(team.lower(), team)
        team = ef.ALIASES.get(team.lower(), team)
        team = canon.get(team.lower(), team)
        if not re.search(r"\b(19|20)\d\d\b", title) and team.lower() not in league_of:
            skipped += 1
            continue
        if team.lower() not in league_of:
            hits = [n for n in canon.values() if n.lower() in league_of and len(n) > 3
                    and re.search(rf"\b{re.escape(n)}\b", title, re.I)]
            if hits:
                team = max(hits, key=len)
        k = ef.key_of(title, team)
        if k in known_keys:
            dup += 1
            continue
        known_keys.add(k)
        out.append({"id": hashlib.md5(p["url"].encode()).hexdigest()[:12], "title": title, "team": team,
                    "league": league_of.get(team.lower(), "Άλλες ομάδες"),
                    "version": guess_version(title), "image": p["image"], "s": "D"})
    probe.update({"raw": len(raw), "added": len(out), "duplicates": dup, "skipped": skipped,
                  "seconds": int(time.time() - started)})
    probe["added_samples"] = out[:8]
    return out


def relink(items):
    """Μετά το merge_teams: ξαναβρίσκει πρωτάθλημα για τα προϊόντα D."""
    league_of = {}
    for team, rows in ef._group([i for i in items if i.get("s") not in ("B", "D")]).items():
        c = Counter(r["league"] for r in rows if r["league"] not in ("Retro", "Παιδικά", "Γυναικεία"))
        if c:
            league_of[team.lower()] = c.most_common(1)[0][0]
    for i in items:
        if i.get("s") == "D":
            i["team"] = ef.ALIASES.get(i["team"].lower(), i["team"])
            i["league"] = league_of.get(i["team"].lower()) or ef.LEAGUE_FOR.get(i["team"].lower()) or "Άλλες ομάδες"
    return items
