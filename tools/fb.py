"""Meta Graph API helper. Token comes from the FB_ACCESS_TOKEN environment variable
(cloud environment setting) or a local .env file next to this repo. Never commit the token."""
import json, os, sys, time, uuid, urllib.request, urllib.parse, urllib.error

def _token():
    t = os.environ.get('FB_ACCESS_TOKEN')
    if t: return t.strip()
    here = os.path.dirname(os.path.abspath(__file__))
    for p in (os.path.join(here, '.env'), os.path.join(here, '..', '.env')):
        if os.path.exists(p):
            for l in open(p):
                if l.startswith('FB_ACCESS_TOKEN='): return l.split('=', 1)[1].strip()
    sys.exit('FB_ACCESS_TOKEN is not set. Add it to the cloud environment variables (or a local .env).')

T = _token()
V = 'https://graph.facebook.com/v21.0/'
ACC = 'act_2231082870807784'   # "POD" ad account (t-shirts AND maths). NOT the FB_AD_ACCOUNT_ID in the old .env.
PAGE = '778368278695744'; IG = '17841467330427206'; PX = '4087238801530944'; BIZ = '3563302417261140'

def _open(r, path, tries=4):
    for i in range(tries):
        try:
            return json.load(urllib.request.urlopen(r, timeout=120))
        except urllib.error.HTTPError as e:
            body = e.read().decode()[:1500]
            if i < tries - 1 and ('"code":17' in body or '"code":4' in body or '"code":80004' in body):
                print("Meta rate limit, waiting", 60 * (i + 1), "s", file=sys.stderr); time.sleep(60 * (i + 1)); continue
            print('ERROR', path, body); sys.exit(1)

def get(path, **params):
    q = urllib.parse.urlencode({**params, 'access_token': T})
    return _open(urllib.request.Request(V + path + ('&' if '?' in path else '?') + q), path)

def get_all(path, **params):
    out, r = [], get(path, **params)
    while True:
        out += r.get('data', [])
        nxt = r.get('paging', {}).get('next')
        if not nxt: return out
        r = _open(urllib.request.Request(nxt), path)

def post(path, data):
    data = {k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in data.items()}
    return _open(urllib.request.Request(V + path, urllib.parse.urlencode({**data, 'access_token': T}).encode()), path)

def upload_image(file_path):
    """Upload a local JPG/PNG to the ad account, return its image_hash."""
    fn = os.path.basename(file_path); c = open(file_path, 'rb').read(); b = uuid.uuid4().hex
    body = f'--{b}\r\nContent-Disposition: form-data; name="access_token"\r\n\r\n{T}\r\n'.encode()
    body += f'--{b}\r\nContent-Disposition: form-data; name="filename"; filename="{fn}"\r\nContent-Type: image/jpeg\r\n\r\n'.encode() + c + f'\r\n--{b}--\r\n'.encode()
    r = urllib.request.Request(V + f'{ACC}/adimages', body, {'Content-Type': f'multipart/form-data; boundary={b}'})
    return list(_open(r, 'adimages')['images'].values())[0]['hash']

if __name__ == '__main__':   # python3 fb.py "<path>?fields=..."  -> quick read
    print(json.dumps(get(sys.argv[1]), indent=1)[:8000])
