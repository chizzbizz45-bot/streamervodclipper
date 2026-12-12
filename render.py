#!/usr/bin/env python3
"""Render vertical 1080x1920 clips from a clips.json plan.

Usage:  python render.py plan.json [--only CLIP_ID] [--preview]

Plan format (times are in SOURCE seconds; the renderer maps them to the sped-up output):
{
  "video": "work/vod/source.mp4",
  "clips": [{
    "id": "dog_reaction",
    "layout": "split",            # split = facecam top / content bottom; facecam = only his cam; full = whole frame, blurred bars
    "facecam": [x, y, w, h],      # optional, source pixels. Auto-detected if missing
    "content": [x, y, w, h],      # optional, defaults to the whole frame
    "content_fit": "fill",        # fill (crop to panel) | fit (whole content, blurred bars); per segment: "fit"
    # per segment: "speed": 0.4 (slow-mo), "role": "replay" (instant replay of a jump scare, "snap": false)
    "segments": [                 # played in this order. Typical: payoff teaser as hook, then set-up -> payoff
      {"start": 120.4, "end": 122.0, "role": "hook"},
      {"start": 110.0, "end": 124.5, "role": "main"}
    ],
    "payoff": 121.0,              # riser ends here, bass impact + zoom hit here
    "hook_text": "HE WAS NOT READY FOR THIS DOG",
    "speed": 1.12,
    "music": "funny",             # folder in assets/music, a file path, or "none"
    "events": [ {"t": 121.8, "sfx": "vineboom", "fx": "zoom"},
                {"t": 117.0, "sfx": "wrong", "fx": "shake"} ],
    "emphasis": ["dog", "what"]   # words drawn red and bigger in captions
  }]
}
Automatic edits added to every clip (turn off with "auto": false):
  quiet fahhh at 0:00 ("intro_sfx": false to skip), camera flash + white flash at every cut (not into a replay), dead air inside shots cut out ("tighten"),
  build-up riser only with "riser": true,
  bass impact + small zoom punch + light shake on the payoff, music ducked under his voice and dipped during the riser,
  slow push-in on every shot, word-by-word captions, title box (no progress bar: viewers shouldn't know when it ends).
"""
import argparse, json, os, re, subprocess, hashlib, shutil
import numpy as np
import cv2
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.abspath(__file__))
A = lambda *p: os.path.join(ROOT, "assets", *p)
W, H, FPS, SR = 1080, 1920, 30, 48000
SPLIT_TOP = 780  # facecam panel height in split layout

SFX = {"fahhh": "fahhh.mp3", "flash": "camera flash.mp3", "riser": "metallic riser.mp3",
       "right": "right.mp3", "wrong": "wrong.mp3", "vineboom": "vineboom.mp3", "bass": "bass impact.mp3", "pop": "pop.mp3"}
# Joe's voice must sit clearly above everything else: music and every SFX are scaled by this
# (0.55 = about -5 dB relative to the voice). User request: "increase Joe's volume vs music and SFX".
BED_GAIN = 0.55
SFX_GAIN = {"fahhh": 0.3, "flash": 0.5, "riser": 0.5, "right": 0.55, "wrong": 0.25,
            "vineboom": 0.38, "bass": 0.8, "pop": 0.8}
YELLOW, RED, WHITE = (255, 225, 0), (255, 60, 60), (255, 255, 255)
SUB_RED = (255, 20, 20)
FADE_SFX = {"vineboom": (0.12, 1.0)}  # name: (seconds at full level, fade-out seconds)
SUB_DUR = 2.4  # seconds the subscribe pop-up stays up


# ---------------------------------------------------------------- media helpers
def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height", "-of", "json", path],
                         capture_output=True, text=True, check=True).stdout
    s = json.loads(out)["streams"][0]
    return s["width"], s["height"]


def read_frames(path, start, dur, speed, sw, sh):
    """Yield BGR frames for [start, start+dur) sped up by `speed`, at output FPS."""
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", path,
           "-vf", f"setpts=PTS/{speed},fps={FPS},scale={sw}:{sh}", "-f", "rawvideo",
           "-pix_fmt", "bgr24", "-"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    n = sw * sh * 3
    try:
        while True:
            buf = p.stdout.read(n)
            if len(buf) < n:
                break
            yield np.frombuffer(buf, np.uint8).reshape(sh, sw, 3)
    finally:
        p.kill(); p.wait()


def read_audio(path, start=None, dur=None, speed=1.0):
    cmd = ["ffmpeg", "-v", "error"]
    if start is not None:
        cmd += ["-ss", f"{start:.3f}", "-t", f"{dur:.3f}"]
    cmd += ["-i", path, "-vn"]
    if speed != 1.0:
        f, sp = [], speed
        while sp < 0.5:  # atempo only goes down to 0.5: chain it for slow-mo
            f.append("atempo=0.5"); sp /= 0.5
        f.append(f"atempo={sp}")
        cmd += ["-af", ",".join(f)]
    cmd += ["-ac", "2", "-ar", str(SR), "-f", "f32le", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.float32).reshape(-1, 2).copy()


# ---------------------------------------------------------------- facecam detection
_det = None


def detect_faces(frame):
    global _det
    h, w = frame.shape[:2]
    s = 640 / w
    small = cv2.resize(frame, (640, int(h * s)))
    if _det is None:
        _det = cv2.FaceDetectorYN.create(A("models", "yunet.onnx"), "", (640, small.shape[0]), 0.7)
    _det.setInputSize((640, small.shape[0]))
    _, faces = _det.detect(small)
    if faces is None:
        return []
    return [(f[0] / s, f[1] / s, f[2] / s, f[3] / s, float(f[-1])) for f in faces]


def grab(path, t, sw, sh):
    return next(read_frames(path, t, 0.2, 1.0, sw, sh), None)


