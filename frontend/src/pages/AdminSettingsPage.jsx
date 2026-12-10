import { useEffect, useState } from 'react'
import { getGlobalModerationSettings, saveGlobalModerationSettings } from '../lib/adminStorage.js'
import { DEFAULT_SETTINGS } from '../lib/adminStorage.js'
import { motion as Motion, AnimatePresence } from 'framer-motion'
import { Settings, SlidersHorizontal, Loader2, EyeOff, VolumeX, RotateCcw, CheckCircle2, Save } from 'lucide-react'

// Same bounds as the API (backend/cloud_api.py SettingsBody).
const NSFW_RANGE = [0.25, 0.9]
const PROFANITY_RANGE = [0.3, 0.95]

function AdminSettingsPage() {
  const [settings, setSettings] = useState(null)
  const [saved, setSaved] = useState(null)
  const [savedToast, setSavedToast] = useState('')
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  const loading = settings === null

  useEffect(() => {
    let active = true
    getGlobalModerationSettings()
      .then((data) => {
        if (!active) return
        setSettings(data)
        setSaved(data)
      })
      .catch((err) => {
        if (!active) return
        setError(err.message)
        setSettings({ ...DEFAULT_SETTINGS })
      })
    return () => {
      active = false
    }
  }, [])

  const dirty = saved && settings &&
    (saved.nsfwThreshold !== settings.nsfwThreshold || saved.profanityThreshold !== settings.profanityThreshold)

  const edit = (patch) => setSettings((current) => ({ ...current, ...patch }))

  const save = async (next = settings, label = 'Platform thresholds saved. They apply from the next upload.') => {
    try {
      setSaving(true)
      setError('')
      await saveGlobalModerationSettings(next)
      setSettings(next)
      setSaved(next)
      setSavedToast(label)
      setTimeout(() => setSavedToast(''), 3000)
    } catch (err) {
      setError(err.message)
    } finally {
      setSaving(false)
    }
  }

  const applyPreset = (preset) => {
    if (preset === 'strict') edit({ nsfwThreshold: 0.35, profanityThreshold: 0.4 })
    else if (preset === 'balanced') edit({ ...DEFAULT_SETTINGS })
    else if (preset === 'permissive') edit({ nsfwThreshold: 0.9, profanityThreshold: 0.95 })
  }

  const handleReset = () => save({ ...DEFAULT_SETTINGS }, 'Reset to baseline defaults')

  if (loading) {
    return (
      <div className="flex h-[60vh] items-center justify-center">
        <div className="flex flex-col items-center gap-4 text-indigo-600">
          <Loader2 className="h-10 w-10 animate-spin" />
          <p className="text-sm font-medium animate-pulse text-slate-600">Loading secure configuration...</p>
        </div>
      </div>
    )
  }

  return (
    <Motion.div
      initial={{ opacity: 0, y: 15 }}
      animate={{ opacity: 1, y: 0 }}
      className="space-y-8 max-w-4xl"
    >
      <section className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4 pb-4 border-b border-slate-200">
        <div>
          <div className="flex items-center gap-2.5">
            <h1 className="text-2xl sm:text-3xl font-extrabold text-slate-900 tracking-tight flex items-center gap-2.5">
              <Settings className="text-purple-700 h-7 w-7" />
              Global Moderation Policy
            </h1>
            <span className="badge-slate font-mono text-[10px]">Baseline Tuning</span>
          </div>
          <p className="mt-1 text-slate-600 text-xs sm:text-sm">
            Platform ceilings for every account. A job uses the stricter of the profile’s threshold and this one, so
            guardians can be stricter than the platform but never more permissive.
          </p>
        </div>

        <div className="flex gap-2 self-start">
          <button type="button" onClick={handleReset} disabled={saving} className="btn-secondary text-xs">
            <RotateCcw className="h-3.5 w-3.5" />
            <span>Reset Defaults</span>
          </button>
          <button type="button" onClick={() => save()} disabled={!dirty || saving} className="btn-primary text-xs disabled:opacity-50">
            <Save className="h-3.5 w-3.5" />
            <span>{saving ? 'Saving…' : 'Save changes'}</span>
          </button>
        </div>
      </section>

      <AnimatePresence>
        {savedToast && (
          <Motion.div
            initial={{ opacity: 0, y: -8 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -8 }}
            className="flex items-center gap-2 rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-xs font-medium text-emerald-800 shadow-2xs"
          >
            <CheckCircle2 className="h-4 w-4 text-emerald-600 flex-shrink-0" />
            <span>{savedToast}</span>
          </Motion.div>
        )}
      </AnimatePresence>
      {error && <p role="alert" className="text-sm text-rose-700">{error}</p>}

      {/* Preset Buttons */}
      <section className="glass-card rounded-2xl p-5">
        <span className="text-[11px] font-bold uppercase tracking-wider text-slate-500 block mb-3">
          Sensitivity Presets
        </span>
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <button
            type="button"
            onClick={() => applyPreset('strict')}
            className="p-3.5 rounded-xl border border-rose-200 bg-rose-50/70 hover:bg-rose-100 text-left transition shadow-2xs"
          >
            <p className="text-xs font-bold text-rose-800">Strict Defense</p>
            <p className="text-[11px] text-slate-500 mt-1">Aggressive visual censorship and sensitive speech muting</p>
          </button>
          <button
            type="button"
            onClick={() => applyPreset('balanced')}
            className="p-3.5 rounded-xl border border-indigo-200 bg-indigo-50/70 hover:bg-indigo-100 text-left transition shadow-2xs"
          >
            <p className="text-xs font-bold text-indigo-800">Balanced Standard</p>
            <p className="text-[11px] text-slate-500 mt-1">Default: 72% nudity, 58% toxic speech</p>
          </button>
          <button
            type="button"
            onClick={() => applyPreset('permissive')}
            className="p-3.5 rounded-xl border border-amber-200 bg-amber-50/70 hover:bg-amber-100 text-left transition shadow-2xs"
          >
            <p className="text-xs font-bold text-amber-800">Permissive Review</p>
            <p className="text-[11px] text-slate-500 mt-1">Flags only high-confidence explicit sequences</p>
          </button>
        </div>
      </section>

      <section className="glass-card rounded-2xl p-6 sm:p-7 relative overflow-hidden">
        <div className="relative z-10">
          <div className="flex items-center gap-3 mb-6 pb-5 border-b border-slate-200">
            <SlidersHorizontal className="h-5 w-5 text-indigo-600" />
            <div>
              <h2 className="text-base font-bold text-slate-900">Threshold Calibration</h2>
              <p className="text-xs text-slate-500 mt-0.5">A moment is filtered when the model score reaches the threshold. Lower is stricter.</p>
            </div>
          </div>

          <div className="space-y-6">
            <div className="bg-slate-50 rounded-xl p-5 border border-slate-200">
              <label className="block">
                <div className="flex items-center justify-between mb-3.5">
                  <div className="flex items-center gap-3">
                    <div className="p-2 rounded-lg bg-rose-50 text-rose-700 border border-rose-200">
                      <EyeOff className="h-4 w-4" />
                    </div>
                    <div>
                      <span className="text-xs font-semibold text-slate-900 block">NSFW (Visual Content)</span>
                      <span className="text-[11px] text-slate-500">NudeNet exposed-region detector score</span>
                    </div>
                  </div>
                  <span className="text-sm font-bold tabular-nums text-indigo-700 bg-white px-3 py-1 rounded-lg border border-slate-200 font-mono shadow-2xs">
                    {Math.round(settings.nsfwThreshold * 100)}%
                  </span>
                </div>
                
                <input
                  type="range"
                  min={NSFW_RANGE[0]}
                  max={NSFW_RANGE[1]}
                  step="0.01"
                  value={settings.nsfwThreshold}
                  onChange={(e) => edit({ nsfwThreshold: Number(e.target.value) })}
                  className="w-full h-1.5 bg-slate-200 rounded-lg appearance-none cursor-pointer accent-indigo-600"
                />
                <div className="flex justify-between text-[10px] text-slate-400 font-mono mt-2">
                  <span>Strict ({Math.round(NSFW_RANGE[0] * 100)}%)</span>
                  <span>Permissive ({Math.round(NSFW_RANGE[1] * 100)}%)</span>
                </div>
              </label>
            </div>

            <div className="bg-slate-50 rounded-xl p-5 border border-slate-200">
              <label className="block">
                <div className="flex items-center justify-between mb-3.5">
                  <div className="flex items-center gap-3">
                    <div className="p-2 rounded-lg bg-amber-50 text-amber-700 border border-amber-200">
                      <VolumeX className="h-4 w-4" />
                    </div>
                    <div>
                      <span className="text-xs font-semibold text-slate-900 block">Toxic speech (audio and subtitles)</span>
                      <span className="text-[11px] text-slate-500">Detoxify score on Whisper transcript segments</span>
                    </div>
                  </div>
                  <span className="text-sm font-bold tabular-nums text-indigo-700 bg-white px-3 py-1 rounded-lg border border-slate-200 font-mono shadow-2xs">
                    {Math.round(settings.profanityThreshold * 100)}%
                  </span>
                </div>
                
                <input
                  type="range"
                  min={PROFANITY_RANGE[0]}
                  max={PROFANITY_RANGE[1]}
                  step="0.01"
                  value={settings.profanityThreshold}
                  onChange={(e) => edit({ profanityThreshold: Number(e.target.value) })}
                  className="w-full h-1.5 bg-slate-200 rounded-lg appearance-none cursor-pointer accent-indigo-600"
                />
                <div className="flex justify-between text-[10px] text-slate-400 font-mono mt-2">
                  <span>Strict ({Math.round(PROFANITY_RANGE[0] * 100)}%)</span>
                  <span>Permissive ({Math.round(PROFANITY_RANGE[1] * 100)}%)</span>
                </div>
              </label>
            </div>
          </div>
        </div>
      </section>
    </Motion.div>
  )
}

export default AdminSettingsPage
