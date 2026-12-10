import { useState, useRef, useEffect } from 'react'
import { useAuth } from '../context/AuthContext.jsx'
import { aiBaseUrl, aiMode, analyzeVideo, hasResumableUpload, MAX_UPLOAD_BYTES, ALLOWED_EXTENSIONS } from '../lib/aiClient.js'
import { approveVideo, deleteVideo } from '../lib/adminStorage.js'
import { motion as Motion, AnimatePresence } from 'framer-motion'
import { UploadCloud, CheckCircle2, AlertCircle, FileVideo, ShieldAlert, X, Play, Trash2, MailWarning, Droplets, Scissors, RotateCcw } from 'lucide-react'
import VideoModal from '../components/VideoModal.jsx'

const MAX_DURATION_SECONDS = 60 * 60

function formatBytes(bytes) {
  if (!bytes) return '0 Bytes'
  const k = 1024
  const sizes = ['Bytes', 'KB', 'MB', 'GB']
  const i = Math.min(sizes.length - 1, Math.floor(Math.log(bytes) / Math.log(k)))
  return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + ' ' + sizes[i]
}

/** Duration from the browser's decoder; null when it cannot read the container (e.g. some AVI/MKV). */
function readDuration(file) {
  return new Promise((resolve) => {
    const url = URL.createObjectURL(file)
    const probe = document.createElement('video')
    const done = (value) => {
      URL.revokeObjectURL(url)
      resolve(value)
    }
    probe.preload = 'metadata'
    probe.onloadedmetadata = () => done(Number.isFinite(probe.duration) ? probe.duration : null)
    probe.onerror = () => done(null)
    setTimeout(() => done(null), 8000)
    probe.src = url
  })
}

