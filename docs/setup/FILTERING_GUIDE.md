# How filtering works (pureplay-v3)

## Use it

1. Sign in with a verified email address (or Google), pick the profile whose policy should apply, and open **Upload**.
2. Choose an MP4, WebM, AVI or MKV file of up to **1 GB and 60 minutes**, and a mode:
   - **Blur and bleep** (default): the video keeps its length. Pictures with nudity or kissing are blurred, toxic
     speech is muted and replaced with a 1 kHz tone.
   - **Skip scenes**: those moments are removed from picture and sound, so the video becomes shorter.
3. The browser uploads the file in 8 MB parts, each checked with SHA-256. If the connection drops, pick the same file,
   profile and mode again and the upload resumes from the last finished part (unfinished uploads expire after 24 hours).
4. Processing continues on the server. The dashboard shows *Processing*, then *Pending* (needs your review) or *Failed*.
   A notice appears in the app when the status changes, and an email is sent if SMTP is configured.
5. Open the video. The timeline has a **Visual** lane and an **Audio** lane; markers are coloured by severity
   (mild, moderate, severe) and the legend names each colour in text. Each row in **Filtered moments** shows the time,
   severity, type, action and a sentence explaining why it was filtered, with the model confidence. Click a marker or
   row to jump to it, toggle the censored subtitles, and use **Download report** for the PDF.
6. If it is suitable, choose **I reviewed it — add to child gallery**. Child and teen profiles can only play approved videos.

## Policy

Each job uses the active profile's thresholds, limited by the administrator's platform ceilings: the stricter (lower)
value wins. Lower thresholds filter more.

| Profile type | Nudity | Toxic speech | Kissing |
| --- | --- | --- | --- |
| Child | 0.30 | 0.40 | filtered |
| Teen | 0.50 | 0.70 | filtered |
| Guardian | 0.80 | 0.90 | allowed |

Allowed ranges are 0.25–0.90 for nudity and 0.30–0.95 for toxic speech. The policy is resolved on the server
(`backend/policy.py`, `policy-v3`) and stored with the job, so the browser cannot loosen it.

- **Child profiles are locked in Child-Safe Mode:** visual and audio filtering and kissing are always on, and the
  thresholds can never be looser than the child defaults.
- **Teen and Guardian profiles** have a **Filtering settings** dialog on the Profiles page: visual and audio detection
  can each be switched on or off and set to Low, Medium or High (visual 0.70 / 0.50 / 0.30, audio 0.90 / 0.70 / 0.40),
  and kissing can be toggled. When audio filtering is off, speech is not bleeped and subtitles are not masked.

### Severity and explanations

Every finding carries a severity, a confidence word and a reasoning sentence (`backend/explain.py`):

| Category | Mild | Moderate | Severe |
| --- | --- | --- | --- |
| Nudity | score < 0.50 | 0.50–0.74 | ≥ 0.75 |
| Toxic speech (Detoxify) | score < 0.75 | 0.75–0.89 | ≥ 0.90, or a severe-toxicity / threat label |
| Word list | damn, piss | most listed words | f-word variants, c-word |
| Kissing | always | – | – |

The word list also catches leetspeak (`sh1t`), stretched letters (`fuuuck`) and masked spellings (`f**k`).
Administrators see the totals by category and severity on the admin dashboard, and every admin override
(withhold, restore, delete, suspend) records who did it and why.

## Pipeline

- **Chunking:** the video is split into 120-second chunks with 2 seconds of overlap and analysed by up to 4 parallel
  workers. Findings are merged across chunk boundaries.
- **NudeNet 3.4.2 (320n):** exposed genitalia, breasts, buttocks and anus, checked every 0.5 seconds by default
  (`PUREPLAY_FRAME_INTERVAL`, a multiple of 0.25 s). Frames are decoded at 4 per second for VideoMAE.
- **Audio clean-up:** before Whisper, the audio is resampled with its time offset kept, high-passed at 80 Hz,
  de-noised and loudness-normalised. None of these filters shift the timeline.
