"""Post Instagram Reels from a local queue (official Graph API, resumable upload, no public URL needed).
Queue: ~/Documents/PODAutopilot/ig-queue/queue.json = [{"video": "/abs/path.mp4", "caption": "...", "at": "2026-12-14T17:00:00Z", "status": "queued"}]
  python3 ig_post.py add <video> <at_utc_iso> <caption_file>   # add one item
  python3 ig_post.py list
  python3 ig_post.py run          # post every due item (a launchd job calls this every 5 min)
  python3 ig_post.py test <video> # upload + process only, NO publish (container expires by itself)
Items more than 3h late are marked 'missed' instead of posted (Mac was off), so nothing floods out at once."""
import json, os, sys, time, datetime as dt, urllib.request, urllib.error
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fb import get, post, IG, _token

Q = os.path.expanduser('~/Documents/PODAutopilot/ig-queue/queue.json')
LOG = os.path.expanduser('~/Documents/PODAutopilot/ig-queue/log.txt'); os.makedirs(os.path.dirname(LOG), exist_ok=True)
now = lambda: dt.datetime.now(dt.timezone.utc)
def log(*a):
    line = now().strftime('%Y-%m-%d %H:%M:%SZ ') + ' '.join(str(x) for x in a)
    print(line); open(LOG, 'a').write(line + '\n')
load = lambda: json.load(open(Q)) if os.path.exists(Q) else []
def save(q): os.makedirs(os.path.dirname(Q), exist_ok=True); json.dump(q, open(Q, 'w'), indent=1)

def upload(video, caption):
    c = post(f'{IG}/media', {'media_type': 'REELS', 'upload_type': 'resumable', 'caption': caption, 'share_to_feed': 'true'})
    cid, uri = c['id'], c['uri']
    data = open(video, 'rb').read()
    req = urllib.request.Request(uri, data, {'Authorization': f'OAuth {_token()}', 'offset': '0', 'file_size': str(len(data))})
    r = json.load(urllib.request.urlopen(req, timeout=300))
    if not r.get('success'): raise RuntimeError(f'upload failed: {r}')
    for _ in range(60):  # wait for Instagram to process (usually < 1 min)
        s = get(cid, fields='status_code,status')
        if s.get('status_code') == 'FINISHED': return cid
        if s.get('status_code') in ('ERROR', 'EXPIRED'): raise RuntimeError(f'processing failed: {s}')
        time.sleep(5)
    raise RuntimeError('processing timed out')

def publish(cid):
    mid = post(f'{IG}/media_publish', {'creation_id': cid})['id']
    return mid, get(mid, fields='permalink').get('permalink')

if __name__ == '__main__':
    a = sys.argv[1:] or ['list']
    if a[0] == 'add':
        q = load(); q.append({'video': os.path.abspath(a[1]), 'at': a[2], 'caption': open(a[3]).read().strip(), 'status': 'queued'}); save(q); print('queued', a[1], a[2])
    elif a[0] == 'list':
        for i in load(): print(i['at'], i['status'], os.path.basename(i['video']), i.get('permalink', ''))
    elif a[0] == 'test':
        log('TEST upload (no publish)', a[1], 'container', upload(a[1], 'test'))
    elif a[0] == 'run':
        q = load()
        for i in q:
            if i['status'] != 'queued': continue
            at = dt.datetime.fromisoformat(i['at'].replace('Z', '+00:00'))
            if now() < at: continue
            if now() - at > dt.timedelta(hours=3):  # Mac off / no internet for 3h: move to the same hour on the next free day
                taken = {x['at'] for x in q if x is not i and x['status'] in ('queued', 'posting', 'posted')}
                while at.strftime('%Y-%m-%dT%H:%M:%SZ') in taken or at < now(): at += dt.timedelta(days=1)
                i['at'] = at.strftime('%Y-%m-%dT%H:%M:%SZ'); save(q); log('RESCHEDULED', i['video'], i['at']); continue
            try:  # no internet right now: wait for the next 5-min run, don't burn a try
                urllib.request.urlopen('https://graph.facebook.com', timeout=10)
            except urllib.error.HTTPError: pass
            except Exception as e:
                log('OFFLINE, will retry', i['video'], repr(e)[:80]); break
            i['status'] = 'posting'; save(q)
            try:
                mid, link = publish(upload(i['video'], i['caption']))
                i.update(status='posted', media_id=mid, permalink=link, posted_at=now().isoformat()); log('POSTED', i['video'], link)
            except BaseException as e:
                net = isinstance(e, (urllib.error.URLError, OSError)) and not isinstance(e, urllib.error.HTTPError)
                if not net: i['tries'] = i.get('tries', 0) + 1
                i['status'] = 'queued' if i.get('tries', 0) < 3 else 'failed'; log('ERROR', i['video'], repr(e)[:300])
            save(q)
            break  # one post per run
