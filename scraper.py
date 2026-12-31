#!/usr/bin/env python3
"""
Χτίζει το docs/products.json (χωρίς τιμές) από τις συλλογές του προμηθευτή.

  python scraper.py              # κανονική εκτέλεση
  python scraper.py --discover   # τυπώνει όλα τα collection slugs του site (για το config.json)
  python scraper.py --debug arsenal-man   # σώζει το HTML μιας συλλογής στο debug.html για έλεγχο
"""
import csv
import hashlib
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).parent
CONFIG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
BASE = CONFIG["base_url"].rstrip("/")
OUT_DIR = ROOT / "docs"
IMG_DIR = OUT_DIR / "img"
EXTRA_CSV = ROOT / "extra.csv"

session = requests.Session()
session.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
})

PLACEHOLDER_HINTS = ("img-reloading", "loading", "blank.gif", "placeholder", "data:image")
IMG_ATTRS = ("data-src", "data-original", "data-lazy", "data-lazy-src", "lazy-src", "src")


_blocked_streak = 0


def get(url):
    """429/timeout → αργή υποχώρηση (30s, 60s, 120s) αντί για γρήγορες επαναλήψεις που χειροτερεύουν το μπλοκάρισμα."""
    global _blocked_streak
    for attempt in range(4):
        try:
            r = session.get(url, timeout=30)
            if r.status_code == 404:
                return None
            if r.status_code == 429:
                wait = min(int(r.headers.get("Retry-After", 0) or 0) or 30 * 2 ** attempt, 120)
                print(f"  ! {url}: 429 Too Many Requests — περιμένω {wait}s (προσπάθεια {attempt + 1})")
                if attempt == 3:
                    _blocked_streak += 1
                    return None
                time.sleep(wait)
                continue
            r.raise_for_status()
            _blocked_streak = 0
            return r.text
        except requests.RequestException as e:
            print(f"  ! {url}: {e} (προσπάθεια {attempt + 1})")
            time.sleep(5 * (attempt + 1))
    return None


def pick_image(img):
    if img is None:
        return None
    for attr in IMG_ATTRS:
        val = img.get(attr)
        if val and not any(h in val for h in PLACEHOLDER_HINTS):
            return val.strip()
    srcset = img.get("data-srcset") or img.get("srcset")
    if srcset:
        return re.split(r",\s+", srcset.strip())[-1].split(" ")[0]
    return None


def bigger(url):
    # Τα CDN του Ueeshop δέχονται resize παράμετρο· ζητάμε 600px πλάτος.
    return re.sub(r"w_\d+", "w_600", url) if "x-oss-process" in url else url


def clean_title(text):
    text = re.sub(r"\s+", " ", text or "").strip()
    # Αφαιρεί τυχόν τιμή που κόλλησε στον τίτλο (π.χ. "$25.99", "€19").
    text = re.sub(r"[$€£]\s?\d+[.,]?\d*", "", text).strip(" -|")
    return text


def parse_products(html, page_url):
    soup = BeautifulSoup(html, "lxml")
    found = {}
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if "/products/" not in href:
            continue
        url = urljoin(page_url, href).split("?")[0].split("#")[0]
        img = a.find("img")
        image = pick_image(img)
        title = a.get("title") or (img.get("alt") if img else "") or a.get_text(" ")
        title = clean_title(title)
        entry = found.setdefault(url, {"url": url, "title": "", "image": None})
        if title and len(title) > len(entry["title"]):
            entry["title"] = title
        if image and not entry["image"]:
            entry["image"] = urljoin(page_url, image)
    next_link = soup.find("a", rel="next") or soup.find("link", rel="next")
    next_url = urljoin(page_url, next_link["href"]) if next_link and next_link.get("href") else None
    return [p for p in found.values() if p["title"] and p["image"]], next_url


def scrape_collection(slug):
    items, seen = [], set()
    url = f"{BASE}/collections/{slug}"
    for page in range(1, CONFIG["max_pages_per_collection"] + 1):
        html = get(url)
        if not html:
            break
        products, next_url = parse_products(html, url)
        new = [p for p in products if p["url"] not in seen]
        if not new:
            break
        for p in new:
            seen.add(p["url"])
        items.extend(new)
        url = next_url or f"{BASE}/collections/{slug}?page={page + 1}"
        time.sleep(1.5)  # ευγένεια προς τον server
    return items


