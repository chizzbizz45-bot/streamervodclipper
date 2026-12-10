# Joe Bartolozzi Clipper

Turns a VOD into vertical (1080x1920) short clips that are edited heavily for retention.

## Workflow (with Claude)

1. **You** send a YouTube link or upload the video file.
2. **Scan**: `python scan.py <link-or-file> --name vod1`
   writes `work/vod1/candidates.md`, the top ~40 moments ranked by:
   - loudness spikes above his normal level (yelling, raging, laughing)
   - caption tags `[laughter]`, `[screaming]` and bleeped swears `[ __ ]`
   - rage, funny and hype trigger words, plus repetition ("no no no", "what what")
   - fast talking bursts, and a quiet → loud build (set-up → payoff)
   - live chat spikes and "LMAO / 💀 / KEKW" (YouTube live VODs)
3. **Claude picks the clips.** I read the candidates and the transcript and look at frames. Then I write
   `plans/vod1.json` with a hook, rise and payoff for each clip, the title, the sound effect cues, emphasized words, the layout and the music mood.
4. **Render**: `python render.py plans/vod1.json` writes `out/<clip>.mp4` and `out/<clip>.txt`. The text file holds the
   title, hashtags and the music credit you must paste into the description.

Use `--preview` for a fast low-quality test render. Use `--only <id>` to re-render one clip.

## What every clip gets automatically
| Moment | Sound | Visual |
|---|---|---|
| 0:00 (hook) | `fahhh` (quiet; `"intro_sfx": false` to skip) | – |
| every cut | `camera flash` | white flash |
| ~2.8 s before payoff | `metallic riser` (music dips) | – |
| payoff | `bass impact` | small zoom punch, light shake |
| cues Claude places | `vineboom` / `right` / `wrong` | subtle zoom or shake |

Per-segment options: `"speed"` (e.g. 0.3 for a slow-mo `"role": "replay"`), `"fit"`, `"crop"` ([x,y,w,h] fractions of the game), `"brighten"`, `"snap": false`.
| during the rise (after the hook, before the riser) | `pop` | red **SUBSCRIBE / for more Joe** pops up at the bottom for 2.4 s |

- Played 1.12x by default; pitch stays natural.
- Word-by-word captions: the active word is yellow and emphasized words are red and bigger. Captions pop in.
- Title box during the hook and a slow push-in on every shot. No progress bar: viewers shouldn't know when it ends.
- Every cut, including the last one, lands in a real pause (a quiet gap between sentences), so nobody is cut off mid-sentence.
- `"caption_override": [[out_start, out_end, "TEXT"]]` fixes a line Whisper misheard.
- Royalty-free music (Kevin MacLeod, CC-BY) picked by mood (`funny`, `rage`, `sneaky`, `awkward`),
  ducked under his voice, and loudness-normalized to -14 LUFS.

## Compilations: "Ranking the funniest Joe Bart moments"
Ask for a **compilation** and you get this format; ask for **clips** and you get the single-clip style above.
`python compile.py plans/<name>.json` writes `out/<id>.mp4`, `out/<id>_thumb.jpg` and `out/<id>.txt`.

The format, studied from 4 viral Joe Bart ranking Shorts (breakdown in `references/joe_ranking_shorts.md`):
- black 9:16 canvas; bold Montserrat title low in the top band (`"title"`), the name in blue (`"highlight"`,
  `"highlight_color"`: blue / yellow / red / `#RRGGBB`; `"title_font": "anton"` for the old look)
