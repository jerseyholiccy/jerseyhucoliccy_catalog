# JerseyHubCY – Κατάλογος

Στατικός κατάλογος (χωρίς τιμές) που ενημερώνεται αυτόματα κάθε πρωί από τις συλλογές του προμηθευτή.
Δωρεάν: GitHub Actions (scraper) + GitHub Pages (φιλοξενία).

## Στήσιμο (10 λεπτά)
1. Νέο **public** repo στο GitHub (π.χ. `jerseyhubcy`) και ανέβασε όλα τα αρχεία, μαζί με τον φάκελο `.github`.
2. Settings → Pages → Source: *Deploy from a branch* → `main` / `/docs` → Save.
3. Actions → «Ενημέρωση καταλόγου» → **Run workflow** για το πρώτο γέμισμα.
4. Σε 1–2 λεπτά ο κατάλογος είναι στο `https://<username>.github.io/jerseyhubcy/` → βάλ' το στο bio.

## Τοπικά / έλεγχος
```
pip install -r requirements.txt
python scraper.py --debug arsenal-man   # δείχνει τι πιάνει από μία συλλογή
python scraper.py --discover            # όλα τα slugs του site, για να προσθέσεις ομάδες
python scraper.py                       # χτίζει docs/products.json
cd docs && python -m http.server        # προεπισκόπηση στο localhost:8000
```
Αν το `--debug` βγάλει 0 προϊόντα, άνοιξε το `debug.html` και προσάρμοσε το `parse_products()` στο `scraper.py`.

## Ρυθμίσεις (`config.json`)
- `teams`: ποιες ομάδες/τύποι μπαίνουν. Κάθε τύπος (`fan`, `player`, `kids`, `women`, `retro`) είναι το slug της συλλογής.
- `download_images: true`: κατεβάζει τις φωτογραφίες στο repo αντί να τις φορτώνει από το CDN του προμηθευτή.
- `instagram`: το handle για το κουμπί μηνύματος.

## Χειροκίνητα προϊόντα (π.χ. enjoyfball)
Μετονόμασε το `extra.csv.example` σε `extra.csv` και πρόσθεσε γραμμές `title,team,league,version,image`.
Ενώνονται με τα υπόλοιπα σε κάθε ενημέρωση.

## Custom domain (προαιρετικό)
Settings → Pages → Custom domain, π.χ. `catalog.jerseyhubcy.com` (~10€/χρόνο το domain).
