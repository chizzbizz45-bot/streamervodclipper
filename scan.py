#!/usr/bin/env python3
"""Scan a VOD for clippable moments.

Usage:
  python scan.py <video file | YouTube URL> [--name NAME] [--captions file.json3] [--chat live_chat.json]

Writes work/<NAME>/:
  words.json        every word with start/end seconds (from captions or Whisper)
  energy.json       loudness per 0.25 s (if audio is available)
  candidates.md     ranked list of moments with their transcript, to pick clips from
  candidates.json   the same, machine readable

How moments are scored (the same signals commercial clippers use:
transcript + audio peaks + audience reaction):
  * loudness spikes above his normal speaking level  -> yelling, raging, laughing
  * caption tags [laughter] [screaming] [ __ ] (bleeped swear)
  * rage / hype / funny trigger words ("bro", "what", "no no no", "are you kidding")
  * fast speech bursts (excited delivery)
  * live chat spikes and "LMAO / 💀 / KEKW" messages (YouTube live VODs only)
  * a quiet stretch right before a loud one (set-up -> payoff shape)
"""
import argparse, json, os, re, subprocess, sys
import numpy as np

ROOT = os.path.dirname(os.path.abspath(__file__))

RAGE = r"\b(what|why|no+|stop|bro+|dude|are you (kidding|serious)|shut up|oh my god|omg|wtf|hell|damn|stupid|idiot|dumb|ridiculous|insane|crazy|literally|i swear|how|who|bruh)\b"
FUNNY = r"\b(haha+|lol|lmao|funny|hilarious|joke|weird|disgusting|gross|nasty|cursed|look at|wait|hold on|nah|bro what)\b"
HYPE = r"\b(let'?s go|yes+|oh+|let's|clutch|no way|holy)\b"
CHAT_FUNNY = re.compile(r"(lmao|lmfao|lol|kekw|lul|omegalul|😂|💀|🤣|xd|haha|dead|bro|crying|w+|l+\b)", re.I)


def sh(cmd):
    return subprocess.run(cmd, check=True, capture_output=True, text=True)


def download(url, workdir):
    """Download video + captions + live chat with yt-dlp."""
    out = os.path.join(workdir, "source.%(ext)s")
    cmd = ["yt-dlp", "--js-runtimes", "node", "-f", "bv*[height<=1080]+ba/b",
           "--merge-output-format", "mp4", "--write-auto-subs", "--write-subs",
           "--sub-langs", "en.*,live_chat", "--sub-format", "json3/json", "-o", out, url]
    print("downloading:", " ".join(cmd))
    subprocess.run(cmd, check=False)
    vid = next((os.path.join(workdir, f) for f in os.listdir(workdir)
                if f.startswith("source.") and f.endswith((".mp4", ".mkv", ".webm"))
                and ".part" not in f), None)
    caps = next((os.path.join(workdir, f) for f in sorted(os.listdir(workdir))
                 if f.endswith(".json3")), None)
    chat = next((os.path.join(workdir, f) for f in os.listdir(workdir)
                 if "live_chat" in f), None)
    return vid, caps, chat


def words_from_json3(path):
    d = json.load(open(path))
    words = []
    for e in d.get("events", []):
        t0 = e.get("tStartMs", 0)
        for s in e.get("segs", []) or []:
            txt = s.get("utf8", "").replace("\xa0", " ").strip()
            if not txt or txt == "\n":
                continue
            st = (t0 + s.get("tOffsetMs", 0)) / 1000
            words.append({"w": txt, "s": st})
    words.sort(key=lambda x: x["s"])
    for i, w in enumerate(words):
        nxt = words[i + 1]["s"] if i + 1 < len(words) else w["s"] + 0.5
        w["e"] = round(min(nxt, w["s"] + 1.2), 3)
        w["s"] = round(w["s"], 3)
    return words


def words_from_whisper(audio, model="small.en", chunk=600):
    """Transcribe in 10-minute chunks so multi-hour VODs don't run out of memory."""
    from faster_whisper import WhisperModel
    import soundfile as sf
    m = WhisperModel(model, device="cpu", compute_type="int8")
    if not isinstance(audio, str):
        chunks = [(0.0, audio)]
    else:
        info = sf.info(audio)
        sr, n = info.samplerate, info.frames
        chunks = ((i / sr, sf.read(audio, dtype="float32", start=i, stop=min(n, i + chunk * sr))[0])
                  for i in range(0, n, chunk * sr))
    words = []
    for off, a in chunks:
        segs, _ = m.transcribe(a, word_timestamps=True, vad_filter=True, beam_size=1)
        for seg in segs:
            for w in seg.words:
                words.append({"w": w.word.strip(), "s": round(off + w.start, 3), "e": round(off + w.end, 3)})
        print(f" transcribed {(off + len(a) / 16000) / 60:.0f} min, {len(words)} words", flush=True)
    return words


