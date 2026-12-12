# Notes for Claude: how this user wants clips made

## Two modes
- **"make clips"** → single clips with `render.py` (hook → rise → payoff, captions, SFX, music, subscribe pop-up).
- **"make a compilation (clip)"** → ranking Short with `compile.py` ("Ranking the funniest Joe Bart moments":
  title on top, list 1..N fills in as a countdown, #1 last, label + emoji per moment, raw audio, hard cuts). See README
  and `references/joe_ranking_shorts.md`. Pick moments that work with NO context: one loud line or a visual (a yell,
  a jump scare, a fail), 5-12 s each, labels written like a meme caption ("Use Your Brain", "They're in the walls").
  Unlike the reference Shorts, the user wants SFX: pop on each label + one punchline hit per moment (vary them).
  Music in compilations: the user prefers faint music (default, ducked under speech).
  Order: do NOT go least→most funny. Mix it for retention: open with a weaker one, then the second best, etc.
  Don't put #1 last either: middle or second to last
  (e.g. play #3, #5, #4, #1, #2). Compilations get the subscribe pop-up too (default: 1.2 s into the 2nd moment). Gaming streams: set plan `"facecam"` so cam sits on top, game below.

## Standing preferences (apply to everything new; never redo already-delivered clips unless asked)
- #1 RULE: nobody should be able to scroll past. First second = the funniest visual/line (hook), hook text is a
  curiosity gap about Joe ("CHAT DIDN'T EVEN LET HIM FINISH"), no dead air (render.py jump-cuts quiet word gaps
  > 0.7 s; `"tight": false` on a segment with a silent visual gag), payoff early, end right on the laugh, and every
  clip must make the viewer actually laugh. No build-up riser SFX (off by default; `"riser": true` to bring back).
- No unnecessary transitions inside one continuous moment (one segment, not several, when it's the same shot).
- "From now on" means future clips only; don't re-render past ones.
- No progress bar.
- Joe's voice must be clearly louder than music and SFX (`BED_GAIN` in render.py scales all music/SFX, also used by compile.py).
- Intro `fahhh` is liked but can feel overdone: it's quiet now, no zoom; skip it (`"intro_sfx": false`) when the
  clip already opens on a scream/scare.
- Go easy on zooms: small punch-ins and light shake only.
- Jump scares: what scares him must be clearly visible (crop/brighten the gameplay, slow-mo `replay` segment,
  `"snap": false` so the scare frame isn't cut). If it's not actually on screen in the VOD, say so.
- No flash effect going into a slow-mo replay. Jump-scare clips: `"flash": "intro_replay"` (camera flash only after
  the intro/hook and after the slow-mo). `"flash": "first_last"` = flash only on the first and last transition. Intro should include a bit of build-up, not open straight on the scream.
- Vine boom: quiet, and it decays (steadily quieter until inaudible, `FADE_SFX`), never an abrupt cut, so you still
  hear what's said after it. No `fahhh` inside compilations.
- Keep the `wrong` buzzer quiet and at most one per clip.
- Every cut and the ending must land in a pause: nobody mid-sentence (snap_to_pauses does this; check the printed cuts).
- If several people are in focus/talking, keep them all in frame (track layout / group framing).
- Clips 12-20 s, start right on the action, payoff early. Visual-first moments beat story/talking moments
  (stats: puke-in-cup clip 60% stayed / 89% viewed; hamster story clip 37% stayed).
- Put Joe on the thumbnail when he's in the moment. Thumbnail text is about Joe in the third person ("SCARED JOE"/"HIM"),
  never "ME": the channel isn't Joe's. Joe Bartolozzi = blond, gold chain (on IRL streams often grey tee
  or shirtless). Jynxzi = short blond hair, white tux / striped shirt in the Vegas streams.
- Quality over quantity: offer any clip that has a real chance.
- User liked: quick roast/story with a sharp punchline (e.g. Jynxzi "I looked like a lab experiment").
  Didn't like: generic roulette wins, slot bonus, hot tub, lobster.

## Sources
- Twitch VODs download fine from the cloud (audio first → scan.py → 1080p sections). YouTube is bot-blocked from the
  cloud: ask the user to upload the file; don't try to work around it.
