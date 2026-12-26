import { useCallback, useEffect, useRef, useState } from 'react'
import {
  AUTO_SPEAK_STORAGE_KEY,
  DEFAULT_SPEECH_LANG,
  chunkTextForSpeech,
  isSpeechSynthesisSupported,
  selectBestVoice,
  speechToPlainText,
} from './speech.js'

function readStoredAutoSpeak() {
  try {
    return localStorage.getItem(AUTO_SPEAK_STORAGE_KEY) === 'true'
  } catch {
    return false
  }
}

export function useVoiceOutput({ preferredLang = DEFAULT_SPEECH_LANG } = {}) {
  const [supported] = useState(() => isSpeechSynthesisSupported())
  const [speakingMessageId, setSpeakingMessageId] = useState(null)
  const [notice, setNotice] = useState('')
  const [autoSpeak, setAutoSpeakState] = useState(readStoredAutoSpeak)

  const voicesRef = useRef([])
  const sessionTokenRef = useRef(0)
  const mountedRef = useRef(true)

  useEffect(() => {
    if (!supported) return
    const synth = window.speechSynthesis
    const loadVoices = () => {
      try {
        voicesRef.current = synth.getVoices() || []
      } catch {
        voicesRef.current = []
      }
    }
    loadVoices()
    if (typeof synth.addEventListener === 'function') {
      synth.addEventListener('voiceschanged', loadVoices)
      return () => synth.removeEventListener('voiceschanged', loadVoices)
    }
    const previousHandler = synth.onvoiceschanged
    synth.onvoiceschanged = loadVoices
    return () => {
      if (synth.onvoiceschanged === loadVoices) {
        synth.onvoiceschanged = previousHandler ?? null
      }
    }
  }, [supported])

  const setAutoSpeak = useCallback((enabled) => {
    const next = Boolean(enabled)
    setAutoSpeakState(next)
    try {
      localStorage.setItem(AUTO_SPEAK_STORAGE_KEY, String(next))
    } catch {
      // Ignore storage errors.
    }
  }, [])

  const stop = useCallback(() => {
    sessionTokenRef.current += 1
    if (supported) {
      try {
        window.speechSynthesis.cancel()
      } catch {
        // Ignore browser synthesis errors during cancel.
      }
    }
    if (mountedRef.current) {
      setSpeakingMessageId(null)
    }
  }, [supported])

  const clearNotice = useCallback(() => setNotice(''), [])

  const speak = useCallback(
    (messageId, rawMarkdown, { langOverride } = {}) => {
      if (!supported) {
        setNotice('Voice playback isn’t supported in this browser.')
        return
      }
      const spoken = speechToPlainText(rawMarkdown)
      if (!spoken) {
        setNotice('There is no spoken text in this response.')
        return
      }

      const chunks = chunkTextForSpeech(spoken, 200)
      if (chunks.length === 0) return

      const synth = window.speechSynthesis
      const token = sessionTokenRef.current + 1
      sessionTokenRef.current = token
      setNotice('')

      try {
        synth.cancel()
      } catch {
        // Ignore cancel errors.
      }

      const availableVoices = voicesRef.current.length
        ? voicesRef.current
        : (synth.getVoices?.() ?? [])
      const selection = selectBestVoice(availableVoices, {
        text: spoken,
        preferredLang: langOverride || preferredLang,
      })

      if (selection.missingHindiVoice) {
        setNotice(
          'No Hindi voice pack is installed in this browser/OS, so Hindi text may not sound natural.',
        )
      }

      setSpeakingMessageId(messageId)

      let index = 0
      const speakNext = () => {
        if (!mountedRef.current || sessionTokenRef.current !== token) return
        if (index >= chunks.length) {
          setSpeakingMessageId(null)
          return
        }
        const utterance = new window.SpeechSynthesisUtterance(chunks[index])
        index += 1
        utterance.lang = selection.lang
        if (selection.voice) utterance.voice = selection.voice
        utterance.rate = 1
        utterance.pitch = 1

        utterance.onend = () => {
          if (sessionTokenRef.current !== token) return
          speakNext()
        }
        utterance.onerror = (event) => {
          if (sessionTokenRef.current !== token) return
          const reason = event?.error
          if (reason !== 'canceled' && reason !== 'interrupted') {
            setNotice('Voice playback could not finish on this browser.')
          }
          setSpeakingMessageId(null)
        }

        try {
          synth.speak(utterance)
        } catch {
          setNotice('Voice playback was blocked by the browser. Click Listen to retry.')
          setSpeakingMessageId(null)
        }
      }

      speakNext()
    },
    [preferredLang, supported],
  )

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      sessionTokenRef.current += 1
      if (supported) {
        try {
          window.speechSynthesis.cancel()
        } catch {
          // Ignore teardown errors.
        }
      }
    }
  }, [supported])

  return {
    supported,
    speakingMessageId,
    notice,
    autoSpeak,
    setAutoSpeak,
    clearNotice,
    speak,
    stop,
  }
}
