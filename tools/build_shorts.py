"""Cloud YouTube Shorts for Wink & Grin. Runs on GitHub Actions (.github/workflows/shorts.yml), no Mac involved.

Same source as the Pinterest job (tools/build_pins.py): each image in the public Drive folder "Wink&Grin Pinterest Mockups"
that matches a LIVE tee on winkandgrin.com becomes one 8-second vertical Short (1080x1920; a non-vertical mockup sits on a
blurred copy of itself, never stretched). Optional same-name .txt in Drive = the caption. Soundtracks: "_music-<theme>-*.mp3" files in Drive,
matched to the tee by theme word (see pick_track); none = silent.
Only PER_DAY Shorts go public per UTC day (owner's yes 2026-12-22: from 20 to 22 Dec only the first 3 Shorts of a day got views, later ones 0-6).
Which ones: the best of today's plan (_plan__DATE.json in Drive): drawings before text-only, then plan order. Tees left over only fill
slots still free after FILL_FROM. Each Short is uploaded private with publishAt spread over 16:00-21:30 UTC.
Auth: secret YT_AUTH = base64 JSON {client_id, client_secret, refresh_token} (YouTube upload permission of the channel).
Already-posted tees are tracked in yt/posted.json AND by the store link in the channel's video descriptions (no duplicates).
"""
import urllib.error, base64, datetime as dt, io, json, os, re, subprocess, sys, tempfile, urllib.parse, urllib.request, uuid
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_pins import STORE, drive_files, get, match, store_catalog

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
POSTED = os.path.join(ROOT, 'yt', 'posted.json')
SLOT_HOURS_UTC, PER_DAY, FILL_FROM = tuple(range(16, 22)), 3, '18:30'  # UTC
TAGS = ['funny shirt', 'graphic tee', 'funny t-shirt', 'gift idea', 'sarcastic shirt', 'winkandgrin']


def token():
    a = json.loads(base64.b64decode(os.environ['YT_AUTH']))
    r = get('https://oauth2.googleapis.com/token', urllib.parse.urlencode(dict(client_id=a['client_id'],
            client_secret=a['client_secret'], refresh_token=a['refresh_token'], grant_type='refresh_token')).encode())
    return json.loads(r)['access_token']


def api(tok, path, **q):
    return json.loads(get('https://www.googleapis.com/youtube/v3/' + path + '?' + urllib.parse.urlencode(q),
                          headers={'Authorization': 'Bearer ' + tok}))


def channel_uploads(tok):
    ch = api(tok, 'channels', part='snippet,contentDetails', mine='true')['items'][0]
    pl, descs, page = ch['contentDetails']['relatedPlaylists']['uploads'], [], None
    while True:
        try: r = api(tok, 'playlistItems', part='snippet', playlistId=pl, maxResults=50, **({'pageToken': page} if page else {}))
        except Exception: break  # brand-new channel: playlist may not exist yet
        descs += [i['snippet'].get('description', '') for i in r.get('items', [])]
        page = r.get('nextPageToken')
        if not page: break
    return ch['snippet']['title'], descs


def ffmpeg():
    try:
        import imageio_ffmpeg; return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError: return 'ffmpeg'


def render(img_bytes, music, out):
    with tempfile.TemporaryDirectory() as t:
        src = os.path.join(t, 'in.png'); open(src, 'wb').write(img_bytes)
        ain = ['-i', music] if music else ['-f', 'lavfi', '-i', 'anullsrc=r=44100:cl=stereo']
        vf = ('[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=40:4,eq=brightness=-0.06[bg];'
              '[0:v]scale=1080:1920:force_original_aspect_ratio=decrease[fg];'
              '[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p[v]')
        subprocess.run([ffmpeg(), '-y', '-loglevel', 'error', '-loop', '1', '-framerate', '30', '-i', src, *ain, '-t', '8',
                        '-filter_complex', vf, '-map', '[v]', '-map', '1:a', '-c:v', 'libx264', '-preset', 'medium', '-crf', '20',
                        '-tune', 'stillimage', '-r', '30', '-af', 'afade=t=out:st=7.6:d=0.4', '-c:a', 'aac', '-b:a', '160k',
                        '-ar', '44100', '-movflags', '+faststart', '-shortest', out], check=True)