def save_image(url, pid):
    IMG_DIR.mkdir(parents=True, exist_ok=True)
    ext = Path(urlparse(url).path).suffix.lower() or ".jpg"
    if ext not in (".jpg", ".jpeg", ".png", ".webp"):
        ext = ".jpg"
    dest = IMG_DIR / f"{pid}{ext}"
    if not dest.exists():
        try:
            r = session.get(url, timeout=30)
            r.raise_for_status()
            dest.write_bytes(r.content)
        except requests.RequestException:
            return url
    return f"img/{dest.name}"


def load_extra():
    """Χειροκίνητα προϊόντα (π.χ. από enjoyfball): extra.csv με στήλες title,team,league,version,image"""
    if not EXTRA_CSV.exists():
        return []
    rows = []
    with EXTRA_CSV.open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row.get("title") and row.get("image"):
                pid = hashlib.md5(row["image"].encode()).hexdigest()[:12]
                rows.append({
                    "id": pid,
                    "title": row["title"].strip(),
                    "team": row.get("team", "").strip(),
                    "league": row.get("league", "").strip() or "Άλλα πρωταθλήματα",
                    "version": row.get("version", "").strip() or "Fan",
                    "image": row["image"].strip(),
                })
    return rows



TEAM_STOP = re.compile(
    r"(\b(home|away|third|fourth|pre-?match|training|goalkeeper|gk|special|"
    r"anniversary|concept|edition|jersey|kit|shirt|suit|vest|jacket|hoodie|"
    r"sweatshirt|tracksuit|shorts|polo|windbreaker|long sleeve|short sleeve|kids|women|"
    r"fan version|player version|retro|commemorative|limited|world cup|euro cup|euro|"
    r"copa america|full[- ]zip|reversible|casual|baseball|second|season|leisure|"
    r"ucl|champions|champions league|european cup|fa cup|final|terrace icons|"
    r"oktoberfest|avengers|lv|snake|china knot|hollywood|night|soccer|men'?s|"
    r"black|white|green|blue|pink|yellow|lake green|navy|gold|purple|"
    r"\d+(st|nd|rd|th)|\d-star|\d{4})\b|\bx\b|✖|#\d|\()", re.I)

TEAM_PREFIX = re.compile(r"^(unisex|youth|men'?s|women'?s|adidas|nike|puma|world cup|copa am[eé]rica)\s+", re.I)

NBA_TEAMS = [
    "Atlanta Hawks", "Boston Celtics", "Brooklyn Nets", "Charlotte Hornets", "Chicago Bulls",
    "Cleveland Cavaliers", "Dallas Mavericks", "Denver Nuggets", "Detroit Pistons",
    "Golden State Warriors", "Houston Rockets", "Indiana Pacers", "Los Angeles Clippers",
    "LA Clippers", "Los Angeles Lakers", "Memphis Grizzlies", "Miami Heat", "Milwaukee Bucks",
    "Minnesota Timberwolves", "New Orleans Pelicans", "New York Knicks", "Oklahoma City Thunder",
    "Orlando Magic", "Philadelphia 76ers", "Phoenix Suns", "Portland Trail Blazers",
    "Sacramento Kings", "San Antonio Spurs", "Toronto Raptors", "Utah Jazz", "Washington Wizards",
]

TEAM_ALIASES = {
    "Bayern": "Bayern Munich", "Paris Saint-Germain": "PSG", "Inter Miami CF": "Inter Miami",
    "Inter Miami FC": "Inter Miami", "Galatasaray S.K.": "Galatasaray", "Parma Calcio 1913": "Parma Calcio",
    "Villarreal CF": "Villarreal", "VFB Stuttgart": "Stuttgart", "UD Las Palmas": "Las Palmas",
    "Roma": "AS Roma", "Lyon": "Olympique Lyonnais", "LA Clippers": "Los Angeles Clippers",
    "Messi": "Argentina", "Maradona": "Argentina", "Ronaldo": "Portugal",
    "Paris": "Paris FC", "Inter Milan Second": "Inter Milan",
}


def guess_version(title):
    t = title.lower()
    if "kid" in t or "child" in t or "baby" in t or "youth" in t:
        return "Παιδικά"
    if "women" in t or "woman" in t or "female" in t:
        return "Γυναικεία"
    if "retro" in t or re.search(r"\b(19[5-9]\d|200\d|201[0-9])\b", t):
        return "Retro"
    if "player" in t:
        return "Player"
    return "Fan"


