import { useState } from 'react'
import { motion as Motion, AnimatePresence } from 'framer-motion'
import { User, Lock, ChevronDown, Check } from 'lucide-react'
import { useAuth } from '../context/AuthContext.jsx'

export default function ProfileSwitcher() {
  const { profiles, activeProfile, switchProfile, hasPin, needsPinFor, resetPins, user } = useAuth()
  const [busy, setBusy] = useState(false)
  const [isOpen, setIsOpen] = useState(false)
  const [pendingProfile, setPendingProfile] = useState(null)
  const [pin, setPin] = useState('')
  const [error, setError] = useState('')
  const [forgot, setForgot] = useState(false)
  const [password, setPassword] = useState('')
  const [notice, setNotice] = useState('')
  const usesPassword = user?.providerData?.some((p) => p.providerId === 'password') ?? true

  const closePin = () => {
    setPendingProfile(null)
    setPin('')
    setError('')
    setForgot(false)
    setPassword('')
    setNotice('')
  }

  const handleSwitch = async (profile) => {
    if (profile.id === activeProfile?.id) {
      setIsOpen(false)
      return
    }
    // PIN rules (checked by the API): leaving a Child/Teen profile for the
    // Guardian profile, a target with its own PIN, or leaving a locked profile.
    if (needsPinFor(profile)) {
      closePin()
      setPendingProfile(profile)
    } else {
      await switchProfile(profile.id)
      setIsOpen(false)
    }
  }

  const confirmPin = async () => {
    if (!pendingProfile || busy) return
    setBusy(true)
    const result = await switchProfile(pendingProfile.id, pin)
    setBusy(false)
    if (result.success) {
      closePin()
      setIsOpen(false)
    } else {
      setError(result.error || 'Incorrect PIN')
    }
  }

  // Forgot PIN: the account password (or Google) proves the guardian; a child does not know it.
  const confirmReset = async () => {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      await resetPins(password)
      setForgot(false)
      setPassword('')
      setPin('')
      setNotice('PIN reset. Choose a new 4-6 digit PIN to continue.')
    } catch (reason) {
      setError(reason.message || 'Could not reset the PIN')
    } finally {
      setBusy(false)
    }
  }

  if (profiles.length === 0) return null
  // A guardian unlock with no PIN stored yet sets the PIN (business rule BR-02).
  const guardian = profiles.find((p) => p.type === 'guardian')
  const creating = Boolean(pendingProfile?.type === 'guardian' && guardian && !hasPin(guardian.id))

  let heading = 'Enter Security PIN'
  let hint = pendingProfile?.type === 'guardian'
    ? 'Guardian passcode required'
    : `Restricted access for ${pendingProfile?.name}`
  if (forgot) {
    heading = 'Reset the PIN'
    hint = usesPassword
      ? 'Confirm your account password. Every profile PIN is cleared.'
      : 'Confirm with your Google account. Every profile PIN is cleared.'
  } else if (creating) {
    heading = 'Create a guardian PIN'
    hint = 'No PIN is set yet. The 4-6 digits you enter become your guardian PIN.'
  }

  return (
    <div className="relative">
      <button
        onClick={() => setIsOpen(!isOpen)}
        className="flex items-center gap-2 rounded-xl bg-white border border-slate-200 px-3.5 py-1.5 text-xs text-slate-700 shadow-xs hover:bg-slate-50 hover:border-slate-300 transition-all"
      >
        <div className={`h-2 w-2 rounded-full ${activeProfile?.type === 'child' ? 'bg-amber-500' : activeProfile?.type === 'teen' ? 'bg-amber-600' : 'bg-emerald-500'}`} />
        <span className="font-semibold">{activeProfile?.name || 'Select Profile'}</span>
        <ChevronDown className={`h-3.5 w-3.5 text-slate-400 transition-transform ${isOpen ? 'rotate-180' : ''}`} />
      </button>

      <AnimatePresence>
        {isOpen && (
          <>
            <div className="fixed inset-0 z-40" onClick={() => setIsOpen(false)} />
            <Motion.div
              initial={{ opacity: 0, y: 6, scale: 0.98 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: 6, scale: 0.98 }}
              className="absolute right-0 mt-2 z-50 w-64 rounded-2xl bg-white border border-slate-200 shadow-xl backdrop-blur-2xl p-2"
            >
              {!pendingProfile ? (
                <div className="space-y-1">
                  <p className="px-3 py-1.5 text-[10px] font-bold uppercase tracking-wider text-slate-400 font-mono">Switch Profile</p>
                  {profiles.map((profile) => (
                    <button
                      key={profile.id}
                      onClick={() => handleSwitch(profile)}
                      className={`w-full flex items-center justify-between px-3 py-2 rounded-xl transition-colors ${
                        activeProfile?.id === profile.id ? 'bg-indigo-50 text-indigo-700 font-semibold' : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                      }`}
                    >
                      <div className="flex items-center gap-3">
                        <User size={16} className={profile.type === 'child' ? 'text-amber-500' : profile.type === 'teen' ? 'text-amber-600' : 'text-emerald-600'} />
                        <div className="text-left">
                          <p className="text-sm font-semibold">{profile.name}</p>
                          <p className="text-[10px] opacity-70 uppercase font-mono">{profile.type}</p>
                        </div>
                      </div>
                      {activeProfile?.id === profile.id && <Check size={14} className="text-indigo-600" />}
                      {hasPin(profile.id) && <Lock size={12} className="opacity-40" />}
                    </button>
                  ))}
                </div>
              ) : (
                <div className="p-4 space-y-4">
                  <div className="text-center">
                    <Lock className="mx-auto h-8 w-8 text-indigo-600 mb-2" />
                    <h3 className="text-sm font-bold text-slate-900">{heading}</h3>
                    <p className="text-xs text-slate-500">{hint}</p>
                  </div>
                  {notice && <p className="text-[11px] text-emerald-700 text-center font-medium">{notice}</p>}
                  {forgot ? (
                    <form
                      onSubmit={(e) => {
                        e.preventDefault()
                        confirmReset()
                      }}
                      className="space-y-3"
                    >
                      {usesPassword && (
                        <>
                          <label htmlFor="pin-reset-password" className="sr-only">Account password</label>
                          <input
                            id="pin-reset-password"
                            type="password"
                            autoComplete="current-password"
                            autoFocus
                            value={password}
                            onChange={(e) => {
                              setPassword(e.target.value)
                              setError('')
                            }}
                            className="w-full bg-slate-50 border border-slate-200 rounded-lg px-3 py-2 text-sm text-slate-900 focus:border-indigo-500 focus:bg-white focus:outline-none"
                            placeholder="Account password"
                          />
                        </>
                      )}
                      {error && <p className="text-[11px] text-rose-600 text-center font-medium">{error}</p>}
                      <div className="flex gap-2">
                        <button
                          type="button"
                          onClick={() => {
                            setForgot(false)
                            setPassword('')
                            setError('')
                          }}
                          className="btn-secondary flex-1 text-xs py-1.5"
                        >
                          Back
                        </button>
                        <button
                          type="submit"
                          disabled={(usesPassword && !password) || busy}
                          className="btn-primary flex-1 text-xs py-1.5 disabled:opacity-50"
                        >
                          {busy ? 'Checking…' : usesPassword ? 'Reset PIN' : 'Confirm with Google'}
                        </button>
                      </div>
                    </form>
                  ) : (
                    <form
                      onSubmit={(e) => {
                        e.preventDefault()
                        confirmPin()
                      }}
                      className="space-y-4"
                    >
                      <label htmlFor="profile-pin" className="sr-only">PIN</label>
                      <input
                        id="profile-pin"
                        type="password"
                        inputMode="numeric"
                        pattern="[0-9]*"
                        maxLength={6}
                        autoFocus
                        value={pin}
                        onChange={(e) => {
                          const val = e.target.value.replace(/\D/g, '').slice(0, 6)
                          setPin(val)
                          setError('')
                        }}
                        className="w-full bg-slate-50 border border-slate-200 rounded-lg px-3 py-2 text-center text-xl tracking-[0.4em] font-mono text-slate-900 focus:border-indigo-500 focus:bg-white focus:outline-none"
                        placeholder="••••••"
                      />
                      {error && <p className="text-[11px] text-rose-600 text-center font-medium">{error}</p>}
                      <div className="flex gap-2">
                        <button type="button" onClick={closePin} className="btn-secondary flex-1 text-xs py-1.5">
                          Cancel
                        </button>
                        <button
                          type="submit"
                          disabled={!pin || busy}
                          className="btn-primary flex-1 text-xs py-1.5 disabled:opacity-50"
                        >
                          {busy ? 'Checking…' : creating ? 'Set PIN' : 'Verify'}
                        </button>
                      </div>
                      {!creating && (
                        <button
                          type="button"
                          onClick={() => {
                            setForgot(true)
                            setError('')
                            setNotice('')
                          }}
                          className="w-full text-[11px] font-semibold text-indigo-600 hover:text-indigo-800"
                        >
                          Forgot PIN?
                        </button>
                      )}
                    </form>
                  )}
                </div>
              )}
            </Motion.div>
          </>
        )}
      </AnimatePresence>
    </div>
  )
}