function UploadPage() {
  const { activeProfile, user, usage, limits, resendVerification, refreshAccount } = useAuth()
  const [selectedFile, setSelectedFile] = useState(null)
  const [title, setTitle] = useState('')
  const [mode, setMode] = useState('blur')
  const [validationError, setValidationError] = useState('')
  const [progress, setProgress] = useState(0)
  const [phase, setPhase] = useState('upload') // upload | processing
  const [status, setStatus] = useState('')
  const [isDragging, setIsDragging] = useState(false)
  const [uploadState, setUploadState] = useState('idle') // idle, uploading, success, error
  const [video, setVideo] = useState(null)
  const [previewOpen, setPreviewOpen] = useState(false)
  const [aiServerStatus, setAiServerStatus] = useState({ online: false, checking: true })
  const [verificationSent, setVerificationSent] = useState(false)
  const fileInputRef = useRef(null)
  const uploadController = useRef(null)

  const maxBytes = limits?.max_upload_bytes || MAX_UPLOAD_BYTES
  const extensions = limits?.extensions || ALLOWED_EXTENSIONS
  const emailVerified = Boolean(
    user?.emailVerified || user?.providerData?.some((provider) => provider.providerId === 'google.com'),
  )
  const needsVerification = aiMode === 'jobs' && user && !emailVerified
  const canResume = selectedFile && activeProfile && hasResumableUpload(selectedFile, activeProfile.id, mode)

  useEffect(() => () => uploadController.current?.abort(), [])

  useEffect(() => {
    let isMounted = true
    const controller = new AbortController()
    const checkAiHealth = async () => {
      try {
        if (!aiBaseUrl) throw new Error('AI URL is not configured')
        const res = await fetch(`${aiBaseUrl}/api/health`, { signal: controller.signal })
        if (res.ok && isMounted) {
          setAiServerStatus({ online: true, checking: false })
          return
        }
      } catch {
        /* offline */
      }
      if (isMounted) setAiServerStatus({ online: false, checking: false })
    }
    checkAiHealth()
    return () => {
      isMounted = false
      controller.abort()
    }
  }, [])

  const validateFile = async (file) => {
    if (!file) return 'No file selected.'
    const name = file.name.toLowerCase()
    if (!extensions.some((ext) => name.endsWith(ext))) {
      return `Unsupported file type. Use ${extensions.join(', ')}.`
    }
    if (file.size > maxBytes) return `File is ${formatBytes(file.size)}; the limit is ${formatBytes(maxBytes)}.`
    const duration = await readDuration(file)
    if (duration && duration > MAX_DURATION_SECONDS + 1) {
      return `Video is ${Math.round(duration / 60)} minutes long; the limit is 60 minutes.`
    }
    return ''
  }

  const handleFileSelect = async (file) => {
    setValidationError('')
    if (!file) return
    const error = await validateFile(file)
    if (error) {
      setValidationError(error)
      setSelectedFile(null)
      return
    }
    setSelectedFile(file)
    if (!title) {
      const baseName = file.name.replace(/\.[^/.]+$/, '').replace(/[-_]/g, ' ')
      setTitle(baseName.charAt(0).toUpperCase() + baseName.slice(1))
    }
  }

  const handleStartUpload = async (e) => {
    e.preventDefault()
    setValidationError('')
    if (!selectedFile) {
      setValidationError('Please select a video file.')
      return
    }
    if (!activeProfile) {
      setValidationError('Create or select a profile first; its policy decides what is filtered.')
      return
    }
    if (needsVerification) {
      setValidationError('Verify your email address before uploading.')
      return
    }
    const finalTitle = title.trim() || selectedFile.name.replace(/\.[^/.]+$/, '') || 'Uploaded video'

    setUploadState('uploading')
    setPhase('upload')
    setProgress(0)
    setStatus('Preparing upload…')
    uploadController.current = new AbortController()
    try {
      const result = await analyzeVideo({
        file: selectedFile,
        user,
        profileId: activeProfile.id,
        mode,
        title: finalTitle,
        signal: uploadController.current.signal,
        onProgress: (percent, done, total) => {
          setPhase('upload')
          setProgress(percent)
          setStatus(total ? `Uploading part ${done} of ${total}` : `Uploading: ${percent}%`)
        },
        onStatus: (message, percent) => {
          setPhase('processing')
          setProgress(Math.round(Number(percent) || 0))
          setStatus(message)
        },
      })
      const analysis = {
        ...result.guardrail_verdict,
        flag_count: result.flag_count,
        subtitles: result.subtitles,
        policy: result.policy,
      }
      setVideo({
        id: result.job_id,
        title: finalTitle,
        status: 'Pending',
        file_size: selectedFile.size,
        mime_type: selectedFile.type,
        media_path: result.media_path,
        subtitles_path: result.subtitles_path,
        report_path: result.report_path,
        ai_analysis: analysis,
      })
      setProgress(100)
      setUploadState('success')
      setPreviewOpen(true)
      refreshAccount?.()
    } catch (error) {
      if (error.name === 'AbortError') {
        setUploadState('idle')
        setStatus('')
        return
      }
      setStatus(error.message || 'Processing failed. Please try again.')
      setUploadState('error')
    }
  }

  const handleCancel = () => {
    uploadController.current?.abort()
    setUploadState('idle')
    setValidationError('Upload paused. Choose the same file and profile again to resume from the last completed part.')
  }

  const handleReset = () => {
    setSelectedFile(null)
    setTitle('')
    setValidationError('')
    setProgress(0)
    setStatus('')
    setVideo(null)
    setUploadState('idle')
    if (fileInputRef.current) fileInputRef.current.value = ''
  }

  const handleApprove = async () => {
    if (!window.confirm('Have you watched the entire filtered video and confirmed it is suitable for your child?')) return
    try {
      await approveVideo(video.id)
      setVideo((current) => ({ ...current, status: 'Approved' }))
    } catch (error) {
      setStatus('Approval failed: ' + error.message)
    }
  }

  const handleDelete = async () => {
    if (!window.confirm('Permanently delete this video, its subtitles and its report?')) return
    try {
      await deleteVideo(video.id)
      setPreviewOpen(false)
      handleReset()
    } catch (error) {
      setStatus('Delete failed: ' + error.message)
    }
  }

  const sendVerification = async () => {
    try {
      await resendVerification()
      setVerificationSent(true)
    } catch (error) {
      setValidationError(error.message)
    }
  }

  const analysis = video?.ai_analysis
  const flagCount = Number(analysis?.flag_count ?? analysis?.timeline?.length ?? 0)

  return (
    <Motion.div initial={{ opacity: 0, y: 15 }} animate={{ opacity: 1, y: 0 }} className="space-y-8">
      <section className="pb-4 border-b border-slate-200">
        <div className="flex items-center gap-2.5">
          <h1 className="flex items-center gap-2.5 text-2xl sm:text-3xl font-extrabold tracking-tight text-slate-900">
            <UploadCloud className="h-7 w-7 text-indigo-600" />
            Media Upload & AI Scanner
          </h1>
          <span className="badge-indigo font-mono text-[10px]">Processing Pipeline</span>
        </div>
        <p className="mt-1 max-w-2xl text-xs sm:text-sm text-slate-600">
          Videos are uploaded in resumable 8 MB parts, checked for nudity, kissing and toxic speech using the active
          profile’s policy, and returned with censored subtitles and a PDF report.
        </p>
      </section>

      <section className="glass-card relative overflow-hidden rounded-2xl p-6 sm:p-10">
        <div className="relative z-10 flex flex-col items-center">
          <div className="w-full max-w-2xl">
            <div className="mb-3 flex items-center justify-between rounded-xl border border-slate-200 bg-slate-50 px-4 py-3">
              <div className="flex items-center gap-2.5">
                <ShieldAlert className="h-4 w-4 text-indigo-600" />
                <span className="text-xs font-semibold text-slate-600">Policy from profile</span>
              </div>
              <span className="text-xs font-bold text-indigo-700 font-mono">
                {activeProfile ? `${activeProfile.name} (${activeProfile.type})` : 'No profile selected'}
              </span>
            </div>

            <div className="mb-3 flex items-center gap-2.5 rounded-xl border border-slate-200/80 bg-white/80 px-4 py-3 shadow-xs">
              <span
                className={`h-2.5 w-2.5 rounded-full shrink-0 ${
                  aiServerStatus.online ? 'bg-emerald-500' : aiServerStatus.checking ? 'bg-amber-400 animate-pulse' : 'bg-rose-500'
                }`}
              />
              <span className="text-xs font-bold text-slate-800">
                Processing service: {aiServerStatus.online ? 'online' : aiServerStatus.checking ? 'connecting…' : 'unreachable'}
              </span>
              {usage && limits && (
                <span className="ml-auto text-[11px] font-mono text-slate-500">
                  {formatBytes(usage.stored_bytes)} / {formatBytes(limits.account_storage_bytes)} · {usage.jobs_today}/{limits.daily_jobs} today
                </span>
              )}
            </div>

            {needsVerification && (
              <div className="mb-6 flex items-start gap-2 rounded-xl border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
                <MailWarning className="h-4 w-4 mt-0.5 shrink-0 text-amber-600" />
                <div className="flex-1">
                  Uploads need a verified email address. Open the link we sent to {user.email}, then reload this page.
                </div>
                <button type="button" onClick={sendVerification} disabled={verificationSent} className="font-semibold text-amber-800 underline disabled:no-underline">
                  {verificationSent ? 'Sent' : 'Resend'}
                </button>
              </div>
            )}

            <AnimatePresence mode="wait">
              {uploadState === 'idle' && (
                <Motion.form
                  key="idle"
                  initial={{ opacity: 0, scale: 0.98 }}
                  animate={{ opacity: 1, scale: 1 }}
                  exit={{ opacity: 0, scale: 0.98 }}
                  onSubmit={handleStartUpload}
                  className="space-y-5"
                >
                  {!selectedFile ? (
                    <div
                      className={`group relative flex cursor-pointer flex-col items-center justify-center rounded-2xl border-2 border-dashed p-8 sm:p-10 text-center transition-all duration-200 ${
                        isDragging ? 'border-indigo-500 bg-indigo-50/50' : 'border-slate-300 bg-slate-50/50 hover:border-indigo-400 hover:bg-slate-50'
                      }`}
                      onDragOver={(e) => {
                        e.preventDefault()
                        setIsDragging(true)
                      }}
                      onDragLeave={() => setIsDragging(false)}
                      onDrop={(e) => {
                        e.preventDefault()
                        setIsDragging(false)
                        handleFileSelect(e.dataTransfer.files?.[0])
                      }}
                      onClick={() => fileInputRef.current?.click()}
                    >
                      <input
                        ref={fileInputRef}
                        className="hidden"
                        type="file"
                        accept={extensions.join(',')}
                        onChange={(e) => handleFileSelect(e.target.files?.[0])}
                      />
                      <div className="mb-3.5 flex h-14 w-14 items-center justify-center rounded-2xl bg-indigo-50 border border-indigo-200 text-indigo-600 group-hover:scale-105 transition-transform">
                        <FileVideo className="h-7 w-7" />
                      </div>
                      <h3 className="text-sm sm:text-base font-bold text-slate-900">Choose a video file or drag and drop</h3>
                      <div className="mt-4 flex flex-wrap justify-center items-center gap-2 text-[10px] font-mono">
                        {extensions.map((ext) => (
                          <span key={ext} className="badge-slate">{ext.slice(1).toUpperCase()}</span>
                        ))}
                        <span className="badge-slate">Max {formatBytes(maxBytes)} · 60 minutes</span>
                      </div>
                    </div>
                  ) : (
                    <div className="flex items-center justify-between rounded-xl border border-indigo-200 bg-indigo-50/80 p-3.5">
                      <div className="flex items-center gap-3 min-w-0">
                        <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-indigo-100 text-indigo-600">
                          <FileVideo className="h-5 w-5" />
                        </div>
                        <div className="min-w-0">
                          <p className="font-bold text-slate-900 text-xs sm:text-sm truncate">{selectedFile.name}</p>
                          <p className="text-[11px] text-slate-600 mt-0.5 font-mono">
                            {formatBytes(selectedFile.size)}
                            {canResume && ' · an earlier upload of this file will resume'}
                          </p>
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() => setSelectedFile(null)}
                        className="rounded-lg p-1.5 text-slate-500 hover:bg-rose-50 hover:text-rose-600 transition"
                        title="Remove file"
                      >
                        <X className="h-4 w-4" />
                      </button>
                    </div>
                  )}

                  <div>
                    <label className="mb-1.5 block text-xs font-semibold text-slate-700">
                      Video Title <span className="text-slate-400 font-normal">(defaults to the file name)</span>
                    </label>
                    <input
                      type="text"
                      maxLength={120}
                      placeholder="e.g. Fun Cartoon Episode"
                      value={title}
                      onChange={(e) => setTitle(e.target.value)}
                      className="input-field text-xs sm:text-sm"
                    />
                  </div>

                  <fieldset>
                    <legend className="mb-1.5 block text-xs font-semibold text-slate-700">How should unsuitable moments be handled?</legend>
                    <div className="grid sm:grid-cols-2 gap-2">
                      {[
                        ['blur', Droplets, 'Blur and bleep', 'Keeps the full video. Pictures are blurred, toxic speech is muted with a tone.'],
                        ['cut', Scissors, 'Skip scenes', 'Removes the moments entirely. The video becomes shorter.'],
                      ].map(([value, icon, label, help]) => { const Icon = icon; return (
                        <label
                          key={value}
                          className={`flex cursor-pointer gap-2.5 rounded-xl border p-3 text-xs ${
                            mode === value ? 'border-indigo-400 bg-indigo-50' : 'border-slate-200 bg-white hover:bg-slate-50'
                          }`}
                        >
                          <input type="radio" name="mode" value={value} checked={mode === value} onChange={() => setMode(value)} className="mt-0.5 accent-indigo-600" />
                          <span>
                            <span className="flex items-center gap-1.5 font-bold text-slate-900">
                              <Icon className="h-3.5 w-3.5 text-indigo-600" />
                              {label}
                            </span>
                            <span className="mt-0.5 block text-slate-600">{help}</span>
                          </span>
                        </label>
                      )})}
                    </div>
                  </fieldset>

                  {validationError && (
                    <div className="flex items-center gap-2 rounded-xl border border-rose-200 bg-rose-50 p-3 text-xs text-rose-700 font-medium">
                      <AlertCircle className="h-4 w-4 shrink-0 text-rose-600" />
                      <span>{validationError}</span>
                    </div>
                  )}

                  <button
                    type="submit"
                    disabled={!selectedFile || needsVerification}
                    className="btn-primary w-full py-3 text-xs sm:text-sm flex items-center justify-center gap-2 disabled:opacity-40 disabled:cursor-not-allowed shadow-lg shadow-indigo-600/20"
                  >
                    {canResume ? <RotateCcw className="h-4 w-4" /> : <Play className="h-4 w-4 fill-current" />}
                    <span>{canResume ? 'Resume upload' : 'Upload and filter'}</span>
                  </button>
                </Motion.form>
              )}

              {uploadState === 'uploading' && (
                <Motion.div
                  key="uploading"
                  initial={{ opacity: 0, scale: 0.95 }}
                  animate={{ opacity: 1, scale: 1 }}
                  exit={{ opacity: 0, scale: 0.95 }}
                  className="flex flex-col items-center py-10 text-center"
                >
                  <div className="mb-2 text-[11px] font-bold uppercase tracking-wider text-slate-500">
                    {phase === 'upload' ? 'Step 1 of 2 · Upload' : 'Step 2 of 2 · Filtering'}
                  </div>
                  <div className="relative mb-6 h-32 w-32">
                    <svg className="h-full w-full -rotate-90" viewBox="0 0 100 100">
                      <circle cx="50" cy="50" r="45" className="stroke-slate-200" strokeWidth="8" fill="none" />
                      <Motion.circle
                        cx="50"
                        cy="50"
                        r="45"
                        className={phase === 'upload' ? 'stroke-indigo-600' : 'stroke-emerald-600'}
                        strokeWidth="8"
                        fill="none"
                        strokeLinecap="round"
                        animate={{ strokeDasharray: `${(progress / 100) * 283} 283` }}
                        transition={{ duration: 0.3 }}
                      />
                    </svg>
                    <div className="absolute inset-0 flex items-center justify-center">
                      <span className="text-3xl font-extrabold text-slate-900">{progress}%</span>
                    </div>
                  </div>
                  <h3 className="mb-2 text-lg font-bold text-slate-900">{status}</h3>
                  <p className="text-xs text-slate-500 max-w-md">
                    {phase === 'upload'
                      ? 'You can pause and resume later; finished parts are kept for 24 hours.'
                      : 'Long videos are split into 2-minute chunks and analysed in parallel. You can leave this page; the result will appear on your dashboard.'}
                  </p>
                  {phase === 'upload' && (
                    <button type="button" onClick={handleCancel} className="btn-secondary mt-5 text-xs">
                      Pause upload
                    </button>
                  )}
                </Motion.div>
              )}

              {uploadState === 'success' && video && (
                <Motion.div key="success" initial={{ opacity: 0, scale: 0.95 }} animate={{ opacity: 1, scale: 1 }} className="flex flex-col items-center py-8 text-center">
                  <div className="mb-6 flex h-20 w-20 items-center justify-center rounded-full bg-emerald-100">
                    <CheckCircle2 className="h-10 w-10 text-emerald-600" />
                  </div>
                  <h3 className="mb-2 text-2xl font-bold text-slate-900">Filtering complete</h3>
                  <p className="mb-6 max-w-md text-sm text-slate-600">
                    {flagCount} moment{flagCount === 1 ? '' : 's'} filtered. Watch the result before adding it to the child gallery.
                  </p>
                  <div className="mb-8 w-full rounded-2xl border border-slate-200 bg-slate-50 p-5 text-left text-xs">
                    <div className="flex items-center justify-between mb-2">
                      <h4 className="text-base font-bold text-slate-900">{video.title}</h4>
                      <span className={video.status === 'Approved' ? 'badge-emerald' : 'badge-amber'}>Status: {video.status}</span>
                    </div>
                    <div className="grid grid-cols-2 gap-2 font-mono text-slate-500">
                      <div>Size: {formatBytes(video.file_size)}</div>
                      <div>Mode: {analysis?.mode === 'cut' ? 'skip scenes' : 'blur + bleep'}</div>
                      <div>Subtitle words masked: {analysis?.subtitles?.masked_words ?? 0}</div>
                      <div>Verified: {analysis?.verification_passed ? 'yes' : 'no'}</div>
                    </div>
                  </div>
                  <div className="flex flex-col sm:flex-row gap-3 w-full justify-center">
                    {analysis?.verification_passed && video.status !== 'Approved' && (
                      <button type="button" className="btn-secondary" onClick={handleApprove}>
                        I reviewed it — add to child gallery
                      </button>
                    )}
                    <button type="button" onClick={() => setPreviewOpen(true)} className="btn-primary flex items-center justify-center gap-2">
                      <Play className="h-4 w-4 fill-current" />
                      Watch filtered video
                    </button>
                    <button type="button" onClick={handleReset} className="btn-secondary">
                      Upload another
                    </button>
                    <button
                      type="button"
                      onClick={handleDelete}
                      className="rounded-xl px-4 py-2 text-xs sm:text-sm font-semibold text-rose-600 bg-rose-50 hover:bg-rose-100 border border-rose-200 flex items-center justify-center gap-1.5"
                    >
                      <Trash2 className="h-4 w-4" />
                      Delete
                    </button>
                  </div>
                  {status && <p className="mt-4 text-xs text-rose-600">{status}</p>}
                </Motion.div>
              )}

              {uploadState === 'error' && (
                <Motion.div key="error" initial={{ opacity: 0, scale: 0.95 }} animate={{ opacity: 1, scale: 1 }} className="flex flex-col items-center py-12 text-center">
                  <div className="mb-6 flex h-20 w-20 items-center justify-center rounded-full bg-rose-100">
                    <AlertCircle className="h-10 w-10 text-rose-600" />
                  </div>
                  <h3 className="mb-2 text-2xl font-bold text-slate-900">Upload or processing failed</h3>
                  <p className="mb-8 max-w-md text-sm text-rose-600 font-medium">{status}</p>
                  <button onClick={() => setUploadState('idle')} className="btn-secondary">
                    Try again
                  </button>
                </Motion.div>
              )}
            </AnimatePresence>
          </div>
        </div>
      </section>

      <VideoModal isOpen={previewOpen} onClose={() => setPreviewOpen(false)} video={video} onDelete={video ? handleDelete : undefined}>
        {analysis?.verification_passed && video?.status !== 'Approved' && (
          <button type="button" className="btn-secondary text-xs" onClick={handleApprove}>
            I reviewed it — add to child gallery
          </button>
        )}
      </VideoModal>
    </Motion.div>
  )
}

export default UploadPage
