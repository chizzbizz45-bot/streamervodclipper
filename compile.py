"""Ranking compilation Shorts ("Ranking the funniest Joe Bart moments").

Use this when asked for a COMPILATION. For single clips use render.py as before.

The format (studied from 4 viral Joe Bart ranking Shorts, see references/joe_ranking_shorts.md):
  * black 9:16 canvas; bold two-line title in the top band (y ~230-330), streamer's name in colour (blue by default)
  * the clip fills a ~4:5 panel (y 300-1650), framed tight on whoever is talking (everyone in frame)
  * black band under the panel (watermark space)
  * a ranking list 1..N sits on the left over the video; it starts empty
  * clips usually play as a countdown, #N first and #1 last (play order = list order, so any order works)
  * as each clip starts its label pops into its slot (short phrase + emoji) and stays
  * optional teaser: open on ~2 s of the #1 moment with the whole list filled, then start the countdown
  * raw moments, hard cuts, original audio + faint ducked music, no zooms, no captions by default
  * SFX (the user wants them): a pop as each label lands, plus a hit on each punchline (item "sfx")
  * every cut lands in a pause (render.snap_to_pauses), so nobody is cut off mid-sentence

Usage:  python compile.py plans/my_ranking.json [--preview]

Plan:
{
  "id": "rank_vegas2",
  "title": "Ranking the funniest Joe Bart moments",
  "highlight": ["JOE", "BART"],            # title words drawn in colour
  "highlight_color": "blue",               # blue (default) | yellow | red | "#RRGGBB"
  "title_font": "montserrat",              # montserrat (default, like the references) | anton
  "facecam": [x, y, w, h],                 # gaming streams: source-pixel box of the streamer's cam -> cam on top,
                                           # gameplay below (item "box" picks the gameplay part). Without it,
                                           # IRL group framing is used (it would lock onto the cam overlay)
  "layout": "overlay",                     # overlay (list over the video, default) | below (list in a panel under it)
  "teaser": 2.0,                           # optional: open on this many seconds of the #1 moment, list full
  "items": [                               # play order = list order; give #N first, #1 last
    {"rank": 5, "video": "work/x/v/a_1080.mp4", "words": "work/x/v/a_1080.words.json",
     "start": 12.0, "end": 19.5, "label": "lab experiment", "emoji": "😭",
     "box": [0.1, 0, 0.8, 1],              # optional: fixed fractional crop instead of face tracking
     "note": "Joe gets pranked"},          # optional small italic line under the list
    ...
  ],
  "reveal_sfx": "pop",                     # sound as each label pops in (null = none); "reveal_vol": 0.45
  "top_sfx": "bass",                       # optional: different sound for the #1 reveal
  # per item: "sfx": [[source_sec, "vineboom"], [source_sec, "fahhh", 0.4]]  -> punchline hits
  "music": "funny",                        # default: faint music (user preference); a folder in assets/music, a file, or "none"
  "music_vol": 0.08,                       # faint; ducked ~75% under speech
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
TITLE_H = 300            # black title band (title sits low in it, like the references)
PANEL_Y, PANEL_H = TITLE_H, 1350   # ~4:5 video panel, black band below it
LAYOUTS = {
    # list over the left of the video
    "overlay": dict(panel_h=1350, list_x=30, list_y0=PANEL_Y + 60, list_dy=96, num=62, label=42),
    # shorter video, list in the black area under it
    "below": dict(panel_h=1000, list_x=60, list_y0=PANEL_Y + 1000 + 70, list_dy=92, num=62, label=46),
}
GOLD, SILVER, BRONZE = (255, 200, 40), (220, 225, 235), (230, 150, 80)
COLORS = {"blue": (45, 156, 255), "yellow": (255, 225, 0), "red": (255, 45, 45)}
EMOJI_FONT = "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf"


# ---------------------------------------------------------------- text
def anton(size):
    return ImageFont.truetype(r.A("fonts", "Anton.ttf"), size)


def hex_color(c):
    if isinstance(c, (list, tuple)):
        return tuple(c)
    if c in COLORS:
        return COLORS[c]
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def title_img(text, highlight, color="blue", face="montserrat"):
    """One or two centred lines, white bold sans with the highlight words in colour."""
    hilite = hex_color(color)
    mk = (lambda sz: r.font(sz, "ExtraBold")) if face == "montserrat" else anton
    words = text.upper().split()
    hl = {h.upper() for h in highlight}
    # keep runs of highlight words ("JOE BART") together as one token
    toks = []
    for w in words:
        if toks and w.strip("!?.,'\"") in hl and toks[-1].split()[-1].strip("!?.,'\"") in hl:
            toks[-1] += " " + w
        else:
            toks.append(w)
    for size in range(84, 44, -4):
        f = mk(size)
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
    y0 = TITLE_H - 60 - lh * (len(lines) - 1)
    for i, ln in enumerate(lines):
        total = f.getlength(" ".join(ln))
        x = (W - total) / 2
        for w in ln:
            col = hilite if w.strip("!?.,'\"").upper() in hl else (255, 255, 255)
            d.text((x, y0 + i * lh), w, font=f, fill=col, anchor="lm", stroke_width=3, stroke_fill=(0, 0, 0))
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


def list_layer(items, n_ranks, shown, pop, lay=LAYOUTS["overlay"]):
    """RGBA overlay with numbers 1..N and the labels revealed so far.
    shown: set of ranks whose label is visible; pop: (rank, 0..1) for the label being revealed."""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    fn = r.font(lay["num"], "Black")
    by_rank = {it["rank"]: it for it in items}
    LIST_X, LIST_Y0, LIST_DY = lay["list_x"], lay["list_y0"], lay["list_dy"]
    for n in range(1, n_ranks + 1):
        y = LIST_Y0 + (n - 1) * LIST_DY
        d.text((LIST_X, y), f"{n}.", font=fn, fill=rank_color(n), anchor="lm", stroke_width=5, stroke_fill=(0, 0, 0))
        if n not in shown or n not in by_rank:
            continue
        it = by_rank[n]
        k = 1.0
        if pop and pop[0] == n:
            t = pop[1]  # quick overshoot pop: 0 -> 1.15 -> 1
            k = 1.15 * min(1, t / 0.6) if t < 0.6 else 1.15 - 0.15 * (t - 0.6) / 0.4
        size = max(8, int(lay["label"] * k))
        fl = r.font(size, "ExtraBold")
        label = it["label"]
        x = LIST_X + int(lay["num"] * 1.15)
        d.text((x, y + 3), label, font=fl, fill=(255, 255, 255), anchor="lm",
               stroke_width=max(2, int(5 * k)), stroke_fill=(0, 0, 0))
        e = emoji_img(it.get("emoji", ""), int(lay["label"] * 1.1 * k))
        if e is not None:
            ex = int(x + fl.getlength(label) + 12)
            img.alpha_composite(e, (ex, int(y + 3 - e.height / 2)))
    return np.array(img)


def note_img(text):
    """Small italic serif subtitle (e.g. "Joe gets pranked"), like the references."""
    try:
        f = ImageFont.truetype(r.A("fonts", "SerifItalic.ttf"), 50)
    except OSError:
        f = r.font(48, "Bold")
    img = Image.new("RGBA", (W, 110), (0, 0, 0, 0))
    ImageDraw.Draw(img).text((W / 2, 55), text, font=f, fill=(255, 255, 255), anchor="mm",
                             stroke_width=3, stroke_fill=(0, 0, 0))
    return np.array(img)


# ---------------------------------------------------------------- framing
class Framer:
    """Same group framing as render.py's track layout: keep everyone talking in frame, move smoothly."""

    def __init__(self, sw, sh, box=None, ph=PANEL_H, facecam=None, fc_h=500):
        self.sw, self.sh, self.box, self.ph = sw, sh, box, ph
        self.fc, self.fc_h = facecam, fc_h
        self.minw = min(sw, sh * W / ph)
        self.gx = self.gw = self.tgt = None

    def __call__(self, src, k):
        sw, sh = self.sw, self.sh
        if self.fc:  # gaming stream: streamer's cam on top, gameplay (or the item's box of it) below
            top = r.cover(src, self.fc, W, self.fc_h)
            b = self.box or [0, 0, min(1.0, self.fc[0] / sw), 1]  # default: the game left of the cam overlay
            gb = [b[0] * sw, b[1] * sh, b[2] * sw, b[3] * sh]
            bot = r.cover(src, gb, W, self.ph - self.fc_h)
            out = np.vstack([top, bot])
            out[self.fc_h - 3:self.fc_h + 3] = 0
            return out
        if self.box:
            b = self.box
            return r.fit_blur(src, [b[0] * sw, b[1] * sh, b[2] * sw, b[3] * sh], W, self.ph)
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
        return r.fit_blur(src, [x0, 0, self.gw, sh], W, self.ph)


