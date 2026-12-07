"""Ranking compilation Shorts ("Ranking the funniest Joe Bart moments").

Use this when asked for a COMPILATION. For single clips use render.py as before.

The format (studied from viral Joe Bart ranking Shorts):
  * black 9:16 canvas, big two-line title fixed at the top, the streamer's name in colour
  * the clip fills a large panel under the title, framed on whoever is talking (everyone in frame)
  * a ranking list 1..N sits on the left over the video; it starts empty
  * clips play as a countdown, #N first and #1 (the best) last
  * as each clip starts its label pops into its slot (2-3 words + emoji) and stays
  * raw moments, hard cuts, original audio only: no music, no SFX, no zooms, no captions by default
  * every cut lands in a pause (render.snap_to_pauses), so nobody is cut off mid-sentence

Usage:  python compile.py plans/my_ranking.json [--preview]

Plan:
{
  "id": "rank_vegas2",
  "title": "Ranking the funniest Joe Bart moments",
  "highlight": ["JOE", "BART"],            # title words drawn in colour
  "items": [                               # play order = list order; give #N first, #1 last
    {"rank": 5, "video": "work/x/v/a_1080.mp4", "words": "work/x/v/a_1080.words.json",
     "start": 12.0, "end": 19.5, "label": "lab experiment", "emoji": "😭",
     "box": [0.1, 0, 0.8, 1],              # optional: fixed fractional crop instead of face tracking
     "note": "Joe gets pranked"},          # optional small italic line under the list
    ...
  ],
  "captions": false,                       # optional word captions at the bottom of the panel
  "speed": 1.0,
  "thumb": {"rank": 1, "t": 3.0}           # optional: cover frame = item with that rank, t seconds in
}
"""
import argparse, json, os, subprocess, sys

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.argv, _argv = sys.argv[:1], sys.argv  # render.py parses nothing at import, but be safe
import render as r
sys.argv = _argv

W, H, FPS, SR = r.W, r.H, r.FPS, r.SR
ROOT = r.ROOT
TITLE_H = 340            # black title band
PANEL_Y, PANEL_H = TITLE_H, 1440
LIST_X, LIST_Y0, LIST_DY = 34, PANEL_Y + 70, 128
GOLD, SILVER, BRONZE = (255, 200, 40), (220, 225, 235), (230, 150, 80)
HILITE = (255, 225, 0)
EMOJI_FONT = "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf"


# ---------------------------------------------------------------- text
def anton(size):
    return ImageFont.truetype(r.A("fonts", "Anton.ttf"), size)


def title_img(text, highlight):
    """Two centred lines, white Anton with highlight words in yellow, thick outline."""
    words = text.upper().split()
    hl = {h.upper() for h in highlight}
    # keep runs of highlight words ("JOE BART") together as one token
    toks = []
    for w in words:
        if toks and w.strip("!?.,'\"") in hl and toks[-1].split()[-1].strip("!?.,'\"") in hl:
            toks[-1] += " " + w
        else:
            toks.append(w)
    for size in range(92, 50, -4):
        f = anton(size)
        # balanced two-line split if it doesn't fit on one line
        if f.getlength(" ".join(toks)) <= W - 120 or len(toks) == 1:
            lines = [toks]
        else:
            best = min(range(1, len(toks)), key=lambda i: abs(f.getlength(" ".join(toks[:i])) - f.getlength(" ".join(toks[i:]))))
            lines = [toks[:best], toks[best:]]
        if max(f.getlength(" ".join(l)) for l in lines) <= W - 80:
            break
    lines = [" ".join(l).split() for l in lines]
    img = Image.new("RGBA", (W, TITLE_H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    lh = int(size * 1.17)
    y0 = TITLE_H / 2 - lh * (len(lines) - 1) / 2 + 20
    for i, ln in enumerate(lines):
        total = f.getlength(" ".join(ln))
        x = (W - total) / 2
        for w in ln:
            col = HILITE if w.strip("!?.,'\"").upper() in hl else (255, 255, 255)
            d.text((x, y0 + i * lh), w, font=f, fill=col, anchor="lm", stroke_width=7, stroke_fill=(0, 0, 0))
            x += f.getlength(w + " ")
    return np.array(img)


def emoji_img(ch, size):
    if not ch:
        return None
    try:
        ef = ImageFont.truetype(EMOJI_FONT, 109)
        im = Image.new("RGBA", (140, 140), (0, 0, 0, 0))
        ImageDraw.Draw(im).text((70, 70), ch, font=ef, embedded_color=True, anchor="mm")
        bb = im.getbbox()
        if not bb:
            return None
        im = im.crop(bb)
        s = size / max(im.size)
        return im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))), Image.LANCZOS)
    except Exception:
        return None


def rank_color(n):
    return {1: GOLD, 2: SILVER, 3: BRONZE}.get(n, (255, 255, 255))


