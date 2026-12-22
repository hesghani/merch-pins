"""Cloud Instagram reels for Wink & Grin. Runs on GitHub Actions in this PUBLIC repo (.github/workflows/ig.yml): one long job
each evening checks every 5 min (GitHub's timers barely fire on the private pod-ads repo, where this used to live). No Mac.
Plan = shirts/daily/<date>/plan.json of pod-ads, read from the public Drive folder as `_plan__<date>.json` (the 02:00 research
uploads it; pod-ads is private).

Each run posts at most ONE reel: the first design of today's plan (shirts/daily/<UTC date>/plan.json, written by the
cloud research) whose reel_at has come, that is not posted yet, and that is LIVE on winkandgrin.com (the Mac lists it).
Video = ChatGPT's Drive mockup `mockup__<campaign>.*` as an 8-second 9:16 reel with a Drive soundtrack (same render as the
YouTube Shorts in hesghani/merch-pins, cloned to ./merch-pins by the workflow). Caption = the plan's ig_caption.
Missed slots (GitHub skips many scheduled runs): an overdue reel is still posted up to LATE hours after its slot, one per run
and at least GAP minutes after the previous reel, so skipped runs delay posts instead of losing them, without bursts.
Posted reels are tracked in ig/posted.json. If ig/HOLD exists nothing is posted (owner's switch).
  python3 ig_cloud.py            # post the next due reel
  python3 ig_cloud.py --dry-run  # show what would be posted, render the video, post nothing
"""
import datetime as dt, json, os, re, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from build_pins import drive_files, get, match, store_catalog
from build_shorts import pick_track, render

ROOT = os.path.dirname(HERE)
POSTED, HOLD = os.path.join(ROOT, 'ig', 'posted.json'), os.path.join(ROOT, 'ig', 'HOLD')
DRY = '--dry-run' in sys.argv
now = dt.datetime.now(dt.timezone.utc)
LATE, GAP = 30, 40  # hours a missed slot stays postable (a reel missed at night posts the next evening); minutes between two reels


def main():
    if os.path.exists(HOLD) and not DRY:
        print('HOLD: ig/HOLD exists, nothing posted.'); return
    if not DRY:  # token check (GitHub secret FB_ACCESS_TOKEN); result saved to ig/status.txt so it can be checked from git
        from fb import get as fbget, IG
        u = fbget(IG, fields='username').get('username')
        os.makedirs(os.path.dirname(POSTED), exist_ok=True)
        open(os.path.join(ROOT, 'ig', 'status.txt'), 'w').write(f'{now:%Y-%m-%d %H}h UTC token OK, account @{u}\n')  # hourly: fewer commits
    posted = json.load(open(POSTED)) if os.path.exists(POSTED) else {}
    last = max((dt.datetime.fromisoformat(v['posted_at']) for v in posted.values() if v.get('posted_at')), default=None)
    if last and now - last < dt.timedelta(minutes=GAP):
        print(f'last reel {int((now - last).total_seconds() // 60)} min ago, waiting ({GAP} min gap)'); return
    designs, files = [], drive_files()
    for day in sorted({(now - dt.timedelta(hours=h)).strftime('%Y-%m-%d') for h in range(0, LATE + 1, 6)} | {now.strftime('%Y-%m-%d')}):
        fid = next((f for f, n in files if n == f'_plan__{day}.json'), None)
        if fid: designs += json.loads(get(f'https://drive.google.com/uc?export=download&id={fid}'))['designs']
    if not designs: print('no plan for today'); return
    due = [d for d in designs if d.get('campaign') and d.get('reel_at') and d['campaign'].lower() not in posted
           and dt.timedelta(0) <= now - dt.datetime.fromisoformat(d['reel_at'].replace('Z', '+00:00')) <= dt.timedelta(hours=LATE)]
    due.sort(key=lambda d: d['reel_at'])
    if not due: print('nothing due'); return
    live = {g['slug'].lower(): g for g in store_catalog()}
    for d in due:
        c = d['campaign'].lower()
        cl = c if c in live else next((s for s in live if re.fullmatch(re.escape(c) + r'-\d+', s)), None)  # Mayzing adds -1
        if not cl: print('NOT LISTED on the store yet, skipped:', c); continue
        mock = next(((fid, n) for fid, n in files if re.fullmatch(rf'mockup__{re.escape(c)}\.(png|jpe?g|webp)', n, re.I)), None)
        if not mock:  # older naming: any Drive mockup that matches this store tee (same rule as the Pinterest/YouTube jobs)
            mock = next(((fid, n) for fid, n in files if not n.startswith('_') and re.search(r'\.(png|jpe?g|webp)$', n, re.I)
                         and (match(n, list(live.values())) or {}).get('slug', '').lower() == cl), None)
        if not mock: print('NO MOCKUP in Drive yet, skipped:', c); continue
        tracks = [(fid, n) for fid, n in files if re.fullmatch(r'_music.*\.mp3', n.lower())]
        with tempfile.TemporaryDirectory() as t:
            music, tr = None, pick_track(tracks, f"{c} {d.get('title', '')}")
            if tr:
                music = os.path.join(t, 'm.mp3'); open(music, 'wb').write(get(f'https://drive.google.com/uc?export=download&id={tr[0]}'))
            out = os.path.join(t, c + '.mp4')
            render(get(f'https://drive.google.com/uc?export=download&id={mock[0]}'), music, out)
            cap = d.get('ig_caption') or 'If you get it, wear it 👕\nShirt link in bio 🔗'
            if tr and 'kevinmacleod' in tr[1].lower():  # CC BY 4.0 licence requires this credit
                cap += '\n\nMusic: "Monkeys Spinning Monkeys" Kevin MacLeod (incompetech.com), CC BY 4.0'
            print(f'{"DRY RUN, would post" if DRY else "posting"}: {c} | {mock[1]} | music {tr[1] if tr else None} | '
                  f'{os.path.getsize(out) // 1024} KB\n{cap}')
            if DRY: return
            from ig_post import publish, upload
            mid, link = publish(upload(out, cap))
        posted[c] = {'media_id': mid, 'permalink': link, 'posted_at': now.isoformat(), 'slot': d['reel_at'], 'file': mock[1]}
        os.makedirs(os.path.dirname(POSTED), exist_ok=True)
        json.dump(posted, open(POSTED, 'w'), indent=1, ensure_ascii=False)
        print('POSTED', c, link)
        return  # one reel per run


if __name__ == '__main__':
    main()
