import { useState } from 'react'
import { useAuth } from '../context/AuthContext.jsx'
import { motion as Motion, AnimatePresence } from 'framer-motion'
import { Users, Shield, Lock, Plus, Trash2, CheckCircle2, EyeOff, VolumeX, Heart, KeyRound, SlidersHorizontal } from 'lucide-react'
import PolicyEditor from '../components/PolicyEditor.jsx'
import { Link } from 'react-router-dom'
import { policyPresets } from '../data/mockData.js'

// Same ranges the API clamps to (backend/policy.py). Lower = stricter.
const NUDITY_RANGE = { min: 0.25, max: 0.9 }
const PROFANITY_RANGE = { min: 0.3, max: 0.95 }

const TONES = {
  rose: { text: 'text-rose-600', accent: 'accent-rose-600', bar: 'bg-rose-500', chip: 'border-rose-300 bg-rose-50 text-rose-700 shadow-2xs', avatar: 'bg-rose-50 text-rose-700 border border-rose-200', badge: 'badge-rose' },
  amber: { text: 'text-amber-600', accent: 'accent-amber-600', bar: 'bg-amber-500', chip: 'border-amber-300 bg-amber-50 text-amber-700 shadow-2xs', avatar: 'bg-amber-50 text-amber-700 border border-amber-200', badge: 'badge-amber' },
  indigo: { text: 'text-indigo-600', accent: 'accent-indigo-600', bar: 'bg-indigo-500', chip: 'border-indigo-300 bg-indigo-50 text-indigo-700 shadow-2xs', avatar: 'bg-indigo-50 text-indigo-700 border border-indigo-200', badge: 'badge-indigo' },
}

const emptyForm = () => ({ name: '', type: 'child', ...policyPresets.child })
const digits = (value) => value.replace(/\D/g, '').slice(0, 6)

const pinInputClass =
  'w-full rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 text-center text-lg tracking-[0.4em] font-mono text-slate-900 focus:border-indigo-500 focus:bg-white focus:outline-none'

function PinField({ value, onChange, placeholder = '••••••', autoFocus = false }) {
  return (
    <input
      type="password"
      inputMode="numeric"
      pattern="[0-9]*"
      maxLength={6}
      autoFocus={autoFocus}
      className={pinInputClass}
      placeholder={placeholder}
      value={value}
      onChange={(e) => onChange(digits(e.target.value))}
    />
  )
}

function ThresholdSlider({ icon, label, color, value, range, onChange, strictLabel }) {
  const Icon = icon
  return (
    <div className="rounded-xl border border-slate-200 bg-slate-50 p-3.5">
      <div className="flex items-center justify-between mb-2">
        <span className="text-xs font-semibold text-slate-700 flex items-center gap-1.5">
          <Icon className={`h-3.5 w-3.5 ${TONES[color].text}`} />
          {label}
        </span>
        <span className={`text-xs font-mono font-bold ${TONES[color].text}`}>{Math.round(value * 100)}%</span>
      </div>
      <input
        type="range"
        min={range.min}
        max={range.max}
        step="0.05"
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
        className={`w-full h-1.5 bg-slate-200 rounded-lg appearance-none cursor-pointer ${TONES[color].accent}`}
      />
      <div className="flex justify-between text-[10px] text-slate-500 font-mono mt-1">
        <span>{strictLabel} ({Math.round(range.min * 100)}%)</span>
        <span>Permissive ({Math.round(range.max * 100)}%)</span>
      </div>
    </div>
  )
}

function Meter({ label, value, color }) {
  return (
    <div>
      <div className="flex justify-between text-slate-500 mb-1">
        <span>{label}</span>
        <span className="font-mono text-slate-700 font-semibold">{Math.round(value * 100)}%</span>
      </div>
      <div className="h-1.5 bg-slate-100 rounded-full overflow-hidden">
        <div className={`h-full ${TONES[color].bar} rounded-full`} style={{ width: `${Math.round(value * 100)}%` }} />
      </div>
    </div>
  )
}