def overlay_edges(frames, face):
    """Find the facecam overlay rectangle around `face` using edges that stay put while the game moves."""
    g = np.median(np.stack([cv2.cvtColor(f, cv2.COLOR_BGR2GRAY).astype(np.float32) for f in frames]), 0)
    gx = np.abs(cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3))
    gy = np.abs(cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3))
    # temporal stability: pixels whose value barely changes across frames
    st = np.std(np.stack([cv2.cvtColor(f, cv2.COLOR_BGR2GRAY).astype(np.float32) for f in frames]), 0)
    h, w = g.shape
    x, y, fw, fh = face

    def best(profile, lo, hi, step):
        rng = list(range(int(lo), int(hi), step))
        if not rng:
            return None
        vals = np.array([profile(i) for i in rng])
        k = int(np.argmax(vals))
        return rng[k] if vals[k] > 4 * (np.median(vals) + 1e-3) and vals[k] > 12 else None

    ys0, ys1 = int(max(0, y - fh)), int(min(h, y + 2 * fh))
    xs0, xs1 = int(max(0, x - fw)), int(min(w, x + 2 * fw))
    L = best(lambda c: gx[ys0:ys1, c].mean(), x - 1, max(-1, x - 4 * fw), -1)
    R = best(lambda c: gx[ys0:ys1, c].mean(), x + fw + 1, min(w, x + fw + 4 * fw), 1)
    T = best(lambda r: gy[r, xs0:xs1].mean(), y - 1, max(-1, y - 3 * fh), -1)
    B = best(lambda r: gy[r, xs0:xs1].mean(), y + fh + 1, min(h, y + fh + 4 * fh), 1)
    return L, T, R, B