def list_layer(items, n_ranks, shown, pop):
    """RGBA overlay with numbers 1..N and the labels revealed so far.
    shown: set of ranks whose label is visible; pop: (rank, 0..1) for the label being revealed."""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    fn = anton(84)
    by_rank = {it["rank"]: it for it in items}
    for n in range(1, n_ranks + 1):
        y = LIST_Y0 + (n - 1) * LIST_DY
        d.text((LIST_X, y), f"{n}.", font=fn, fill=rank_color(n), anchor="lm", stroke_width=6, stroke_fill=(0, 0, 0))
        if n not in shown or n not in by_rank:
            continue
        it = by_rank[n]
        k = 1.0
        if pop and pop[0] == n:
            t = pop[1]  # quick overshoot pop: 0 -> 1.15 -> 1
            k = 1.15 * min(1, t / 0.6) if t < 0.6 else 1.15 - 0.15 * (t - 0.6) / 0.4
        size = max(8, int(56 * k))
        fl = r.font(size, "Black")
        label = it["label"]
        x = LIST_X + 92
        d.text((x, y + 4), label, font=fl, fill=(255, 255, 255), anchor="lm",
               stroke_width=max(2, int(6 * k)), stroke_fill=(0, 0, 0))
        e = emoji_img(it.get("emoji", ""), int(60 * k))
        if e is not None:
            ex = int(x + fl.getlength(label) + 14)
            img.alpha_composite(e, (ex, int(y + 4 - e.height / 2)))
    return np.array(img)


def note_img(text):
    f = ImageFont.truetype(r.A("fonts", "Montserrat.ttf"), 52)
    img = Image.new("RGBA", (W, 110), (0, 0, 0, 0))
    ImageDraw.Draw(img).text((W / 2, 55), text, font=f, fill=(255, 255, 255), anchor="mm",
                             stroke_width=4, stroke_fill=(0, 0, 0))
    return np.array(img)


# ---------------------------------------------------------------- framing
class Framer:
    """Same group framing as render.py's track layout: keep everyone talking in frame, move smoothly."""

    def __init__(self, sw, sh, box=None):
        self.sw, self.sh, self.box = sw, sh, box
        self.minw = min(sw, sh * W / PANEL_H)
        self.gx = self.gw = self.tgt = None

    def __call__(self, src, k):
        sw, sh = self.sw, self.sh
        if self.box:
            b = self.box
            return r.fit_blur(src, [b[0] * sw, b[1] * sh, b[2] * sw, b[3] * sh], W, PANEL_H)
        if k % 10 == 0 or self.gw is None:
            g = r.group_box(src, sw, sh, self.minw)
            if g is not None:
                self.tgt = g
                if self.gw is None:
                    self.gx, self.gw = g
            elif self.gw is None:
                self.gx, self.gw = sw / 2, self.minw
        if self.tgt is not None:
            self.gx += (self.tgt[0] - self.gx) * 0.06
            self.gw += (self.tgt[1] - self.gw) * (0.12 if self.tgt[1] > self.gw else 0.03)
        x0 = min(max(0, self.gx - self.gw / 2), sw - self.gw)
        return r.fit_blur(src, [x0, 0, self.gw, sh], W, PANEL_H)


# ---------------------------------------------------------------- build
def P(p):
    return p if os.path.isabs(p) else os.path.join(ROOT, p)


