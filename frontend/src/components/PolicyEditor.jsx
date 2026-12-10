import { useState } from 'react'
import { motion as Motion } from 'framer-motion'
import { Eye, Ear, Heart, SlidersHorizontal } from 'lucide-react'
import { SENSITIVITY_LEVELS, levelFor } from '../data/mockData.js'

const LEVELS = ['low', 'medium', 'high']

function ModalityControl({ icon, title, enabled, onToggle, level, onLevel, help }) {
  const Icon = icon
  return (
    <fieldset className="rounded-xl border border-slate-200 bg-slate-50 p-3.5 space-y-2.5">
      <div className="flex items-center justify-between">
        <legend className="text-xs font-semibold text-slate-800 flex items-center gap-1.5">
          <Icon className="h-3.5 w-3.5 text-indigo-600" />
          {title}
        </legend>
        <label className="flex items-center gap-2 text-xs font-medium text-slate-700 cursor-pointer">
          {enabled ? 'On' : 'Off'}
          <input type="checkbox" className="h-4 w-4 accent-indigo-600" checked={enabled} onChange={(e) => onToggle(e.target.checked)} />
        </label>
      </div>
      <div className="grid grid-cols-3 gap-1.5" role="radiogroup" aria-label={`${title} sensitivity`}>
        {LEVELS.map((value) => (
          <button
            key={value}
            type="button"
            role="radio"
            aria-checked={level === value}
            disabled={!enabled}
            onClick={() => onLevel(value)}
            className={`rounded-lg border py-1.5 text-xs font-semibold capitalize transition disabled:opacity-40 ${
              level === value ? 'border-indigo-400 bg-indigo-50 text-indigo-800' : 'border-slate-200 bg-white text-slate-600 hover:bg-slate-100'
            }`}
          >
            {value}
          </button>
        ))}
      </div>
      <p className="text-[11px] text-slate-500">{help}</p>
    </fieldset>
  )
}

/** Teen and Guardian settings (report FR-7.1, FR-7.2). Child profiles are locked. */
export default function PolicyEditor({ profile, onSave, onClose }) {
  const policy = profile.policy || {}
  const [visual, setVisual] = useState(policy.visual !== false)
  const [audio, setAudio] = useState(policy.audio !== false)
  const [visualLevel, setVisualLevel] = useState(levelFor('visual', policy.nudity))
  const [audioLevel, setAudioLevel] = useState(levelFor('audio', policy.profanity))
  const [kissing, setKissing] = useState(Boolean(policy.kissing))

  const save = () => {
    onSave({
      visual,
      audio,
      kissing: visual && kissing,
      nudity: SENSITIVITY_LEVELS.visual[visualLevel],
      profanity: SENSITIVITY_LEVELS.audio[audioLevel],
    })
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 backdrop-blur-sm p-4">
      <Motion.div
        initial={{ opacity: 0, scale: 0.95 }}
        animate={{ opacity: 1, scale: 1 }}
        role="dialog"
        aria-modal="true"
        aria-label={`Filtering settings for ${profile.name}`}
        className="w-full max-w-md rounded-3xl border border-slate-200 bg-white p-6 shadow-2xl space-y-4"
      >
        <div className="flex items-center gap-3 text-indigo-600">
          <SlidersHorizontal className="h-6 w-6" />
          <h3 className="text-lg font-bold text-slate-900">Filtering for “{profile.name}”</h3>
        </div>
        <p className="text-xs text-slate-500">
          High sensitivity filters more. Settings apply to the next video uploaded with this profile; the platform
          minimum set by the administrator always applies.
        </p>
        <ModalityControl
          icon={Eye}
          title="Visual filtering"
          enabled={visual}
          onToggle={setVisual}
          level={visualLevel}
          onLevel={setVisualLevel}
          help="Nudity (and kissing, if enabled below) in the picture."
        />
        <ModalityControl
          icon={Ear}
          title="Audio filtering"
          enabled={audio}
          onToggle={setAudio}
          level={audioLevel}
          onLevel={setAudioLevel}
          help="Profanity and toxic speech, in the sound and the subtitles."
        />
        <label className="flex items-center justify-between rounded-xl border border-slate-200 bg-slate-50 p-3.5 cursor-pointer">
          <span className="text-xs font-semibold text-slate-700 flex items-center gap-1.5">
            <Heart className="h-3.5 w-3.5 text-pink-600" />
            Filter kissing scenes
          </span>
          <input
            type="checkbox"
            className="h-4 w-4 accent-pink-600"
            disabled={!visual}
            checked={visual && kissing}
            onChange={(e) => setKissing(e.target.checked)}
          />
        </label>
        <div className="flex gap-2">
          <button type="button" onClick={onClose} className="btn-secondary flex-1 py-2 text-xs">
            Cancel
          </button>
          <button type="button" onClick={save} className="btn-primary flex-1 py-2 text-xs">
            Save settings
          </button>
        </div>
      </Motion.div>
    </div>
  )
}