def auto_facecam(path, times, sw, sh):
    """Return (kind, box). kind: 'overlay' (small cam in a corner), 'full' (frame is the cam), None."""
    hits, frames = [], []
    for t in times:
        f = grab(path, t, sw, sh)
        if f is None:
            continue
        frames.append(f)
        faces = detect_faces(f)
        if faces:
            hits.append(max(faces, key=lambda x: x[2] * x[3] * x[4]))
    if len(hits) < max(2, len(times) // 3):
        return None, None
    x, y, fw, fh = np.median(np.array([h[:4] for h in hits]), axis=0)
    cx, cy = x + fw / 2, y + fh / 2
    if fw / sw >= 0.12:
        return "full", [0, 0, sw, sh, cx, cy]
    L, T, R, B = overlay_edges(frames, (x, y, fw, fh)) if len(frames) >= 3 else (None,) * 4
    # fall back to a face-sized guess / the frame edge for any side without a clear border
    cw, ch = 3.4 * fw, 2.4 * fh
    gl, gt = cx - cw / 2, cy - 0.45 * ch
    L = L if L is not None else (0 if gl < sw * 0.06 else gl)
    T = T if T is not None else (0 if gt < sh * 0.06 else gt)
    R = R if R is not None else (sw if gl + cw > sw * 0.94 else gl + cw)
    B = B if B is not None else (sh if gt + ch > sh * 0.94 else gt + ch)
    L, T, R, B = max(0, L), max(0, T), min(sw, R), min(sh, B)
    return "overlay", [int(L) + 2, int(T) + 2, int(R - L) - 4, int(B - T) - 4, cx, cy]


def avoid_box(content, fc, tw, th):
    """Focus point for filling the content panel that keeps the facecam overlay out of frame."""
    x, y, w, h = content[:4]
    ar = tw / th
    cw = min(w, h * ar)
    cx = x + w / 2
    if fc:
        fx0, fx1 = fc[0] - 16, fc[0] + fc[2] + 16  # margin so the overlay border never peeks in
        l, r = cx - cw / 2, cx + cw / 2
        if fx1 > l and fx0 < r:  # overlaps: slide away from the cam
            if (fx0 + fx1) / 2 < cx:
                cx = min(x + w - cw / 2, fx1 + cw / 2)
            else:
                cx = max(x + cw / 2, fx0 - cw / 2)
    return (cx, y + h / 2)


# ---------------------------------------------------------------- image helpers
def cover(img, box, tw, th, focus=None):
    """Crop `box` of img to aspect tw:th (centered on focus) and resize to tw x th."""
    x, y, w, h = [float(v) for v in box[:4]]
    ar = tw / th
    if w / h > ar:
        nw = h * ar
        fx = focus[0] if focus else x + w / 2
        x = min(max(x, fx - nw / 2), x + w - nw); w = nw
    else:
        nh = w / ar
        fy = focus[1] if focus else y + h / 2
        y = min(max(y, fy - nh * 0.45), y + h - nh); h = nh
    crop = img[int(y):int(y + h), int(x):int(x + w)]
    return cv2.resize(crop, (tw, th), interpolation=cv2.INTER_LINEAR)


def fit_blur(img, box, tw, th):
    x, y, w, h = [int(v) for v in box[:4]]
    src = img[y:y + h, x:x + w]
    bg = cv2.GaussianBlur(cover(img, box, tw // 4, th // 4), (0, 0), 6)
    bg = (cv2.resize(bg, (tw, th)) * 0.55).astype(np.uint8)
    s = min(tw / w, th / h)
    nw, nh = int(w * s), int(h * s)
    fg = cv2.resize(src, (nw, nh))
    oy, ox = (th - nh) // 2, (tw - nw) // 2
    bg[oy:oy + nh, ox:ox + nw] = fg
    return bg


def zoom(img, z, ox=0, oy=0):
    if z <= 1.001 and not ox and not oy:
        return img
    h, w = img.shape[:2]
    m = np.float32([[z, 0, (1 - z) * w / 2 + ox], [0, z, (1 - z) * h / 2 + oy]])
    return cv2.warpAffine(img, m, (w, h), borderMode=cv2.BORDER_REFLECT)


def paste_rgba(frame, rgba, cx, cy):
    """Alpha-blend an RGBA numpy image centred at (cx, cy) onto a BGR frame."""
    h, w = rgba.shape[:2]
    x0, y0 = int(cx - w / 2), int(cy - h / 2)
    fx0, fy0 = max(0, x0), max(0, y0)
    fx1, fy1 = min(frame.shape[1], x0 + w), min(frame.shape[0], y0 + h)
    if fx1 <= fx0 or fy1 <= fy0:
        return
    sub = rgba[fy0 - y0:fy1 - y0, fx0 - x0:fx1 - x0]
    a = sub[:, :, 3:4].astype(np.float32) / 255
    roi = frame[fy0:fy1, fx0:fx1].astype(np.float32)
    frame[fy0:fy1, fx0:fx1] = (roi * (1 - a) + sub[:, :, 2::-1].astype(np.float32) * a).astype(np.uint8)


_fonts = {}


def font(size, weight="Black"):
    k = (size, weight)
    if k not in _fonts:
        f = ImageFont.truetype(A("fonts", "Montserrat.ttf"), size)
        try:
            f.set_variation_by_name(weight)
        except Exception:
            pass
        _fonts[k] = f
    return _fonts[k]


# ---------------------------------------------------------------- captions
def clean(w):
    return re.sub(r"[^\w'?!$%#&-]", "", w).upper()


def group_words(words, max_words=3, max_chars=16):
    groups, cur = [], []
    for w in words:
        t = clean(w["w"])
        if not t:
            continue
        w = dict(w, t=t)
        gap = w["s"] - cur[-1]["e"] if cur else 0
        if cur and (len(cur) >= max_words or gap > 0.35 or
                    sum(len(x["t"]) + 1 for x in cur) + len(t) > max_chars):
            groups.append(cur); cur = []
        cur.append(w)
        if re.search(r"[.?!,]$", w["w"]):
            groups.append(cur); cur = []
    if cur:
        groups.append(cur)
    for i, g in enumerate(groups):
        nxt = groups[i + 1][0]["s"] if i + 1 < len(groups) else g[-1]["e"] + 0.4
        g_end = min(nxt, g[-1]["e"] + 0.5)
        for w in g:
            w["gs"], w["ge"] = g[0]["s"], g_end
    return groups


_cap_cache = {}


def caption_img(group, active, emphasis):
    key = (tuple(w["t"] for w in group), active)
    if key in _cap_cache:
        return _cap_cache[key]
    words = [w["t"] for w in group]
    emph = [any(e.upper() in w for e in emphasis) for w in words]
    sizes = [int(96 * (1.15 if e else 1.0)) for e in emph]
    fonts = [font(s) for s in sizes]
    space = 26
    widths = [f.getbbox(t, stroke_width=10)[2] for f, t in zip(fonts, words)]
    total = sum(widths) + space * (len(words) - 1)
    lines = [list(range(len(words)))]
    if total > W - 80 and len(words) > 1:  # wrap into two lines
        lines = [list(range(len(words) - 1)), [len(words) - 1]]
    lh = 130
    img = Image.new("RGBA", (W, lh * len(lines) + 40), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for li, idxs in enumerate(lines):
        lw = sum(widths[i] for i in idxs) + space * (len(idxs) - 1)
        x = (W - lw) / 2
        for i in idxs:
            col = YELLOW if i == active else (RED if emph[i] else WHITE)
            y = 20 + li * lh + (lh - sizes[i]) / 2
            d.text((x + 6, y + 8), words[i], font=fonts[i], fill=(0, 0, 0, 160),
                   stroke_width=10, stroke_fill=(0, 0, 0, 160))
            d.text((x, y), words[i], font=fonts[i], fill=col, stroke_width=10, stroke_fill=(0, 0, 0))
            x += widths[i] + space
    arr = np.array(img)
    _cap_cache[key] = arr
    return arr


def title_img(text):
    f = font(58)
    words, lines, cur = text.upper().split(), [], ""
    for w in words:
        if f.getlength((cur + " " + w).strip()) > W - 200 and cur:
            lines.append(cur); cur = w
        else:
            cur = (cur + " " + w).strip()
    lines.append(cur)
    lh = 72
    bw = int(max(f.getlength(l) for l in lines)) + 70
    bh = lh * len(lines) + 40
    img = Image.new("RGBA", (bw + 16, bh + 16), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((8, 12, bw + 8, bh + 12), 26, fill=(0, 0, 0, 110))
    d.rounded_rectangle((4, 4, bw + 4, bh + 4), 26, fill=(255, 255, 255, 255))
    for i, l in enumerate(lines):
        d.text(((bw + 8) / 2, 24 + i * lh + lh / 2 - 6), l, font=f, fill=(0, 0, 0), anchor="mm")
    return np.array(img)


def subscribe_img(text="SUBSCRIBE", sub="for more Joe"):
    """Red SUBSCRIBE call-out with a white outline, and a small line underneath."""
    big, small = font(118), font(50)
    bw = int(big.getbbox(text, stroke_width=12)[2]) + 40
    img = Image.new("RGBA", (max(bw, W - 100), 230), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    cx = img.width / 2
    d.text((cx + 7, 78), text, font=big, fill=(0, 0, 0, 150), anchor="mm", stroke_width=14, stroke_fill=(0, 0, 0, 150))
    d.text((cx, 70), text, font=big, fill=SUB_RED, anchor="mm", stroke_width=14, stroke_fill=(0, 0, 0))
    d.text((cx, 70), text, font=big, fill=SUB_RED, anchor="mm", stroke_width=5, stroke_fill=WHITE)
    if sub:
        d.text((cx, 172), sub.upper(), font=small, fill=WHITE, anchor="mm", stroke_width=7, stroke_fill=(0, 0, 0))
    return np.array(img)


def paste_subscribe(frame, img, age, y=None):
    """Subscribe pop-up `age` seconds after it appears: pop-in with overshoot, gentle pulse, quick pop-out."""
    left = SUB_DUR - age
    if age < 0 or left <= 0:
        return
    if age < 0.12:
        k = 0.2 + 1.0 * age / 0.12
    elif age < 0.22:
        k = 1.2 - 0.2 * (age - 0.12) / 0.1
    else:
        k = 1.0 + 0.035 * np.sin((age - 0.22) * 9)
    if left < 0.15:
        k *= max(0.05, left / 0.15)
    si = img if abs(k - 1) < 0.01 else cv2.resize(img, (max(2, int(img.shape[1] * k)), max(2, int(img.shape[0] * k))))
    paste_rgba(frame, si, W / 2, H - 200 if y is None else y)


def subscribe_time(total, hook_end, riser_start, payoff):
    """When to show the pop-up: in the rise (after the hook, before the riser/payoff build).
    Falls back to right after the payoff, then to the very end."""
    lo = max(hook_end + 0.4, 0.3 * total)
    hi = min(x for x in (riser_start, payoff, total) if x is not None) - 0.3
    if hi - lo >= SUB_DUR:
        return lo
    if payoff is not None and total - (payoff + 0.9) >= SUB_DUR - 0.4:
        return payoff + 0.9
    return max(0.5, total - SUB_DUR)


# ---------------------------------------------------------------- thumbnail
def thumb_text_img(text, max_w=980):
    """Huge yellow Anton text with a thick black outline, wrapped to 1-3 lines, slightly tilted."""
    words = text.upper().split()
    size = 190
    while True:
        f = ImageFont.truetype(A("fonts", "Anton.ttf"), size)
        lines, cur = [], ""
        for w in words:
            if cur and f.getlength(cur + " " + w) > max_w - 40:
                lines.append(cur); cur = w
            else:
                cur = (cur + " " + w).strip()
        lines.append(cur)
        if (len(lines) <= 3 and max(f.getlength(l) for l in lines) <= max_w - 40) or size <= 90:
            break
        size -= 10
    lh = int(size * 1.08)
    img = Image.new("RGBA", (max_w + 80, lh * len(lines) + 80), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for i, l in enumerate(lines):
        col = YELLOW if i != len(lines) - 1 or len(lines) == 1 else WHITE
        y = 40 + i * lh + lh / 2
        d.text((img.width / 2 + 10, y + 12), l, font=f, fill=(0, 0, 0, 170), anchor="mm",
               stroke_width=18, stroke_fill=(0, 0, 0, 170))
        d.text((img.width / 2, y), l, font=f, fill=col, anchor="mm", stroke_width=18, stroke_fill=(0, 0, 0))
    img = img.rotate(3, resample=Image.BICUBIC, expand=True)
    return np.array(img)


def punch_up(img):
    """Thumbnail grade: more saturation and contrast, a light sharpen and a vignette."""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV).astype(np.float32)
    hsv[..., 1] = np.clip(hsv[..., 1] * 1.35, 0, 255)
    img = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR).astype(np.float32)
    img = np.clip((img - 128) * 1.15 + 136, 0, 255)
    blur = cv2.GaussianBlur(img, (0, 0), 2.0)
    img = np.clip(img * 1.6 - blur * 0.6, 0, 255)
    h, w = img.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w]
    v = 1 - 0.45 * (((xx - w / 2) / (w / 1.3)) ** 2 + ((yy - h / 2) / (h / 1.3)) ** 2)
    return np.clip(img * v[..., None], 0, 255).astype(np.uint8)


def best_thumb_time(video, tl, fc, sw, sh, payoff_src):
    """Score frames every 0.2s: big sharp face x how loud he is right then, boosted around the payoff.
    Loud = yelling / laughing = the most expressive face, which is what gets the click."""
    best = (-1, tl[0]["start"])
    for s in tl:
        if s.get("role") == "hook" and len(tl) > 1:
            continue
        dur = s["end"] - s["start"]
        a = read_audio(video, s["start"], dur).mean(1)
        win = int(0.2 * SR)
        rms = np.array([np.sqrt(np.mean(a[i:i + win] ** 2) + 1e-9) for i in range(0, max(1, len(a) - win), win)])
        loud = rms / (np.median(rms) + 1e-6)
        for k, fr in enumerate(read_frames(video, s["start"], dur, 1.0, sw, sh)):
            if k % 6:
                continue
            t = s["start"] + k / FPS
            reg = fr
            if fc:
                x, y, w, h = [int(v) for v in fc[:4]]
                reg = fr[max(0, y):y + h, max(0, x):x + w]
            if reg.size == 0:
                continue
            faces = detect_faces(reg)
            if not faces:
                continue
            fx, fy, fw, fh, conf = max(faces, key=lambda f: f[2] * f[3])
            face = reg[int(max(0, fy)):int(fy + fh), int(max(0, fx)):int(fx + fw)]
            if face.size == 0:
                continue
            sharp = cv2.Laplacian(cv2.cvtColor(face, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var()
            li = min(len(loud) - 1, int((t - s["start"]) / 0.2)) if len(loud) else 0
            score = conf * np.log1p(sharp) * (1 + min(3.0, loud[li] if len(loud) else 1))
            if payoff_src is not None and -0.4 <= t - payoff_src <= 2.0:
                score *= 1.35
            if score > best[0]:
                best = (score, t)
    return best[1]


def group_box(frame, sw, sh, minw, pad=0.9):
    """(centre x, width) of a full-height window around every real face in the frame."""
    faces = [f for f in detect_faces(frame) if f[2] > sw * 0.025]
    if not faces:
        return None
    big = max(f[2] for f in faces)
    faces = [f for f in faces if f[2] > big * 0.35]  # ignore tiny background faces
    x0 = min(f[0] for f in faces) - pad * big
    x1 = max(f[0] + f[2] for f in faces) + pad * big
    w = min(sw, max(minw, x1 - x0))
    return (x0 + x1) / 2, w


def face_x(frame):
    """x centre of the most prominent face (size x confidence), or None."""
    faces = detect_faces(frame)
    if not faces:
        return None
    f = max(faces, key=lambda f: f[2] * f[3] * f[4])
    return f[0] + f[2] / 2


def make_thumb(video, t, layout, fc, focus, content, cfocus, fit, sw, sh, text, path):
    fr = grab(video, t, sw, sh)
    if fr is None:
        return None
    if layout == "split":
        top_h = 1060  # face gets the bigger share on the thumbnail
        top = cover(fr, fc, W, top_h, focus)
        cf = avoid_box(content, fc, W, H - top_h)  # panel aspect differs from the video's, recompute
        bot = fit_blur(fr, content, W, H - top_h) if fit == "fit" else cover(fr, content, W, H - top_h, cf)
        img = np.vstack([zoom(top, 1.12), bot])
        cv2.rectangle(img, (0, top_h - 6), (W, top_h + 6), (0, 0, 0), -1)
        ty = top_h
    elif layout == "facecam":
        img = zoom(cover(fr, fc or [0, 0, sw, sh], W, H, focus), 1.18)
        ty = 1320
    elif layout == "track":
        fx = focus[0] if focus else face_x(fr)
        img = zoom(cover(fr, [0, 0, sw, sh], W, H, (fx if fx is not None else sw / 2, sh / 2)), 1.12)
        ty = 1320
    else:
        img = fit_blur(fr, content, W, H)
        ty = 1320
    img = punch_up(img)
    if text:
        paste_rgba(img, thumb_text_img(text), W / 2, ty)
    cv2.imwrite(path, img)
    return path


def transcribe(wav16, model):
    from faster_whisper import WhisperModel
    m = WhisperModel(model, device="cpu", compute_type="int8")
    import soundfile as sf
    audio = sf.read(wav16, dtype="float32")[0]
    segs, _ = m.transcribe(audio, word_timestamps=True, vad_filter=False, beam_size=5,
                           condition_on_previous_text=False)
    return [{"w": w.word.strip(), "s": w.start, "e": w.end} for s in segs for w in s.words]


# ---------------------------------------------------------------- audio mixing
_sfx_cache = {}


def sfx(name):
    if name not in _sfx_cache:
        p = A("sfx", SFX.get(name, name))
        a = read_audio(p)
        a /= max(1e-4, np.abs(a).max())
        if name in FADE_SFX:  # hit, then it steadily gets quieter until you can't hear it (a decay, not a cut)
            hold, tail = FADE_SFX[name]
            n0, n1 = int(hold * SR), int((hold + tail) * SR)
            a = a[:n1].copy()
            m = len(a) - n0
            env = np.ones(len(a), np.float32)
            env[n0:] = 10 ** (-45 / 20 * np.linspace(0, 1, m))  # straight line in dB: 0 -> -45 dB
            env[-int(0.03 * SR):] *= np.linspace(1, 0, int(0.03 * SR))
            a *= env[:, None]
        _sfx_cache[name] = a
    return _sfx_cache[name]


def add(buf, clip, at, gain):
    i = int(at * SR)
    if i < 0:
        clip, i = clip[-i:], 0
    n = min(len(clip), len(buf) - i)
    if n > 0:
        buf[i:i + n] += clip[:n] * gain


def pick_music(spec, cid, dur):
    if not spec or spec == "none":
        return None, None
    if os.path.isfile(spec):
        path = spec
    else:
        d = A("music", spec)
        files = sorted(f for f in os.listdir(d) if f.endswith(".mp3"))
        path = os.path.join(d, files[int(hashlib.md5(cid.encode()).hexdigest(), 16) % len(files)])
    m = read_audio(path)
    m /= max(1e-4, np.abs(m).max())
    n = int(dur * SR)
    off = int(len(m) * 0.15) if len(m) > n * 1.5 else 0  # skip slow intros
    m = np.tile(m, (n // len(m) + 2, 1))[off:off + n]
    return m, os.path.splitext(os.path.basename(path))[0]


def envelope(x, win=0.08):
    mono = np.abs(x).mean(axis=1)
    k = int(win * SR)
    c = np.convolve(mono, np.ones(k) / k, mode="same")
    return c


def snap_to_words(start, end, words, search=1.0, max_lead=0.25, max_tail=0.35):
    """Move cut points into the pauses between words so nothing starts or ends mid-word.
    Adapted from OpenShorts clip_selection.snap_clip_to_words (MIT, github.com/mutonby/openshorts)."""
    if not words:
        return start, end
    starts = [w["s"] for w in words]; ends = [w["e"] for w in words]
    near = [s for s in starts if abs(s - start) <= search]
    if near:
        ws = min(near, key=lambda s: abs(s - start))
        prev = [e for e in ends if e <= ws]
        gap = ws - max(prev) if prev else max_lead * 2
        start = max(0.0, ws - min(max_lead, gap / 2))
    near = [e for e in ends if abs(e - end) <= search]
    if near:
        we = min(near, key=lambda e: abs(e - end))
        nxt = [s for s in starts if s >= we]
        gap = min(nxt) - we if nxt else max_tail * 2
        end = we + min(max_tail, gap / 2)
    return round(start, 3), round(end, 3)


def _quiet_level(video):
    """10 ms RMS envelope of the source audio, so a 'pause' must also be quiet (catches crosstalk Whisper missed)."""
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", video, "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
                         capture_output=True).stdout
    a = np.frombuffer(raw, np.float32)
    n = len(a) // 160
    return np.sqrt((a[:n * 160].reshape(n, 160) ** 2).mean(1) + 1e-12)


def snap_to_pauses(start, end, words, env=None, back=2.5, fwd=1.5, min_gap=0.28, lead=0.12, tail=0.25):
    """Put each cut in a real pause: a gap between words of >= min_gap that is also quiet in the audio,
    preferring sentence ends. Start cuts land just before someone begins talking, end cuts just after
    they finish, so no cut chops a person mid-sentence."""
    if not words:
        return start, end
    ws = sorted(words, key=lambda w: w["s"])
    quiet_thr = np.percentile(env, 35) if env is not None and len(env) else None

    def quiet(a, b):
        if quiet_thr is None or b - a < 0.05:
            return True
        seg = env[int(a * 100):max(int(a * 100) + 1, int(b * 100))]
        return len(seg) == 0 or np.median(seg) <= quiet_thr * 1.6

    # pauses: (pause_start, pause_end, ends_sentence)
    pauses = [(-1e9, ws[0]["s"], True)]
    for p, n in zip(ws, ws[1:]):
        if n["s"] - p["e"] >= min_gap and quiet(p["e"] + 0.05, n["s"] - 0.05):
            pauses.append((p["e"], n["s"], p["w"].rstrip()[-1:] in ".?!"))
    pauses.append((ws[-1]["e"], 1e9, True))

    def pick(t, key, lo, hi):
        best = None
        for p in pauses:
            x = key(p)
            if lo <= x - t <= hi:
                score = abs(x - t) - (0.6 if p[2] else 0) - min(p[1] - p[0], 1.0) * 0.5
                if best is None or score < best[0]:
                    best = (score, p)
        return best[1] if best else None

    p = pick(start, lambda p: p[1], -back, fwd)  # next speech begins at p[1]
    if p:
        start = max(0.0, p[1] - min(lead, (p[1] - p[0]) / 2))
    p = pick(end, lambda p: p[0], -fwd, back)  # speech ended at p[0]
    if p:
        end = p[0] + min(tail, (p[1] - p[0]) / 2)
    return round(start, 3), round(end, 3)


def tighten(segs, words, env, max_gap=0.7, keep=0.15):
    """Split main segments at quiet word gaps longer than max_gap and drop the dead air (keep 0.15 s each side).
    The pieces are marked "tight": jump cuts with no flash and no re-framing. "tight": false on a segment skips it
    (e.g. a silent visual gag)."""
    quiet_thr = np.percentile(env, 35) if env is not None and len(env) else None
    out = []
    for s in segs:
        if s.get("role") in ("hook", "replay") or s.get("tight") is False or s.get("speed"):
            out.append(s); continue
        ws = sorted([w for w in words if s["start"] <= w["s"] and w["e"] <= s["end"]], key=lambda w: w["s"])
        cuts = []
        for p, n in zip(ws, ws[1:]):
            a, b = p["e"] + keep, n["s"] - keep
            if n["s"] - p["e"] > max_gap and b > a:
                seg = env[int(a * 100):int(b * 100)] if quiet_thr is not None else []
                if quiet_thr is None or len(seg) == 0 or np.percentile(seg, 90) <= quiet_thr * 1.6:
                    cuts.append((a, b))
        st = s["start"]
        for i, (a, b) in enumerate(cuts):
            out.append(dict(s, start=st, end=a, tight=i > 0 or s.get("tight", False)))
            st = b
        out.append(dict(s, start=st, end=s["end"], tight=bool(cuts) or s.get("tight", False)))
        if cuts:
            print(f"[jumpcut] removed {sum(b - a for a, b in cuts):.1f}s of dead air in {len(cuts)} gaps")
    return out


# ---------------------------------------------------------------- main render
def render_clip(clip, video, outdir, preview=False, whisper_model="small.en", words=None):
    cid = clip["id"]
    sw0, sh0 = probe(video)
    sc = min(1.0, 1920 / sw0)
    sw, sh = int(sw0 * sc) // 2 * 2, int(sh0 * sc) // 2 * 2
    S = lambda b: [v * sc for v in b] if b else None
    speed = clip.get("speed", 1.12)
    segs = clip["segments"]
    if words and clip.get("snap", True):
        env = _quiet_level(video)
        segs = [dict(s, start=a, end=b) for s in segs
                for a, b in [snap_to_pauses(s["start"], s["end"], words, env) if s.get("snap", True)
                             else (s["start"], s["end"])]]
        for s in segs:
            print(f"[{cid}] cut {s['role']:4} {s['start']:.2f}-{s['end']:.2f}")
        if clip.get("tighten", True):  # cut dead air inside shots (only quiet gaps, so laughs/screams stay)
            segs = tighten(segs, words, env, clip.get("max_gap", 0.7))
    auto = clip.get("auto", True)

    # timeline
    tl, t = [], 0.0
    for s in segs:
        sp = s.get("speed", speed)  # per-segment speed, e.g. 0.4 for a slow-mo replay of a jump scare
        d = (s["end"] - s["start"]) / sp
        tl.append(dict(s, sp=sp, o0=t, o1=t + d)); t += d
    total = t

    def out_t(src):
        cands = [s for s in tl if s["start"] <= src <= s["end"]]
        if not cands:
            return None
        s = next((c for c in cands if c.get("role") not in ("hook", "replay")), cands[0])
        return s["o0"] + (src - s["start"]) / s["sp"]

    # events in output time
    ev = []
    for e in clip.get("events", []):
        ot = e["out"] if "out" in e else out_t(e["t"])
        if ot is not None:
            ev.append(dict(e, ot=ot))
    payoff = out_t(clip["payoff"]) if clip.get("payoff") is not None else None
    riser_start = None
    if auto:
        if clip.get("intro_sfx", True):  # keep it, but quieter and with no zoom (user: "sometimes overdone")
            ev.append({"ot": 0.0, "sfx": "fahhh", "fx": None})
        only_key = clip.get("flash") == "intro_replay"  # flash only after the hook and after the slow-mo replay
        real = [i for i in range(1, len(tl)) if not (tl[i].get("tight") or tl[i].get("cont"))]  # jump cuts inside a shot never flash
        for i, s in enumerate(tl[1:], 1):
            prev = tl[i - 1].get("role")
            if i not in real:
                continue
            if only_key and prev not in ("hook", "replay"):
                continue
            if clip.get("flash") == "first_last" and i not in (real[0], real[-1]):
                continue  # flash only on the first and the last transition
            if s.get("role") == "replay" or (prev == "replay" and not only_key):
                continue  # never flash going into a slow-mo replay (user: "it ruins it")
            ev.append({"ot": s["o0"], "sfx": "flash", "fx": "flash"})
        if payoff is not None and clip.get("riser", False):  # build-up riser: off by default (user removed it)
            rl = len(sfx("riser")) / SR
            prev_cut = max([s["o0"] for s in tl if s["o0"] <= payoff] + [0])
            riser_start = max(prev_cut + 0.3, payoff - rl)
            ev.append({"ot": riser_start, "sfx": "riser", "fx": None, "end": payoff})
        if payoff is not None:
            ev.append({"ot": payoff, "sfx": "bass", "fx": "zoom_shake"})

    # subscribe pop-up (plan: "subscribe": false to turn off, or {"t"/"out", "text", "sub"})
    sub_cfg = clip.get("subscribe", True)
    sub_t = None
    if sub_cfg:
        sub_cfg = sub_cfg if isinstance(sub_cfg, dict) else {}
        hook_end = max(3.0, tl[0]["o1"] if len(tl) > 1 else 0)
        sub_t = (sub_cfg["out"] if "out" in sub_cfg else out_t(sub_cfg["t"]) if "t" in sub_cfg
                 else subscribe_time(total, hook_end, riser_start, payoff))
        if sub_t is not None:
            sub_t = min(max(0.0, sub_t), max(0.0, total - 1.0))
            ev.append({"ot": sub_t, "sfx": "pop", "fx": None})
            sub_img = subscribe_img(sub_cfg.get("text", "SUBSCRIBE"), sub_cfg.get("sub", "for more Joe"))

    # ---- audio
    voice = np.concatenate([read_audio(video, s["start"], s["end"] - s["start"], s["sp"]) for s in tl])
    n = int(total * SR)
    voice = np.pad(voice, ((0, max(0, n - len(voice))), (0, 0)))[:n]
    fade = int(0.012 * SR)
    for s in tl[1:]:  # soften cuts
        i = int(s["o0"] * SR)
        voice[max(0, i - fade):i] *= np.linspace(1, 0, min(fade, i))[:, None]
        voice[i:i + fade] *= np.linspace(0, 1, len(voice[i:i + fade]))[:, None]
    peak = np.abs(voice).max()
    voice *= 0.7 / max(peak, 1e-4)
    mix = voice.copy()
    music, music_name = pick_music(clip.get("music", "funny"), cid, total)
    if music is not None:
        env = envelope(voice)
        thr = np.percentile(env, 70) + 1e-4
        g = 0.16 * BED_GAIN * (1 - 0.7 * np.clip(env / thr, 0, 1))
        if riser_start is not None:
            a, b = int(riser_start * SR), int(payoff * SR)
            g[a:b] *= 0.35
        fi = int(0.3 * SR); g[:fi] *= np.linspace(0, 1, fi)
        fo = int(0.6 * SR); g[-fo:] *= np.linspace(1, 0, fo)
        mix += music * g[:, None]
    for e in ev:
        if e.get("sfx"):
            a = sfx(e["sfx"])
            if e.get("end"):
                a = a[-int((e["end"] - e["ot"]) * SR):]  # riser: trim from the front so it lands on the payoff
            add(mix, a, e["ot"], BED_GAIN * e.get("vol", SFX_GAIN.get(e["sfx"], 0.6)))
    mix = np.clip(mix, -1, 1)
    os.makedirs(outdir, exist_ok=True)
    tmp = os.path.join(outdir, f".{cid}")
    os.makedirs(tmp, exist_ok=True)
    mix_path, v16 = os.path.join(tmp, "mix.f32"), os.path.join(tmp, "voice16k.wav")
    mix.astype(np.float32).tofile(mix_path)
    voice.astype(np.float32).tofile(os.path.join(tmp, "voice.f32"))
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i",
                    os.path.join(tmp, "voice.f32"), "-ac", "1", "-ar", "16000", v16], check=True)

    # ---- captions (Whisper on the sped-up voice, so timings are already in output time)
    if clip.get("captions", True):
        print(f"[{cid}] transcribing for captions...")
        words = transcribe(v16, whisper_model)
        cut_times = [s["o0"] for s in tl[1:]]
        for w in words:  # never let a caption group straddle a cut
            for c in cut_times:
                if w["s"] < c < w["e"]:
                    w["e"] = c
        fixes = {k.upper(): v for k, v in clip.get("fix", {}).items()}  # e.g. {"Bartlett": "Bart"}
        for w in words:
            k = re.sub(r"[^\w'-]", "", w["w"]).upper()
            if k in fixes:
                w["w"] = w["w"].replace(re.sub(r"[^\w'-]", "", w["w"]), fixes[k]) if fixes[k] else ""
        # "caption_override": [[out_start, out_end, "TEXT"]] replaces whatever Whisper heard in that window
        for a0, a1, text in clip.get("caption_override", []):
            new = text.split()
            idx = [i for i, w in enumerate(words) if a0 <= w["s"] < a1]
            if idx:
                s0, e1 = words[idx[0]]["s"], words[idx[-1]]["e"]
            else:
                s0, e1 = a0, a1
            step = (e1 - s0) / len(new)
            words = [w for i, w in enumerate(words) if i not in set(idx)]
            words += [{"w": t, "s": s0 + i * step, "e": s0 + (i + 1) * step} for i, t in enumerate(new)]
            words.sort(key=lambda w: w["s"])
        merged = []
        for w in words:
            if merged and re.match(r"^[,.]?\d", w["w"]) and w["w"][0] in ",." and merged[-1]["w"][-1:].isdigit():
                merged[-1] = dict(merged[-1], w=merged[-1]["w"] + w["w"], e=w["e"])
            elif w["w"].strip():
                merged.append(w)
        words = merged
        groups = group_words(words)
        json.dump(words, open(os.path.join(tmp, "words.json"), "w"))
    else:
        groups = []
    flat = [w for g in groups for w in g]
    emphasis = [e for e in clip.get("emphasis", [])]

    # ---- layout
    layout = clip.get("layout", "split")
    fc, focus = S(clip.get("facecam")), None
    if layout in ("split", "facecam") and not fc:
        times = sorted(set(float(x) for s in tl for x in np.linspace(s["start"], s["end"] - 0.25, 4)))
        kind, box = auto_facecam(video, times, sw, sh)
        print(f"[{cid}] facecam auto-detect: {kind} {box and [int(v) for v in box[:4]]}")
        if kind == "overlay":
            fc, focus = box[:4], box[4:]
        elif kind == "full":
            layout, fc, focus = "facecam", [0, 0, sw, sh], box[4:]
        else:
            layout = "full"
    content = S(clip.get("content")) or [0, 0, sw, sh]
    fit = clip.get("content_fit", "fill")
    cfocus = avoid_box(content, fc if layout == "split" else None, W, H - SPLIT_TOP)
    title = title_img(clip["hook_text"]) if clip.get("hook_text") else None
    cap_y = {"split": SPLIT_TOP + 10, "facecam": 1300, "full": 1450, "track": 1330}[layout]
    title_y = {"split": SPLIT_TOP + 260, "facecam": 1600, "full": 300, "track": 330}[layout]
    title_until = total if clip.get("title_mode") == "always" else max(3.0, tl[0]["o1"] if len(tl) > 1 else 0)

    def fx_at(t):
        z, ox, oy, flash = 1.0, 0.0, 0.0, 0.0
        for e in ev:
            dt = t - e["ot"]
            if dt < 0 or dt > 1.0:
                continue
            f = e.get("fx")
            if f in ("zoom", "zoom_shake"):
                amp = 0.05 if f == "zoom" else 0.06  # subtle: user asked to chill on the zooms
                k = min(1, dt / 0.06) if dt < 0.06 else (1 if dt < 0.45 else max(0, 1 - (dt - 0.45) / 0.25))
                z += amp * k
            if f in ("shake", "zoom_shake") and dt < 0.45:
                k = (1 - dt / 0.45) * 12
                ox += np.sin(dt * 90) * k; oy += np.cos(dt * 70) * k
            if f == "zoom_in" and dt < 0.5:
                z += 0.25 * (1 - dt / 0.5) ** 2
            if f == "flash" and dt < 0.28:
                flash = max(flash, 0.9 * (1 - dt / 0.28))
        return z, ox, oy, flash

    # ---- video
    enc = subprocess.Popen(
        ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}",
         "-r", str(FPS), "-i", "-", "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", mix_path,
         "-af", "loudnorm=I=-14:TP=-1.0:LRA=11", "-c:v", "libx264",
         "-preset", "veryfast" if preview else "medium", "-crf", "28" if preview else "18",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest",
         "-movflags", "+faststart", os.path.join(outdir, f"{cid}.mp4")], stdin=subprocess.PIPE)
    fi = 0
    track_x, fixed_x = None, clip.get("focus_x")
    gx = gw = tgt = None
    for s in tl:
        if not (s.get("tight") or s.get("cont")):
            gx = gw = tgt = None  # each real cut re-frames the new shot (jump cuts keep the framing)
        nf = int(round((s["o1"] - s["o0"]) * FPS))
        frames = read_frames(video, s["start"], s["end"] - s["start"] + 0.2, s["sp"], sw, sh)
        last = None
        for k in range(nf):
            src = next(frames, None)
            src = last if src is None else src
            if src is None:
                src = np.zeros((sh, sw, 3), np.uint8)
            last = src
            t = fi / FPS
            push = 1.0 + 0.015 * (k / max(1, nf))  # very slow push-in per shot
            if layout == "split":
                top = cover(src, fc, W, SPLIT_TOP, focus)
                if s.get("crop"):  # per-segment fractional [x, y, w, h] of the source, e.g. to show a jump scare
                    cx, cy, cw, ch = s["crop"]
                    cb = [cx * sw, cy * sh, cw * sw, ch * sh]
                    bot = cover(src, cb, W, H - SPLIT_TOP, (cb[0] + cb[2] / 2, cb[1] + cb[3] / 2))
                else:
                    bot = (fit_blur(src, content, W, H - SPLIT_TOP) if s.get("fit", fit) == "fit" else
                           cover(src, content, W, H - SPLIT_TOP, cfocus))
                if s.get("brighten"):  # lift dark horror-game footage so the scare reads on a phone
                    bot = cv2.convertScaleAbs(bot, alpha=s["brighten"], beta=12)
                frame = np.vstack([zoom(top, push), zoom(bot, push)])
                cv2.rectangle(frame, (0, SPLIT_TOP - 3), (W, SPLIT_TOP + 3), (0, 0, 0), -1)
            elif layout == "facecam":
                frame = zoom(cover(src, fc or [0, 0, sw, sh], W, H, focus), push)
            elif layout == "track" and s.get("box"):
                bx = s["box"]  # fractional [x, y, w, h] of the source, shown whole with blurred bars
                frame = zoom(fit_blur(src, [bx[0] * sw, bx[1] * sh, bx[2] * sw, bx[3] * sh], W, H), push)
            elif layout == "track" and s.get("view") == "fit":
                frame = zoom(fit_blur(src, [0, 0, sw, sh], W, H), push)
            elif layout == "track":
                # IRL "group" framing: a window that holds every visible face (never tighter than 3:4),
                # smoothed like a camera operator; wider groups get blurred bars instead of being cut off
                minw = min(sw, sh * clip.get("min_aspect", 0.75))
                if k % 10 == 0 or gw is None:
                    g = group_box(src, sw, sh, minw)
                    if g is not None:
                        tgt = g
                        if gw is None:
                            gx, gw = g
                    elif gw is None:
                        gx, gw = sw / 2, minw
                if tgt is not None:
                    gx += (tgt[0] - gx) * 0.06
                    gw += (tgt[1] - gw) * (0.12 if tgt[1] > gw else 0.03)  # widen fast, tighten slowly
                if s.get("focus_x") is not None:
                    if s.get("cont"):  # continuous shot: glide the camera to the new spot instead of jumping
                        gx += (s["focus_x"] * sw - gx) * 0.12
                    else:
                        gx = s["focus_x"] * sw
                x0 = min(max(0, gx - gw / 2), sw - gw)
                frame = zoom(fit_blur(src, [x0, 0, gw, sh], W, H), push)
            else:
                frame = zoom(fit_blur(src, content, W, H), push)
            z, ox, oy, flash = fx_at(t)
            frame = zoom(frame, z, ox, oy)
            if flash > 0:
                frame = cv2.addWeighted(frame, 1 - flash, np.full_like(frame, 255), flash, 0)
            # captions
            cur = next((w for w in flat if w["gs"] <= t < w["ge"]), None)
            if cur:
                g = next(g for g in groups if cur in g)
                act = max([i for i, w in enumerate(g) if w["s"] <= t] + [0])
                img = caption_img(g, act, emphasis)
                age = t - g[0]["s"]
                pop = 0.78 + 0.3 * min(1, age / 0.07) if age < 0.07 else (1.08 - 0.08 * min(1, (age - 0.07) / 0.08))
                if abs(pop - 1) > 0.01:
                    img = cv2.resize(img, (int(img.shape[1] * pop), int(img.shape[0] * pop)))
                paste_rgba(frame, img, W / 2, cap_y)
            if title is not None and t < title_until:
                age = t
                s_ = 0.6 + 0.4 * min(1, age / 0.15) if age < 0.15 else 1.0
                if title_until - t < 0.12:
                    s_ = max(0.05, (title_until - t) / 0.12)
                ti = title if s_ == 1.0 else cv2.resize(title, (int(title.shape[1] * s_), int(title.shape[0] * s_)))
                paste_rgba(frame, ti, W / 2, title_y)
            # subscribe pop-up: scale pop-in with overshoot, gentle pulse, quick pop-out
            if sub_t is not None:
                paste_subscribe(frame, sub_img, t - sub_t)
            enc.stdin.write(frame.tobytes())
            fi += 1
    enc.stdin.close(); enc.wait()

    # thumbnail / cover (plan: "thumb": {"t": source_sec, "text": "..."}; default text = thumb_text or hook_text)
    th = clip.get("thumb", {}) or {}
    if th is not False:
        tt = th.get("t")
        if tt is None:
            print(f"[{cid}] picking thumbnail frame...")
            tt = best_thumb_time(video, tl, fc if layout == "split" else (fc if layout == "facecam" else None),
                                 sw, sh, clip.get("payoff"))
        ttext = th.get("text", clip.get("thumb_text", clip.get("hook_text", "")))
        if th.get("focus_x") is not None:
            focus = (th["focus_x"] * sw, sh / 2)
        tp = make_thumb(video, tt, layout, fc, focus, content, cfocus, fit, sw, sh, ttext,
                        os.path.join(outdir, f"{cid}_thumb.jpg"))
        print(f"[{cid}] thumbnail at {tt:.2f}s -> {tp}")

    # posting notes
    with open(os.path.join(outdir, f"{cid}.txt"), "w") as f:
        f.write(f"{clip.get('hook_text', '')}\n\n{clip.get('description', '')}\n")
        f.write(f"#joebartolozzi #joebart #streamer #funny #shorts {clip.get('tags', '')}".rstrip() + "\n")
        if music_name:
            f.write(f'\nMusic: "{music_name}" Kevin MacLeod (incompetech.com)\n'
                    f"Licensed under Creative Commons: By Attribution 4.0 License\n"
                    f"http://creativecommons.org/licenses/by/4.0/\n")
    shutil.rmtree(tmp, ignore_errors=True)
    print(f"[{cid}] done -> {os.path.join(outdir, cid + '.mp4')} ({total:.1f}s, layout={layout})")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("plan")
    ap.add_argument("--only")
    ap.add_argument("--out", default=os.path.join(ROOT, "out"))
    ap.add_argument("--preview", action="store_true", help="fast low-quality encode")
    ap.add_argument("--whisper-model", default="small.en")
    a = ap.parse_args()
    plan = json.load(open(a.plan))
    words = None
    wp = plan.get("words") or os.path.join(os.path.dirname(os.path.abspath(plan.get("video", "."))), "words.json")
    for cand in (wp, os.path.join(ROOT, wp)):
        if os.path.isfile(cand):
            words = json.load(open(cand)); print("snapping cuts to words from", cand); break
    for c in plan["clips"]:
        if a.only and c["id"] != a.only:
            continue
        cw = json.load(open(os.path.join(ROOT, c["words"]))) if c.get("words") else words
        render_clip(c, c.get("video", plan.get("video")), a.out, a.preview, a.whisper_model, cw)


if __name__ == "__main__":
    main()
