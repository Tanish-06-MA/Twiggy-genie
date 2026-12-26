/**
 * Pure browser-native Web Speech API helpers for Twiggy Genie.
 * Zero external dependencies, zero API keys, zero backend audio processing.
 */

export const SPEECH_LANGUAGES = [
  { id: 'en-IN', shortLabel: 'EN', label: 'English (India)', note: 'Best for English & Romanized dish names' },
  { id: 'hi-IN', shortLabel: 'HI', label: 'Hindi / Hinglish (best-effort)', note: 'Outputs Devanagari for Hindi & mixed speech' },
]

export const DEFAULT_SPEECH_LANG = 'en-IN'
export const AUTO_SPEAK_STORAGE_KEY = 'twiggy_auto_speak'
export const SPEECH_LANG_STORAGE_KEY = 'twiggy_speech_lang'

const DEVANAGARI_RE = /[\u0900-\u097F]/

export function getSpeechRecognitionConstructor(win = typeof window !== 'undefined' ? window : null) {
  if (!win) return null
  return win.SpeechRecognition || win.webkitSpeechRecognition || null
}

export function isSpeechRecognitionSupported(win = typeof window !== 'undefined' ? window : null) {
  return Boolean(getSpeechRecognitionConstructor(win))
}

export function isSpeechSynthesisSupported(win = typeof window !== 'undefined' ? window : null) {
  return Boolean(
    win &&
      typeof win.speechSynthesis === 'object' &&
      win.speechSynthesis !== null &&
      typeof win.speechSynthesis.speak === 'function' &&
      typeof win.SpeechSynthesisUtterance === 'function',
  )
}

export function detectDevanagari(text) {
  return typeof text === 'string' && DEVANAGARI_RE.test(text)
}

export function isValidSpeechLang(lang) {
  return SPEECH_LANGUAGES.some((item) => item.id === lang)
}

/**
 * Picks the best available SpeechSynthesisVoice for a response.
 * Returns { voice, lang, missingHindiVoice }.
 */
export function selectBestVoice(voices, { text = '', preferredLang = DEFAULT_SPEECH_LANG } = {}) {
  const list = Array.isArray(voices) ? voices : []
  const hasDevanagari = detectDevanagari(text)
  const wantsHindi = hasDevanagari || preferredLang === 'hi-IN'

  const byExact = (code) =>
    list.find((v) => String(v?.lang ?? '').toLowerCase() === code.toLowerCase())
  const byPrefix = (prefix) =>
    list.find((v) => String(v?.lang ?? '').toLowerCase().startsWith(prefix.toLowerCase()))

  if (wantsHindi) {
    const hiVoice = byExact('hi-IN') || byPrefix('hi')
    if (hiVoice) {
      return { voice: hiVoice, lang: hiVoice.lang || 'hi-IN', missingHindiVoice: false }
    }
    const fallbackEn = byExact('en-IN') || byPrefix('en') || list[0] || null
    return {
      voice: fallbackEn,
      lang: hasDevanagari ? 'hi-IN' : fallbackEn?.lang || 'en-IN',
      missingHindiVoice: hasDevanagari,
    }
  }

  const enIn = byExact('en-IN')
  if (enIn) return { voice: enIn, lang: enIn.lang || 'en-IN', missingHindiVoice: false }
  const anyEn = byPrefix('en')
  if (anyEn) return { voice: anyEn, lang: anyEn.lang || 'en-IN', missingHindiVoice: false }
  const defaultVoice = list.find((v) => v?.default) || list[0] || null
  return {
    voice: defaultVoice,
    lang: defaultVoice?.lang || preferredLang || 'en-IN',
    missingHindiVoice: false,
  }
}

/**
 * Converts a user-facing Markdown assistant message into clean, speakable plain text.
 * Strips fenced code blocks, raw JSON blocks, table separators, Markdown punctuation,
 * and raw URLs so TTS never reads formatting noise or internal payloads aloud.
 */
