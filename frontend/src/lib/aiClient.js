// Browser client for the PurePlay API. Videos go straight to the processing
// service in 8 MB parts; every safety decision is made by the API.
const configuredMode = import.meta.env.VITE_AI_API_MODE
export const aiBaseUrl = (import.meta.env.VITE_AI_API_URL ||
  (import.meta.env.DEV && configuredMode !== 'jobs' ? 'http://127.0.0.1:8000' : '')).replace(/\/$/, '')
export const aiMode = configuredMode || (aiBaseUrl.includes('.modal.run') ? 'jobs' : 'local')

export const MAX_UPLOAD_BYTES = 1024 * 1024 * 1024
export const ALLOWED_EXTENSIONS = ['.mp4', '.webm', '.avi', '.mkv']
const RESUME_KEY = 'pureplay_resumable_upload'

export class ApiError extends Error {
  constructor(message, status) {
    super(message)
    this.status = status
  }
}

function requireBase() {
  if (!aiBaseUrl) {
    throw new Error('Set VITE_AI_API_URL in .env.local and restart the frontend, or set it in Vercel and redeploy.')
  }
}

/** Absolute URL for a relative API path such as /api/media/<id>?token=... */
export function apiUrl(path) {
  if (!path) return ''
  return new URL(path, `${aiBaseUrl}/`).href
}

async function bearer(user) {
  if (!user?.getIdToken) throw new Error('Sign in with your PurePlay account first.')
  return `Bearer ${await user.getIdToken()}`
}

export async function apiRequest(user, path, { method = 'GET', body, headers = {}, signal, raw } = {}) {
  requireBase()
  let response
  try {
    response = await fetch(`${aiBaseUrl}${path}`, {
      method, signal, body: raw ?? (body === undefined ? undefined : JSON.stringify(body)),
      headers: {
        Authorization: await bearer(user),
        ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
        ...headers,
      },
    })
  } catch (error) {
    if (error.name === 'AbortError') throw error
    throw new Error('Cannot reach the PurePlay service. Check your connection and try again.')
  }
  const data = await response.json().catch(() => ({}))
  if (!response.ok) {
    const detail = typeof data.detail === 'string' ? data.detail
      : Array.isArray(data.detail) ? 'Some values are out of range.' : `Request failed (${response.status})`
    throw new ApiError(detail, response.status)
  }
  return data
}

function delay(ms, signal) {
  return new Promise((resolve, reject) => {
    const abort = () => {
      clearTimeout(timer)
      reject(new DOMException('Cancelled', 'AbortError'))
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', abort)
      resolve()
    }, ms)
    if (signal?.aborted) abort()
    else signal?.addEventListener('abort', abort, { once: true })
  })
}

async function sha256Hex(buffer) {
  const digest = await crypto.subtle.digest('SHA-256', buffer)
  return [...new Uint8Array(digest)].map((byte) => byte.toString(16).padStart(2, '0')).join('')
}

function fileKey(file, profileId, mode) {
  return [file.name, file.size, file.lastModified, profileId, mode].join('|')
}

/** Upload a file in parts, resuming an earlier interrupted upload of the same file. */
async function resumableUpload({ user, file, profileId, mode, title, onProgress, signal }) {
  const key = fileKey(file, profileId, mode)
  let saved = null
  try { saved = JSON.parse(localStorage.getItem(RESUME_KEY) || 'null') } catch { saved = null }
  let upload = null
  if (saved?.key === key) {
    upload = await apiRequest(user, `/api/uploads/${saved.uploadId}`, { signal }).catch(() => null)
  }
  if (!upload) {
    upload = await apiRequest(user, '/api/uploads', {
      method: 'POST', signal,
      body: { filename: file.name, size: file.size, profile_id: profileId, mode, title },
    })
    upload.part_count = Math.ceil(file.size / upload.part_bytes)
    localStorage.setItem(RESUME_KEY, JSON.stringify({ key, uploadId: upload.upload_id }))
  }
  const received = new Set(upload.received)
  const total = upload.part_count
  const report = () => onProgress?.(Math.round(received.size / total * 100), received.size, total)
  report()
  for (let number = 0; number < total; number += 1) {
    if (received.has(number)) continue
    const part = await file.slice(number * upload.part_bytes, (number + 1) * upload.part_bytes).arrayBuffer()
    const checksum = await sha256Hex(part)
    for (let attempt = 1; ; attempt += 1) {
      try {
        await apiRequest(user, `/api/uploads/${upload.upload_id}/parts/${number}`, {
          method: 'PUT', raw: part, signal,
          headers: { 'Content-Type': 'application/octet-stream', 'X-Part-SHA256': checksum },
        })
        break
      } catch (error) {
        if (error.name === 'AbortError' || attempt >= 4 || (error.status && error.status < 500 && error.status !== 400)) throw error
        await delay(1000 * attempt, signal)
      }
    }
    received.add(number)
    report()
  }
  const submitted = await apiRequest(user, `/api/uploads/${upload.upload_id}/complete`, { method: 'POST', signal })
  localStorage.removeItem(RESUME_KEY)
  return submitted
}

