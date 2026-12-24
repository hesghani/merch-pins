"""Cloud TikTok videos for Wink & Grin. Runs on GitHub Actions (.github/workflows/tiktok.yml), no Mac and no phone involved.

Same source, video and choice as the YouTube Shorts (tools/build_shorts.py): each image in the public Drive mockups folder that matches a
LIVE tee becomes one 8-second vertical video; today's plan first, drawings before text-only; leftovers only fill slots free after 18:30 UTC.
Publishing goes through Buffer (free plan, approved by TikTok, so posts are public): the video is uploaded to Buffer with a time and
Buffer posts it. PER_DAY = 3 because Buffer warns that TikTok gives zero views to API accounts posting more than 1-3 a day.
Every post is declared as own-brand promotion and as AI-made (the mockup photos are), as TikTok requires.
Auth: secret BUFFER_API_KEY (scopes: account, posts and assets, read + write). No key or no TikTok channel yet = does nothing.
More than one TikTok channel in Buffer: set the repository variable TIKTOK_CHANNEL to the right name.
No duplicates: tt/posted.json AND the store link in the captions Buffer already holds. If tt/HOLD exists nothing is posted.
  python3 tools/build_tiktok.py            # schedule today's videos
  python3 tools/build_tiktok.py --draft    # one real upload saved as a Buffer DRAFT: tests everything, publishes nothing
  python3 tools/build_tiktok.py --check    # only test the key and the TikTok connection
  python3 tools/build_tiktok.py --dry-run  # render and show what would be posted; needs no key
"""
import base64, datetime as dt, json, os, re, sys, tempfile, urllib.error
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_pins import drive_files, get, match, store_catalog
from build_shorts import FILL_FROM, PER_DAY, day_slots, pick, pick_track, plan_order, render

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
POSTED, HOLD = os.path.join(ROOT, 'tt', 'posted.json'), os.path.join(ROOT, 'tt', 'HOLD')
TAGS = '#funnyshirts #graphictee #funny #relatable #giftideas'  # TikTok allows 5 at most
KEY = os.environ.get('BUFFER_API_KEY', '').strip()
CREATE = '''mutation($input: CreatePostInput!) { createPost(input: $input) {
  ... on PostActionSuccess { post { id dueAt status } }  ... on MutationError { message } } }'''


def http(url, body, headers):
    try: return json.loads(get(url, body, {'Authorization': 'Bearer ' + KEY, **headers}))
    except urllib.error.HTTPError as e: sys.exit(f'Buffer refused: HTTP {e.code} {e.read().decode("utf-8", "replace")[:500]}')


def gql(query, **variables):
    r = http('https://api.buffer.com', json.dumps({'query': query, 'variables': variables}).encode(), {'Content-Type': 'application/json'})
    if r.get('errors'): sys.exit('Buffer error: ' + '; '.join(e.get('message', '?') for e in r['errors'])[:500])
    return r['data']


def channel():
    """(organization id, TikTok channel id), or None when no TikTok account is connected in Buffer yet."""
    found = []
    for o in gql('{ account { organizations { id } } }')['account']['organizations']:
        q = 'query($o: OrganizationId!) { channels(input: {organizationId: $o}) { id name service isDisconnected isQueuePaused } }'
        found += [(o['id'], c) for c in gql(q, o=o['id'])['channels'] if c['service'] == 'tiktok']
    want = os.environ.get('TIKTOK_CHANNEL', '').strip().lstrip('@').lower()
    if want: found = [x for x in found if (x[1]['name'] or '').lstrip('@').lower() == want]
    if not found: return None
    if len(found) > 1: sys.exit(f'{len(found)} TikTok accounts in Buffer: set the repository variable TIKTOK_CHANNEL to the one to use')
    org, c = found[0]
    if c['isDisconnected']: sys.exit('TikTok is disconnected in Buffer: reconnect it at publish.buffer.com/settings/channels')
    if c['isQueuePaused']: print('::warning::the TikTok queue is paused in Buffer')
    return org, c['id']


def in_buffer(org, ch):
    """Posts Buffer holds for this channel from the last 14 days (older ones are in tt/posted.json). Free plan = 1,000 requests a month."""
    since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=14)).strftime('%Y-%m-%dT%H:%M:%SZ')
    q = '''query($o: OrganizationId!, $c: [ChannelId!], $after: String, $since: DateTime) { posts(first: 50, after: $after, input: {organizationId: $o,
        filter: {channelIds: $c, dueAt: {start: $since}, status: [scheduled, sending, sent, error]}}) { edges { node { text dueAt status error { message } } }
        pageInfo { hasNextPage endCursor } } }'''
    out, after = [], None
    for _ in range(20):
        r = gql(q, o=org, c=[ch], after=after, since=since)['posts']
        out += [e['node'] for e in r['edges']]
        if not r['pageInfo']['hasNextPage']: break
        after = r['pageInfo']['endCursor']
    for p in out:
        if p['status'] == 'error': print(f"::warning::TikTok post failed ({p['dueAt']}): {(p.get('error') or {}).get('message')}")
    return out


def upload(org, path):
    b64 = lambda s: base64.b64encode(s.encode()).decode()
    data = open(path, 'rb').read()
    a = http('https://uploads.buffer.com/uploads', data, {
        'Tus-Resumable': '1.0.0', 'Content-Type': 'application/offset+octet-stream', 'Upload-Length': str(len(data)),
        'Upload-Metadata': f'filename {b64(os.path.basename(path))},organizationId {b64(org)}'})
    if a.get('status') != 'ready': sys.exit(f'Buffer did not accept the video: {a.get("status")}')
    return a['id']


