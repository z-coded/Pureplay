// Lower values are stricter: a finding scoring at or above the value is filtered.
export const defaultPolicy = {
  nudity: 0.5,
  profanity: 0.7,
  kissing: true,
}

export const policyPresets = {
  child: { nudity: 0.3, profanity: 0.4, kissing: true },
  teen: { nudity: 0.5, profanity: 0.7, kissing: true },
  guardian: { nudity: 0.8, profanity: 0.9, kissing: false },
}

// Low / Medium / High sensitivity (report FR-7.2). Higher sensitivity = lower threshold.
export const SENSITIVITY_LEVELS = {
  visual: { low: 0.7, medium: 0.5, high: 0.3 },
  audio: { low: 0.9, medium: 0.7, high: 0.4 },
}

/** The level closest to a stored threshold. */
export function levelFor(modality, threshold) {
  const levels = SENSITIVITY_LEVELS[modality]
  const value = Number.isFinite(Number(threshold)) ? Number(threshold) : levels.medium
  return Object.entries(levels).reduce((best, [name, t]) =>
    Math.abs(t - value) < Math.abs(levels[best] - value) ? name : best, 'medium')
}
