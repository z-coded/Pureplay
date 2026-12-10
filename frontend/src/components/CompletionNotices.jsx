import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { CheckCircle2, AlertCircle, X } from 'lucide-react'
import { onUserVideosSnapshot } from '../lib/adminStorage.js'

/**
 * On-screen notice when a video finishes or fails (report FR-10.2). The
 * dashboard listens to Firestore, so the notice appears as soon as the worker
 * writes the new status, on whichever page is open.
 */
export default function CompletionNotices({ uid }) {
  const [notices, setNotices] = useState([])
  const statuses = useRef(null)

  useEffect(() => {
    if (!uid) return undefined
    statuses.current = null
    return onUserVideosSnapshot(uid, (videos) => {
      const previous = statuses.current
      const next = new Map(videos.map((video) => [video.id, video.status]))
      statuses.current = next
      if (!previous) return // first snapshot: nothing has changed yet
      const finished = videos.filter(
        (video) => previous.get(video.id) === 'Processing' && ['Pending', 'Failed'].includes(video.status),
      )
      if (finished.length) {
        setNotices((current) => [
          ...current,
          ...finished.map((video) => ({ id: `${video.id}-${video.status}`, video })),
        ])
      }
    })
  }, [uid])

  if (!notices.length) return null
  return (
    <div className="fixed bottom-4 right-4 z-50 flex w-80 flex-col gap-2" aria-live="polite">
      {notices.map(({ id, video }) => {
        const failed = video.status === 'Failed'
        const Icon = failed ? AlertCircle : CheckCircle2
        return (
          <div
            key={id}
            role="status"
            className={`rounded-xl border p-3 shadow-lg text-xs ${failed ? 'border-rose-200 bg-rose-50 text-rose-900' : 'border-emerald-200 bg-emerald-50 text-emerald-900'}`}
          >
            <div className="flex items-start gap-2">
              <Icon className="h-4 w-4 mt-0.5 shrink-0" />
              <div className="flex-1">
                <p className="font-bold">{failed ? 'Filtering failed' : 'Filtered video ready'}</p>
                <p className="mt-0.5 truncate">{video.title || video.file_name}</p>
                {!failed && (
                  <Link to="/processed-videos" className="mt-1 inline-block font-semibold underline">
                    Review it
                  </Link>
                )}
              </div>
              <button
                type="button"
                aria-label="Dismiss notice"
                onClick={() => setNotices((current) => current.filter((notice) => notice.id !== id))}
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>
        )
      })}
    </div>
  )
}
