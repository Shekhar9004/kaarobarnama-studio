# Cloud daily tasks (scheduled Claude tasks, 06:00-09:45 IST)

These tasks run in the cloud while the desktop is off. They read and write only
the private inbox repo. They never upload, publish or schedule anything, and
they never approve anything: every output is a draft waiting at a gate.

## Rules every task follows

1. **Usage guard first.** Before any work, check readable limits (vidIQ
   balance, Claude plan percentage if available, YouTube quota ledger). If any
   is at or above 80%, write `inbox/<date>/STOPPED.json` with the readings and
   stop. If the Claude plan percentage is not readable, use the fixed caps below
   and record "not readable" in `inbox/<date>/usage.json`.
2. **No invented numbers.** Copy metrics exactly as the API returned them. A
   missing metric stays `null` with a reason in `unavailable`.
3. **Every fact has a source URL** that was actually opened. Facts without one
   are dropped, not softened.
4. **No scraping.** Only the YouTube Data API, vidIQ tools (when credits
   allow), and normal web pages for fact sources.

Fixed caps per day (used when a limit is not readable): 1 collection run,
1 snapshot run, 100 videos analysed, 10 topic briefs, 5 Reel scripts,
6 revision batches.

## 06:00 Collect

```
python -m studio.research.run collect --out inbox/<date>/research.json
```

Needs `YOUTUBE_API_KEY` in the task's environment. If vidIQ has credits, also
add Instagram Reels outliers (`vidiq_instagram_tiktok_outlier_search`, Hindi
and Indian-business audience) as `platform: "instagram"` rows, with views as
vidIQ returned them.

## 07:30 Second snapshot and analysis

```
python -m studio.research.run snapshot --research inbox/<date>/research.json
```

Then, for the top 100 by velocity, add `analysis` to each video:
`hook`, `first_3s`, `curiosity_gap`, `why_keep_watching`, `structure`,
`emotions`, `pacing`, `payoff`, `share_trigger`, `original_angle_possible`,
and `rubric` with 0-100 scores for `topic_demand`, `hook`, `curiosity`,
`storytelling`, `audience_relevance`, `originality`. Base the analysis on
title, description and transcript where available; say "transcript not
available" rather than guessing what the video says.

## 08:15 Ten topics

Write `inbox/<date>/topics.json`:

```json
{"topics": [{
  "topic": "Nirma vs Hindustan Lever detergent war",
  "category": "brands",
  "rank": 1,
  "format": "reel",
  "title_hi": "...",
  "angle": "...",
  "why_viral": "...",
  "reference_videos": ["https://..."],
  "facts": [{"text": "...", "source_url": "https://..."}],
  "audience_interest": "...",
  "hook": "...",
  "duration_seconds": 50,
  "competition": "...",
  "originality": 72,
  "confidence": "medium"
}]}
```

Ten different topics: at most 2 per category (business, history, technology,
infrastructure, brands, startups, unusual stories); none proposed in the last
60 days unless there is real news; Indian audience first.

## 08:45 Five Reel scripts

For the 5 highest-ranked topics, write `inbox/<date>/scripts/<project_slug>.json`
(`project_slug` = `<date>-<slugified topic>`):

```json
{"project_slug": "2026-12-08-nirma-vs-hindustan-lever-detergent-war",
 "text_hi": "full narration",
 "est_duration_seconds": 50,
 "claims": [{"sentence": "...", "source_url": "https://..."}],
 "scenes": [{"number": 1, "start_seconds": 0, "narration": "...", "tone": "...",
             "speed": "...", "pauses": "...", "pronunciation": "...",
             "visual": "...", "image_prompt": "...", "on_screen_text": "...",
             "music_mood": "...", "sfx": "..."}]}
```

Style: natural spoken Hindi, first second is the hook, no "hello friends",
numbers written the way they are spoken, English only where it is more natural,
30-60 seconds, one complete story with a payoff.

## 09:45 Commit

Commit `inbox/<date>/` to the inbox repo. The desktop pulls it at 10:30.

## 11:00-17:00 hourly: revisions

Read `requests/*.json` written by the desktop (script revision requests and
scripts for other approved topics), write new script versions to
`inbox/<date>/scripts/`, delete handled requests, commit.