def upload(tok, path, meta):
    b = 'wg' + uuid.uuid4().hex
    body = (f'--{b}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{json.dumps(meta)}\r\n'
            f'--{b}\r\nContent-Type: video/mp4\r\n\r\n').encode() + open(path, 'rb').read() + f'\r\n--{b}--\r\n'.encode()
    r = get('https://www.googleapis.com/upload/youtube/v3/videos?uploadType=multipart&part=snippet,status', body,
            {'Authorization': 'Bearer ' + tok, 'Content-Type': f'multipart/related; boundary={b}'})
    return json.loads(r)


def pick_track(tracks, text):
    """Drive tracks are named _music-<theme words>-<anything>.mp3, e.g. _music-cat-kitten-playful.mp3,
    _music-grumpy-old-dad-oldtimey.mp3, _music-any-quirky1.mp3. A track whose theme word is in the tee's slug/name wins;
    otherwise a general one (_music-any-*) is picked, rotating by tee so Shorts don't all sound the same."""
    if not tracks: return None
    tw = {w for x in re.findall(r'[a-z]+', text.lower()) for w in (x, x.rstrip('s'))}
    themed = [t for t in tracks if tw & (set(re.findall(r'[a-z]+', t[1].lower()[7:-4])) - {'any', 'mp'})]
    pool = themed or [t for t in tracks if '-any' in t[1].lower()] or tracks
    import hashlib
    return pool[int(hashlib.md5(text.encode()).hexdigest(), 16) % len(pool)]


