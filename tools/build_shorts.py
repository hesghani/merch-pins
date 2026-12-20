"""Cloud YouTube Shorts for Wink & Grin. Runs on GitHub Actions (.github/workflows/shorts.yml), no Mac involved.

Same source as the Pinterest job (tools/build_pins.py): each image in the public Drive folder "Wink&Grin Pinterest Mockups"
that matches a LIVE tee on winkandgrin.com becomes one 8-second vertical Short (1080x1920; a non-vertical mockup sits on a
blurred copy of itself, never stretched). Optional same-name .txt in Drive = the caption. Soundtracks: "_music-<theme>-*.mp3" files in Drive,
matched to the tee by theme word (see pick_track); none = silent.
Each Short is uploaded private with publishAt = the next free hourly slot 16:00-21:00 UTC (same pattern as the IG queue; every new tee gets a Short).
Auth: secret YT_AUTH = base64 JSON {client_id, client_secret, refresh_token} (YouTube upload permission of the channel).
Already-posted tees are tracked in yt/posted.json AND by the store link in the channel's video descriptions (no duplicates).
"""
import base64, datetime as dt, io, json, os, re, subprocess, sys, tempfile, urllib.parse, urllib.request, uuid
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_pins import STORE, drive_files, get, match, store_catalog

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..')
POSTED = os.path.join(ROOT, 'yt', 'posted.json')
SLOT_HOURS_UTC, MAX_PER_RUN = tuple(range(16, 22)), 20  # same as the IG queue: 6 tees a day, one per hour 16:00-21:00 UTC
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


def next_slots(taken, n):
    d = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=20)  # YouTube needs publishAt in the future; 2 h pushed same-day Shorts to tomorrow
    day, out = d.date(), []
    while len(out) < n:
        for h in SLOT_HOURS_UTC:
            s = dt.datetime(day.year, day.month, day.day, h, tzinfo=dt.timezone.utc)
            iso = s.strftime('%Y-%m-%dT%H:%M:%SZ')
            if s > d and iso not in taken and len(out) < n: out.append(iso)
        day += dt.timedelta(days=1)
    return out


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
    todo = todo[:MAX_PER_RUN]
    slots = next_slots({v['publish_at'] for v in posted.values()}, len(todo))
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
            v = upload(tok, out, meta)
            posted[slug] = {'video_id': v['id'], 'publish_at': when, 'file': name, 'music': tr[1] if tr else None}
            os.makedirs(os.path.dirname(POSTED), exist_ok=True)
            json.dump(posted, open(POSTED, 'w'), indent=1, ensure_ascii=False)
            print(f'uploaded {slug} -> https://youtube.com/shorts/{v["id"]} (goes public {when})')
    print(f'store {len(catalog)} tees | drive {len(files)} files | new shorts {len(todo)}')


def publish_now(ids):
    """Make scheduled Shorts public right away (owner: 'do it now' when the day's slots were missed)."""
    tok = token()
    for vid in ids:
        body = json.dumps({'id': vid, 'status': {'privacyStatus': 'public', 'selfDeclaredMadeForKids': False}}).encode()
        req = urllib.request.Request('https://www.googleapis.com/youtube/v3/videos?part=status', body, method='PUT',
                                     headers={'Authorization': 'Bearer ' + tok, 'Content-Type': 'application/json'})
        print('public now:', vid, json.loads(urllib.request.urlopen(req, timeout=60).read())['status']['privacyStatus'])


if __name__ == '__main__':
    if os.environ.get('PUBLISH_NOW'):
        publish_now(os.environ['PUBLISH_NOW'].replace(',', ' ').split()); sys.exit()
    main()
