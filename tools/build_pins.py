"""Cloud Pinterest feed for Wink & Grin. Runs on GitHub Actions (.github/workflows/pins.yml), no Mac involved.

Source of WHAT to pin: the Drive folder "Wink&Grin Pinterest Mockups" (shared view-only by link).
  - every image there = one pin. Name it after the tee, e.g. "Sometimes I Just Be Fartin.png".
  - optional caption: a .txt file with the same name ("Sometimes I Just Be Fartin.txt").
  - to force the store match, end the name with "__<store-slug>", e.g. "Frog__fartin-frog.png".
Source of the LINK: winkandgrin.com's public catalog API. A mockup is pinned only once its tee is live on the store
(matched by name); until then it waits and is retried on the next run.
Output: wg/<slug>.jpg + wg/<slug>.html (page with a "Shop this tee" button; Pinterest only accepts feed links on the
claimed site hesghani.github.io/merch-pins) + wg/feed.xml, which Pinterest auto-publishes to board "Funny Graphic Tees".
"""
import datetime as dt, email.utils, html, io, json, os, re, sys, urllib.parse, urllib.request

FOLDER = '1XFZl5NU9ZRDeVt9qFOvi3_SHHn85MIuF'
STORE, STORE_SLUG = 'https://winkandgrin.com', 'KKGg'
SITE = 'https://hesghani.github.io/merch-pins/wg/'
WG = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'wg')
ITEMS, KEEP = os.path.join(WG, 'items.json'), 200
UA = {'User-Agent': 'Mozilla/5.0 (WinkAndGrinPins)'}
STOP = set('a an the and of to my i im is it its me tee tees t shirt tshirt shirts funny mockup png jpg jpeg final v1 v2 v3 '
           'black navy charcoal white grey gray front back flat lay'.split())
PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{t} – Wink &amp; Grin</title><meta name="description" content="{d}"><link rel="canonical" href="{page}">
<meta property="og:title" content="{t}"><meta property="og:description" content="{d}"><meta property="og:image" content="{img}"><meta property="og:url" content="{page}">
<style>body{{font-family:-apple-system,Segoe UI,Roboto,sans-serif;max-width:560px;margin:0 auto;padding:16px;color:#222;text-align:center}}
img{{width:100%;border-radius:12px}}a.b{{display:block;margin:18px 0;padding:18px;background:#e60023;color:#fff;font-size:22px;font-weight:700;border-radius:40px;text-decoration:none}}</style></head><body>
<h1 style="font-size:24px">{t}</h1><a href="{shop}"><img src="{img}" alt="{t}"></a>
<a class="b" href="{shop}">Shop this tee →</a><p>{d}</p>
<p style="font-size:13px;color:#777">Sold by Wink &amp; Grin (Ilizin LLC) at winkandgrin.com · <a href="../privacy.html">Privacy</a></p></body></html>
"""
CATALOG_Q = """query($storeSlug:String!,$language:String!,$currency:String!,$query:String!,$searchAfter:String,$productTagsLvl0:[String!]!,
$productTagsLvl1:[String!]!,$collectionsLvl0:[String!]!,$collectionsLvl1:[String!]!){searchCatalogGroups(storeSlug:$storeSlug,
language:$language,currency:$currency,query:$query,searchAfter:$searchAfter,productTagsLvl0:$productTagsLvl0,productTagsLvl1:
$productTagsLvl1,collectionsLvl0:$collectionsLvl0,collectionsLvl1:$collectionsLvl1){groups{name slug merchProduct{name description}}
pagination{hasNextPage nextCursor}}}"""


def get(url, data=None, headers=None):
    req = urllib.request.Request(url, data, {**UA, **(headers or {})})
    return urllib.request.urlopen(req, timeout=60).read()


def store_catalog():
    out, after = [], None
    for _ in range(50):
        v = {'storeSlug': STORE_SLUG, 'language': 'en', 'currency': 'USD', 'query': '', 'searchAfter': after,
             'productTagsLvl0': [], 'productTagsLvl1': [], 'collectionsLvl0': [], 'collectionsLvl1': []}
        d = json.loads(get(STORE + '/api/graphql', json.dumps({'query': CATALOG_Q, 'variables': v}).encode(),
                           {'Content-Type': 'application/json'}))['data']['searchCatalogGroups']
        out += d['groups']
        if not d['pagination']['hasNextPage']: return out
        after = d['pagination']['nextCursor']
    return out


def drive_files():
    """(id, name) of every file in the public Drive folder."""
    s = get(f'https://drive.google.com/embeddedfolderview?id={FOLDER}').decode('utf-8', 'replace')
    ids = re.findall(r'id="entry-([\w-]+)"', s)
    names = [html.unescape(n) for n in re.findall(r'class="flip-entry-title">([^<]*)<', s)]
    if len(ids) != len(names): sys.exit(f'Drive folder listing looks wrong ({len(ids)} ids, {len(names)} names)')
    return list(zip(ids, names))


def words(t):
    t = re.sub(r'([a-z])([A-Z])', r'\1 \2', t)
    return {w for w in re.findall(r'[a-z0-9]+', t.lower().replace("'", '')) if w not in STOP and not re.fullmatch(r'[a-z]{2}\d{2}|\d+', w)}


def match(name, catalog):
    """Store group for a mockup name, or None. Explicit '__slug' wins; else best word overlap (>= 2 words, >= 60%)."""
    stem = os.path.splitext(name)[0]
    if '__' in stem:
        slug = stem.rsplit('__', 1)[1].strip().lower()
        return next((g for g in catalog if g['slug'].lower() == slug), None) or next(  # Mayzing adds -1 when a URL is taken
            (g for g in catalog if re.fullmatch(re.escape(slug) + r'-\d+', g['slug'].lower())), None)
    mw, best, score = words(stem), None, 0
    for g in catalog:
        gw = words(f"{g['name']} {g['slug']} {(g.get('merchProduct') or {}).get('name', '')}")
        common = len(mw & gw)
        sc = common / max(1, min(len(mw), len(gw)))
        if common >= 2 and sc >= 0.6 and (sc, common) > (score, 0):
            best, score = g, sc
    return best


def main():
    os.makedirs(WG, exist_ok=True)
    items = json.load(open(ITEMS)) if os.path.exists(ITEMS) else []
    pinned = {i['link'].rstrip('/').rsplit('/', 1)[-1].lower() for i in items}
    status = {'run_at': dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), 'errors': []}
    try: catalog = store_catalog()
    except Exception as ex: catalog = []; status['errors'].append(f'store API: {ex}')
    try: files = drive_files()
    except Exception as ex:
        files = []
        status['errors'].append('Drive folder not shared "anyone with the link" (401)' if '401' in str(ex) else f'Drive: {ex}')
    texts = {os.path.splitext(n)[0]: fid for fid, n in files if n.lower().endswith('.txt')}
    added, waiting = [], []
    for fid, name in files:
        if name.startswith('_') or not re.search(r'\.(png|jpe?g|webp)$', name, re.I): continue  # '_design__…' = print file for the store, not a post
        g = match(name, catalog)
        if not g: waiting.append(name); continue
        slug = g['slug']
        if slug.lower() in pinned: continue
        from PIL import Image
        try: im = Image.open(io.BytesIO(get(f'https://drive.google.com/uc?export=download&id={fid}'))).convert('RGB')
        except Exception as ex: status['errors'].append(f'download {name}: {ex}'); continue
        im.thumbnail((1500, 2250)); im.save(f'{WG}/{slug}.jpg', 'JPEG', quality=88)
        stem = os.path.splitext(name)[0]
        desc = get(f'https://drive.google.com/uc?export=download&id={texts[stem]}').decode('utf-8', 'replace') \
            if stem in texts else ((g.get('merchProduct') or {}).get('description') or '')
        if desc.startswith('Made by our small family-run shop'): desc = ''
        title = ((g.get('merchProduct') or {}).get('name') or g['name']).strip()
        desc = re.sub(r'#\w+', '', desc); desc = re.sub(r'\s+', ' ', desc).strip() or f'{title} from Wink & Grin.'
        items.append({'slug': slug, 'title': title, 'desc': desc[:480], 'link': f'{STORE}/{slug}',
                      'at': dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')})
        pinned.add(slug.lower()); added.append(slug)
    items = sorted(items, key=lambda i: i['at'])[-KEEP:]
    json.dump(items, open(ITEMS, 'w'), indent=1, ensure_ascii=False)
    e = html.escape
    rss = ['<?xml version="1.0" encoding="UTF-8"?>', '<rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/"><channel>',
           '<title>Wink &amp; Grin tees</title><link>https://hesghani.github.io/merch-pins/</link>',
           '<description>Funny graphic tees from Wink &amp; Grin</description>']
    for i in items:
        slug, img, page = i['slug'], SITE + i['slug'] + '.jpg', SITE + i['slug'] + '.html'
        if not os.path.exists(f'{WG}/{slug}.jpg'): continue
        shop = i['link'] + '?utm_source=pinterest&utm_medium=organic'
        open(f'{WG}/{slug}.html', 'w').write(PAGE.format(t=e(i['title']), d=e(i['desc']), img=img, shop=e(shop), page=page))
        when = dt.datetime.strptime(i['at'], '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=dt.timezone.utc)
        body = f'<img src="{img}"/><p>{e(i["desc"])}</p>'
        rss.append(f'<item><title>{e(i["title"])}</title><link>{page}</link><guid isPermaLink="false">wg-{slug}</guid>'
                   f'<pubDate>{email.utils.format_datetime(when)}</pubDate><description>{e(body)}</description>'
                   f'<enclosure url="{img}" type="image/jpeg" length="{os.path.getsize(f"{WG}/{slug}.jpg")}"/>'
                   f'<media:content url="{img}" medium="image" type="image/jpeg"/></item>')
    rss.append('</channel></rss>')
    open(f'{WG}/feed.xml', 'w').write('\n'.join(rss) + '\n')
    status.update(store_tees=len(catalog), drive_files=len(files), new_pins=added, waiting_for_store=waiting, feed_items=len(items))
    json.dump(status, open(f'{WG}/status.json', 'w'), indent=1, ensure_ascii=False)
    print(json.dumps(status, indent=1, ensure_ascii=False))


if __name__ == '__main__':
    main()