def guess_team(title):
    if re.search(r"\b(cleats|boots)\b", title, re.I):
        return "Παπούτσια"
    for nba in NBA_TEAMS:
        if nba.lower() in title.lower():
            return TEAM_ALIASES.get(nba, nba)
    t = re.sub(r"^\s*(retro\s+)?", "", title, flags=re.I)
    t = re.sub(r"^\s*\d{2,4}(\s*[/-]\s*\d{2,4})?\s*", "", t)
    t = re.sub(r"^\s*(retro\s+)?", "", t, flags=re.I)
    for _ in range(3):
        t = TEAM_PREFIX.sub("", t)
    m = TEAM_STOP.search(t)
    team = t[:m.start()] if m else t
    team = re.sub(r"\s+", " ", team).strip(" -|,.&")
    return TEAM_ALIASES.get(team, team) or "Άλλα"


def merge_teams(items):
    """Ενώνει παραλλαγές («Juventus Del Piero» → «Juventus») και βρίσκει ομάδα για όσα έμειναν «Άλλα»."""
    from collections import Counter
    counts = Counter(i["team"] for i in items)
    generic = {"FC", "New York", "Real", "Club", "Inter", "Paris", "Los Angeles", "Άλλα", "Παπούτσια"}
    known = {n for n, c in counts.items() if c >= 2 and n not in generic}
    nba = set(NBA_TEAMS) | set(TEAM_ALIASES.values())

    def base(name):
        if name in nba:
            return name
        words = name.split()
        for n in range(1, len(words)):
            cand = " ".join(words[:n])
            if cand in known:
                return cand
        return name

    for i in items:
        team = base(i["team"])
        if team == "Άλλα":
            hits = [k for k in known if re.search(rf"\b{re.escape(k)}\b", i["title"], re.I)]
            team = max(hits, key=len) if hits else team
        i["team"] = TEAM_ALIASES.get(team, team)
    return items


