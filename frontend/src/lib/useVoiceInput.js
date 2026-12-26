import { useCallback, useEffect, useRef, useState } from 'react'
import {
  DEFAULT_SPEECH_LANG,
  SPEECH_LANG_STORAGE_KEY,
  createVoiceSessionController,
  getSpeechRecognitionConstructor,
  isValidSpeechLang,
  mapSpeechError,
} from './speech.js'

function readStoredSpeechLang() {
  try {
    const saved = localStorage.getItem(SPEECH_LANG_STORAGE_KEY)
    return saved && isValidSpeechLang(saved) ? saved : DEFAULT_SPEECH_LANG
  } catch {
    return DEFAULT_SPEECH_LANG
  }
}

export function useVoiceInput({ onFinalTranscript, onBeforeStart } = {}) {
  const [supported] = useState(() => Boolean(getSpeechRecognitionConstructor()))
  const [listening, setListening] = useState(false)
  const [interimText, setInterimText] = useState('')
  const [error, setError] = useState('')
  const [lang, setLangState] = useState(readStoredSpeechLang)

  const recognitionRef = useRef(null)
  const sessionRef = useRef(null)
  const mountedRef = useRef(true)
  const onFinalRef = useRef(onFinalTranscript)
  const onBeforeStartRef = useRef(onBeforeStart)

  useEffect(() => {
    onFinalRef.current = onFinalTranscript
  }, [onFinalTranscript])

  useEffect(() => {
    onBeforeStartRef.current = onBeforeStart
  }, [onBeforeStart])

  const setLang = useCallback((nextLang) => {
    if (!isValidSpeechLang(nextLang)) return
    setLangState(nextLang)
    setError('')
    try {
      localStorage.setItem(SPEECH_LANG_STORAGE_KEY, nextLang)
    } catch {
      // Ignore storage errors in privacy mode.
    }
  }, [])

  const clearError = useCallback(() => setError(''), [])

  const abort = useCallback(() => {
    sessionRef.current?.cancel()
    sessionRef.current = null
    const active = recognitionRef.current
    recognitionRef.current = null
    if (active) {
      active.onstart = null
      active.onresult = null
      active.onerror = null
      active.onend = null
      try {
        active.abort()
      } catch {
        // Already stopped.
      }
    }
    if (mountedRef.current) {
      setListening(false)
      setInterimText('')
    }
  }, [])

  const stop = useCallback(() => {
    const active = recognitionRef.current
    if (!active) return
    try {
      active.stop()
    } catch {
      abort()
    }
  }, [abort])

  const start = useCallback(() => {
    const Recognition = getSpeechRecognitionConstructor()
    if (!Recognition) {
      setError('Voice input isn’t supported in this browser. Type your message or use Chrome/Edge.')
      return
    }

    // Stop any active playback or prior recognition session to prevent echo loops.
    onBeforeStartRef.current?.()
    abort()
    setError('')
    setInterimText('')

    let recognition
    try {
      recognition = new Recognition()
    } catch {
      setError('Could not start voice input in this browser.')
      return
    }

    const session = createVoiceSessionController({
      onComplete: (finalTranscript) => {
        if (!mountedRef.current) return
        onFinalRef.current?.(finalTranscript)
      },
    })
    sessionRef.current = session

    recognition.lang = lang
    recognition.continuous = false
    recognition.interimResults = true
    recognition.maxAlternatives = 1

    recognition.onstart = () => {
      if (recognitionRef.current !== recognition || !mountedRef.current) return
      setListening(true)
    }

    recognition.onresult = (event) => {
      if (recognitionRef.current !== recognition || !mountedRef.current) return
      let interimChunk = ''
      for (let i = event.resultIndex; i < event.results.length; i += 1) {
        const result = event.results[i]
        const transcript = result?.[0]?.transcript ?? ''
        if (!transcript) continue
        if (result.isFinal) {
          session.recordFinal(transcript)
        } else {
          interimChunk += transcript
        }
      }
      setInterimText(interimChunk.trim())
    }

    recognition.onerror = (event) => {
      if (recognitionRef.current !== recognition || !mountedRef.current) return
      session.cancel()
      const message = mapSpeechError(event?.error)
      if (message) setError(message)
      setListening(false)
      setInterimText('')
    }

    recognition.onend = () => {
      if (recognitionRef.current !== recognition) return
      recognitionRef.current = null
      if (sessionRef.current === session) sessionRef.current = null
      if (mountedRef.current) {
        setListening(false)
        setInterimText('')
        // Only emits if finalized non-empty text was recorded and session was not cancelled/errored.
        session.complete()
      }
    }

    recognitionRef.current = recognition
    try {
      recognition.start()
    } catch {
      session.cancel()
      sessionRef.current = null
      recognitionRef.current = null
      setListening(false)
      setError('Could not access the microphone. Check permissions and try again.')
    }
  }, [abort, lang])

  const toggle = useCallback(() => {
    if (listening) {
      stop()
    } else {
      start()
    }
  }, [listening, start, stop])

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      sessionRef.current?.cancel()
      sessionRef.current = null
      const active = recognitionRef.current
      recognitionRef.current = null
      if (active) {
        active.onstart = null
        active.onresult = null
        active.onerror = null
        active.onend = null
        try {
          active.abort()
        } catch {
          // Ignore teardown errors.
        }
      }
    }
  }, [])

  return {
    supported,
    listening,
    interimText,
    error,
    lang,
    setLang,
    clearError,
    start,
    stop,
    abort,
    toggle,
  }
}