function ProfileManagementPage() {
  const {
    role,
    profiles,
    activeProfile,
    activeProfileId,
    guardianProfile,
    createProfile,
    deleteProfile,
    switchProfile,
    updateProfilePin,
    updateProfilePolicy,
    hasPin,
    needsPinFor,
  } = useAuth()
  const [policyTarget, setPolicyTarget] = useState(null)
  const [form, setForm] = useState(emptyForm)
  const [saveSuccess, setSaveSuccess] = useState('')
  const [busy, setBusy] = useState(false)

  // Switch prompt
  const [switchTarget, setSwitchTarget] = useState(null)
  const [pinInput, setPinInput] = useState('')
  const [pinError, setPinError] = useState('')

  // Gate for child/teen mode
  const [gatePin, setGatePin] = useState('')
  const [gateError, setGateError] = useState('')

  // PIN editor (set/change/clear a profile PIN)
  const [pinTarget, setPinTarget] = useState(null)
  const [newPin, setNewPin] = useState('')
  const [currentGuardianPin, setCurrentGuardianPin] = useState('')
  const [pinEditError, setPinEditError] = useState('')

  const flash = (message) => {
    setSaveSuccess(message)
    setTimeout(() => setSaveSuccess(''), 4000)
  }

  if (role !== 'guardian' && role !== 'admin') {
    return (
      <div className="rounded-3xl border border-slate-200 bg-white p-10 text-center max-w-xl mx-auto shadow-sm">
        <Shield className="h-12 w-12 text-indigo-600 mx-auto mb-4" />
        <h2 className="text-2xl font-bold text-slate-900">Guardian Authorization Required</h2>
        <p className="mt-2 text-slate-600 text-sm">
          Profile management and threshold policy authoring is restricted to guardian accounts.
        </p>
        <Link to="/dashboard" className="mt-6 inline-flex items-center gap-2 btn-primary">
          Return to Dashboard
        </Link>
      </div>
    )
  }

  // In child or teen mode the guardian passcode is needed to manage profiles.
  if ((activeProfile?.type === 'child' || activeProfile?.type === 'teen') && guardianProfile) {
    const handleUnlockGate = async (e) => {
      e.preventDefault()
      if (!/^\d{4,6}$/.test(gatePin)) {
        setGateError('Enter the 4-6 digit guardian passcode.')
        return
      }
      setBusy(true)
      const res = await switchProfile(guardianProfile.id, gatePin)
      setBusy(false)
      if (!res.success) setGateError(res.error || 'Incorrect guardian passcode.')
      else {
        setGatePin('')
        setGateError('')
      }
    }

    return (
      <div className="rounded-3xl border border-slate-200 bg-white p-8 sm:p-10 text-center max-w-md mx-auto shadow-lg mt-8">
        <div className="mx-auto mb-4 flex h-16 w-16 items-center justify-center rounded-2xl bg-indigo-50 border border-indigo-200 text-indigo-600">
          <Lock className="h-8 w-8" />
        </div>
        <h2 className="text-2xl font-extrabold text-slate-900 tracking-tight">Guardian Passcode Required</h2>
        <p className="mt-2 text-slate-600 text-xs sm:text-sm">
          {hasPin(guardianProfile.id)
            ? 'Profile management is locked in Junior mode. Enter the guardian passcode to continue.'
            : 'No guardian passcode exists yet. The 4-6 digit code you enter now becomes the guardian passcode.'}
        </p>
        <form onSubmit={handleUnlockGate} className="mt-6 space-y-4">
          <PinField
            autoFocus
            value={gatePin}
            onChange={(v) => {
              setGatePin(v)
              setGateError('')
            }}
          />
          {gateError && <p className="text-xs text-rose-600 font-medium">{gateError}</p>}
          <div className="flex gap-2">
            <Link to="/dashboard" className="btn-secondary flex-1 py-2.5 text-xs text-center">
              Return to Dashboard
            </Link>
            <button type="submit" disabled={!gatePin || busy} className="btn-primary flex-1 py-2.5 text-xs disabled:opacity-50">
              {busy ? 'Checking…' : 'Unlock & Manage'}
            </button>
          </div>
        </form>
      </div>
    )
  }

  const guardianHasPin = guardianProfile ? hasPin(guardianProfile.id) : false

  const applyPreset = (type) => setForm((prev) => ({ ...prev, type, ...policyPresets[type] }))

  const submit = (e) => {
    e.preventDefault()
    const name = form.name.trim()
    if (!name) return
    // Child profiles always start (and stay) in Child-Safe Mode.
    const policy = form.type === 'child'
      ? { ...policyPresets.child, visual: true, audio: true }
      : { nudity: Number(form.nudity), profanity: Number(form.profanity), kissing: Boolean(form.kissing), visual: true, audio: true }
    createProfile({ name, type: form.type, policy })
    flash(`Profile "${name}" created. Add a PIN from the profile list if it should be locked.`)
    setForm(emptyForm())
  }

  const handleSwitch = async (profile) => {
    if (profile.id === activeProfileId) return
    if (needsPinFor(profile)) {
      setSwitchTarget(profile)
      setPinInput('')
      setPinError('')
      return
    }
    await switchProfile(profile.id)
  }

  const handleConfirmSwitch = async (e) => {
    e.preventDefault()
    if (!switchTarget) return
    setBusy(true)
    const res = await switchProfile(switchTarget.id, pinInput)
    setBusy(false)
    if (!res.success) setPinError(res.error || 'Incorrect PIN. Please try again.')
    else {
      setSwitchTarget(null)
      setPinInput('')
      setPinError('')
    }
  }

  const openPinEditor = (profile) => {
    setPinTarget(profile)
    setNewPin('')
    setCurrentGuardianPin('')
    setPinEditError('')
  }

  const savePin = async (clear = false) => {
    if (!pinTarget) return
    if (!clear && !/^\d{4,6}$/.test(newPin)) {
      setPinEditError('A PIN is 4-6 digits.')
      return
    }
    if (guardianHasPin && !/^\d{4,6}$/.test(currentGuardianPin)) {
      setPinEditError('Enter the current guardian passcode to change PINs.')
      return
    }
    setBusy(true)
    const res = await updateProfilePin(pinTarget.id, clear ? '' : newPin, currentGuardianPin)
    setBusy(false)
    if (!res.success) {
      setPinEditError(res.error || 'Could not update the PIN.')
      return
    }
    flash(clear ? `PIN removed from "${pinTarget.name}".` : `PIN saved for "${pinTarget.name}".`)
    setPinTarget(null)
  }

  const handleDelete = (profile) => {
    if (profile.isPrimary) return
    if (window.confirm(`Are you sure you want to delete profile "${profile.name}"?`)) deleteProfile(profile.id)
  }

  return (
    <div className="space-y-8">
      <section className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 pb-4 border-b border-slate-200">
        <div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-2xl sm:text-3xl font-extrabold text-slate-900 tracking-tight flex items-center gap-2.5">
              <Users className="h-7 w-7 text-indigo-600" />
              Family Profiles & Policy Tiers
            </h1>
            <span className="badge-slate font-mono text-[10px]">Policy Engine</span>
          </div>
          <p className="mt-1 text-slate-600 text-xs sm:text-sm max-w-2xl">
            Each profile carries its own thresholds. The server applies the stricter of the profile value and the
            administrator ceiling when a video is filtered.
          </p>
        </div>
      </section>

      <AnimatePresence>
        {saveSuccess && (
          <Motion.div
            initial={{ opacity: 0, y: -8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -8 }}
            className="flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-xs font-medium text-emerald-800 shadow-2xs"
          >
            <CheckCircle2 className="h-4 w-4 text-emerald-600 flex-shrink-0" />
            <span>{saveSuccess}</span>
          </Motion.div>
        )}
      </AnimatePresence>

      <div className="grid gap-6 lg:grid-cols-12 items-start">
        {/* Profile creator */}
        <section className="lg:col-span-6 glass-card rounded-2xl p-6 sm:p-7 space-y-5">
          <div className="pb-3.5 border-b border-slate-200">
            <h2 className="text-base font-bold text-slate-900 flex items-center gap-2">
              <Plus className="h-4 w-4 text-indigo-600" />
              Create New Profile
            </h2>
            <p className="text-xs text-slate-500 mt-0.5">Author policy thresholds and maturity tiers</p>
          </div>

          <div>
            <label className="text-[11px] font-bold uppercase tracking-wider text-slate-500 block mb-2">Preset Templates</label>
            <div className="grid grid-cols-3 gap-2">
              {[
                ['child', 'Child (Strict)', 'rose'],
                ['teen', 'Teen (Balanced)', 'amber'],
                ['guardian', 'Guardian (Open)', 'indigo'],
              ].map(([type, label, color]) => (
                <button
                  key={type}
                  type="button"
                  onClick={() => applyPreset(type)}
                  className={`py-2 px-3 rounded-xl text-xs font-semibold border transition-all ${
                    form.type === type
                      ? TONES[color].chip
                      : 'border-slate-200 bg-slate-50 text-slate-600 hover:text-slate-900 hover:bg-slate-100'
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          <form className="space-y-4" onSubmit={submit}>
            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1.5">Profile Name</label>
              <input
                className="input-field text-xs sm:text-sm"
                placeholder="e.g. Alex, Sarah (Child), Junior"
                required
                maxLength={40}
                value={form.name}
                onChange={(e) => setForm((prev) => ({ ...prev, name: e.target.value }))}
              />
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-700 mb-1.5">Maturity Tier</label>
              <select
                className="input-field text-xs sm:text-sm cursor-pointer"
                value={form.type}
                onChange={(e) => setForm((prev) => ({ ...prev, type: e.target.value }))}
              >
                <option value="child">Child (Strict filtering)</option>
                <option value="teen">Teen (Balanced filtering)</option>
                <option value="guardian">Guardian (Least filtering)</option>
              </select>
            </div>

            {form.type === 'child' ? (
              <div className="rounded-xl border border-rose-200 bg-rose-50/80 p-3.5 text-xs text-rose-900 space-y-1">
                <p className="font-bold flex items-center gap-1.5">
                  <Lock className="h-3.5 w-3.5" /> Child-Safe Mode
                </p>
                <p>
                  Visual and audio filtering are always on at the highest sensitivity, and kissing is filtered. These
                  settings cannot be loosened; the server enforces them.
                </p>
              </div>
            ) : (
            <div className="space-y-3 pt-1">
              <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500 block">Sensitivity Calibration</span>
              <ThresholdSlider
                icon={EyeOff}
                label="Nudity Threshold"
                color="rose"
                range={NUDITY_RANGE}
                value={form.nudity}
                strictLabel="Strict"
                onChange={(nudity) => setForm((prev) => ({ ...prev, nudity }))}
              />
              <ThresholdSlider
                icon={VolumeX}
                label="Profanity / Toxic Speech Threshold"
                color="indigo"
                range={PROFANITY_RANGE}
                value={form.profanity}
                strictLabel="Strict"
                onChange={(profanity) => setForm((prev) => ({ ...prev, profanity }))}
              />
              <label className="flex items-center justify-between rounded-xl border border-slate-200 bg-slate-50 p-3.5 cursor-pointer">
                <span className="text-xs font-semibold text-slate-700 flex items-center gap-1.5">
                  <Heart className="h-3.5 w-3.5 text-pink-600" />
                  Filter kissing scenes
                </span>
                <input
                  type="checkbox"
                  className="h-4 w-4 accent-pink-600"
                  checked={Boolean(form.kissing)}
                  onChange={(e) => setForm((prev) => ({ ...prev, kissing: e.target.checked }))}
                />
              </label>
            </div>
            )}

            <button type="submit" className="btn-primary w-full py-3 text-xs sm:text-sm">
              Save Family Profile
            </button>
          </form>
        </section>

        {/* Profile list */}
        <section className="lg:col-span-6 glass-card rounded-2xl p-6 sm:p-7 space-y-5">
          {guardianProfile && (
            <div className="rounded-xl border border-indigo-200 bg-indigo-50/70 p-4 space-y-2">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2">
                  <Lock className="h-4 w-4 text-indigo-600" />
                  <span className="text-xs font-bold text-slate-900">Guardian Master Passcode</span>
                </div>
                <span
                  className={`text-[10px] font-mono px-2 py-0.5 rounded font-bold ${
                    guardianHasPin ? 'bg-emerald-100 text-emerald-800' : 'bg-amber-100 text-amber-800'
                  }`}
                >
                  {guardianHasPin ? 'PASSCODE ACTIVE' : 'NO PASSCODE SET'}
                </span>
              </div>
              <p className="text-[11px] text-slate-600">
                {guardianHasPin
                  ? 'Stored hashed on the server. Needed to leave Junior/Child mode and to change any PIN. Five wrong attempts lock PIN entry for five minutes.'
                  : 'Set a passcode so children cannot switch back into Guardian mode.'}
              </p>
              <div className="pt-1 flex justify-end">
                <button
                  type="button"
                  onClick={() => openPinEditor(guardianProfile)}
                  className="text-xs font-semibold text-indigo-600 hover:text-indigo-800 transition"
                >
                  {guardianHasPin ? 'Change Passcode' : 'Set Passcode Now'}
                </button>
              </div>
            </div>
          )}

          <div className="pb-3.5 border-b border-slate-200">
            <h2 className="text-base font-bold text-slate-900 flex items-center gap-2">
              <Shield className="h-4 w-4 text-indigo-600" />
              Managed Profiles ({profiles.length})
            </h2>
            <p className="text-xs text-slate-500 mt-0.5">Switch the active profile, set PINs or remove profiles</p>
          </div>

          <div className="space-y-3">
            {profiles.length === 0 ? (
              <div className="text-center py-12 border border-dashed border-slate-200 rounded-xl bg-slate-50">
                <Users className="h-10 w-10 text-slate-400 mx-auto mb-2" />
                <p className="text-xs font-semibold text-slate-700">No custom profiles yet</p>
                <p className="text-[11px] text-slate-500 mt-1">Use the form to create child and teen profiles.</p>
              </div>
            ) : (
              profiles.map((profile) => {
                const isActive = profile.id === activeProfileId
                const tone = profile.type === 'child' ? 'rose' : profile.type === 'teen' ? 'amber' : 'indigo'
                return (
                  <article
                    key={profile.id}
                    className={`rounded-xl border p-4 transition-all ${
                      isActive ? 'border-indigo-300 bg-indigo-50/60 shadow-xs' : 'border-slate-200 bg-white hover:border-slate-300 hover:shadow-xs'
                    }`}
                  >
                    <div className="flex items-start justify-between gap-3">
                      <div className="flex items-center gap-3">
                        <div className={`h-10 w-10 rounded-xl flex items-center justify-center font-bold text-sm ${TONES[tone].avatar}`}>
                          {profile.name.charAt(0).toUpperCase()}
                        </div>
                        <div>
                          <div className="flex items-center gap-2">
                            <span className="font-bold text-slate-900 text-sm">{profile.name}</span>
                            <span className={`${TONES[tone].badge} text-[10px]`}>{profile.type}</span>
                            {hasPin(profile.id) && (
                              <span className="text-[10px] text-slate-500 flex items-center gap-1 font-mono">
                                <Lock className="h-3 w-3 text-slate-400" /> PIN
                              </span>
                            )}
                          </div>
                          {isActive && (
                            <span className="inline-flex items-center gap-1 text-[11px] font-semibold text-indigo-700 mt-0.5">
                              <CheckCircle2 className="h-3.5 w-3.5 text-indigo-600" /> Active Enforcement
                            </span>
                          )}
                        </div>
                      </div>

                      <div className="flex items-center gap-1.5">
                        {!isActive && (
                          <button type="button" onClick={() => handleSwitch(profile)} className="btn-secondary text-xs py-1 px-2.5">
                            Set Active
                          </button>
                        )}
                        {profile.type !== 'child' && (
                          <button
                            type="button"
                            onClick={() => setPolicyTarget(profile)}
                            title="Filtering settings"
                            aria-label={`Filtering settings for ${profile.name}`}
                            className="p-1.5 rounded-lg text-slate-400 hover:text-indigo-600 hover:bg-indigo-50 transition"
                          >
                            <SlidersHorizontal className="h-4 w-4" />
                          </button>
                        )}
                        {profile.type !== 'guardian' && (
                          <button
                            type="button"
                            onClick={() => openPinEditor(profile)}
                            title="Set or remove PIN"
                            className="p-1.5 rounded-lg text-slate-400 hover:text-indigo-600 hover:bg-indigo-50 transition"
                          >
                            <KeyRound className="h-4 w-4" />
                          </button>
                        )}
                        {!profile.isPrimary && (
                          <button
                            type="button"
                            onClick={() => handleDelete(profile)}
                            title="Delete profile"
                            className="p-1.5 rounded-lg text-slate-400 hover:text-rose-600 hover:bg-rose-50 transition"
                          >
                            <Trash2 className="h-4 w-4" />
                          </button>
                        )}
                      </div>
                    </div>

                    {profile.type === 'child' && (
                      <p className="mt-3 text-[11px] font-semibold text-rose-700 flex items-center gap-1">
                        <Lock className="h-3 w-3" /> Child-Safe Mode: visual and audio filtering locked on
                      </p>
                    )}
                    <div className="mt-4 pt-4 border-t border-slate-100 grid grid-cols-3 gap-2 text-[11px]">
                      {profile.type !== 'child' && profile.policy?.visual === false ? (
                        <div><div className="text-slate-500 mb-1">Visual</div><span className="font-semibold text-slate-500">Off</span></div>
                      ) : (
                        <Meter label="Nudity" value={profile.policy?.nudity ?? 0.5} color="rose" />
                      )}
                      {profile.type !== 'child' && profile.policy?.audio === false ? (
                        <div><div className="text-slate-500 mb-1">Audio</div><span className="font-semibold text-slate-500">Off</span></div>
                      ) : (
                        <Meter label="Profanity" value={profile.policy?.profanity ?? 0.7} color="indigo" />
                      )}
                      <div>
                        <div className="text-slate-500 mb-1">Kissing</div>
                        <span className={`font-semibold ${profile.policy?.kissing ? 'text-pink-700' : 'text-slate-500'}`}>
                          {profile.policy?.kissing ? 'Filtered' : 'Allowed'}
                        </span>
                      </div>
                    </div>
                  </article>
                )
              })
            )}
          </div>
        </section>
      </div>

      {/* Switch PIN prompt */}
      {switchTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 backdrop-blur-sm p-4">
          <Motion.div
            initial={{ opacity: 0, scale: 0.95 }}
            animate={{ opacity: 1, scale: 1 }}
            className="w-full max-w-sm rounded-3xl border border-slate-200 bg-white p-6 shadow-2xl"
          >
            <div className="flex items-center gap-3 text-indigo-600 mb-2">
              <Lock className="h-6 w-6" />
              <h3 className="text-lg font-bold text-slate-900">Enter PIN</h3>
            </div>
            <p className="text-xs text-slate-500 mb-4">
              {switchTarget.type === 'guardian'
                ? hasPin(switchTarget.id)
                  ? 'Enter the guardian passcode to switch to this profile.'
                  : 'Choose a 4-6 digit guardian passcode. It will be required from now on.'
                : `Switching to "${switchTarget.name}" needs a PIN.`}
            </p>
            <form onSubmit={handleConfirmSwitch} className="space-y-4">
              <PinField
                autoFocus
                value={pinInput}
                onChange={(v) => {
                  setPinInput(v)
                  setPinError('')
                }}
              />
              {pinError && <p className="text-xs text-rose-600 font-medium">{pinError}</p>}
              <div className="flex gap-2">
                <button type="button" onClick={() => setSwitchTarget(null)} className="btn-secondary flex-1 py-2 text-xs">
                  Cancel
                </button>
                <button type="submit" disabled={busy} className="btn-primary flex-1 py-2 text-xs disabled:opacity-50">
                  {busy ? 'Checking…' : 'Unlock & Switch'}
                </button>
              </div>
            </form>
          </Motion.div>
        </div>
      )}

      {policyTarget && (
        <PolicyEditor
          profile={policyTarget}
          onClose={() => setPolicyTarget(null)}
          onSave={(policy) => {
            updateProfilePolicy(policyTarget.id, policy)
            flash(`Filtering settings saved for "${policyTarget.name}". They apply to the next upload.`)
            setPolicyTarget(null)
          }}
        />
      )}

      {/* PIN editor */}
      {pinTarget && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 backdrop-blur-sm p-4">
          <Motion.div
            initial={{ opacity: 0, scale: 0.95 }}
            animate={{ opacity: 1, scale: 1 }}
            className="w-full max-w-sm rounded-3xl border border-slate-200 bg-white p-6 shadow-2xl space-y-4"
          >
            <div className="flex items-center gap-3 text-indigo-600">
              <KeyRound className="h-6 w-6" />
              <h3 className="text-lg font-bold text-slate-900">
                {pinTarget.type === 'guardian' ? 'Guardian Passcode' : `PIN for "${pinTarget.name}"`}
              </h3>
            </div>
            <div className="space-y-1.5">
              <label className="text-xs font-semibold text-slate-700">New PIN (4-6 digits)</label>
              <PinField autoFocus value={newPin} onChange={(v) => { setNewPin(v); setPinEditError('') }} />
            </div>
            {guardianHasPin && (
              <div className="space-y-1.5">
                <label className="text-xs font-semibold text-slate-700">Current guardian passcode</label>
                <PinField value={currentGuardianPin} onChange={(v) => { setCurrentGuardianPin(v); setPinEditError('') }} />
              </div>
            )}
            {pinEditError && <p className="text-xs text-rose-600 font-medium">{pinEditError}</p>}
            <div className="flex gap-2">
              <button type="button" onClick={() => setPinTarget(null)} className="btn-secondary flex-1 py-2 text-xs">
                Cancel
              </button>
              {hasPin(pinTarget.id) && pinTarget.type !== 'guardian' && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => savePin(true)}
                  className="btn-secondary flex-1 py-2 text-xs text-rose-700 disabled:opacity-50"
                >
                  Remove PIN
                </button>
              )}
              <button type="button" disabled={busy} onClick={() => savePin(false)} className="btn-primary flex-1 py-2 text-xs disabled:opacity-50">
                {busy ? 'Saving…' : 'Save PIN'}
              </button>
            </div>
          </Motion.div>
        </div>
      )}
    </div>
  )
}

export default ProfileManagementPage