def build(plan, outdir, preview=False, whisper_model="small.en"):
    cid = plan["id"]
    items = plan["items"]
    n_ranks = max(it["rank"] for it in items)
    speed = plan.get("speed", 1.0)

    # snap every cut into a pause so nobody is cut off mid-sentence
    for it in items:
        if it.get("words") and it.get("snap", True):
            words = json.load(open(P(it["words"])))
            env = r._quiet_level(P(it["video"]))
            it["start"], it["end"] = r.snap_to_pauses(it["start"], it["end"], words, env)
        print(f"[{cid}] #{it['rank']} {it['label']!r} {it['start']:.2f}-{it['end']:.2f}")

    # timeline
    t = 0.0
    for it in items:
        it["o0"] = t
        it["dur"] = (it["end"] - it["start"]) / speed
        t += it["dur"]
    total = t

    # audio: original audio of each moment, 40 ms fades at the joins so cuts don't click
    mix = np.zeros((int(total * SR) + SR, 2), np.float32)
    fade = int(0.04 * SR)
    for it in items:
        a = r.read_audio(P(it["video"]), it["start"], it["end"] - it["start"], speed)
        if len(a) > 2 * fade:
            ramp = np.linspace(0, 1, fade, dtype=np.float32)[:, None]
            a[:fade] *= ramp; a[-fade:] *= ramp[::-1]
        r.add(mix, a, it["o0"], 1.0)
    mix = mix[:int(total * SR)]
    mix_path = os.path.join(outdir, f".{cid}.f32")
    mix.astype(np.float32).tofile(mix_path)

    # optional word captions
    caps = []
    if plan.get("captions"):
        import soundfile as sf
        wav = os.path.join(outdir, f".{cid}.wav")
        m16 = cv2.resize(mix.mean(1, keepdims=True), (1, int(len(mix) * 16000 / SR))).ravel()
        sf.write(wav, m16, 16000)
        words = r.transcribe(wav, whisper_model)
        os.remove(wav)
        for g in r.group_words(words):
            caps.append((g[0]["s"], g[-1]["e"], g))

    title = title_img(plan["title"], plan.get("highlight", ["JOE", "BART", "BARTOLOZZI"]))
    notes = {it["rank"]: note_img(it["note"]) for it in items if it.get("note")}

    enc = subprocess.Popen(
        ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}",
         "-r", str(FPS), "-i", "-", "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", mix_path,
         "-af", "loudnorm=I=-14:TP=-1.0:LRA=11", "-c:v", "libx264",
         "-preset", "veryfast" if preview else "medium", "-crf", "28" if preview else "18",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest",
         "-movflags", "+faststart", os.path.join(outdir, f"{cid}.mp4")], stdin=subprocess.PIPE)

    base = np.zeros((H, W, 3), np.uint8)
    r.paste_rgba(base, title, W / 2, TITLE_H / 2)
    shown, layer_cache = set(), {}
    cover_frame = None
    th = plan.get("thumb", {})
    th_rank = th.get("rank", min(it["rank"] for it in items))
    fi = 0
    for it in items:
        video = P(it["video"])
        sw0, sh0 = r.probe(video)
        sc = min(1.0, 1920 / sw0)
        sw, sh = int(sw0 * sc) // 2 * 2, int(sh0 * sc) // 2 * 2
        framer = Framer(sw, sh, it.get("box"))
        shown.add(it["rank"])
        nframes = int(round(it["dur"] * FPS))
        for k, src in enumerate(r.read_frames(video, it["start"], it["end"] - it["start"], speed, sw, sh)):
            if k >= nframes:
                break
            frame = base.copy()
            frame[PANEL_Y:PANEL_Y + PANEL_H] = framer(src, k)
            tl = k / FPS
            pop = (it["rank"], tl / 0.35) if tl < 0.35 else None
            key = (frozenset(shown), None if pop is None else round(pop[1], 2))
            if key not in layer_cache:
                if len(layer_cache) > 64:
                    layer_cache.clear()
                layer_cache[key] = list_layer(items, n_ranks, shown, pop)
            r.paste_rgba(frame, layer_cache[key], W / 2, H / 2)
            if it["rank"] in notes:
                r.paste_rgba(frame, notes[it["rank"]], W / 2, PANEL_Y + PANEL_H - 150)
            if caps:
                ot = it["o0"] + tl
                for s, e, g in caps:
                    if s <= ot < e:
                        act = max(i for i, w in enumerate(g) if w["s"] <= ot) if any(w["s"] <= ot for w in g) else 0
                        ci = r.caption_img(g, act, plan.get("emphasis", []))
                        r.paste_rgba(frame, ci, W / 2, PANEL_Y + PANEL_H - 160)
                        break
            if it["rank"] == th_rank and cover_frame is None and tl >= th.get("t", it["dur"] * 0.4):
                cover_frame = frame.copy()
            enc.stdin.write(frame.tobytes())
            fi += 1
        # pad if the decoder came up short so audio and video stay in step
        while fi < int(round((it["o0"] + it["dur"]) * FPS)):
            enc.stdin.write(frame.tobytes()); fi += 1
    enc.stdin.close(); enc.wait()
    os.remove(mix_path)

    # cover: the #1 moment with the whole list filled in
    if cover_frame is None:
        cover_frame = frame
    cov = cover_frame.copy()
    cov[PANEL_Y:PANEL_Y + PANEL_H] = r.punch_up(cov[PANEL_Y:PANEL_Y + PANEL_H])
    r.paste_rgba(cov, list_layer(items, n_ranks, {it["rank"] for it in items}, None), W / 2, H / 2)
    cv2.imwrite(os.path.join(outdir, f"{cid}_thumb.jpg"), cov, [cv2.IMWRITE_JPEG_QUALITY, 92])

    with open(os.path.join(outdir, f"{cid}.txt"), "w") as f:
        f.write(plan.get("yt_title", plan["title"]) + "\n\n")
        for it in sorted(items, key=lambda i: i["rank"]):
            f.write(f"{it['rank']}. {it['label']} {it.get('emoji', '')}\n")
        f.write("\n#joebartolozzi #joebart #streamer #funny #shorts " + plan.get("tags", "") + "\n")
    print(f"[{cid}] done -> {os.path.join(outdir, cid + '.mp4')} ({total:.1f}s)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("plan")
    ap.add_argument("--out", default=os.path.join(ROOT, "out"))
    ap.add_argument("--preview", action="store_true")
    ap.add_argument("--whisper-model", default="small.en")
    a = ap.parse_args()
    plan = json.load(open(a.plan))
    os.makedirs(a.out, exist_ok=True)
    for p in plan.get("compilations", [plan]):
        build(p, a.out, a.preview, a.whisper_model)


if __name__ == "__main__":
    main()
