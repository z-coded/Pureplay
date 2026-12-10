import { useEffect, useState } from 'react'
import { useAuth } from '../context/AuthContext.jsx'
import { onUserVideosSnapshot, approveVideo, unapproveVideo, deleteVideo } from '../lib/adminStorage.js'
import { apiUrl } from '../lib/aiClient.js'
import VideoModal from '../components/VideoModal.jsx'

const STATUS_STYLE = {
  Approved: ['bg-emerald-50 text-emerald-700', 'Guardian approved'],
  Pending: ['bg-amber-50 text-amber-800', 'Awaiting guardian review'],
  Processing: ['bg-indigo-50 text-indigo-700', 'Processing…'],
  Failed: ['bg-rose-50 text-rose-700', 'Processing failed'],
  Flagged: ['bg-rose-50 text-rose-700', 'Withheld by administrator'],
}

export default function ProcessedVideosPage() {
  const { user, activeProfile } = useAuth()
  const [videos, setVideos] = useState([])
  const [selected, setSelected] = useState(null)
  const [error, setError] = useState('')
  const [busyId, setBusyId] = useState(null)
  const guardian = activeProfile?.type === 'guardian'

  useEffect(() => onUserVideosSnapshot(user?.uid, setVideos, (err) => setError(err.message)), [user?.uid])

  const visible = videos.filter((video) => guardian || video.status === 'Approved')

  const run = async (video, action) => {
    try {
      setBusyId(video.id)
      setError('')
      await action(video.id)
      setSelected(null)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusyId(null)
    }
  }

  const approve = (video) => {
    if (!guardian) return
    if (!window.confirm('Have you watched the entire filtered video and confirmed it is suitable for your child?')) return
    run(video, approveVideo)
  }
  const revoke = (video) => {
    if (!guardian || !window.confirm('Remove this video from the child gallery? It will return to Pending review.')) return
    run(video, unapproveVideo)
  }
  const remove = (video) => {
    if (!guardian || !window.confirm(`Permanently delete "${video.title || video.file_name}"?`)) return
    run(video, deleteVideo)
  }

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold">Processed video review</h1>
      <p className="text-sm text-slate-600">
        Preview each filtered video, jump to its flagged moments, download the PDF report, then approve it for the child
        gallery or revoke approval later.
      </p>
      {error && <p role="alert" className="text-rose-700">{error}</p>}
      {!visible.length && <p>No filtered videos yet. Upload a clip to start.</p>}
      {visible.map((video) => {
        const analysis = video.ai_analysis
        const [style, label] = STATUS_STYLE[video.status] || STATUS_STYLE.Pending
        const ready = Boolean(analysis) && video.status !== 'Processing' && video.status !== 'Failed'
        return (
          <section key={video.id} className="space-y-3 border-b border-slate-200 py-5">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div>
                <h2 className="font-semibold text-slate-900">{video.title || video.file_name}</h2>
                {ready ? (
                  <p className="mt-1 text-sm text-slate-600">
                    {Number(analysis.flag_count ?? analysis.timeline?.length ?? 0)} moments filtered
                    {' · '}
                    {analysis.mode === 'cut'
                      ? `${Number(analysis.removed_seconds || 0).toFixed(1)} s removed`
                      : `${Number(analysis.obscured_seconds || 0).toFixed(1)} s blurred, ${Number(analysis.bleeped_seconds || 0).toFixed(1)} s bleeped`}
                    {analysis.subtitles?.masked_words > 0 && ` · ${analysis.subtitles.masked_words} subtitle words masked`}
                  </p>
                ) : (
                  <p className="mt-1 text-sm text-slate-600">{video.status === 'Failed' ? video.error || 'Filtering failed.' : 'Filtering in progress.'}</p>
                )}
              </div>
              <span className={`rounded-full px-2.5 py-1 text-xs font-semibold ${style}`}>{label}</span>
            </div>
            <div className="flex flex-wrap gap-3">
              {ready && (
                <button className="btn-primary" onClick={() => setSelected(video)}>
                  Preview filtered video
                </button>
              )}
              {ready && video.report_path && (
                <a className="btn-secondary" href={apiUrl(video.report_path)} target="_blank" rel="noreferrer">
                  Download report
                </a>
              )}
              {guardian && ready && video.status === 'Pending' && analysis.verification_passed === true && (
                <button className="btn-secondary" disabled={busyId === video.id} onClick={() => approve(video)}>
                  Approve for child gallery
                </button>
              )}
              {guardian && video.status === 'Approved' && (
                <button className="btn-secondary" disabled={busyId === video.id} onClick={() => revoke(video)}>
                  Revoke gallery approval
                </button>
              )}
              {guardian && video.status !== 'Processing' && (
                <button className="text-sm font-semibold text-rose-600" disabled={busyId === video.id} onClick={() => remove(video)}>
                  Delete
                </button>
              )}
            </div>
          </section>
        )
      })}
      <VideoModal isOpen={Boolean(selected)} onClose={() => setSelected(null)} video={selected}>
        {guardian && selected?.status === 'Pending' && selected?.ai_analysis?.verification_passed && (
          <button className="btn-secondary text-xs" onClick={() => approve(selected)}>
            Approve for child gallery
          </button>
        )}
      </VideoModal>
    </div>
  )
}
