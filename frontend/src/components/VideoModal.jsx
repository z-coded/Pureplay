import { useEffect, useRef, useState } from 'react'
import { X, ShieldCheck, CheckCircle2, Download, Trash2, ShieldAlert, FileText, Captions, CaptionsOff } from 'lucide-react'
import { motion as Motion, AnimatePresence } from 'framer-motion'
import { formatClock, viewerVerdict } from '../lib/moderationVerdict.js'
import { apiUrl } from '../lib/aiClient.js'
import { useAuth } from '../context/AuthContext.jsx'

const SEVERITIES = ['mild', 'moderate', 'severe']
// Severity is always shown as text as well as colour (report FR-8.2).
const SEVERITY_STYLE = {
  mild: { dot: 'bg-amber-400', badge: 'bg-amber-100 text-amber-800' },
  moderate: { dot: 'bg-orange-500', badge: 'bg-orange-100 text-orange-800' },
  severe: { dot: 'bg-rose-600', badge: 'bg-rose-100 text-rose-800' },
}
const VISUAL_REASONS = ['nudity', 'kissing']

// Older results have no type or severity; derive them.
const itemType = (item) =>
  item.type ||
  (item.reasons.some((r) => VISUAL_REASONS.includes(r))
    ? item.reasons.every((r) => VISUAL_REASONS.includes(r)) ? 'visual' : 'visual+audio'
    : 'audio')
const itemSeverity = (item) => (SEVERITY_STYLE[item.severity] ? item.severity : 'moderate')

