"""
Τρίτη πηγή (vintagefootyera.com, WooCommerce) — ΜΟΝΟ ελληνικές και κυπριακές ομάδες.

Δοκιμάζει με τη σειρά: WooCommerce Store API → HTML αναζήτησης.
Ό,τι κι αν γίνει, δεν σταματά ποτέ τον κύριο scraper. Γράφει docs/vfe_probe.json για έλεγχο.
Προϊόντα με εικόνα που φαίνεται φτιαγμένη από AI (όνομα αρχείου «ChatGPT…») και όσα δεν έχουν απόθεμα παραλείπονται.
"""
import hashlib
import html
import re
import time

import requests
from bs4 import BeautifulSoup

BASE = "https://vintagefootyera.com"
LEAGUE = "Ελλάδα & Κύπρος"
SEARCHES = ["olympiacos", "panathinaikos", "paok", "aek", "omonia", "aris thessaloniki",
            "apoel", "anorthosis", "greece", "cyprus", "trabzonspor", "gremio", "botafogo",
            "fortaleza", "hajduk", "red star"]
# κλειδί (πεζά, όπως φαίνεται στον τίτλο) → όνομα ομάδας στον κατάλογο
GRCY = "Ελλάδα & Κύπρος"
TEAMS = {
    "olympiacos": ("Olympiacos", GRCY), "panathinaikos": ("Panathinaikos", GRCY), "paok": ("PAOK", GRCY),
    "aek": ("AEK Athens", GRCY), "aek athens": ("AEK Athens", GRCY), "aek larnaca": ("AEK Larnaca", GRCY),
    "omonia": ("Omonia", GRCY), "aris thessaloniki": ("Aris", GRCY), "apoel": ("APOEL", GRCY),
    "anorthosis": ("Anorthosis", GRCY), "greece": ("Greece", GRCY), "cyprus": ("Cyprus", GRCY),
    # ομάδες που λείπουν από τους άλλους δύο προμηθευτές
    "trabzonspor": ("Trabzonspor", "Τουρκία"), "gremio": ("Gremio", "Βραζιλία"), "grêmio": ("Gremio", "Βραζιλία"),
    "botafogo": ("Botafogo", "Βραζιλία"), "fortaleza": ("Fortaleza", "Βραζιλία"),
    "hajduk": ("Hajduk Split", "Άλλες ευρωπαϊκές"), "red star": ("Red Star Belgrade", "Άλλες ευρωπαϊκές"),
}
CATEGORIES = ["other-football-shirts"]
SKIP = re.compile(r"\b(scarf|cap|hat|bag|ball|socks|gloves|keychain|patch|gift card|shipping)\b", re.I)
probe = {"api": {}, "html": {}, "kept": 0}

_s = requests.Session()
_s.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0 Safari/537.36", "Accept-Language": "en-US,en;q=0.9"})


def _get(url, **kw):
    for _ in range(3):
        try:
            r = _s.get(url, timeout=30, **kw)
            if r.status_code in (400, 401, 403, 404):
                return r
            r.raise_for_status()
            return r
        except Exception:  # noqa: BLE001
            time.sleep(3)
    return None


def team_of(title):
    """→ (όνομα ομάδας, league) ή None"""
    t = title.lower()
    for k in sorted(TEAMS, key=len, reverse=True):
        if re.search(rf"\b{re.escape(k)}", t):
            return TEAMS[k]
    return None


def version_of(title):
    t = title.lower()
    if "kid" in t:
        return "Παιδικά"
    if "women" in t:
        return "Γυναικεία"
    if "retro" in t or "vintage" in t:
        return "Retro"
    m = re.search(r"\b(\d{2})\s*/\s*(\d{2})\b", t)
    if m:
        yy = int(m.group(1))
        if yy >= 50 or yy <= 19:
            return "Retro"
    if "player" in t:
        return "Player"
    return "Fan"


def clean_title(name):
    name = html.unescape(re.sub(r"<[^>]+>", "", name)).replace("–", "-").replace("—", "-")
    return re.sub(r"\s+", " ", name).strip()


def _from_api(term, kind="search"):
    out, page = [], 1
    while page <= 6:
        r = _get(f"{BASE}/wp-json/wc/store/v1/products",
                 params={kind: term, "per_page": 100, "page": page})
        if r is None or r.status_code != 200:
            probe["api"][f"{kind}:{term}"] = f"status {getattr(r, 'status_code', None)}"
            break
        try:
            data = r.json()
        except Exception:  # noqa: BLE001
            probe["api"][f"{kind}:{term}"] = "not json"
            break
        for p in data:
            imgs = p.get("images") or []
            out.append({"title": clean_title(p.get("name", "")), "url": p.get("permalink", ""),
                        "image": (imgs[0].get("src") if imgs else "") or "",
                        "in_stock": p.get("is_in_stock", True)})
        probe["api"][f"{kind}:{term}"] = len(out)
        if len(data) < 100:
            break
        page += 1
    return out


def _from_html(term, kind="search"):
    out = []
    if kind == "category":
        r = _get(f"{BASE}/product-category/{term}/")
    else:
        r = _get(f"{BASE}/", params={"s": term, "post_type": "product"})
    if r is None or r.status_code != 200:
        probe["html"][f"{kind}:{term}"] = f"status {getattr(r, 'status_code', None)}"
        return out
    soup = BeautifulSoup(r.text, "lxml")
    for li in soup.select("li.product"):
        a = li.select_one("a.woocommerce-LoopProduct-link, a[href]")
        h = li.select_one(".woocommerce-loop-product__title, h2, h3")
        im = li.select_one("img")
        if not (a and h and im):
            continue
        src = im.get("data-src") or im.get("data-lazy-src") or im.get("src") or ""
        src = re.sub(r"\?.*$", "", src)
        # i0.wp.com/vintagefootyera.com/... → κανονικό url
        src = re.sub(r"^https://i\d\.wp\.com/", "https://", src)
        src = re.sub(r"-\d+x\d+(\.\w+)$", r"\1", src)
        out.append({"title": clean_title(h.get_text()), "url": a["href"], "image": src,
                    "in_stock": "outofstock" not in " ".join(li.get("class", []))})
    probe["html"][f"{kind}:{term}"] = len(out)
    return out


def collect(existing_urls=()):
    rows, seen = [], set(existing_urls)
    jobs = [(c, "category") for c in CATEGORIES] + [(t, "search") for t in SEARCHES]
    for term, kind in jobs:
        found = _from_api(term, kind)
        if not found:
            found = _from_html(term, kind)
        for p in found:
            if not p["title"] or not p["url"] or p["url"] in seen:
                continue
            hit = team_of(p["title"])
            if not hit:
                continue
            team, league = hit
            if SKIP.search(p["title"]) or not p["in_stock"] or not p["image"].startswith("https://"):
                continue
            if "chatgpt" in p["image"].lower():
                continue
            seen.add(p["url"])
            rows.append({"id": hashlib.md5(p["url"].encode()).hexdigest()[:12], "title": p["title"],
                         "team": team, "league": league, "version": version_of(p["title"]),
                         "image": p["image"], "s": "C"})
        time.sleep(1)
    probe["kept"] = len(rows)
    return rows