- each moment fills a ~4:5 panel (y 300-1650), framed on everyone who's talking; black band underneath
- a list 1..N on the left over the video starts empty; it usually counts down, #N first and #1 (the best) last
  (play order = the order of `items`; mix it for retention and keep #1 in the middle or second to last, e.g. #3, #5, #4, #1, #2)
- subscribe pop-up on by default (`"subscribe": false` or `{"out": sec}`)
- `"facecam": [x,y,w,h]` (source px): gaming layout with the cam on top and the game below
- when a moment starts, its label pops into its slot (a short phrase + emoji) and stays there
- `"teaser": 2.0` opens on ~2 s of the #1 moment with the whole list showing, then starts the countdown
  (the teaser's end snaps into a pause as well)
- `"layout": "below"` puts the list in the black area under a shorter video instead of over it
- raw moments with hard cuts and original audio plus faint ducked music, no zooms (captions optional, off by default)
- SFX: a pop as each label lands (`"reveal_sfx"`, `"reveal_vol"`; `"top_sfx": "bass"` for the #1 reveal) and a hit
  on each punchline: per item `"sfx": [[source_sec, "vineboom"], [source_sec, "fahhh", 0.45]]`
- every cut snaps to a pause; the cover is the #1 moment with the whole list filled in

```json
{"id": "rank_vegas2", "title": "Ranking the funniest Joe Bart moments", "highlight": ["JOE", "BART"],
 "teaser": 2.0,
 "items": [
   {"rank": 5, "video": "work/vegas2/v/komodo_1080.mp4", "words": "work/vegas2/v/komodo_1080.words.json",
    "start": 24.4, "end": 35.6, "label": "komodo dragon", "emoji": "🦎"},
   ...
   {"rank": 1, "video": "...", "start": 7.2, "end": 13.9, "label": "lab experiment", "emoji": "😭"}]}
```
Optional per item: `"box": [x,y,w,h]` (fixed crop), `"note": "Joe gets pranked"` (small italic line). Plan: `"captions": true`,
`"speed"`, `"thumb": {"rank": 1, "t": 3.0}`. Aim for 5 moments of 5-12 s each (30-55 s total). See `plans/rank_test3.json`.
Faint music is on by default (`"music": "funny"`, `"music_vol"` 0.08), ducked ~75% under speech; the credit goes in
`out/<id>.txt` (put it in the description). `"music": "none"` turns it off.

## Thumbnails
Every clip also gets `out/<clip>_thumb.jpg` (1080x1920). It's picked automatically: frames every 0.2 s are scored by
face size, sharpness and how loud he is at that moment (yelling or laughing = the most expressive face), with a boost
around the payoff. The frame gets punchier colour and contrast, a vignette, a zoom on the face and huge yellow
text (`thumb_text` in the plan, else `hook_text`). Text stays in the centre so TikTok's 3:4 grid crop doesn't cut it.
Override with `"thumb": {"t": <source sec>, "text": "..."}`, or `"thumb": false`.
Subscribe pop-up: `"subscribe": false` to turn it off, or `{"t": <source sec>, "text": "...", "sub": "..."}`.

## Layouts
- `split`: his webcam on top and the gameplay or the video he's reacting to below. The webcam overlay is found automatically
  (face detection plus the overlay's straight borders) and kept out of the bottom panel.
- `facecam`: only his camera, filling the screen.
- `full`: the whole frame with blurred bars.
- `track`: for IRL streams. Frames every visible face (zooms out for groups, never tighter than 3:4), smoothed like a camera
  operator. A segment can set `"view": "fit"` (show the whole frame, e.g. a roulette wheel) or `"focus_x": 0-1`.
Set `"facecam": [x,y,w,h]` in the plan to override the detection.

## Credits
- Cut-point snapping adapted from [OpenShorts](https://github.com/mutonby/openshorts) (MIT).

## Setup
```
pip install -r requirements.txt     # also needs ffmpeg and node (for yt-dlp)
```
Assets live in `assets/`: `sfx/`, `music/<mood>/`, `fonts/`, `models/yunet.onnx`.

## Twitch VODs (easiest)
Twitch links work straight from the cloud, so there's nothing to download yourself. Claude grabs the audio only (about 800 MB for 9 hours),
scans it, then downloads just the video sections it needs:
```
yt-dlp -f Audio_Only -o work/vod/audio.mp4 <twitch link>
python scan.py work/vod/audio.mp4 --name vod --whisper-model base.en
yt-dlp -f 1080p60 --download-sections "*2:43:40-2:45:10" -o work/vod/v/clip.mp4 <twitch link>
```
Per-clip `"video"`, `"words"` and caption `"fix"` (e.g. `{"Bartlett": "Bart"}`) go in the plan. See `plans/vegas.json`.

## Getting a VOD
YouTube blocks downloads from cloud servers, so the VOD is downloaded on your own computer.

**Windows: double-click `get_vod.bat`.** It installs yt-dlp and ffmpeg the first time (then asks you to run it again),
asks for the YouTube link and an optional start/end time, deletes the previous `joe_vod.mp4`, downloads a 480p
copy (small enough to upload, no shrinking needed) and opens the folder with the file selected.

Manual equivalent:
```
yt-dlp -f "bv*[height<=480]+ba/b[height<=480]" --merge-output-format mp4 -o "joe_vod.mp4" "<youtube link>"
```

## Asset credits
- Music: Kevin MacLeod (incompetech.com), CC BY 4.0. Each clip's `.txt` includes the credit line for the description.
- Fonts: Montserrat, Anton, Bangers (Google Fonts, SIL Open Font License).
- Face detection: YuNet from opencv_zoo.
- Sound effects: free meme sounds from myinstants.com.
