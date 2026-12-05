import { useEffect, useState } from 'react'
import { useAuth } from '../context/AuthContext.jsx'
import { onUserVideosSnapshot, approveVideo, unapproveVideo } from '../lib/adminStorage.js'
import VideoModal from '../components/VideoModal.jsx'

export default function ProcessedVideosPage() {
  const { user, activeProfile } = useAuth()
  const [videos, setVideos] = useState([])
  const [selected, setSelected] = useState(null)
  const [error, setError] = useState('')
  const [busyId, setBusyId] = useState(null)
  const guardian = activeProfile?.type === 'guardian'
  useEffect(() => onUserVideosSnapshot(user?.uid, setVideos), [user?.uid])
  const processed = videos.filter((video) =>
    video.ai_analysis?.decision === 'FILTERED_REVIEW_REQUIRED')
  const visible = processed.filter((video) => guardian || video.status === 'Approved')
  const approve = async (video) => {
    if (!guardian) return
    const verified = video.ai_analysis?.verification_passed === true
    const confirmation = verified
      ? 'Have you watched the entire filtered video and confirmed it is suitable for your child?'
      : 'This demo preview did not pass automated verification. Approve it only if you personally reviewed the entire output and accept the remaining findings. Continue?'
    if (!window.confirm(confirmation)) return
    try {
      setBusyId(video.id)
      await approveVideo(video.id, user?.uid)
      setSelected(null)
    } catch (err) { setError(err.message) }
    finally { setBusyId(null) }
  }
  const revoke = async (video) => {
    if (!guardian || !window.confirm('Remove this video from the child gallery? It will return to Pending review.')) return
    try {
      setBusyId(video.id)
      await unapproveVideo(video.id)
      setSelected(null)
    } catch (err) { setError(err.message) }
    finally { setBusyId(null) }
  }
  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold">Processed video review</h1>
      <p className="text-sm text-slate-600">Preview each final edited video, inspect its timestamped flags, then approve it for the child gallery or revoke approval later.</p>
      {error && <p role="alert" className="text-rose-700">{error}</p>}
      {!visible.length && <p>No filtered videos yet. Upload a clip to start.</p>}
      {visible.map((video) => (
        <section key={video.id} className="space-y-3 border-b border-slate-200 py-5">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h2 className="font-semibold text-slate-900">{video.title || video.file_name}</h2>
              <p className="mt-1 text-sm text-slate-600">
                {Number(video.ai_analysis.removed_seconds || 0).toFixed(1)} seconds removed
                {' · '}{Number(video.ai_analysis.flag_count ?? video.ai_analysis.flags?.length ??
                  video.ai_analysis.removed_intervals?.length ?? 0)} flags
              </p>
            </div>
            <span className={`rounded-full px-2.5 py-1 text-xs font-semibold ${
              video.status === 'Approved' ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-800'
            }`}>
              {video.status === 'Approved' ? 'Guardian approved' : 'Awaiting guardian review'}
            </span>
          </div>
          {video.ai_analysis.verification_passed !== true && (
            <p className="text-xs font-medium text-rose-700">
              Demo preview only: automated verification found residual flags. Guardian judgment is required before gallery approval.
            </p>
          )}
          <div className="flex flex-wrap gap-3">
            <button className="btn-primary" onClick={() => setSelected(video)}>Preview final video</button>
            {guardian && video.status !== 'Approved' && (
              <button className="btn-secondary" disabled={busyId === video.id} onClick={() => approve(video)}>
                Approve for child gallery
              </button>
            )}
            {guardian && video.status === 'Approved' && (
              <button className="btn-secondary" disabled={busyId === video.id} onClick={() => revoke(video)}>
                Revoke gallery approval
              </button>
            )}
          </div>
        </section>
      ))}
      <VideoModal isOpen={Boolean(selected)} onClose={() => setSelected(null)}
        videoUrl={selected?.download_url} title={selected?.title}
        aiAnalysis={selected?.ai_analysis} videoData={selected} />
    </div>
  )
}
