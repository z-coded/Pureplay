// Only explicit server verdicts can approve a newly analyzed video.
export function moderationStatus(analysis) {
  const verdict = analysis?.guardrail_verdict || analysis
  if (verdict?.decision === 'FILTERED_REVIEW_REQUIRED') return 'Pending'
  if (['BLOCKED_VIOLATION', 'RESTRICTED_PIN_REQUIRED'].includes(verdict?.decision) ||
      verdict?.safety_status === 'REJECTED') return 'Flagged'
  if (verdict?.decision === 'CENSOR_AND_STREAM' || verdict?.safety_status === 'REDACTED') return 'Flagged'
  if (verdict?.decision === 'SAFE_TO_STREAM' && verdict?.safety_status === 'APPROVED') return 'Approved'
  return 'Pending'
}

export function playbackVerdict(analysis) {
  const verdict = analysis?.guardrail_verdict || analysis
  const status = moderationStatus(verdict)
  const blocked = ['BLOCKED_VIOLATION', 'RESTRICTED_PIN_REQUIRED'].includes(verdict?.decision) ||
    verdict?.safety_status === 'REJECTED'
  const demoPreview = verdict?.demo_preview === true
  return {
    canPlay: status === 'Approved' || (!blocked && (verdict?.decision === 'CENSOR_AND_STREAM' ||
      (verdict?.decision === 'FILTERED_REVIEW_REQUIRED' && verdict?.verification_passed === true) ||
      demoPreview)),
    label: blocked ? 'Playback blocked' : status === 'Approved' ? 'No violations detected' :
      verdict?.decision === 'CENSOR_AND_STREAM' ? 'Redactions applied' :
        demoPreview ? 'Demo preview · review required' :
        verdict?.decision === 'FILTERED_REVIEW_REQUIRED' ? 'Filtered · guardian review' : 'Review required',
    reason: verdict?.policy_reason || 'No verifiable analysis is stored. Re-upload this video for analysis.',
  }
}

/** Count filtered moments by reason, e.g. { nudity: 3, profanity: 1 }. */
export function findingSummary(analysis) {
  const counts = {}
  for (const item of analysis?.timeline || analysis?.flags || []) {
    for (const reason of item.reasons || []) counts[reason] = (counts[reason] || 0) + 1
  }
  return counts
}

export function formatClock(seconds) {
  const s = Math.max(0, Math.floor(Number(seconds) || 0))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const sec = String(s % 60).padStart(2, '0')
  return h ? `${h}:${String(m).padStart(2, '0')}:${sec}` : `${m}:${sec}`
}

/** Decide whether the current viewer may play a stored video. */
export function viewerVerdict(video, profileType) {
  const analysis = video?.ai_analysis
  if (video?.status === 'Processing') {
    return { canPlay: false, label: 'Processing', reason: 'This video is still being filtered.' }
  }
  if (video?.status === 'Failed') {
    return { canPlay: false, label: 'Processing failed', reason: video.error || 'Filtering failed. Upload the video again.' }
  }
  if (video?.status === 'Flagged') {
    return { canPlay: false, label: 'Flagged by administrator', reason: 'An administrator has withheld this video.' }
  }
  const verdict = playbackVerdict(analysis)
  if (profileType !== 'guardian' && video?.status !== 'Approved') {
    return { ...verdict, canPlay: false, reason: 'A guardian must review this filtered video first.' }
  }
  return verdict
}

/** Platform analytics (report FR-9.4): detections by category and by severity over many videos. */
export function detectionTotals(videos) {
  const byReason = {}
  const bySeverity = { mild: 0, moderate: 0, severe: 0 }
  let processed = 0
  for (const video of videos) {
    const analysis = video?.ai_analysis
    if (!analysis) continue
    processed += 1
    for (const item of analysis.timeline || analysis.flags || []) {
      for (const reason of item.reasons || []) byReason[reason] = (byReason[reason] || 0) + 1
      const severity = bySeverity[item.severity] === undefined ? 'moderate' : item.severity
      bySeverity[severity] += 1
    }
  }
  return { processed, byReason, bySeverity }
}