# ---------------------------------------------------------------- build
def P(p):
    return p if os.path.isabs(p) else os.path.join(ROOT, p)


def build(plan, outdir, preview=False, whisper_model="small.en"):
    cid = plan["id"]
    items = [dict(it) for it in plan["items"]]
    n_ranks = max(it["rank"] for it in items)
    lay = LAYOUTS[plan.get("layout", "overlay")]
    ph = lay["panel_h"]
    speed = plan.get("speed", 1.0)

    # snap every cut into a pause so nobody is cut off mid-sentence
    for it in items:
        if it.get("words") and it.get("snap", True):
            words = json.load(open(P(it["words"])))
            env = r._quiet_level(P(it["video"]))
            it["start"], it["end"] = r.snap_to_pauses(it["start"], it["end"], words, env)
        print(f"[{cid}] #{it['rank']} {it['label']!r} {it['start']:.2f}-{it['end']:.2f}")

    # teaser: open on the first seconds of the #1 moment with the whole list showing.
    # Its end is snapped into a pause too, so the teaser never cuts a word in half.
    if plan.get("teaser"):
        top = min(items, key=lambda i: i["rank"])
        tz = dict(top, teaser=True)
        te = top["start"] + plan["teaser"]
        if top.get("words"):
            words = json.load(open(P(top["words"])))
            _, te = r.snap_to_pauses(top["start"], te, words, r._quiet_level(P(top["video"])), back=1.0, fwd=1.5)
        tz["end"] = te
        items.insert(0, tz)
        print(f"[{cid}] teaser {tz['start']:.2f}-{tz['end']:.2f}")
    real = [it for it in items if not it.get("teaser")]
    all_ranks = {it["rank"] for it in real}
    # timeline
    t = 0.0
    for it in items:
        it["o0"] = t
        it["dur"] = (it["end"] - it["start"]) / speed
        t += it["dur"]
    total = t

    # audio: original audio of each moment, 40 ms fades at the joins so cuts don't click
    mix = np.zeros((int(total * SR) + SR, 2), np.float32)   # voice (original audio)
    fx = np.zeros_like(mix)                                  # sound effects
    fade = int(0.04 * SR)
    for it in items:
        a = r.read_audio(P(it["video"]), it["start"], it["end"] - it["start"], speed)
        if len(a) > 2 * fade:
            ramp = np.linspace(0, 1, fade, dtype=np.float32)[:, None]
            a[:fade] *= ramp; a[-fade:] *= ramp[::-1]
        r.add(mix, a, it["o0"], 1.0)
        if it.get("teaser"):
            continue
        # a pop as each label lands in the list (#1 gets a heavier hit), then the item's punchline SFX
        rs = plan.get("reveal_sfx", "pop")
        if rs:
            name = plan.get("top_sfx", rs) if it["rank"] == min(all_ranks) else rs
            r.add(fx, r.sfx(name), it["o0"], plan.get("reveal_vol", 0.45))
        for e in it.get("sfx", []):
            t, name = e[0], e[1]
            if it["start"] <= t < it["end"]:
                vol = e[2] if len(e) > 2 else r.SFX_GAIN.get(name, 0.6)
                r.add(fx, r.sfx(name), it["o0"] + (t - it["start"]) / speed, vol)
    # subscribe pop-up (plan "subscribe": false to turn off, or {"out": sec, "text", "sub"}); default: 1.2 s into
    # the 2nd moment, so it lands once people are hooked but well before the end
    sub_cfg = plan.get("subscribe", True)
    sub_t = sub_img = None
    if sub_cfg:
        sub_cfg = sub_cfg if isinstance(sub_cfg, dict) else {}
        real_items = [it for it in items if not it.get("teaser")]
        sub_t = sub_cfg.get("out", real_items[min(1, len(real_items) - 1)]["o0"] + 1.2)
        sub_t = min(max(0.0, sub_t), max(0.0, total - r.SUB_DUR))
        sub_img = r.subscribe_img(sub_cfg.get("text", "SUBSCRIBE"), sub_cfg.get("sub", "for more Joe"))
        r.add(fx, r.sfx("pop"), sub_t, r.SFX_GAIN["pop"])
    n = int(total * SR)
    voice, fx = mix[:n], fx[:n]
    voice *= 0.7 / max(np.abs(voice).max(), 1e-4)   # same level SFX gains were tuned for in render.py
    mix = voice + fx * r.BED_GAIN   # keep Joe clearly above SFX and music
    # optional faint music, ducked hard whenever someone talks
    music, music_name = r.pick_music(plan.get("music", "funny"), cid, total)
    if music is not None:
        env = r.envelope(voice)
        thr = np.percentile(env, 70) + 1e-4
        g = plan.get("music_vol", 0.08) * r.BED_GAIN * (1 - 0.75 * np.clip(env / thr, 0, 1))
        fi = int(0.3 * SR); g[:fi] *= np.linspace(0, 1, fi)
        fo = int(0.8 * SR); g[-fo:] *= np.linspace(1, 0, fo)
        mix += music[:n] * g[:, None]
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

    title = title_img(plan["title"], plan.get("highlight", ["JOE", "BART", "BARTOLOZZI"]),
                      plan.get("highlight_color", "blue"), plan.get("title_font", "montserrat"))
    notes = {it["rank"]: note_img(it["note"]) for it in real if it.get("note")}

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
    th_rank = th.get("rank", min(all_ranks))
    fi = 0
    for it in items:
        video = P(it["video"])
        sw0, sh0 = r.probe(video)
        sc = min(1.0, 1920 / sw0)
        sw, sh = int(sw0 * sc) // 2 * 2, int(sh0 * sc) // 2 * 2
        fc = it.get("facecam", plan.get("facecam"))
        framer = Framer(sw, sh, it.get("box"), ph, [v * sc for v in fc] if fc else None)
        teaser = it.get("teaser")
        if not teaser:
            shown.add(it["rank"])
        nframes = int(round(it["dur"] * FPS))
        for k, src in enumerate(r.read_frames(video, it["start"], it["end"] - it["start"], speed, sw, sh)):
            if k >= nframes:
                break
            frame = base.copy()
            frame[PANEL_Y:PANEL_Y + ph] = framer(src, k)
            tl = k / FPS
            vis = all_ranks if teaser else shown
            pop = (it["rank"], tl / 0.35) if tl < 0.35 and not teaser else None
            key = (frozenset(vis), None if pop is None else round(pop[1], 2))
            if key not in layer_cache:
                if len(layer_cache) > 64:
                    layer_cache.clear()
                layer_cache[key] = list_layer(real, n_ranks, vis, pop, lay)
            r.paste_rgba(frame, layer_cache[key], W / 2, H / 2)
            if it["rank"] in notes and not teaser:
                r.paste_rgba(frame, notes[it["rank"]], W / 2, PANEL_Y + ph - 130)
            if caps:
                ot = it["o0"] + tl
                for s, e, g in caps:
                    if s <= ot < e:
                        act = max(i for i, w in enumerate(g) if w["s"] <= ot) if any(w["s"] <= ot for w in g) else 0
                        ci = r.caption_img(g, act, plan.get("emphasis", []))
                        r.paste_rgba(frame, ci, W / 2, PANEL_Y + ph - 160)
                        break
            if it["rank"] == th_rank and not teaser and cover_frame is None and tl >= th.get("t", it["dur"] * 0.4):
                cover_frame = frame.copy()
            if sub_t is not None:
                r.paste_subscribe(frame, sub_img, it["o0"] + tl - sub_t)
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
    cov[PANEL_Y:PANEL_Y + ph] = r.punch_up(cov[PANEL_Y:PANEL_Y + ph])
    r.paste_rgba(cov, list_layer(real, n_ranks, all_ranks, None, lay), W / 2, H / 2)
    cv2.imwrite(os.path.join(outdir, f"{cid}_thumb.jpg"), cov, [cv2.IMWRITE_JPEG_QUALITY, 92])

    with open(os.path.join(outdir, f"{cid}.txt"), "w") as f:
        f.write(plan.get("yt_title", plan["title"]) + "\n\n")
        for it in sorted(real, key=lambda i: i["rank"]):
            f.write(f"{it['rank']}. {it['label']} {it.get('emoji', '')}\n")
        f.write("\n#joebartolozzi #joebart #streamer #funny #shorts " + plan.get("tags", "") + "\n")
        if music_name:
            f.write(f'\nMusic: "{music_name}" Kevin MacLeod (incompetech.com)\n'
                    "Licensed under Creative Commons: By Attribution 4.0 License\n"
                    "http://creativecommons.org/licenses/by/4.0/\n")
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
