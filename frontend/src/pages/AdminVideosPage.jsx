import { useEffect, useMemo, useState } from 'react'
import {
  onVideosSnapshot,
  adminApproveVideo,
  adminDeleteVideo,
  flagVideo,
  unflagVideo,
  aggregateViolationsByUser,
  askReason,
} from '../lib/adminStorage.js'
import { apiUrl } from '../lib/aiClient.js'
import { findingSummary } from '../lib/moderationVerdict.js'
import { Play, FileText, Trash2, Check, Video, Search, Ban, Undo2 } from 'lucide-react'
import VideoModal from '../components/VideoModal.jsx'

function formatBytes(bytes) {
  if (!bytes) return '—'
  const k = 1024
  const sizes = ['B', 'KB', 'MB', 'GB']
  const i = Math.floor(Math.log(bytes) / Math.log(k))
  return parseFloat((bytes / Math.pow(k, i)).toFixed(1)) + ' ' + sizes[i]
}

function AdminVideosPage() {
  const [videos, setVideos] = useState([])
  const [loading, setLoading] = useState(true)
  const [query, setQuery] = useState('')
  const [statusFilter, setStatusFilter] = useState('all')
  const [activeVideo, setActiveVideo] = useState(null)
  const [actionLoading, setActionLoading] = useState(null)

  useEffect(() => {
    const unsub = onVideosSnapshot((items) => {
      setVideos(items)
      setLoading(false)
    })
    return () => unsub()
  }, [])

  const byUser = useMemo(() => aggregateViolationsByUser(videos), [videos])

  const filteredVideos = useMemo(() => {
    const q = query.trim().toLowerCase()
    return videos.filter((row) => {
      // Status filter
      if (statusFilter !== 'all') {
        const itemStatus = row.status || 'Pending'
        if (itemStatus.toLowerCase() !== statusFilter.toLowerCase()) return false
      }

      if (!q) return true
      return (
        (row.title && row.title.toLowerCase().includes(q)) ||
        (row.file_name && row.file_name.toLowerCase().includes(q)) ||
        (row.fileName && row.fileName.toLowerCase().includes(q)) ||
        (row.user_email && row.user_email.toLowerCase().includes(q)) ||
        (row.userEmail && row.userEmail.toLowerCase().includes(q)) ||
        String(row.user_id || row.userId || '').toLowerCase().includes(q)
      )
    })
  }, [videos, query, statusFilter])

  const act = async (videoId, action, question, required = false) => {
    const reason = askReason(question, required)
    if (reason === null) return
    try {
      setActionLoading(videoId)
      await action(videoId, reason)
    } catch (err) {
      alert('Action failed: ' + err.message)
    } finally {
      setActionLoading(null)
    }
  }

  if (loading) {
    return (
      <div className="flex h-64 items-center justify-center">
        <div className="h-8 w-8 animate-spin rounded-full border-2 border-indigo-600 border-t-transparent" />
      </div>
    )
  }

  return (
    <div className="space-y-8">
      {/* Header */}
      <section className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 pb-4 border-b border-slate-200">
        <div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-2xl sm:text-3xl font-extrabold text-slate-900 tracking-tight flex items-center gap-2.5">
              <Video className="h-7 w-7 text-purple-700" />
              Content Repository & Moderation Logs
            </h1>
            <span className="badge-slate font-mono text-[10px]">Cloud Datastore</span>
          </div>
          <p className="mt-1 text-slate-600 text-xs sm:text-sm">
            Inspect real-time asset telemetry, verify classification confidence, and execute moderation overrides.
          </p>
        </div>
      </section>

      {/* Main Filter & Table Section */}
      <section className="glass-card rounded-2xl p-6">
        <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between mb-6">
          {/* Status Filter Buttons */}
          <div className="flex items-center gap-1.5 bg-slate-100 border border-slate-200 p-1 rounded-xl self-start">
            {['all', 'Pending', 'Approved', 'Flagged', 'Processing', 'Failed'].map((st) => (
              <button
                key={st}
                onClick={() => setStatusFilter(st)}
                className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition-all ${
                  statusFilter === st
                    ? 'bg-white text-indigo-700 border border-slate-200 shadow-2xs'
                    : 'text-slate-600 hover:text-slate-900'
                }`}
              >
                {st === 'all' ? 'All Records' : st}
              </button>
            ))}
          </div>

          {/* Search Box */}
          <div className="relative w-full md:max-w-sm">
            <Search className="absolute left-3.5 top-1/2 -translate-y-1/2 h-4 w-4 text-slate-400" />
            <input
              type="search"
              placeholder="Search title, email, or filename..."
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              className="input-field pl-10 pr-4 text-xs"
            />
          </div>
        </div>

        <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
          <table className="min-w-full text-left text-sm">
            <thead className="border-b border-slate-200 bg-slate-50 text-[11px] uppercase tracking-wider text-slate-500 font-semibold">
              <tr>
                <th className="py-3 px-4">Video Details</th>
                <th className="py-3 px-4">Uploader</th>
                <th className="py-3 px-4">AI Telemetry</th>
                <th className="py-3 px-4">Safety Status</th>
                <th className="py-3 px-4 text-right">Moderator Controls</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 bg-white">
              {filteredVideos.map((row) => {
                const title = row.title || row.file_name
                const currentStatus = row.status || 'Pending'
                const analysis = row.ai_analysis
                const findings = Object.entries(findingSummary(analysis))

                return (
                  <tr key={row.id} className="text-slate-700 hover:bg-slate-50 transition-colors">
                    <td className="py-3.5 px-4 max-w-[260px]">
                      <div className="font-semibold text-slate-900 truncate" title={title}>
                        {title}
                      </div>
                      <div className="flex items-center gap-2 text-[10px] font-mono text-slate-400 mt-1">
                        <span>{formatBytes(row.file_size)}</span>
                        <span>•</span>
                        <span>{row.mime_type || 'video/mp4'}</span>
                      </div>
                    </td>

                    <td className="py-3.5 px-4 text-xs">
                      <div className="text-slate-900 font-medium">{row.user_email || row.user_id}</div>
                      <div className="text-slate-400 font-mono text-[10px] mt-0.5">
                        {row.uploaded_at ? new Date(row.uploaded_at).toLocaleDateString() : '—'}
                      </div>
                    </td>

                    <td className="py-3.5 px-4">
                      {analysis ? (
                        <div className="flex flex-col gap-1 text-[11px] font-mono text-slate-600">
                          <span>
                            {findings.length ? findings.map(([reason, n]) => `${reason} ${n}`).join(' · ') : 'no findings'}
                          </span>
                          <span className="text-slate-400">
                            {analysis.mode === 'cut' ? 'skip scenes' : 'blur + bleep'} · verified {analysis.verification_passed ? 'yes' : 'no'}
                          </span>
                        </div>
                      ) : (
                        <div className="text-[11px] text-slate-500 font-mono">
                          {currentStatus === 'Failed' ? row.error || 'failed' : 'not analysed yet'}
                        </div>
                      )}
                    </td>

                    <td className="py-3.5 px-4">
                      {currentStatus === 'Approved' ? (
                        <span className="badge-emerald">● Approved</span>
                      ) : currentStatus === 'Flagged' ? (
                        <span className="badge-rose">● Withheld</span>
                      ) : currentStatus === 'Failed' ? (
                        <span className="badge-rose">● Failed</span>
                      ) : currentStatus === 'Processing' ? (
                        <span className="badge-indigo">● Processing</span>
                      ) : (
                        <span className="badge-amber">● Pending</span>
                      )}
                    </td>

                    <td className="py-3.5 px-4 text-right">
                      <div className="flex items-center justify-end gap-1.5">
                        {analysis && row.media_path && (
                          <>
                            <button
                              onClick={() => setActiveVideo(row)}
                              className="btn-secondary p-1.5 text-indigo-600"
                              title="Play filtered video"
                            >
                              <Play className="h-3.5 w-3.5" />
                            </button>
                            {row.report_path && (
                              <a
                                href={apiUrl(row.report_path)}
                                target="_blank"
                                rel="noreferrer"
                                className="btn-secondary p-1.5 text-slate-700"
                                title="Download PDF report"
                              >
                                <FileText className="h-3.5 w-3.5" />
                              </a>
                            )}
                          </>
                        )}

                        {currentStatus === 'Pending' && analysis?.verification_passed && (
                          <button
                            disabled={actionLoading === row.id}
                            onClick={() => act(row.id, adminApproveVideo, 'Approve this video for the uploader\'s child gallery?')}
                            className="flex items-center gap-1 rounded-lg border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-xs font-semibold text-emerald-700 hover:bg-emerald-100 transition disabled:opacity-50"
                            title="Approve (administrator override)"
                          >
                            <Check className="h-3 w-3" />
                            <span>Approve</span>
                          </button>
                        )}
                        {(currentStatus === 'Pending' || currentStatus === 'Approved') && (
                          <button
                            disabled={actionLoading === row.id}
                            onClick={() => act(row.id, flagVideo, 'Withhold this video? It will leave the child gallery until released.', true)}
                            className="flex items-center gap-1 rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-1 text-xs font-semibold text-amber-700 hover:bg-amber-100 transition disabled:opacity-50"
                            title="Withhold from playback"
                          >
                            <Ban className="h-3 w-3" />
                            <span>Withhold</span>
                          </button>
                        )}
                        {currentStatus === 'Flagged' && (
                          <button
                            disabled={actionLoading === row.id}
                            onClick={() => act(row.id, unflagVideo, 'Release this video back to guardian review?')}
                            className="flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-50 transition disabled:opacity-50"
                            title="Release back to guardian review"
                          >
                            <Undo2 className="h-3 w-3" />
                            <span>Release</span>
                          </button>
                        )}

                        <button
                          disabled={actionLoading === row.id}
                          onClick={() => act(row.id, adminDeleteVideo, 'Permanently delete this video, its subtitles and report?')}
                          className="rounded-lg border border-rose-200 bg-rose-50 p-1.5 text-rose-700 hover:bg-rose-100 transition disabled:opacity-50"
                          title="Delete video and files"
                        >
                          <Trash2 className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
          {filteredVideos.length === 0 && (
            <p className="py-12 text-center text-xs text-slate-500">No media records match the current filter query.</p>
          )}
        </div>
      </section>

      {/* Aggregated Rollup by User */}
      <section className="glass-card rounded-2xl p-6">
        <h2 className="text-base font-bold text-slate-900">Aggregated Activity Rollup by Account</h2>
        <p className="mt-0.5 text-xs text-slate-500">Total uploads and violation metrics computed live from Firestore data.</p>
        <div className="mt-5 overflow-x-auto rounded-xl border border-slate-200 bg-white">
          <table className="min-w-full text-left text-sm">
            <thead className="border-b border-slate-200 bg-slate-50 text-[11px] uppercase tracking-wider text-slate-500 font-semibold">
              <tr>
                <th className="py-3 px-4">User Account</th>
                <th className="py-3 px-4">Total Uploads</th>
                <th className="py-3 px-4">Flagged Assets</th>
                <th className="py-3 px-4">Approved Assets</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100 bg-white">
              {byUser.map((row) => (
                <tr key={row.userId || row.userEmail} className="text-slate-700 hover:bg-slate-50 transition-colors">
                  <td className="py-3.5 px-4 font-semibold text-slate-900 text-xs sm:text-sm">{row.userEmail || row.userId}</td>
                  <td className="py-3.5 px-4 text-slate-600 font-mono text-xs">{row.totalVideos}</td>
                  <td className="py-3.5 px-4 font-mono text-xs">
                    <span className="badge-rose text-[10px]">{row.flaggedCount}</span>
                  </td>
                  <td className="py-3.5 px-4 font-mono text-xs">
                    <span className="badge-emerald text-[10px]">{row.approvedCount}</span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {byUser.length === 0 && <p className="py-8 text-center text-xs text-slate-500">No account activity recorded.</p>}
        </div>
      </section>

      {/* Video Modal Player */}
      <VideoModal
        isOpen={!!activeVideo}
        onClose={() => setActiveVideo(null)}
        video={activeVideo}
      />
    </div>
  )
}

export default AdminVideosPage
