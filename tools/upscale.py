"""Cloud print files for Mayzing: 4500x5400 px, 300 dpi, transparent PNG. Runs on GitHub Actions (.github/workflows/upscale.yml).

For every ChatGPT design `_design__<campaign>.png` in the public Drive folder that has no print file yet, or whose Drive
file changed since its print was made (sha256 of the source kept in prints-branch/src.json; the owner edits designs), it AI-upscales it 4x with Real-ESRGAN (realesrgan-x4plus-anime, the same model the Amazon Merch
pipeline used: it rebuilds edges, a plain resize makes grainy prints), alpha included, then fits the art onto a
4500x5400 transparent canvas (top-centred, 1% side margin), makes the art solid (alpha >= 250 -> 255, <= 5 -> 0) and saves
it at 300 dpi to out/<campaign>.png. The workflow (one job per design, in parallel) publishes out/ on the branch `prints`
(https://raw.githubusercontent.com/hesghani/merch-pins/prints/<campaign>.png); the Mac listing uploads
those files to Mayzing as they are.
  python3 upscale_cloud.py --todo            # how many designs still need a print file (no torch needed)
  python3 upscale_cloud.py                   # make them
  python3 upscale_cloud.py --test in.png     # upscale one local file to out/test.png
"""
import datetime as dt, hashlib, io, json, os, re, sys
HERE = os.path.dirname(os.path.abspath(__file__))

OUT, DONE = os.path.join(HERE, '..', 'out'), os.path.join(HERE, '..', 'prints-branch')  # DONE = checkout of branch `prints`
W, H, MARGIN = 4500, 5400, 0.01
MODEL = os.environ.get('ESRGAN_MODEL', os.path.join(HERE, '..', 'RealESRGAN_x4plus_anime_6B.pth'))


def sha(b): return hashlib.sha256(b).hexdigest()[:16]


def todo():
    """(campaign, Drive id) of designs that need a print file. The owner's own print `_design__<c>_merch.png` (already
    4500x5400) wins over ChatGPT's `_design__<c>.png`: it is copied as-is, never AI-upscaled again."""
    from build_pins import drive_files, get
    src = json.load(open(os.path.join(DONE, 'src.json'))) if os.path.exists(os.path.join(DONE, 'src.json')) else {}
    pick = {}
    for fid, n in drive_files():
        m = re.fullmatch(r'_design__(.+?)(_merch)?\.png', n, re.I)
        if m and (m.group(2) or m.group(1).lower() not in pick): pick[m.group(1).lower()] = fid
    out = []
    for c, fid in sorted(pick.items()):
        if not os.path.exists(os.path.join(DONE, c + '.png')) or src.get(c) != sha(get(f'https://drive.google.com/uc?export=download&id={fid}')):
            out.append((c, fid))
    return out


def esrgan(model, rgb, tile=192, pad=12):
    """rgb: float32 HxWx3 in 0..1 -> 4x upscaled, processed in overlapping tiles (low memory on a 7 GB runner)."""
    import numpy as np, torch
    h, w, _ = rgb.shape
    out = np.zeros((h * 4, w * 4, 3), np.float32)
    for y in range(0, h, tile):
        for x in range(0, w, tile):
            y0, x0, y1, x1 = max(y - pad, 0), max(x - pad, 0), min(y + tile + pad, h), min(x + tile + pad, w)
            t = torch.from_numpy(rgb[y0:y1, x0:x1].transpose(2, 0, 1).copy())[None]
            with torch.no_grad(): r = model(t)[0].clamp(0, 1).numpy().transpose(1, 2, 0)
            ty, tx = (y - y0) * 4, (x - x0) * 4
            th, tw = min(tile, h - y) * 4, min(tile, w - x) * 4
            out[y * 4:y * 4 + th, x * 4:x * 4 + tw] = r[ty:ty + th, tx:tx + tw]
    return out


def make_print(png_bytes, dest, model):
    import numpy as np
    from PIL import Image
    im = Image.open(io.BytesIO(png_bytes)).convert('RGBA')
    if im.width >= W:  # already a print file (the owner's own upscale): fit to 4500x5400 @300dpi, no AI pass
        if im.size != (W, H): im = im.resize((W, round(im.height * W / im.width)), Image.LANCZOS).crop((0, 0, W, H))
        os.makedirs(os.path.dirname(dest), exist_ok=True); im.save(dest, 'PNG', optimize=True, dpi=(300, 300))
        print(f'print file {os.path.basename(dest)}: owner file used as-is {im.size}', flush=True); return
    a = np.asarray(im, np.float32) / 255
    rgb = esrgan(model, a[..., :3])
    al = esrgan(model, np.repeat(a[..., 3:4], 3, axis=2)).mean(axis=2, keepdims=True)  # alpha upscaled by the model too
    art = Image.fromarray((np.concatenate([rgb, al], 2) * 255 + .5).astype(np.uint8), 'RGBA')
    art = art.crop(art.getchannel('A').point(lambda v: 255 if v > 8 else 0).getbbox())
    s = min(W * (1 - 2 * MARGIN) / art.width, H * (1 - MARGIN) / art.height)
    art = art.resize((round(art.width * s), round(art.height * s)), Image.LANCZOS)
    c = Image.new('RGBA', (W, H), (0, 0, 0, 0))
    c.alpha_composite(art, ((W - art.width) // 2, round(H * MARGIN)))  # top-centred: chest print position
    c.putalpha(c.getchannel('A').point(lambda v: 255 if v >= 250 else (0 if v <= 5 else v)))
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    c.save(dest, 'PNG', optimize=True, dpi=(300, 300))
    print(f'print file {os.path.basename(dest)}: {c.size[0]}x{c.size[1]} @300dpi, art {art.width}x{art.height} '
          f'(from {im.width}x{im.height}, x{s * 4:.2f})', flush=True)


def Image_w(b):
    from PIL import Image
    return Image.open(io.BytesIO(b)).width


def load_model():
    import spandrel, torch
    torch.set_num_threads(os.cpu_count() or 4)
    return spandrel.ModelLoader().load_from_file(MODEL).eval()


if __name__ == '__main__':
    if '--todo' in sys.argv:
        n = len(todo()); print('todo', n)
        if os.environ.get('GITHUB_OUTPUT'): open(os.environ['GITHUB_OUTPUT'], 'a').write(f'todo={n}\n')
    elif '--matrix' in sys.argv:  # JSON list for the workflow matrix
        j = json.dumps([{'c': c, 'fid': f} for c, f in todo()]); print(j)
        if os.environ.get('GITHUB_OUTPUT'): open(os.environ['GITHUB_OUTPUT'], 'a').write(f'jobs={j}\n')
    elif '--one' in sys.argv:
        from build_pins import get
        c, fid = sys.argv[sys.argv.index('--one') + 1:sys.argv.index('--one') + 3]
        b = get(f'https://drive.google.com/uc?export=download&id={fid}')
        make_print(b, os.path.join(OUT, c + '.png'), None if Image_w(b) >= W else load_model())
        open(os.path.join(OUT, c + '.sha'), 'w').write(sha(b))  # publish step records it in src.json
    elif '--test' in sys.argv:
        make_print(open(sys.argv[sys.argv.index('--test') + 1], 'rb').read(), os.path.join(OUT, 'test.png'), load_model())
    else:
        from build_pins import get
        jobs = todo()
        if jobs:
            m = load_model()
            for c, fid in jobs:
                make_print(get(f'https://drive.google.com/uc?export=download&id={fid}'), os.path.join(OUT, c + '.png'), m)
