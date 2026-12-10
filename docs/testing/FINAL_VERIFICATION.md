# PurePlay 1.0.0 — final verification against the 100 % report

This maps every functional requirement (Ch. 2.6), non-functional requirement (Ch. 2.7) and the Chapter 5 test
cases that were still open ("To be recorded on the final build") to the code, the automated test and the
measured result. Branch `complete-100`, December 2026.

**How it was tested**

| Suite | Command | Result |
| --- | --- | --- |
| Backend unit, API and render tests (real FFmpeg, scripted analyser) | `python -m unittest backend.test_media_flow backend.test_cloud_api backend.test_cut_media backend.test_requirements` | 60 / 60 pass |
| Requirement tests (one per FR, named after it) | `backend/test_requirements.py` | 15 / 15 pass (included above) |
| Frontend tests (session, authentication, playback rules) | `npm test` | 23 / 23 pass |
| Lint / production build | `npm run lint`, `npm run build` | clean / builds |
| End-to-end and performance (45-minute video through the real API and FFmpeg) | `python -m backend.e2e_performance` | see §3 |
| Real models on Modal (Whisper, Detoxify, NudeNet, VideoMAE; CPU) | `modal run backend/modal_filter_check.py` | see §3 |

## 1. Functional requirements

| ID | Requirement (short) | Implementation | Verified by | Status |
| --- | --- | --- | --- | --- |
| FR-1.1 | Guardian registration, unique email, password rules, email verification | `AuthContext.register`, Firebase Auth; uploads need `email_verified` | `authentication.test.mjs`; `test_auth_required_and_suspended_accounts_blocked` | Met |
| FR-1.2 | Log in, log out, change password, reset by email | `AuthContext` login/logout/`changePassword` (re-authenticates first), `ForgotPasswordPage`; **Account** page | `authentication.test.mjs` (logout, login errors) | Met (email delivery is Firebase's) |
| FR-1.3 | Child, Teen and Guardian profiles with age defaults | `ProfileManagementPage`, `policy.py` defaults | `test_fr_1_3_and_7_1_…`, `test_profile_type_defaults_and_clamping` | Met |
| FR-1.4 | Guardian PIN before changes to Child profiles / PINs | Server PIN check with hashing and lockout (`/api/pins/*`); Child settings locked | `test_pins_are_hashed_and_locked_out`, `test_pin_lockout` | Met (deviation 4) |
| FR-2.1 | Admin search, view, restrict, suspend users | `AdminUsersPage` search + suspend; `/api/admin/users/{uid}/suspend` | `test_admin_actions_need_admin_claim` | Met |
| FR-2.2 | Global thresholds; guardians cannot go below the platform minimum protection | `AdminSettingsPage`, `PUT /api/admin/settings`; ceiling applied with `min` | `test_fr_2_2_platform_threshold_is_a_ceiling`, `test_admin_threshold_caps_profile_policy` | Met |
| FR-2.3 | Usage statistics, violations per user, who overrode and why | Admin dashboard; reason required to withhold, stored as `admin_reason` / `admin_actor` and logged | `test_flagged_video_cannot_be_approved` (reason), `test_fr_9_4_…` | Met |
| FR-3.1 | Accept MP4, AVI, MKV (and WebM) uploads | `/api/uploads` extension check; 8 MB parts with SHA-256 | `test_upload_validation`, `test_multi_part_upload_…`; E2E | Met |
| FR-3.2 | Validate format, size, integrity; unique ID and metadata | 1 GB / 60 min limit, part hashes, `probe`, UUID job IDs | `test_upload_validation`; E2E 413 at 1.2 GB | Met |
| FR-3.3 | Frames at a configurable interval (default 0.5 s), resized, timestamped | `PUREPLAY_FRAME_INTERVAL` = 0.5 s for NudeNet; 4 fps for VideoMAE; 320 px frames | Modal smoke test | Met |
| FR-3.4 | Normalise audio, keep its offset, handle videos without audio | `AUDIO_FILTER` (resample with `first_pts=0`, high-pass, de-noise, loudness); `has_audio` skips speech | `test_fr_3_4_video_without_audio_skips_speech_and_renders`, Modal smoke test | Met |
| FR-4.1 | Pretrained NSFW model on each sampled frame | NudeNet 3.4.2 | Modal smoke test | Met |
| FR-4.2 | Compare with the profile threshold; record score and time | `scan_visuals` events carry score, time, label | Modal smoke test; `test_fr_8_1_…` | Met |
| FR-4.3 | Label frames by content type and store the result | NudeNet class stored as `labels`; result stored per job | `test_fr_8_1_…` | Met |
| FR-5.1 | Whisper transcript with timestamps | Whisper base, `word_timestamps=True` | Modal smoke test | Met (PER-3 see §3) |
| FR-5.2 | Map each word to its exact time | Word-level times; mute covers the whole word | `test_fr_5_2_and_6_2_mute_covers_the_whole_word` | Met |
| FR-5.3 | Blacklisted words and common variants | Leetspeak, stretched letters, masked spellings | `test_fr_5_3_blacklist_catches_common_variants…` | Met |
| FR-5.4 | Detoxify; label mild / moderate / severe | `explain.score_severity`, `toxicity_events` | `test_fr_5_4_every_speech_finding_has_a_severity` | Met |
| FR-6.1 | Blur flagged frames | Blur mode; black-out retry if still detected | `test_blur_mode_…`, `test_blur_residual_is_blacked_out_then_verified` | Met |
| FR-6.2 | Mute or bleep flagged audio, full word | 1 kHz bleep | `test_blur_mode_bleeps_speech_and_masks_subtitles`, Modal smoke test | Met |
| FR-6.3 | Skip entire flagged scenes | Cut mode | `test_cut_mode_removes_scene_and_retimes_subtitles`; E2E | Met |
| FR-6.4 | Synchronised export for playback or download | Parts rendered and joined into H.264/AAC MP4 | E2E PER-4 | Met |
| FR-6.5 | Profile sensitivity, Child stricter than Teen | `resolve_policy`, Child-Safe Mode | `test_fr_7_2_and_6_5_…`, `test_policy_is_resolved_on_the_server` | Met |
| FR-7.1 | Visual / audio on-off for Teen; always on for Child | `PolicyEditor`, `policy.visual/audio` | `test_fr_7_1_teen_modalities…`, `test_fr_7_1_audio_filtering_off…` | Met |
| FR-7.2 | Low / Medium / High per modality on Teen | `SENSITIVITY_LEVELS`, `PolicyEditor` | `test_fr_7_2_and_6_5_…` | Met |
| FR-7.3 | Per-video summary with timestamps, categories, confidence | `VideoModal` list, `verdict.summary` | `test_fr_8_1_and_7_3_…` | Met |
| FR-7.4 | Weekly email digest | Modal Cron `weekly_digest`, `digest.run_weekly` | `test_weekly_digest_is_stored_and_sent`, `test_fr_8_3_and_7_4_…` | Met (live SMTP not exercised) |
| FR-8.1 | Readable reasoning per segment | `explain.describe` | `test_fr_8_1_and_7_3_…`, `test_describe_handles_findings_without_a_score` | Met |
| FR-8.2 | Colour-coded timeline by type and severity, text labels | Two-lane timeline, severity colours and text legend | `test_fr_8_2_cut_mode_keeps_severity…` | Met |
| FR-8.3 | PDF reports exportable and in the digest | `/api/reports/{id}`; digest attaches up to 10 PDFs | `test_fr_8_3_and_7_4_…`; E2E | Met |
| FR-9.1 | Filtering summary per video | `report.pdf`, `verdict.summary` | `test_report_builds_without_findings`; E2E | Met |
| FR-9.2 | Reports as PDF | ReportLab | E2E (owner-only download checked) | Met |
| FR-9.3 | Activity logs per profile | Logs carry `profile_id`/`profile_name`; `ActivityFeed` profile filter | `test_fr_9_3_upload_is_logged_with_the_profile` | Met |
| FR-9.4 | System-wide analytics, digest sent automatically | Admin "Detections across the platform"; Monday Cron | `test_fr_9_4_…` | Met |
| FR-10.1 | Media player and upload UI with progress, responsive | `UploadPage` progress ring, `VideoModal` player | Manual (browser) | Met (see §4) |
| FR-10.2 | Progress and completion notice on screen or by email | `CompletionNotices` (Firestore listener); SMTP `notify` | Code review | Met (live SMTP not exercised) |
| FR-10.3 | Secure handling; encrypted in transit and at rest | HTTPS only (Modal, Firebase); token-protected files; Firestore rules | `test_other_user_cannot_read_or_delete_job`, `test_files_need_the_token` | Met |
| FR-10.4 | Scalable storage and processing | Modal Volume, 4 parallel chunk workers | E2E (23 chunks) | Met (deviation 1) |

## 2. Non-functional requirements

| ID | Requirement | Result |
| --- | --- | --- |
| PER-1 | 95 % of non-upload requests within 3 s | See §3 (p95 per endpoint) |
| PER-2 | Status change visible within 5 s | Firestore listeners push status changes (`onSnapshot`); not timed in a browser |
| PER-3 | Transcription within 20 % of video duration | Not measured on the production GPU; the CPU smoke test is a short clip (§3) |
| PER-4 | A/V sync within 50 ms | See §3 (ffprobe on both 45-minute outputs) |
| SEC-1 | Unauthenticated or cross-owner attempts denied | `test_auth_required…`, `test_other_user_cannot_read_or_delete_job`, `test_files_need_the_token`; E2E |
| SEC-2 | Five wrong PINs lock out | `test_pins_are_hashed_and_locked_out`, `test_pin_lockout` |
| SEC-3 | Users cannot change roles, policies or results from the browser | Server resolves policy; admin claim required; `firestore.rules`; `test_admin_actions_need_admin_claim` |
| SEC-4 | No passwords, PINs, tokens or transcripts in routine logs | Code review of `store.log` calls: file name, profile, mode and reasons only |
| USE-1 | Upload within two clicks of the dashboard | Upload in the main navigation (one click) |
| USE-2 | Form errors name the field and the fix | Code review of the forms |
| USE-3 | Keyboard only, 360 px without horizontal scroll | Not measured in a browser (§4) |

## 3. End-to-end and performance results

Raw numbers: [E2E_RESULTS.json](E2E_RESULTS.json). Local run on Windows 11, 8 CPUs, Python 3.13, FFmpeg, 4 render
workers; the analyser is scripted (fixed findings) so the run measures the API, planning, rendering, subtitles and
report, not model accuracy. Source: generated 45-minute (2700 s) 640×360 video, 810 MB, AAC audio, SubRip track,
23 chunks. Findings: severe profanity at 10:00, severe nudity at 21:40, mild kissing spanning the 20:00 chunk boundary.

| Case | Expected | Measured | Result |
| --- | --- | --- | --- |
| FT-13 large, resumable upload | 45-min ~800 MB file; cut at 40 %; resumes; 1.2 GB refused | 97 parts; stopped after 38; server reported parts 0–37; early completion refused (409); 59 parts sent after resume, none twice; 22.7–24.3 s (32–34 MB/s locally). 1.2 GB start refused with 413 | Pass |
| FT-14 subtitle censoring | Word masked in the track and WebVTT; cues in sync after cuts | "That was b\*\*\*\*\*\*\*" (both modes); "What the f\*\*\* is that" in blur; dropped with the removed speech in cut; `mov_text` track in the MP4 | Pass |
| IT-11 chunk boundary | Event across a boundary found once | 1 kissing interval in both modes | Pass |
| IT-12 subtitle re-timing | Within 0.2 s after cuts | 0.000 s error for the cue after the removed scenes | Pass |
| IT-13 delete | Video, captions and report removed with the job | Job folder gone after `DELETE /api/jobs/{id}` | Pass |
| UT-14/15/16, FT-12 report | PDF with profile, severity and intervals; owner only | 4.4 KB PDF, text checked for profile name, severity and actions; wrong token 404; other user 404 on status and delete | Pass |
| Output duration | Matches plan | cut 2688.47 s vs 2688.40 s planned; blur 2700.0 s | Pass |
| PER-4 A/V sync | ≤ 50 ms | start offset 21.4 ms, end offset 0.0 ms (both modes) | Pass |
| PER-1 latency | 95 % of non-upload requests < 3 s | p95: `/api/me` 34 ms, `/api/jobs/{id}` 29 ms, `/api/subtitles/{id}` 32 ms, `/api/health` 19 ms (200 requests each, in-process) | Pass |
| Render throughput | — | cut 255 s (10.6× real time), blur 176 s (15.4×) for 45 minutes, plus the verification pass | Recorded |

**Real models on Modal** (`modal run backend/modal_filter_check.py`, CPU, 51.5 s): Whisper and Detoxify found the
spoken profanity in an espeak clip in both modes; the cue became "[censored speech]" (blur) or was dropped with
the removed speech (cut); cut mode removed the flagged scene (440 Hz and 660 Hz kept); the bleep measured 1000 Hz
and kept audio 440 Hz; a remaining finding after rendering stopped publication. PER-3 (transcription time) was not
timed separately; it should be measured on the deployed GPU worker.

**Defect found and fixed during this run:** for Matroska/WebM files whose audio outlasts the picture, `probe`
used the container length, so the visual scan reported "did not cover the full chunk" and the job failed. `probe`
now reads the video stream's `DURATION` tag (`test_probe_uses_video_length_when_audio_runs_longer`).

## 4. Not covered by automated runs

- Browser end-to-end (clicking through the UI), PER-2 timing and USE-3 (keyboard / 360 px).
- Firestore security rules against a live project or the emulator.
- Real email delivery (SMTP completion notices, weekly digest, Firebase verification and reset emails).
- Production deployment: Modal was used only for an ephemeral `modal run`, not `modal deploy`.
- Model accuracy (UT-07/08 onset error, precision / recall): no labelled evaluation set.

## 5. Deviations from the report text

1. **Modal instead of Cloud Functions and Cloud Storage** (handover decision D1): FastAPI on Modal with a Modal
   Volume; Firebase is used for Auth and Firestore.
2. **Auto-mute confidence:** Detoxify findings are applied at the profile threshold (0.40 Child, 0.70 Teen) rather than
   a single 0.85 default, which is stricter.
3. **Frame sampling:** NudeNet runs every 0.5 s (configurable) as specified; VideoMAE needs 4 frames per second
   for its 16-frame windows.
4. **Child settings:** locked in Child-Safe Mode rather than editable after a PIN. A PIN still guards leaving a Child
   profile, so a child can never loosen the policy.
