// Firestore reads for the dashboards, and writes routed through the PurePlay API.
// The browser cannot change video status, approvals, suspension or settings
// directly: firestore.rules only allow it to read its own records and edit its
// own profile list. There is no sample or offline data.
import {
  collection, doc, getDoc, limit, onSnapshot, orderBy, query, setDoc, where,
} from 'firebase/firestore'
import { auth, db } from '../firebase/config.js'
import * as api from './aiClient.js'

export const USERS_COLLECTION = 'users'
export const VIDEOS_COLLECTION = 'videos'
export const DEFAULT_SETTINGS = { nsfwThreshold: 0.72, profanityThreshold: 0.58 }

function currentUser() {
  if (!auth?.currentUser) throw new Error('Sign in again to continue.')
  return auth.currentUser
}

function listen(q, callback, onError) {
  if (!db) {
    callback([])
    return () => {}
  }
  return onSnapshot(
    q,
    (snapshot) => callback(snapshot.docs.map((d) => ({ ...d.data(), id: d.id }))),
    (error) => {
      console.warn('Firestore listener error:', error)
      onError?.(error)
      callback([])
    },
  )
}

// ─── users ────────────────────────────────────────────────────────────────────
/** Create the signed-in user's own record. Role and suspension are server-managed. */
export async function ensureUserDocument({ uid, email, displayName }) {
  if (!uid || !db) return null
  const ref = doc(db, USERS_COLLECTION, uid)
  const existing = await getDoc(ref)
  if (existing.exists()) return existing.data()
  const record = {
    id: uid, uid, email: email ?? '', display_name: displayName ?? email?.split('@')[0] ?? '',
    role: 'guardian', suspended: false, created_at: new Date().toISOString(),
  }
  await setDoc(ref, record)
  return record
}

export function onUsersSnapshot(callback, onError) {
  if (!db) return listen(null, callback)
  return listen(query(collection(db, USERS_COLLECTION), orderBy('created_at', 'desc')), callback, onError)
}

export const setUserSuspended = (userId, suspended, reason) => api.adminSetSuspended(currentUser(), userId, suspended, reason)
export const setUserAdmin = (userId, admin, reason) => api.adminSetRole(currentUser(), userId, admin, reason)

// ─── videos ───────────────────────────────────────────────────────────────────
export function onVideosSnapshot(callback, onError) {
  if (!db) return listen(null, callback)
  return listen(query(collection(db, VIDEOS_COLLECTION), orderBy('uploaded_at', 'desc')), callback, onError)
}

export function onUserVideosSnapshot(userId, callback, onError) {
  if (!db || !userId) {
    callback([])
    return () => {}
  }
  return listen(query(collection(db, VIDEOS_COLLECTION), where('user_id', '==', userId),
    orderBy('uploaded_at', 'desc')), callback, onError)
}

/** Owner approval after review; the API refuses unverified or flagged output. */
export const approveVideo = (videoId) => api.approveVideo(currentUser(), videoId)
export const unapproveVideo = (videoId) => api.unapproveVideo(currentUser(), videoId)
export const deleteVideo = (videoId) => api.deleteVideo(currentUser(), videoId)

/** Administrator moderation. */
export const flagVideo = (videoId, reason) => api.adminSetVideoStatus(currentUser(), videoId, 'Flagged', reason)
export const unflagVideo = (videoId, reason) => api.adminSetVideoStatus(currentUser(), videoId, 'Pending', reason)
export const adminApproveVideo = (videoId, reason) => api.adminSetVideoStatus(currentUser(), videoId, 'Approved', reason)
export const adminDeleteVideo = (videoId, reason) => api.adminDeleteVideo(currentUser(), videoId, reason)

/** Ask an administrator why; null when they cancel. `required` refuses an empty answer. */
export function askReason(question, required = false) {
  for (;;) {
    const answer = window.prompt(`${question}\n\nReason (saved in the activity log):`)
    if (answer === null) return null
    if (answer.trim() || !required) return answer.trim()
  }
}

// ─── activity and digests ─────────────────────────────────────────────────────
export function onActivitySnapshot(userId, callback, onError, count = 20) {
  if (!db) return listen(null, callback)
  const base = collection(db, 'activity')
  const q = userId
    ? query(base, where('uid', '==', userId), orderBy('at', 'desc'), limit(count))
    : query(base, orderBy('at', 'desc'), limit(count))
  return listen(q, callback, onError)
}

export function onLatestDigest(userId, callback) {
  if (!db || !userId) return listen(null, callback)
  return listen(query(collection(db, 'digests'), where('uid', '==', userId),
    orderBy('created_at', 'desc'), limit(1)), callback)
}

// ─── aggregation helpers ──────────────────────────────────────────────────────
export function computeMetrics(videos) {
  const count = (status) => videos.filter((v) => v.status === status).length
  return {
    total: videos.length, flagged: count('Flagged'), approved: count('Approved'),
    pending: count('Pending'), processing: count('Processing'), failed: count('Failed'),
  }
}

export function aggregateViolationsByUser(videos) {
  const map = new Map()
  for (const v of videos) {
    const key = v.user_email || v.user_id
    const entry = map.get(key) ?? {
      userId: v.user_id, userEmail: v.user_email, totalVideos: 0,
      flaggedCount: 0, approvedCount: 0, pendingCount: 0,
    }
    entry.totalVideos += 1
    if (v.status === 'Flagged') entry.flaggedCount += 1
    else if (v.status === 'Approved') entry.approvedCount += 1
    else entry.pendingCount += 1
    map.set(key, entry)
  }
  return [...map.values()].sort((a, b) => b.flaggedCount - a.flaggedCount)
}

// ─── platform settings ────────────────────────────────────────────────────────
export async function getGlobalModerationSettings() {
  if (!db) return { ...DEFAULT_SETTINGS }
  const snapshot = await getDoc(doc(db, 'settings', 'moderation'))
  return { ...DEFAULT_SETTINGS, ...(snapshot.exists() ? snapshot.data() : {}) }
}

export const saveGlobalModerationSettings = (settings) =>
  api.adminSaveSettings(currentUser(), {
    nsfwThreshold: Number(settings.nsfwThreshold), profanityThreshold: Number(settings.profanityThreshold),
  })
