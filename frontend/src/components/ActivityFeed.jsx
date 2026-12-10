import { useEffect, useState } from 'react'
import { Activity, Mail } from 'lucide-react'
import { onActivitySnapshot, onLatestDigest } from '../lib/adminStorage.js'

const LABELS = {
  upload: 'Uploaded a video',
  processed: 'Filtering finished',
  failed: 'Filtering failed',
  approve: 'Approved a video for the child gallery',
  unapprove: 'Removed a video from the child gallery',
  delete: 'Deleted a video',
  pin_failed: 'Wrong PIN entered',
  pin_set: 'PIN set or changed',
  pin_cleared: 'PIN removed',
  suspend: 'Suspended an account',
  reinstate: 'Reinstated an account',
  grant_admin: 'Granted administrator role',
  revoke_admin: 'Revoked administrator role',
  flag: 'Withheld a video',
  unflag: 'Released a withheld video',
  admin_approve: 'Administrator approved a video',
  settings: 'Changed platform thresholds',
}

function describe(entry) {
  const detail = entry.detail || {}
  const bits = []
  if (detail.profile_name) bits.push(`profile ${detail.profile_name}`)
  if (detail.file) bits.push(detail.file)
  if (entry.action === 'processed') bits.push(`${detail.findings ?? 0} findings`)
  if (detail.error) bits.push(detail.error)
  if (entry.action === 'settings') bits.push(`nudity ${detail.nsfwThreshold}, profanity ${detail.profanityThreshold}`)
  if (detail.reason) bits.push(`reason: ${detail.reason}`)
  return bits.join(' · ')
}

/** Recent activity. With `uid` it shows one account; without it (admins) all accounts. */
export function ActivityFeed({ uid, title = 'Recent activity', count = 15, showUser = false, profiles = [] }) {
  const [entries, setEntries] = useState([])
  const [error, setError] = useState('')
  const [profileFilter, setProfileFilter] = useState('all')

  useEffect(() => onActivitySnapshot(uid, setEntries, (err) => setError(err.message), count), [uid, count])

  // Per-profile view (report FR-9.3): uploads and filtering events carry the profile.
  const shown = profileFilter === 'all'
    ? entries
    : entries.filter((entry) => entry.detail?.profile_id === profileFilter)

  return (
    <section className="glass-card rounded-2xl p-6">
      <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
        <h2 className="text-lg font-bold text-slate-900 flex items-center gap-2">
          <Activity className="h-5 w-5 text-indigo-600" />
          {title}
        </h2>
        {profiles.length > 1 && (
          <label className="text-xs text-slate-600 flex items-center gap-1.5">
            Profile
            <select
              value={profileFilter}
              onChange={(e) => setProfileFilter(e.target.value)}
              className="rounded-lg border border-slate-200 bg-white px-2 py-1 text-xs"
            >
              <option value="all">All profiles</option>
              {profiles.map((profile) => (
                <option key={profile.id} value={profile.id}>{profile.name}</option>
              ))}
            </select>
          </label>
        )}
      </div>
      {error && <p className="text-xs text-rose-600">Activity could not be loaded: {error}</p>}
      {!error && shown.length === 0 && <p className="text-sm text-slate-500">Nothing yet.</p>}
      <ol className="divide-y divide-slate-100 text-sm">
        {shown.map((entry) => (
          <li key={entry.id} className="flex flex-wrap items-baseline justify-between gap-2 py-2">
            <span className={entry.action === 'pin_failed' || entry.action === 'failed' ? 'text-rose-700 font-medium' : 'text-slate-800'}>
              {LABELS[entry.action] || entry.action}
              {describe(entry) && <span className="text-slate-500"> · {describe(entry)}</span>}
              {showUser && <span className="ml-1 font-mono text-[11px] text-slate-400">{String(entry.uid).slice(0, 8)}</span>}
            </span>
            <time className="font-mono text-[11px] text-slate-500">
              {entry.at ? new Date(entry.at * 1000).toLocaleString() : ''}
            </time>
          </li>
        ))}
      </ol>
    </section>
  )
}

/** The most recent weekly digest, as stored by the Monday job. */
export function DigestCard({ uid }) {
  const [digests, setDigests] = useState([])
  useEffect(() => onLatestDigest(uid, setDigests), [uid])
  const digest = digests[0]

  return (
    <section className="glass-card rounded-2xl p-6">
      <h2 className="text-lg font-bold text-slate-900 flex items-center gap-2 mb-1">
        <Mail className="h-5 w-5 text-indigo-600" />
        Weekly digest
      </h2>
      <p className="text-xs text-slate-500 mb-4">Generated every Monday and emailed when the service has mail settings.</p>
      {!digest ? (
        <p className="text-sm text-slate-500">No digest yet. The first one arrives on the Monday after your first upload.</p>
      ) : (
        <dl className="grid grid-cols-2 gap-3 text-sm">
          <div>
            <dt className="text-[11px] uppercase tracking-wider text-slate-500">Week ending</dt>
            <dd className="font-semibold text-slate-900">{digest.week_ending}</dd>
          </div>
          <div>
            <dt className="text-[11px] uppercase tracking-wider text-slate-500">Uploads</dt>
            <dd className="font-semibold text-slate-900">{digest.uploads}</dd>
          </div>
          <div>
            <dt className="text-[11px] uppercase tracking-wider text-slate-500">Approved by you</dt>
            <dd className="font-semibold text-slate-900">{digest.approvals}</dd>
          </div>
          <div>
            <dt className="text-[11px] uppercase tracking-wider text-slate-500">Wrong PIN attempts</dt>
            <dd className={`font-semibold ${digest.pin_failures ? 'text-rose-700' : 'text-slate-900'}`}>{digest.pin_failures}</dd>
          </div>
          <div className="col-span-2">
            <dt className="text-[11px] uppercase tracking-wider text-slate-500">Findings</dt>
            <dd className="text-slate-800">
              {Object.entries(digest.findings || {}).map(([reason, n]) => `${reason}: ${n}`).join(', ') || 'none'}
            </dd>
          </div>
        </dl>
      )}
    </section>
  )
}