def extract_audio(video, wav):
    sh(["ffmpeg", "-y", "-v", "error", "-i", video, "-vn", "-ac", "1", "-ar", "16000", wav])


def energy_curve(wav, hop=0.25):
    import soundfile as sf
    y, sr = sf.read(wav, dtype="float32")
    n = int(sr * hop)
    frames = len(y) // n
    y = y[: frames * n].reshape(frames, n)
    rms = np.sqrt((y ** 2).mean(axis=1) + 1e-10)
    return (20 * np.log10(rms)).tolist()


def chat_rate(path, duration):
    """Messages per 5 s and 'funny' messages per 5 s from a yt-dlp live_chat json file."""
    bins = int(duration // 5) + 2
    rate, funny = np.zeros(bins), np.zeros(bins)
    for line in open(path, encoding="utf-8", errors="ignore"):
        try:
            j = json.loads(line)
            act = j["replayChatItemAction"]
            t = int(act.get("videoOffsetTimeMsec", 0)) / 1000
            item = act["actions"][0]["addChatItemAction"]["item"]
            r = item.get("liveChatTextMessageRenderer")
            if not r:
                continue
            txt = "".join(x.get("text", x.get("emoji", {}).get("emojiId", ""))
                          for x in r["message"]["runs"])
        except Exception:
            continue
        b = int(t // 5)
        if 0 <= b < bins:
            rate[b] += 1
            if CHAT_FUNNY.search(txt):
                funny[b] += 1
    return rate, funny


def zscore_local(x, win):
    """z-score against a rolling median/MAD so quiet and loud sections are judged fairly."""
    x = np.asarray(x, dtype=float)
    out = np.zeros_like(x)
    for i in range(0, len(x), max(1, win // 8)):
        lo, hi = max(0, i - win), min(len(x), i + win)
        seg = x[lo:hi]
        med = np.median(seg)
        mad = np.median(np.abs(seg - med)) * 1.4826 + 1e-6
        j = min(len(x), i + max(1, win // 8))
        out[i:j] = (x[i:j] - med) / mad
    return out


def score_windows(words, energy, chat, duration, win=20.0, step=2.0):
    hop = 0.25
    ez = zscore_local(energy, int(300 / hop)) if energy else None
    cands = []
    t = 0.0
    while t + win <= duration + step:
        a, b = t, t + win
        ws = [w for w in words if a <= w["s"] < b]
        text = " ".join(w["w"] for w in ws)
        low = text.lower()
        sc, why = 0.0, []
        tags = {k: low.count(k) for k in ("[laughter]", "[screaming]", "[ __ ]", "[ _ ]", "[gasps")}
        if tags["[laughter]"]:
            sc += 3 * tags["[laughter]"]; why.append(f"laughter x{tags['[laughter]']}")
        if tags["[screaming]"]:
            sc += 3 * tags["[screaming]"]; why.append(f"screaming x{tags['[screaming]']}")
        sw = tags["[ __ ]"] + tags["[ _ ]"] + len(re.findall(r"\b(fuck\w*|shit\w*|bitch\w*)\b", low))
        if sw:
            sc += 1.5 * sw; why.append(f"swears x{sw}")
        r = len(re.findall(RAGE, low)); f = len(re.findall(FUNNY, low)); h = len(re.findall(HYPE, low))
        if r: sc += 0.4 * r; why.append(f"rage words x{r}")
        if f: sc += 0.6 * f; why.append(f"funny words x{f}")
        if h: sc += 0.3 * h
        if re.search(r"\b(no+,? no+|what\?* what|bro,? bro)\b", low):
            sc += 1.5; why.append("repetition (no no / what what)")
        rate = len(ws) / win
        if rate > 3.6:
            sc += (rate - 3.6) * 2; why.append(f"fast talk {rate:.1f} w/s")
        if ez is not None:
            i0, i1 = int(a / hop), int(b / hop)
            seg = ez[i0:i1]
            if len(seg):
                peak = float(np.max(seg))
                loud_frac = float((seg > 2.5).mean())
                if peak > 3:
                    sc += min(peak, 8) * 0.6; why.append(f"loud spike z={peak:.1f}")
                sc += loud_frac * 4
                half = len(seg) // 2
                if half > 4 and np.mean(seg[half:]) - np.mean(seg[:half]) > 1.2:
                    sc += 1.5; why.append("quiet->loud build")
        if chat is not None:
            rate_c, funny_c = chat
            b0, b1 = int(a // 5), int(b // 5) + 1
            base = np.median(rate_c) + 1
            cr = rate_c[b0:b1 + 2].max() / base  # chat reacts a few seconds late
            fc = funny_c[b0:b1 + 2].sum()
            if cr > 2:
                sc += min(cr, 6); why.append(f"chat spike x{cr:.1f}")
            if fc > 3:
                sc += min(fc / 3, 5); why.append(f"funny chat msgs {int(fc)}")
        cands.append({"start": round(a, 2), "end": round(b, 2), "score": round(sc, 2),
                      "why": why, "text": text})
        t += step
    # non-max suppression: keep best window per 30 s region
    cands.sort(key=lambda c: -c["score"])
    kept = []
    for c in cands:
        if all(abs(c["start"] - k["start"]) >= 30 for k in kept):
            kept.append(c)
    return kept


def fmt(t):
    t = int(t)
    return f"{t//3600}:{t%3600//60:02d}:{t%60:02d}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("source", help="video file, YouTube URL, or a .json3 captions file")
    ap.add_argument("--name")
    ap.add_argument("--captions", help="YouTube .json3 captions (faster than Whisper)")
    ap.add_argument("--chat", help="yt-dlp live_chat.json")
    ap.add_argument("--whisper-model", default="small.en")
    ap.add_argument("--top", type=int, default=40)
    a = ap.parse_args()

    name = a.name or re.sub(r"\W+", "_", os.path.splitext(os.path.basename(a.source))[0])[:40]
    wd = os.path.join(ROOT, "work", name)
    os.makedirs(wd, exist_ok=True)
    video, caps, chat = None, a.captions, a.chat
    if a.source.startswith("http"):
        video, c2, ch2 = download(a.source, wd)
        caps, chat = caps or c2, chat or ch2
    elif a.source.endswith(".json3"):
        caps = a.source
    else:
        video = os.path.abspath(a.source)

    energy, duration = None, 0
    if video:
        wav = os.path.join(wd, "audio16k.wav")
        if not os.path.exists(wav):
            print("extracting audio..."); extract_audio(video, wav)
        energy = energy_curve(wav)
        duration = len(energy) * 0.25
        json.dump(energy, open(os.path.join(wd, "energy.json"), "w"))

    if caps:
        print("using captions:", caps); words = words_from_json3(caps)
    elif video:
        print("transcribing with Whisper (CPU, this takes a while for long VODs)...")
        words = words_from_whisper(os.path.join(wd, "audio16k.wav"), a.whisper_model)
    else:
        sys.exit("need a video or captions")
    duration = max(duration, words[-1]["e"] if words else 0)
    json.dump(words, open(os.path.join(wd, "words.json"), "w"))

    chatd = chat_rate(chat, duration) if chat and os.path.exists(chat) else None
    cands = score_windows(words, energy, chatd, duration)[: a.top]
    json.dump({"video": video, "duration": duration, "candidates": cands},
              open(os.path.join(wd, "candidates.json"), "w"), indent=1)
    with open(os.path.join(wd, "candidates.md"), "w") as f:
        f.write(f"# Candidates for {name}\nvideo: {video}\nduration: {fmt(duration)}\n"
                f"signals: captions={'yes' if caps else 'whisper'} audio={'yes' if energy else 'no'} "
                f"chat={'yes' if chatd is not None else 'no'}\n\n")
        for i, c in enumerate(cands, 1):
            f.write(f"## {i}. {fmt(c['start'])}-{fmt(c['end'])}  score {c['score']}  "
                    f"({c['start']}s)\n_{', '.join(c['why'])}_\n\n> {c['text']}\n\n")
    print(f"wrote {wd}/candidates.md ({len(cands)} moments)")


if __name__ == "__main__":
    main()