def day_slots(now, taken, n):
    """n free half-hour slots left today, spread evenly (a full day gives 16:00, 18:00, 20:00). Never books a later day."""
    first = now + dt.timedelta(minutes=20)  # YouTube needs publishAt in the future
    free = [s for s in (now.replace(hour=h, minute=m, second=0, microsecond=0) for h in SLOT_HOURS_UTC for m in (0, 30)) if s > first]
    free = [i for i in (s.strftime('%Y-%m-%dT%H:%M:%SZ') for s in free) if i not in taken]
    n = min(n, len(free))
    return [free[i * len(free) // n] for i in range(n)]


def plan_order(files):
    """{campaign: (days, text-only?, place in plan)}: sorts newest plan first, drawings first."""
    order = {}
    for fid, name in files:
        m = re.fullmatch(r'_plan__(\d{4}-\d\d-\d\d)\.json', name)
        if not m: continue
        try: designs = json.loads(get(f'https://drive.google.com/uc?export=download&id={fid}'))['designs']
        except Exception as ex: print(f'{name} not readable: {ex}'); continue
        for i, d in enumerate(designs):
            key = (-dt.date.fromisoformat(m[1]).toordinal(), d.get('kind') != 'drawing', i)
            c = (d.get('campaign') or '').lower()
            if c: order[c] = min(key, order.get(c, key))
    return order


def pick(todo, order, now, used):
    """The Shorts to upload now. Before FILL_FROM only today's top PER_DAY (a slot is kept for one that is not live yet)."""
    camp = lambda t: os.path.splitext(t[1])[0].rsplit('__', 1)[-1].lower()
    today = -now.date().toordinal()
    best = sorted((c for c, k in order.items() if k[0] == today), key=order.get)[:PER_DAY]
    todo = sorted(todo, key=lambda t: order.get(camp(t), (0, True, 0)))
    if now.strftime('%H:%M') < FILL_FROM: todo = [t for t in todo if camp(t) in best]
    return todo[:max(0, PER_DAY - used)]


def main():
    tok = token()
    title, descs = channel_uploads(tok)
    print('channel:', title, '| videos on channel:', len(descs))
    if '--check' in sys.argv: return
    posted = json.load(open(POSTED)) if os.path.exists(POSTED) else {}
    catalog, files = store_catalog(), drive_files()
    texts = {os.path.splitext(n)[0]: fid for fid, n in files if n.lower().endswith('.txt')}
    tracks = [(fid, n) for fid, n in files if re.fullmatch(r'_music.*\.mp3', n.lower())]
    todo = []
    for fid, name in files:
        if name.startswith('_') or not re.search(r'\.(png|jpe?g|webp)$', name, re.I): continue  # '_design__…' = print file for the store, not a post
        g = match(name, catalog)
        if not g: continue
        slug = g['slug']
        if slug.lower() in {k.lower() for k in posted} or any(f'winkandgrin.com/{slug}' in d for d in descs): continue
        if slug not in [t[2]['slug'] for t in todo]: todo.append((fid, name, g))
    now = dt.datetime.now(dt.timezone.utc)
    taken = {v['publish_at'] for v in posted.values()}
    used, waiting = sum(w.startswith(now.strftime('%Y-%m-%d')) for w in taken), len(todo)
    todo = pick(todo, plan_order(files), now, used)
    slots = day_slots(now, taken, len(todo))
    with tempfile.TemporaryDirectory() as t:
        for (fid, name, g), when in zip(todo, slots):
            slug, stem = g['slug'], os.path.splitext(name)[0]
            tee = ((g.get('merchProduct') or {}).get('name') or g['name']).strip()
            tee = re.sub(r'\s*(Unisex\s+)?T-?Shirt$', '', tee, flags=re.I).strip()
            cap = get(f'https://drive.google.com/uc?export=download&id={texts[stem]}').decode('utf-8', 'replace').strip() \
                if stem in texts else 'If you get it, wear it 👕'
            cap = re.sub(r'(?i)shirt link in bio\s*🔗?', '', cap).strip()
            desc = f'{cap}\n\nShop this tee 👉 winkandgrin.com/{slug}\n(Store link is on our channel page.)\n\n#funnyshirt #graphictee #shorts'
            out = os.path.join(t, slug + '.mp4')
            music, tr = None, pick_track(tracks, f"{slug} {tee}")
            if tr:
                music = os.path.join(t, 'm.mp3'); open(music, 'wb').write(get(f'https://drive.google.com/uc?export=download&id={tr[0]}'))
            if tr and 'kevinmacleod' in tr[1].lower():  # CC BY 4.0 licence requires this credit
                desc += '\n\nMusic: "Monkeys Spinning Monkeys" Kevin MacLeod (incompetech.com)\nLicensed under Creative Commons: By Attribution 4.0 http://creativecommons.org/licenses/by/4.0/'
            render(get(f'https://drive.google.com/uc?export=download&id={fid}'), music, out)
            meta = {'snippet': {'title': f'{tee} 😂 #shorts'[:100], 'description': desc[:4900], 'tags': TAGS, 'categoryId': '22',
                                'defaultLanguage': 'en', 'defaultAudioLanguage': 'en'},
                    'status': {'privacyStatus': 'private', 'publishAt': when, 'selfDeclaredMadeForKids': False}}
            try: v = upload(tok, out, meta)
            except urllib.error.HTTPError as e:  # e.g. YouTube's daily upload limit (400 uploadLimitExceeded): the rest go next run
                why = e.read().decode('utf-8', 'replace')
                print(f'YouTube refused {slug}: HTTP {e.code} {why[:600]}'); print('stopping; the rest upload on a later run'); break
            posted[slug] = {'video_id': v['id'], 'publish_at': when, 'file': name, 'music': tr[1] if tr else None}
            os.makedirs(os.path.dirname(POSTED), exist_ok=True)
            json.dump(posted, open(POSTED, 'w'), indent=1, ensure_ascii=False)
            print(f'uploaded {slug} -> https://youtube.com/shorts/{v["id"]} (goes public {when})')
    print(f'store {len(catalog)} tees | drive {len(files)} files | new shorts {len(slots)} | {used} already set for today (max {PER_DAY}) | tees without a Short before this run {waiting}')


if __name__ == '__main__':
    main()