def caption(text, slug, track):
    text = re.sub(r'(?i)shirt link in bio\s*🔗?|#\w+', '', text).strip() or 'If you get it, wear it 👕'
    credit = '\n\nMusic: "Monkeys Spinning Monkeys" Kevin MacLeod (incompetech.com), CC BY 4.0' if 'kevinmacleod' in (track or '').lower() else ''
    return f'{text}\n\n👕 winkandgrin.com/{slug}\n\n{TAGS}{credit}'


def linked(slug, texts):
    """True when a caption already links this tee (whole slug: 'cat' must not match 'cat-mom')."""
    return any(re.search(rf'winkandgrin\.com/{re.escape(slug)}(?![\w-])', t or '', re.I) for t in texts)


def main():
    dry, draft, check = '--dry-run' in sys.argv, '--draft' in sys.argv, '--check' in sys.argv
    if os.path.exists(HOLD) and not dry: print('HOLD: tt/HOLD exists, nothing posted'); return
    if not KEY and not dry: print('NOT CONNECTED: the GitHub secret BUFFER_API_KEY is not set yet'); return
    posted = json.load(open(POSTED)) if os.path.exists(POSTED) else {}
    today = dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%d')
    if not dry and not draft and not check and sum(v['publish_at'].startswith(today) for v in posted.values()) >= PER_DAY:
        print(f'{PER_DAY} TikToks already set for today'); return  # saves Buffer requests
    org = ch = None; held = []
    if KEY:
        c = channel()
        if not c: print('NOT CONNECTED: no TikTok account in Buffer yet'); return
        org, ch = c
        held = in_buffer(org, ch)
        print(f'Buffer OK, TikTok connected, {len(held)} posts there')
    if check: return
    done, texts = {k.lower() for k in posted}, [p['text'] for p in held]
    catalog, files = store_catalog(), drive_files()
    caps = {os.path.splitext(n)[0]: fid for fid, n in files if n.lower().endswith('.txt')}
    tracks = [(fid, n) for fid, n in files if re.fullmatch(r'_music.*\.mp3', n.lower())]
    todo = []
    for fid, name in files:
        if name.startswith('_') or not re.search(r'\.(png|jpe?g|webp)$', name, re.I): continue
        g = match(name, catalog)
        if not g or g['slug'].lower() in done or linked(g['slug'], texts): continue
        if g['slug'] not in [t[2]['slug'] for t in todo]: todo.append((fid, name, g))
    now, waiting = dt.datetime.now(dt.timezone.utc), len(todo)
    norm = lambda s: dt.datetime.fromisoformat(s.replace('Z', '+00:00')).astimezone(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    taken = {norm(p['dueAt']) for p in held if p.get('dueAt')} | {v['publish_at'] for v in posted.values()}
    used = sum(t.startswith(now.strftime('%Y-%m-%d')) for t in taken)
    if dry or draft: todo, slots = sorted(todo, key=lambda t: t[1])[:1], [None]
    else: todo = pick(todo, plan_order(files), now, used); slots = day_slots(now, taken, len(todo))
    with tempfile.TemporaryDirectory() as t:
        for (fid, name, g), when in zip(todo, slots):
            slug, stem = g['slug'], os.path.splitext(name)[0]
            dl = lambda i: get(f'https://drive.google.com/uc?export=download&id={i}')
            tr, music = pick_track(tracks, f"{slug} {(g.get('merchProduct') or {}).get('name') or g['name']}"), None
            if tr: music = os.path.join(t, 'm.mp3'); open(music, 'wb').write(dl(tr[0]))
            text = caption(dl(caps[stem]).decode('utf-8', 'replace') if stem in caps else '', slug, tr and tr[1])
            out = os.path.join(t, slug + '.mp4'); render(dl(fid), music, out)
            if dry: print(f'DRY RUN, would post {slug} | {os.path.getsize(out) // 1024} KB | music {tr and tr[1]}\n{text}'); return
            post = {'channelId': ch, 'text': text, 'schedulingType': 'automatic', 'assets': [{'video': {'id': upload(org, out)}}],
                    'metadata': {'tiktok': {'isBrandOrganic': True, 'isAiGenerated': True}},
                    **({'mode': 'addToQueue', 'saveToDraft': True} if draft else {'mode': 'customScheduled', 'dueAt': when})}
            r = gql(CREATE, input=post)['createPost']
            if not r.get('post'): sys.exit(f'Buffer refused {slug}: {r.get("message")}')
            if draft: print(f'DRAFT made in Buffer for {slug} (nothing published)'); return
            posted[slug] = {'buffer_id': r['post']['id'], 'publish_at': when, 'file': name, 'music': tr and tr[1]}
            os.makedirs(os.path.dirname(POSTED), exist_ok=True)
            json.dump(posted, open(POSTED, 'w'), indent=1, ensure_ascii=False)
            print(f'scheduled {slug} on TikTok for {when}')
    print(f'store {len(catalog)} tees | new TikToks {len(slots) if todo else 0} | {used} already set for today (max {PER_DAY}) | '
          f'tees without a TikTok before this run {waiting} (leftovers from {FILL_FROM} UTC)')


if __name__ == '__main__':
    main()