export function speechToPlainText(rawMarkdown) {
  if (typeof rawMarkdown !== 'string' || !rawMarkdown.trim()) return ''

  let text = rawMarkdown.replace(/\r\n/g, '\n').replace(/\r/g, '\n')

  // Drop fenced code blocks (including ```json payloads).
  text = text.replace(/```[\s\S]*?```/g, ' ')
  text = text.replace(/~~~[\s\S]*?~~~/g, ' ')

  // Drop literal HTML break tags safely.
  text = text.replace(/<br\s*\/?>/gi, ', ')
  text = text.replace(/<\/?[a-z][^>]*>/gi, ' ')

  // Replace markdown links [Label](url) with just the label.
  text = text.replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')

  // Drop bare URLs so voices don't spell out https://...
  text = text.replace(/https?:\/\/\S+/gi, '')

  // Unescape double/single escaped pipes and markdown punctuation.
  text = text.replace(/\\{1,2}\|/g, '|').replace(/\\([*_#[\]()>`~])/g, '$1')

  const lines = text.split('\n')
  const spokenLines = []
  for (const rawLine of lines) {
    const trimmed = rawLine.trim()
    if (!trimmed) continue

    // Skip GFM table separator rows like | --- | :---: |.
    if (/^\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)+\|?$/.test(trimmed)) continue
    // Skip horizontal rules.
    if (/^([-*_])\1{2,}$/.test(trimmed)) continue

    let line = trimmed
    // Turn table rows into comma-separated spoken clauses.
    if (line.includes('|')) {
      const cells = line
        .replace(/^\|/, '')
        .replace(/\|$/, '')
        .split('|')
        .map((cell) => cell.trim())
        .filter(Boolean)
      if (cells.length === 0) continue
      line = cells.join(', ')
    }

    // Strip heading markers, blockquote markers, list bullets, and task checkboxes.
    line = line
      .replace(/^#{1,6}\s+/, '')
      .replace(/^>\s?/, '')
      .replace(/^[-*+]\s+\[[ xX]\]\s+/, '')
      .replace(/^[-*+]\s+/, '')
      .replace(/^\d+[.)]\s+/, '')

    // Strip inline code ticks and emphasis markers without losing words.
    line = line
      .replace(/`([^`]+)`/g, '$1')
      .replace(/\*\*([^*]+)\*\*/g, '$1')
      .replace(/__([^_]+)__/g, '$1')
      .replace(/\*([^*]+)\*/g, '$1')
      .replace(/_([^_]+)_/g, '$1')
      .replace(/~~([^~]+)~~/g, '$1')

    // Normalize currency symbols/codes for natural Indian English/Hindi speech.
    line = line
      .replace(/₹\s*(\d+(?:[.,]\d+)?)/g, '$1 rupees')
      .replace(/\bINR\s*(\d+(?:[.,]\d+)?)/gi, '$1 rupees')
      .replace(/&/g, ' and ')

    // Remove stray leftover markdown decoration symbols (keep Devanagari danda `।`).
    line = line.replace(/[*`#~]+/g, ' ').replace(/\s+/g, ' ').trim()
    if (!line) continue

    // Add a pause between lines if line lacks terminal punctuation.
    if (!/[.!?।,:;]$/.test(line)) {
      line += '.'
    }
    spokenLines.push(line)
  }

  return spokenLines.join(' ').replace(/\s+/g, ' ').trim()
}

/**
 * Splits spoken text into bounded chunks at sentence/clause boundaries
 * to avoid Chromium's ~15s SpeechSynthesis cutoff on long responses.
 */
export function chunkTextForSpeech(text, maxChars = 200) {
  if (typeof text !== 'string') return []
  const cleaned = text.replace(/\s+/g, ' ').trim()
  if (!cleaned) return []
  if (cleaned.length <= maxChars) return [cleaned]

  const sentences = cleaned.match(/[^.!?।]+[.!?।]*/g) || [cleaned]
  const chunks = []
  let current = ''

  const pushOversized = (segment) => {
    const words = segment.trim().split(/\s+/)
    let piece = ''
    for (const word of words) {
      if (!piece) {
        piece = word
      } else if (piece.length + 1 + word.length <= maxChars) {
        piece += ` ${word}`
      } else {
        chunks.push(piece)
        piece = word
      }
    }
    if (piece) chunks.push(piece)
  }

  for (const rawSentence of sentences) {
    const sentence = rawSentence.trim()
    if (!sentence) continue
    if (sentence.length > maxChars) {
      if (current) {
        chunks.push(current)
        current = ''
      }
      pushOversized(sentence)
      continue
    }
    if (!current) {
      current = sentence
    } else if (current.length + 1 + sentence.length <= maxChars) {
      current += ` ${sentence}`
    } else {
      chunks.push(current)
      current = sentence
    }
  }
  if (current) chunks.push(current)
  return chunks
}

/**
 * Appends a finalized transcript cleanly onto existing composer draft text.
 */
export function appendTranscript(existingDraft, transcript) {
  const base = typeof existingDraft === 'string' ? existingDraft.trimEnd() : ''
  const next = typeof transcript === 'string' ? transcript.trim() : ''
  if (!next) return existingDraft ?? ''
  if (!base) return next
  return `${base} ${next}`
}

/**
 * Guards a single SpeechRecognition session so finalized transcripts are
 * accumulated across multiple `isFinal` chunks and emitted at most once —
 * never on interim text, empty text, errors, cancellations, or duplicate `onend`.
 */
export function createVoiceSessionController({ onComplete } = {}) {
  let finalParts = []
  let cancelled = false
  let emitted = false

  return {
    recordFinal(transcript) {
      if (cancelled || emitted) return
      const cleaned = typeof transcript === 'string' ? transcript.trim() : ''
      if (cleaned) finalParts.push(cleaned)
    },
    cancel() {
      cancelled = true
      finalParts = []
    },
    complete() {
      if (cancelled || emitted) return false
      emitted = true
      const combined = finalParts.join(' ').replace(/\s+/g, ' ').trim()
      finalParts = []
      if (!combined) return false
      onComplete?.(combined)
      return true
    },
    isCancelled() {
      return cancelled
    },
    hasEmitted() {
      return emitted
    },
  }
}

/**
 * Maps Web Speech API error codes to concise user-facing messages.
 * Returns null for benign cancellations (`aborted`).
 */
export function mapSpeechError(errorCode) {
  switch (errorCode) {
    case 'aborted':
      return null
    case 'not-allowed':
    case 'service-not-allowed':
      return 'Microphone access was blocked. Allow microphone permission in your browser settings to use voice input.'
    case 'audio-capture':
      return 'No microphone was found. Check your audio input device or type your message instead.'
    case 'no-speech':
      return 'Didn’t catch that. Tap the mic and try speaking again.'
    case 'network':
      return 'Voice recognition hit a network issue. Check your connection or type your message.'
    case 'language-not-supported':
      return 'That voice language isn’t supported by this browser. Try switching between EN and HI.'
    default:
      return 'Voice input stopped unexpectedly. Please try again or type your message.'
  }
}