- **VideoMAE Kinetics-400:** the `kissing` action class over 16-frame (4-second) windows every 2 seconds, operating
  point 0.10. The weights are pinned to revision `488eb9a0565f257b32866000305c8178965eb9f6`.
- **Whisper base + Detoxify (original):** speech is transcribed with word timestamps. Each segment is scored with
  Detoxify (toxicity, severe toxicity, obscene, threat, insult, identity attack); the English word list in
  `backend/speech_policy.py` catches explicit swear words in addition.
- **Planner:** detections are padded by 0.35 seconds and nearby ones merged. In skip mode, the source-to-output
  timeline is recorded so the timeline markers point to the right place in the shorter video.
- **FFmpeg render:** at most 720p and 30 fps, H.264 (crf 21) and AAC, rendered in parts and then joined.
- **Subtitles:** a text subtitle track in the file is used if there is one; otherwise captions are generated from the
  Whisper transcript. Matched words are masked (first letter plus asterisks), cues overlapping speech that Detoxify flagged as toxic become
  "[censored speech]", and in skip mode cues inside removed scenes are dropped and the rest re-timed. The result is
  served as WebVTT and embedded in the MP4 as `mov_text`. Image-based subtitles (PGS, DVD) cannot be censored and
  are dropped, with a warning in the report.
- **Verification:** the output is scanned again. In blur mode, any region that still triggers is blacked out once and
  scanned again; in skip mode any remaining finding fails the job. A pass means no remaining detections, not proof of safety.
- **Report:** `report.pdf` (ReportLab) lists the profile and policy, models, findings by severity, every filtered
  moment with original and output time, action, severity and reasoning, subtitle changes, verification and limits.
  The Monday digest email attaches the reports of that week's videos (up to 10).

## Limits

- Brief scenes between samples, unusual angles, animation, partly covered bodies and transcription errors can be missed.
  Kissing windows can blur or remove innocent surrounding footage. Guardian review remains required.
- Speech filtering covers English. Other languages are reported as a warning, not filtered.
- Text burned into the picture is not censored.
- Verification uses the same models and shares their blind spots.
- Thresholds are starting points and have not been calibrated on a labelled data set.
- Media, subtitle and report URLs contain a random token so the browser can load them; anyone holding a full link can open it.
- VideoMAE is licensed CC-BY-NC-4.0: fine for this non-commercial project, not for a commercial release.

## Checks

From the repository root (FFmpeg must be on PATH):

```powershell
.\.venv-modal\Scripts\python.exe -m unittest backend.test_media_flow backend.test_cloud_api backend.test_cut_media backend.test_requirements
.\.venv-modal\Scripts\python.exe -m backend.e2e_performance --workdir D:/pureplay-e2e   # 45-minute end-to-end run, ~10 GB free space
.\.venv-modal\Scripts\python.exe -X utf8 -m modal run --env main backend/modal_filter_check.py   # uses Modal credits
```

`backend/test_requirements.py` names each test after the report requirement it checks. `backend/e2e_performance.py`
uploads a generated 45-minute, ~800 MB video through the API with an interruption, renders it in both modes and
measures latency and A/V sync. Results and the requirement-by-requirement matrix are in
[docs/testing/FINAL_VERIFICATION.md](../testing/FINAL_VERIFICATION.md).

The local tests render real video with FFmpeg using a scripted analyser (no ML models): blur, bleep frequency,
black-out retry, cut re-timing, subtitle masking and re-timing, PDF generation, and the API's upload, quota, PIN and
admin rules. The Modal smoke test runs the real models.

## Attribution

VideoMAE: Tong et al., *VideoMAE: Masked Autoencoders are Data-Efficient Learners for Self-Supervised Video Pre-Training*
([model card](https://huggingface.co/MCG-NJU/videomae-base-finetuned-kinetics)).
[NudeNet](https://github.com/notAI-tech/NudeNet), [Whisper](https://github.com/openai/whisper),
[Detoxify](https://github.com/unitaryai/detoxify), [ReportLab](https://www.reportlab.com/) and
[FFmpeg](https://ffmpeg.org/) provide the other components.
