import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import {
  EmailAuthProvider,
  GoogleAuthProvider,
  createUserWithEmailAndPassword,
  reauthenticateWithCredential,
  reauthenticateWithPopup,
  onAuthStateChanged,
  sendEmailVerification,
  sendPasswordResetEmail,
  signInWithEmailAndPassword,
  signInWithPopup,
  signOut,
  updatePassword,
  updateProfile,
} from 'firebase/auth'
import { doc, getDoc, setDoc } from 'firebase/firestore'
import { auth, db, isFirebaseConfigured } from '../firebase/config.js'
import { defaultPolicy } from '../data/mockData.js'
import { ensureUserDocument } from '../lib/adminStorage.js'
import * as api from '../lib/aiClient.js'
import { activeKey, cleanProfile, createSessionLoader, emptySession, normalizeProfiles, profileKey } from '../lib/accountSession.js'

const AuthContext = createContext(null)

const googleProvider = new GoogleAuthProvider()
googleProvider.setCustomParameters({ prompt: 'select_account' })

/** Claims and API account state (PIN flags, usage, limits) for one user. */
async function loadAccount(firebaseUser) {
  const token = await firebaseUser.getIdTokenResult().catch(() => null)
  const admin = token?.claims?.admin === true
  let me = {}
  if (api.aiMode === 'jobs' && api.aiBaseUrl) {
    me = await api.getMe(firebaseUser).catch((error) => {
      console.warn('Could not load account state from the PurePlay API:', error)
      return {}
    })
  }
  return { uid: firebaseUser.uid, admin, pins: me.pins || {}, usage: me.usage ?? null, limits: me.limits ?? null }
}

