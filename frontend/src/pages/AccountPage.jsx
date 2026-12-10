import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { UserCog, KeyRound, Mail, MailCheck, CheckCircle2, AlertCircle } from 'lucide-react'
import { useAuth } from '../context/AuthContext.jsx'

function Notice({ kind, children }) {
  if (!children) return null
  const ok = kind === 'ok'
  const Icon = ok ? CheckCircle2 : AlertCircle
  return (
    <p role={ok ? 'status' : 'alert'} className={`flex items-center gap-1.5 text-xs font-medium ${ok ? 'text-emerald-700' : 'text-rose-700'}`}>
      <Icon className="h-3.5 w-3.5" />
      {children}
    </p>
  )
}

/** Account settings: display name, password, email verification and the weekly digest. */
export default function AccountPage() {
  const { user, activeProfile, changePassword, updateAccount, readAccountSettings, resendVerification } = useAuth()
  const [displayName, setDisplayName] = useState(user?.displayName || '')
  const [digestOn, setDigestOn] = useState(true)
  const [profileMessage, setProfileMessage] = useState({})
  const [passwords, setPasswords] = useState({ current: '', next: '', confirm: '' })
  const [passwordMessage, setPasswordMessage] = useState({})
  const [verifyMessage, setVerifyMessage] = useState({})
  const [busy, setBusy] = useState('')

  useEffect(() => {
    let active = true
    readAccountSettings()
      .then((settings) => active && setDigestOn(!settings.digestOptOut))
      .catch(() => {})
    return () => {
      active = false
    }
  }, [readAccountSettings])

  if (activeProfile && activeProfile.type !== 'guardian') {
    return (
      <div className="rounded-3xl border border-slate-200 bg-white p-10 text-center max-w-xl mx-auto shadow-sm">
        <UserCog className="h-12 w-12 text-indigo-600 mx-auto mb-4" />
        <h2 className="text-2xl font-bold text-slate-900">Guardian profile required</h2>
        <p className="mt-2 text-sm text-slate-600">Switch to the guardian profile to change account settings.</p>
        <Link to="/profiles" className="mt-6 inline-flex btn-primary">Switch profile</Link>
      </div>
    )
  }

  const usesPassword = user?.providerData?.some((p) => p.providerId === 'password')
  const verified = Boolean(user?.emailVerified || user?.providerData?.some((p) => p.providerId === 'google.com'))

  const saveProfile = async (e) => {
    e.preventDefault()
    setBusy('profile')
    try {
      await updateAccount({ displayName, digestOptOut: !digestOn })
      setProfileMessage({ ok: 'Account settings saved.' })
    } catch (error) {
      setProfileMessage({ error: error.message })
    } finally {
      setBusy('')
    }
  }

  const savePassword = async (e) => {
    e.preventDefault()
    if (passwords.next !== passwords.confirm) {
      setPasswordMessage({ error: 'New password and confirmation do not match: type the same password in both fields.' })
      return
    }
    setBusy('password')
    try {
      await changePassword(passwords.current, passwords.next)
      setPasswords({ current: '', next: '', confirm: '' })
      setPasswordMessage({ ok: 'Password changed.' })
    } catch (error) {
      const wrong = ['auth/wrong-password', 'auth/invalid-credential'].includes(error.code)
      setPasswordMessage({ error: wrong ? 'Current password is incorrect: check it and try again.' : error.message })
    } finally {
      setBusy('')
    }
  }

  const sendVerification = async () => {
    try {
      await resendVerification()
      setVerifyMessage({ ok: `Verification email sent to ${user.email}.` })
    } catch (error) {
      setVerifyMessage({ error: error.message })
    }
  }

  return (
    <div className="space-y-8 max-w-2xl">
      <section className="pb-4 border-b border-slate-200">
        <h1 className="text-2xl sm:text-3xl font-extrabold text-slate-900 tracking-tight flex items-center gap-2.5">
          <UserCog className="h-7 w-7 text-indigo-600" />
          Account settings
        </h1>
        <p className="mt-1 text-sm text-slate-600">{user?.email}</p>
      </section>

      <form onSubmit={saveProfile} className="glass-card rounded-2xl p-6 space-y-4">
        <h2 className="text-base font-bold text-slate-900 flex items-center gap-2">
          <Mail className="h-4 w-4 text-indigo-600" /> Profile and notifications
        </h2>
        <div>
          <label htmlFor="account-name" className="block text-xs font-semibold text-slate-700 mb-1.5">Display name</label>
          <input id="account-name" className="input-field text-sm" maxLength={60} value={displayName} onChange={(e) => setDisplayName(e.target.value)} />
        </div>
        <label className="flex items-start gap-2.5 text-sm text-slate-700 cursor-pointer">
          <input type="checkbox" className="mt-0.5 h-4 w-4 accent-indigo-600" checked={digestOn} onChange={(e) => setDigestOn(e.target.checked)} />
          <span>
            Email me the weekly digest (videos processed, findings by category and severity, PDF reports attached)
          </span>
        </label>
        <Notice kind="ok">{profileMessage.ok}</Notice>
        <Notice kind="error">{profileMessage.error}</Notice>
        <button type="submit" disabled={busy === 'profile'} className="btn-primary text-sm disabled:opacity-50">
          {busy === 'profile' ? 'Saving…' : 'Save'}
        </button>
      </form>

      <section className="glass-card rounded-2xl p-6 space-y-3">
        <h2 className="text-base font-bold text-slate-900 flex items-center gap-2">
          <MailCheck className="h-4 w-4 text-indigo-600" /> Email verification
        </h2>
        <p className="text-sm text-slate-700">
          {verified ? 'Your email address is verified.' : 'Your email address is not verified yet. Uploads need a verified address.'}
        </p>
        {!verified && (
          <button type="button" onClick={sendVerification} className="btn-secondary text-sm">Resend verification email</button>
        )}
        <Notice kind="ok">{verifyMessage.ok}</Notice>
        <Notice kind="error">{verifyMessage.error}</Notice>
      </section>

      {usesPassword && (
        <form onSubmit={savePassword} className="glass-card rounded-2xl p-6 space-y-4">
          <h2 className="text-base font-bold text-slate-900 flex items-center gap-2">
            <KeyRound className="h-4 w-4 text-indigo-600" /> Change password
          </h2>
          {[
            ['current', 'Current password', 'current-password'],
            ['next', 'New password (at least 6 characters)', 'new-password'],
            ['confirm', 'Confirm new password', 'new-password'],
          ].map(([key, label, autoComplete]) => (
            <div key={key}>
              <label htmlFor={`password-${key}`} className="block text-xs font-semibold text-slate-700 mb-1.5">{label}</label>
              <input
                id={`password-${key}`}
                type="password"
                required
                minLength={key === 'current' ? undefined : 6}
                autoComplete={autoComplete}
                className="input-field text-sm"
                value={passwords[key]}
                onChange={(e) => setPasswords((prev) => ({ ...prev, [key]: e.target.value }))}
              />
            </div>
          ))}
          <Notice kind="ok">{passwordMessage.ok}</Notice>
          <Notice kind="error">{passwordMessage.error}</Notice>
          <button type="submit" disabled={busy === 'password'} className="btn-primary text-sm disabled:opacity-50">
            {busy === 'password' ? 'Changing…' : 'Change password'}
          </button>
        </form>
      )}
    </div>
  )
}