function localUpload(url, file, onProgress, signal) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    const form = new FormData()
    form.append('video', file)
    xhr.open('POST', url)
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress?.(Math.round(event.loaded / event.total * 100))
    }
    xhr.onload = () => {
      let data = {}
      try { data = JSON.parse(xhr.responseText) } catch { data = {} }
      if (xhr.status < 200 || xhr.status >= 300) reject(new Error(data.detail || `Upload failed (${xhr.status})`))
      else resolve(data)
    }
    xhr.onerror = () => reject(new Error('Cannot reach the local AI service on 127.0.0.1:8000.'))
    signal?.addEventListener('abort', () => xhr.abort(), { once: true })
    xhr.onabort = () => reject(new DOMException('Upload cancelled', 'AbortError'))
    xhr.send(form)
  })
}

/**
 * Upload and process a video. Resolves with the job result; the API also
 * writes the video record to Firestore, so the dashboards update by themselves.
 */
export async function analyzeVideo({ file, user, profileId, mode = 'blur', title = '', onProgress, onStatus, signal }) {
  requireBase()
  if (aiMode === 'local') {
    const run = await localUpload(`${aiBaseUrl}/api/samples/run?mode=${mode}`, file, onProgress, signal)
    for (const deadline = Date.now() + 2 * 60 * 60 * 1000; Date.now() < deadline;) {
      const response = await fetch(`${aiBaseUrl}/api/samples/runs/${run.run_id}`, { signal })
      const state = await response.json()
      if (state.status === 'failed') throw new Error(state.error || 'Local processing failed.')
      if (state.status === 'complete') return state.result
      onStatus?.(state.message || 'Processing…', state.progress)
      await delay(1500, signal)
    }
    throw new Error('Local processing exceeded the 2-hour limit.')
  }
  const submitted = await resumableUpload({ user, file, profileId, mode, title, onProgress, signal })
  onStatus?.('Video queued. A processing worker is starting.', 0)
  for (const deadline = Date.now() + 2 * 60 * 60 * 1000; Date.now() < deadline;) {
    await delay(4000, signal)
    const job = await apiRequest(user, `/api/jobs/${submitted.job_id}`, { signal })
    if (job.status === 'failed') throw new Error(job.error || 'Processing failed.')
    if (job.status === 'complete') return { ...job.result, job_id: submitted.job_id }
    onStatus?.(job.message || (job.status === 'processing' ? 'Processing…' : 'Waiting for a worker…'), job.percent ?? 0)
  }
  throw new Error('Processing exceeded the 2-hour limit. Check the dashboard later.')
}

export function hasResumableUpload(file, profileId, mode) {
  try {
    return JSON.parse(localStorage.getItem(RESUME_KEY) || 'null')?.key === fileKey(file, profileId, mode)
  } catch {
    return false
  }
}

// ---------------------------------------------------------------- account and PINs
export const getMe = (user) => apiRequest(user, '/api/me')
export const verifyPin = (user, profileId, pin) =>
  apiRequest(user, '/api/pins/verify', { method: 'POST', body: { profile_id: profileId, pin } })
export const setPin = (user, profileId, pin, currentGuardianPin = '') =>
  apiRequest(user, '/api/pins/set', {
    method: 'POST', body: { profile_id: profileId, pin, current_guardian_pin: currentGuardianPin },
  })
/** Forgot PIN: needs a sign-in from the last 5 minutes (see AuthContext.resetPins). */
export const resetPins = (user) => apiRequest(user, '/api/pins/reset', { method: 'POST' })
export const clearPin = (user, profileId, currentGuardianPin = '') =>
  apiRequest(user, '/api/pins/clear', {
    method: 'POST', body: { profile_id: profileId, current_guardian_pin: currentGuardianPin },
  })

// ---------------------------------------------------------------- guardian review
export const approveVideo = (user, id) => apiRequest(user, `/api/videos/${id}/approve`, { method: 'POST' })
export const unapproveVideo = (user, id) => apiRequest(user, `/api/videos/${id}/unapprove`, { method: 'POST' })
export const deleteVideo = (user, id) => apiRequest(user, `/api/jobs/${id}`, { method: 'DELETE' })

// ---------------------------------------------------------------- administrator
// Every administrator override records who made it and why (report FR-2.3).
export const adminSetSuspended = (user, uid, suspended, reason = '') =>
  apiRequest(user, `/api/admin/users/${uid}/suspend`, { method: 'POST', body: { suspended, reason } })
export const adminSetRole = (user, uid, admin, reason = '') =>
  apiRequest(user, `/api/admin/users/${uid}/admin`, { method: 'POST', body: { admin, reason } })
export const adminSetVideoStatus = (user, id, status, reason = '') =>
  apiRequest(user, `/api/admin/videos/${id}/status`, { method: 'POST', body: { status, reason } })
export const adminDeleteVideo = (user, id, reason = '') =>
  apiRequest(user, `/api/admin/videos/${id}?reason=${encodeURIComponent(reason)}`, { method: 'DELETE' })
export const adminSaveSettings = (user, settings) =>
  apiRequest(user, '/api/admin/settings', { method: 'PUT', body: settings })