def build():
    labels = CONFIG["versions"]
    out, seen_urls = [], set()

    for col in CONFIG.get("collections", []):
        if _blocked_streak >= 3:
            print("! Ο A μας μπλόκαρε (3 συνεχόμενες συλλογές με 429) — σταματάω να τον ζορίζω για σήμερα")
            break
        print(f"→ {col['league']} ({col['slug']})")
        for p in scrape_collection(col["slug"]):
            if p["url"] in seen_urls:
                continue
            seen_urls.add(p["url"])
            pid = hashlib.md5(p["url"].encode()).hexdigest()[:12]
            image = bigger(p["image"])
            if CONFIG.get("download_images"):
                image = save_image(image, pid)
            out.append({"id": pid, "title": p["title"],
                        "team": col.get("team") or guess_team(p["title"]),
                        "league": col["league"], "version": guess_version(p["title"]),
                        "image": image})
        print(f"   σύνολο μέχρι τώρα: {len(out)}")
    for team in CONFIG["teams"]:
        for key, label in labels.items():
            slug = team.get(key)
            if not slug:
                continue
            print(f"→ {team['name']} / {label} ({slug})")
            for p in scrape_collection(slug):
                if p["url"] in seen_urls:
                    continue
                seen_urls.add(p["url"])
                pid = hashlib.md5(p["url"].encode()).hexdigest()[:12]
                image = bigger(p["image"])
                if CONFIG.get("download_images"):
                    image = save_image(image, pid)
                out.append({
                    "id": pid,
                    "title": p["title"],
                    "team": team["name"],
                    "league": team["league"],
                    "version": label,
                    "image": image,
                })
            print(f"   σύνολο μέχρι τώρα: {len(out)}")

    if not out:
        try:
            prev = json.loads((OUT_DIR / "products.json").read_text(encoding="utf-8"))["items"]
            extra_ids = {e["id"] for e in load_extra()}
            out = [i for i in prev if i.get("s") not in ("B", "C", "D") and i.get("id") not in extra_ids]
            print(f"! Ο προμηθευτής A δεν απάντησε — κρατάω τα {len(out)} προηγούμενα προϊόντα του και συνεχίζω με τους άλλους")
        except Exception as e:  # noqa: BLE001
            print(f"  ! δεν βρέθηκε προηγούμενος κατάλογος: {e}")

    merge_teams(out)
    if CONFIG.get("enjoyfball", True) and out:
        try:
            import enjoyfball
            print("→ Δεύτερος προμηθευτής (B)")
            extra = enjoyfball.collect(get, out, guess_team, guess_version)
            print(f"   +{len(extra)} νέα προϊόντα")
            out.extend(extra)
            merge_teams(out)
            enjoyfball.relink(out)
        except Exception as e:  # ποτέ δεν σταματάμε τον κύριο κατάλογο
            print(f"  ! Προμηθευτής B απέτυχε: {e}")
            try:
                enjoyfball.probe["fatal"] = repr(e)[:500]
            except Exception:
                pass
        try:
            OUT_DIR.mkdir(exist_ok=True)
            (OUT_DIR / "ef_probe.json").write_text(json.dumps(enjoyfball.probe, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            pass
    if CONFIG.get("vfe", True) and out:
        try:
            import vfe
            print("→ Ελλάδα & Κύπρος (πηγή C)")
            extra = vfe.collect()
            print(f"   +{len(extra)} νέα προϊόντα")
            out.extend(extra)
        except Exception as e:  # ποτέ δεν σταματάμε τον κύριο κατάλογο
            print(f"  ! Πηγή C απέτυχε: {e}")
        try:
            OUT_DIR.mkdir(exist_ok=True)
            (OUT_DIR / "vfe_probe.json").write_text(json.dumps(vfe.probe, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            pass
    if CONFIG.get("jst", True) and out:
        try:
            import jst
            print("→ Τέταρτος προμηθευτής (D · jerseystonker)")
            extra = jst.collect(out, guess_team, guess_version, CONFIG.get("jst_refresh_days", 7))
            print(f"   +{len(extra)} νέα προϊόντα")
            out.extend(extra)
            merge_teams(out)
            jst.relink(out)
        except Exception as e:  # ποτέ δεν σταματάμε τον κύριο κατάλογο
            print(f"  ! Πηγή D απέτυχε: {e}")
            try:
                jst.probe["fatal"] = repr(e)[:500]
            except Exception:
                pass
        try:
            OUT_DIR.mkdir(exist_ok=True)
            (OUT_DIR / "jst_probe.json").write_text(json.dumps(jst.probe, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:
            pass
    GR = {"Olympiacos", "Panathinaikos", "PAOK", "AEK Athens", "AEK Larnaca", "Omonia", "Aris", "APOEL", "Anorthosis", "Greece", "Cyprus"}
    for i in out:
        if i["team"] in GR:
            i["league"] = "Ελλάδα & Κύπρος"
    out.extend(load_extra())

    if not out:
        print("Δεν βρέθηκε κανένα προϊόν — δεν αλλάζω το products.json. Τρέξε --debug για έλεγχο.")
        sys.exit(1)

    OUT_DIR.mkdir(exist_ok=True)
    data = {
        "shop": CONFIG["shop_name"],
        "instagram": CONFIG["instagram"],
        "updated": datetime.now(timezone.utc).isoformat(timespec="minutes"),
        "items": out,
    }
    (OUT_DIR / "products.json").write_text(
        json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"✓ Γράφτηκαν {len(out)} προϊόντα στο docs/products.json")


def discover():
    html = get(BASE + "/")
    soup = BeautifulSoup(html or "", "lxml")
    seen = {}
    for a in soup.find_all("a", href=True):
        m = re.search(r"/collections/([^/?#]+)", a["href"])
        if m:
            seen.setdefault(m.group(1), a.get("title") or a.get_text(strip=True))
    for slug, title in sorted(seen.items()):
        print(f"{slug:55} {title}")


def debug(slug):
    url = f"{BASE}/collections/{slug}"
    html = get(url) or ""
    (ROOT / "debug.html").write_text(html, encoding="utf-8")
    products, next_url = parse_products(html, url)
    print(f"Βρέθηκαν {len(products)} προϊόντα, επόμενη σελίδα: {next_url}")
    for p in products[:10]:
        print(" -", p["title"], "|", p["image"])


if __name__ == "__main__":
    if "--discover" in sys.argv:
        discover()
    elif "--debug" in sys.argv:
        debug(sys.argv[sys.argv.index("--debug") + 1])
    else:
        build()