export default function VideoModal({ isOpen, onClose, video, onDelete, children }) {
  const { activeProfile, role } = useAuth()
  const videoRef = useRef(null)
  const [captionsOn, setCaptionsOn] = useState(true)

  useEffect(() => {
    if (!isOpen) return
    const handleKeyDown = (e) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', handleKeyDown)
    document.body.style.overflow = 'hidden'
    return () => {
      window.removeEventListener('keydown', handleKeyDown)
      document.body.style.overflow = 'unset'
    }
  }, [isOpen, onClose])

  // Keep the text track in step with the toggle.
  useEffect(() => {
    const tracks = videoRef.current?.textTracks
    if (!tracks) return
    for (const track of tracks) track.mode = captionsOn ? 'showing' : 'hidden'
  }, [captionsOn, isOpen, video?.id])

  const analysis = video?.ai_analysis
  const profileType = role === 'admin' && activeProfile?.type !== 'child' && activeProfile?.type !== 'teen'
    ? 'guardian'
    : activeProfile?.type
  const verdict = viewerVerdict(video, profileType)
  const mediaUrl = apiUrl(video?.media_path || video?.download_url)
  const subtitlesUrl = analysis?.subtitles?.cue_count > 0 || analysis?.subtitles?.available ? apiUrl(video?.subtitles_path) : ''
  const reportUrl = video?.report_path && video?.status !== 'Processing' && video?.status !== 'Failed' ? apiUrl(video.report_path) : ''
  const timeline = analysis?.timeline || analysis?.flags || []
  const outputDuration = Number(analysis?.output_duration || analysis?.original_duration || 0)
  const isApproved = video?.status === 'Approved'

  const seek = (seconds) => {
    const player = videoRef.current
    if (!player) return
    player.currentTime = Math.max(0, Number(seconds) || 0)
    player.play?.().catch(() => {})
  }

  return (
    <AnimatePresence>
      {isOpen && video && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-2 sm:p-4 overflow-y-auto">
          <Motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            onClick={onClose}
            className="fixed inset-0 bg-slate-900/75 backdrop-blur-sm cursor-pointer"
          />

          <Motion.div
            initial={{ opacity: 0, scale: 0.95, y: 15 }}
            animate={{ opacity: 1, scale: 1, y: 0 }}
            exit={{ opacity: 0, scale: 0.95, y: 15 }}
            role="dialog"
            aria-modal="true"
            aria-label={video.title || 'Video player'}
            className="relative z-10 w-full max-w-4xl max-h-[94vh] flex flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl my-auto"
          >
            {/* Header */}
            <div className="flex flex-wrap items-center justify-between gap-2.5 border-b border-slate-200 bg-slate-50/95 px-4 sm:px-5 py-2.5 sm:py-3 shrink-0">
              <div className="flex items-center gap-2 min-w-0 max-w-[60%]">
                {isApproved ? (
                  <CheckCircle2 className="h-5 w-5 text-emerald-600 shrink-0" />
                ) : (
                  <ShieldCheck className="h-5 w-5 text-indigo-600 shrink-0" />
                )}
                <div className="min-w-0">
                  <h3 className="font-bold text-slate-900 truncate text-xs sm:text-sm md:text-base">
                    {video.title || 'PurePlay video'}
                  </h3>
                  <div className="flex items-center gap-2 text-[10px] sm:text-[11px] mt-0.5">
                    <span
                      className={`px-2 py-0.5 rounded font-bold uppercase tracking-wider ${
                        isApproved ? 'bg-emerald-100 text-emerald-800' : 'bg-indigo-100 text-indigo-800'
                      }`}
                    >
                      {isApproved ? 'Guardian approved' : verdict.label}
                    </span>
                    {analysis?.mode && (
                      <span className="text-slate-500 hidden sm:inline">
                        Mode: {analysis.mode === 'cut' ? 'skip scenes' : 'blur + bleep'}
                      </span>
                    )}
                  </div>
                </div>
              </div>

              <div className="flex items-center gap-1.5 sm:gap-2 ml-auto">
                {verdict.canPlay && subtitlesUrl && (
                  <button
                    type="button"
                    onClick={() => setCaptionsOn((on) => !on)}
                    className="flex items-center gap-1 text-[11px] sm:text-xs text-slate-700 hover:text-indigo-600 font-semibold px-2 sm:px-2.5 py-1 sm:py-1.5 rounded-lg border border-slate-300 bg-white"
                    title={captionsOn ? 'Hide subtitles' : 'Show subtitles'}
                    aria-pressed={captionsOn}
                  >
                    {captionsOn ? <Captions className="h-3.5 w-3.5" /> : <CaptionsOff className="h-3.5 w-3.5" />}
                    <span className="hidden sm:inline">Subtitles</span>
                  </button>
                )}
                {reportUrl && (
                  <a
                    href={reportUrl}
                    target="_blank"
                    rel="noreferrer"
                    className="flex items-center gap-1 text-[11px] sm:text-xs text-slate-700 hover:text-indigo-600 font-semibold px-2 sm:px-2.5 py-1 sm:py-1.5 rounded-lg border border-slate-300 bg-white"
                    title="Download the PDF moderation report"
                  >
                    <FileText className="h-3.5 w-3.5 text-slate-500" />
                    <span className="hidden sm:inline">Download report</span>
                  </a>
                )}
                {verdict.canPlay && mediaUrl && (
                  <a
                    href={mediaUrl}
                    download
                    className="flex items-center gap-1 text-[11px] sm:text-xs text-slate-700 hover:text-indigo-600 font-semibold px-2 sm:px-2.5 py-1 sm:py-1.5 rounded-lg border border-slate-300 bg-white"
                    title="Download the filtered MP4"
                  >
                    <Download className="h-3.5 w-3.5 text-slate-500" />
                    <span className="hidden sm:inline">Video</span>
                  </a>
                )}
                {onDelete && (
                  <button
                    type="button"
                    onClick={onDelete}
                    className="flex items-center gap-1 text-[11px] sm:text-xs text-rose-600 font-semibold px-2 sm:px-2.5 py-1 sm:py-1.5 rounded-lg border border-rose-200 bg-rose-50/80 hover:bg-rose-100"
                    title="Delete video"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    <span className="hidden sm:inline">Delete</span>
                  </button>
                )}
                <button
                  type="button"
                  onClick={onClose}
                  className="rounded-lg p-1.5 text-slate-500 hover:bg-slate-200 hover:text-slate-900 bg-slate-100 border border-slate-200"
                  title="Close (Esc)"
                  aria-label="Close dialog"
                >
                  <X className="h-5 w-5" />
                </button>
              </div>
            </div>

            {/* Player */}
            <div className="w-full bg-slate-950 flex items-center justify-center overflow-hidden max-h-[55vh] sm:max-h-[60vh]">
              {verdict.canPlay && mediaUrl ? (
                <video
                  key={mediaUrl}
                  ref={videoRef}
                  src={mediaUrl}
                  controls
                  playsInline
                  crossOrigin="anonymous"
                  className="max-h-[55vh] sm:max-h-[60vh] w-full object-contain"
                >
                  {subtitlesUrl && <track kind="subtitles" src={subtitlesUrl} srcLang="en" label="English (censored)" default />}
                  Your browser does not support HTML5 video.
                </video>
              ) : (
                <div className="p-10 text-center text-white">
                  <ShieldAlert className="mx-auto mb-3 h-8 w-8" />
                  <p className="font-bold">{verdict.label}</p>
                  <p className="mt-2 text-sm">{verdict.reason}</p>
                </div>
              )}
            </div>

            {/* Timeline and details */}
            <div className="border-t border-slate-200 bg-white px-3 sm:px-5 py-3 space-y-3 overflow-y-auto">
              {timeline.length > 0 && outputDuration > 0 && (
                <div>
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-500 mb-1.5">
                    <span className="font-semibold text-slate-700">Filtered moments ({timeline.length})</span>
                    <span className="flex gap-3" aria-label="Severity legend">
                      {SEVERITIES.map((severity) => (
                        <span key={severity} className="flex items-center gap-1">
                          <span className={`h-2 w-2 rounded-full ${SEVERITY_STYLE[severity].dot}`} />
                          {severity}
                        </span>
                      ))}
                    </span>
                  </div>
                  {['visual', 'audio'].map((lane) => (
                    <div key={lane} className="flex items-center gap-2 mb-1">
                      <span className="w-12 shrink-0 text-[10px] font-semibold uppercase tracking-wider text-slate-500">{lane}</span>
                      <div className="relative h-3 flex-1 rounded-full bg-slate-100" aria-label={`${lane} timeline`}>
                        {timeline.map((item, index) => ({ item, index })).filter(({ item }) => itemType(item).includes(lane)).map(({ item, index }) => (
                          <button
                            key={`${lane}-${item.start}-${index}`}
                            type="button"
                            disabled={!verdict.canPlay}
                            onClick={() => seek(item.output_at)}
                            aria-label={`${itemSeverity(item)} ${lane} finding at ${formatClock(item.output_at)}`}
                            title={`${formatClock(item.output_at)} · ${item.action} · ${itemSeverity(item)}: ${item.reasoning || item.reasons.join(', ')}`}
                            className={`absolute top-0 h-3 min-w-[6px] rounded-full ${SEVERITY_STYLE[itemSeverity(item)].dot} hover:ring-2 hover:ring-indigo-300 disabled:cursor-not-allowed`}
                            style={{
                              left: `${Math.min(99, (Number(item.output_at) / outputDuration) * 100)}%`,
                              width: item.action === 'Removed' ? '6px' : `${Math.max(0.6, ((item.end - item.start) / outputDuration) * 100)}%`,
                            }}
                          />
                        ))}
                      </div>
                    </div>
                  ))}
                  <ul className="mt-2 max-h-40 overflow-y-auto divide-y divide-slate-100 text-xs">
                    {timeline.map((item, index) => (
                      <li key={`row-${item.start}-${index}`} className="flex flex-wrap items-start gap-x-2 gap-y-0.5 py-1.5">
                        <button
                          type="button"
                          disabled={!verdict.canPlay}
                          onClick={() => seek(item.output_at)}
                          className="font-mono text-indigo-700 hover:underline disabled:text-slate-400 disabled:no-underline"
                        >
                          {formatClock(item.output_at)}
                        </button>
                        <span className={`rounded px-1.5 text-[10px] font-bold uppercase ${SEVERITY_STYLE[itemSeverity(item)].badge}`}>
                          {itemSeverity(item)}
                        </span>
                        <span className="rounded bg-slate-100 px-1.5 text-[10px] font-semibold uppercase text-slate-600">
                          {itemType(item)}
                        </span>
                        <span className="font-semibold text-slate-800">{item.action}</span>
                        <span className="basis-full sm:basis-auto sm:flex-1 text-slate-700">
                          {item.reasoning || item.reasons.join(', ')}
                        </span>
                        <span className="font-mono text-[11px] text-slate-500">
                          {formatClock(item.start)}–{formatClock(item.end)} in original
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {analysis && (
                <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-slate-600">
                  {analysis.removed_seconds > 0 && <span>{Number(analysis.removed_seconds).toFixed(1)} s removed</span>}
                  {analysis.obscured_seconds > 0 && <span>{Number(analysis.obscured_seconds).toFixed(1)} s blurred</span>}
                  {analysis.bleeped_seconds > 0 && <span>{Number(analysis.bleeped_seconds).toFixed(1)} s bleeped</span>}
                  {analysis.subtitles?.masked_words > 0 && <span>{analysis.subtitles.masked_words} subtitle words masked</span>}
                  {timeline.length === 0 && <span>No moments matched this profile’s policy.</span>}
                </div>
              )}

              {analysis?.warnings?.length > 0 && (
                <details className="text-[11px] text-slate-600">
                  <summary className="cursor-pointer font-semibold">Detection limits</summary>
                  <ul className="mt-1 list-disc pl-4 space-y-0.5">
                    {analysis.warnings.map((warning) => (
                      <li key={warning}>{warning}</li>
                    ))}
                  </ul>
                </details>
              )}

              {children}

              <p className="text-[10px] font-mono text-slate-500">Automated results are not a safety guarantee.</p>
            </div>
          </Motion.div>
        </div>
      )}
    </AnimatePresence>
  )
}