export function AuthProvider({ children }) {
  const [session, setSession] = useState(() => ({ ...emptySession(), loading: true }))
  const [loadedAccount, setAccount] = useState(null)
  const { user, profiles, activeProfileId, loading } = session

  useEffect(() => {
    const loader = createSessionLoader({
      storage: localStorage,
      publish: setSession,
      readProfiles: async (uid) => {
        if (!db) throw new Error('Firebase is not configured')
        const snapshot = await getDoc(doc(db, 'users', uid))
        if (snapshot.exists()) return snapshot.data().profiles
        // Accounts made while the database was unavailable have no record yet; without
        // one, the rules refuse every later profile save.
        const current = auth?.currentUser
        if (current?.uid === uid) {
          await ensureUserDocument({
            uid, email: current.email,
            displayName: current.displayName || current.email?.split('@')[0],
          }).catch((error) => console.error('Could not create the account record:', error))
        }
        return undefined
      },
      onError: (error) => console.error('Could not load account profiles:', error),
    })
    const unsubscribe = auth
      ? onAuthStateChanged(auth, (firebaseUser) => { void loader.load(firebaseUser) })
      : (() => { void loader.load(null); return () => {} })()
    return () => { loader.cancel(); unsubscribe() }
  }, [])

  // Role comes from the server-signed custom claim; PIN state from the API.
  const refreshAccount = useCallback(async (firebaseUser = auth?.currentUser) => {
    if (firebaseUser) setAccount(await loadAccount(firebaseUser))
  }, [])

  useEffect(() => {
    if (loading || !user) return undefined
    let active = true
    loadAccount(user).then((loaded) => {
      if (active) setAccount(loaded)
    })
    return () => {
      active = false
    }
  }, [user, loading])

  // Account state only counts for the user it was loaded for.
  const account = loadedAccount && loadedAccount.uid === user?.uid
    ? { ...loadedAccount, ready: true }
    : { admin: false, pins: {}, usage: null, limits: null, ready: !user }

  useEffect(() => {
    if (loading || !user || !session.dirty || auth?.currentUser?.uid !== user.uid) return
    const clean = profiles.map(cleanProfile)
    localStorage.setItem(profileKey(user.uid), JSON.stringify(clean))
    localStorage.setItem(activeKey(user.uid), activeProfileId || '')
    // Never write cached profiles over an account whose cloud read failed.
    if (db && session.canSaveRemote) {
      setDoc(doc(db, 'users', user.uid), { profiles: clean }, { merge: true })
        .catch((error) => console.error('Could not save account profiles:', error))
    }
  }, [session, loading, user, profiles, activeProfileId])

  const setProfiles = (update) => setSession((previous) => {
    if (!previous.user || previous.loading) return previous
    const next = typeof update === 'function' ? update(previous.profiles) : update
    return { ...previous, profiles: next, dirty: true }
  })
  const setActiveProfileId = (id) => setSession((previous) => {
    if (!previous.user || previous.loading || !previous.profiles.some((p) => p.id === id)) return previous
    return { ...previous, activeProfileId: id, dirty: true }
  })

  const role = user ? (account.admin ? 'admin' : 'guardian') : null
  const activeProfile = useMemo(
    () => profiles.find((profile) => profile.id === activeProfileId) ?? null,
    [activeProfileId, profiles],
  )
  const guardianProfile = profiles.find((p) => p.type === 'guardian') ?? null
  const hasPin = (profileId) => Boolean(account.pins[profileId])
  const isRestricted = (profile) => profile?.type === 'child' || profile?.type === 'teen'

  /** Which profile's PIN unlocks a switch, or null when none is needed. */
  const pinProfileFor = (target) => {
    if (!target || target.id === activeProfile?.id) return null
    if (hasPin(target.id)) return target
    if (target.type === 'guardian' && isRestricted(activeProfile)) return target
    if (isRestricted(activeProfile) && hasPin(activeProfile.id)) return activeProfile
    return null
  }

  const signUp = async (email, password, displayName = '') => {
    if (!auth) throw new Error('Firebase is not configured')
    const response = await createUserWithEmailAndPassword(auth, email, password)
    if (displayName) {
      await updateProfile(response.user, { displayName })
      setSession((previous) => previous.user?.uid === response.user.uid && !previous.loading
        ? { ...previous, profiles: normalizeProfiles(response.user, previous.profiles).profiles, dirty: true }
        : previous)
    }
    await ensureUserDocument({
      uid: response.user.uid, email: response.user.email,
      displayName: displayName || email.split('@')[0],
    })
    try { await sendEmailVerification(response.user) }
    catch (error) { console.warn('Verification email could not be sent:', error) }
    return response
  }

  const logIn = async (email, password) => {
    if (!auth) throw new Error('Firebase is not configured')
    return signInWithEmailAndPassword(auth, email, password)
  }
  const logOut = async () => {
    if (auth) await signOut(auth)
  }
  const resetPassword = (email) => {
    if (!auth) throw new Error('Firebase is not configured')
    return sendPasswordResetEmail(auth, email)
  }
  /** Change the password of an email/password account (report FR-1.2). */
  const changePassword = async (currentPassword, newPassword) => {
    const current = auth?.currentUser
    if (!current?.email) throw new Error('Sign in first')
    if (!current.providerData.some((p) => p.providerId === 'password')) {
      throw new Error('This account signs in with Google; change the password in your Google account.')
    }
    if (String(newPassword).length < 6) throw new Error('The new password must have at least 6 characters.')
    await reauthenticateWithCredential(current, EmailAuthProvider.credential(current.email, currentPassword))
    await updatePassword(current, newPassword)
  }

  /** Forgot PIN: confirm the account password (or Google), then clear every household PIN. */
  const resetPins = async (password = '') => {
    const current = auth?.currentUser
    if (!current) throw new Error('Sign in first')
    if (current.providerData.some((p) => p.providerId === 'password')) {
      if (!password) throw new Error('Enter your account password.')
      try {
        await reauthenticateWithCredential(current, EmailAuthProvider.credential(current.email, password))
      } catch (error) {
        throw new Error(['auth/wrong-password', 'auth/invalid-credential'].includes(error.code)
          ? 'That password is not correct.' : 'Could not confirm your password. Try again.')
      }
    } else {
      await reauthenticateWithPopup(current, googleProvider)
    }
    await current.getIdToken(true) // carry the new sign-in time to the server
    await api.resetPins(current)
    await refreshAccount()
  }

  /** Display name and weekly-digest preference; the only account fields the browser may write. */
  const updateAccount = async ({ displayName, digestOptOut }) => {
    const current = auth?.currentUser
    if (!current || !db) throw new Error('Sign in first')
    const fields = {}
    if (typeof displayName === 'string' && displayName.trim()) {
      await updateProfile(current, { displayName: displayName.trim() })
      fields.display_name = displayName.trim()
    }
    if (typeof digestOptOut === 'boolean') fields.digest_opt_out = digestOptOut
    if (Object.keys(fields).length) await setDoc(doc(db, 'users', current.uid), fields, { merge: true })
  }

  const readAccountSettings = useCallback(async () => {
    const current = auth?.currentUser
    if (!current || !db) return { digestOptOut: false }
    const snapshot = await getDoc(doc(db, 'users', current.uid))
    return { digestOptOut: snapshot.exists() && snapshot.data().digest_opt_out === true }
  }, [])

  const resendVerification = async () => {
    if (!auth?.currentUser) throw new Error('Sign in first')
    await sendEmailVerification(auth.currentUser)
  }
  const signInWithGoogle = async () => {
    if (!auth) throw new Error('Firebase is not configured')
    const response = await signInWithPopup(auth, googleProvider)
    await ensureUserDocument({
      uid: response.user.uid, email: response.user.email,
      displayName: response.user.displayName || response.user.email?.split('@')[0],
    })
    return response
  }

  /** Set or change a profile PIN. Needs the guardian PIN once one exists. */
  const updateProfilePin = async (profileId, newPin, currentGuardianPin = '') => {
    const cleanPin = String(newPin || '').replace(/\D/g, '').slice(0, 6)
    try {
      if (cleanPin) await api.setPin(user, profileId, cleanPin, currentGuardianPin)
      else await api.clearPin(user, profileId, currentGuardianPin)
      await refreshAccount()
      return { success: true }
    } catch (error) {
      return { success: false, error: error.message }
    }
  }

  /** Switch profile. PINs are checked by the API (hashed, with lockout). */
  const switchProfile = async (profileId, pin = '') => {
    const target = profiles.find((p) => p.id === profileId)
    if (!target) return { success: false, error: 'Profile not found' }
    const lock = pinProfileFor(target)
    if (lock) {
      if (!/^\d{4,6}$/.test(pin)) return { success: false, error: 'Enter a 4-6 digit PIN.' }
      try {
        if (lock.type === 'guardian' && !hasPin(lock.id)) {
          // First unlock in a household without a guardian PIN: this becomes the PIN.
          await api.setPin(user, lock.id, pin)
          await refreshAccount()
        } else {
          await api.verifyPin(user, lock.id, pin)
        }
      } catch (error) {
        return { success: false, error: error.status === 403 ? 'Incorrect PIN' : error.message }
      }
    }
    setActiveProfileId(profileId)
    return { success: true }
  }

  const createProfile = ({ name, type, policy }) => {
    if (!user || loading) throw new Error('Sign in before creating a profile')
    const newProfile = {
      id: crypto.randomUUID(),
      name,
      type,
      policy: policy ?? defaultPolicy,
      createdAt: new Date().toISOString(),
    }
    setProfiles((prev) => [...prev, newProfile])
    if (!activeProfileId || profiles.length === 0) setActiveProfileId(newProfile.id)
    return newProfile
  }

  const updateProfilePolicy = (profileId, policy) => {
    setProfiles((prev) => prev.map((p) => (p.id === profileId ? { ...p, policy: { ...p.policy, ...policy } } : p)))
  }

  const deleteProfile = (profileId) => {
    if (profiles.find((p) => p.id === profileId)?.isPrimary) return
    setProfiles((prev) => prev.filter((p) => p.id !== profileId))
    if (activeProfileId === profileId) {
      const remaining = profiles.filter((p) => p.id !== profileId)
      setActiveProfileId(remaining.length > 0 ? remaining[0].id : null)
    }
  }

  const value = {
    user,
    role,
    isFirebaseConfigured,
    loading: loading || (Boolean(user) && !account.ready),
    profiles,
    activeProfile,
    activeProfileId,
    guardianProfile,
    usage: account.usage,
    limits: account.limits,
    hasPin,
    needsPinFor: (profile) => Boolean(pinProfileFor(profile)),
    refreshAccount,
    switchProfile,
    updateProfilePin,
    updateProfilePolicy,
    signUp,
    logIn,
    logOut,
    resetPassword,
    resendVerification,
    changePassword,
    resetPins,
    updateAccount,
    readAccountSettings,
    signInWithGoogle,
    createProfile,
    deleteProfile,
  }

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

// The provider and its consumer hook intentionally share the same context.
// eslint-disable-next-line react-refresh/only-export-components
export const useAuth = () => useContext(AuthContext)
