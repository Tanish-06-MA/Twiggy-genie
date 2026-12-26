import { useCallback, useEffect, useState } from 'react'
import AuthScreen from './components/AuthScreen.jsx'
import ChatScreen from './components/ChatScreen.jsx'
import { apiRequest, ApiError } from './lib/api.js'
import {
  ACCOUNT_EMAIL_KEY,
  CHAT_MESSAGES_KEY,
  CONVERSATION_KEY,
  TOKEN_KEY,
} from './lib/session.js'
import { ThemeContext, useThemeState } from './lib/theme.js'

const EMPTY_FORM = {
  name: '',
  email: '',
  password: '',
  city: '',
  diet: '',
  allergens: [],
}

import { userConversationKey } from './lib/conversations.js'

function App() {
  const themeState = useThemeState()
  const [mode, setMode] = useState('login')
  const [form, setForm] = useState(EMPTY_FORM)
  const [token, setToken] = useState(() => sessionStorage.getItem(TOKEN_KEY))
  const [profile, setProfile] = useState(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [checkingSession, setCheckingSession] = useState(() =>
    Boolean(sessionStorage.getItem(TOKEN_KEY)),
  )

  useEffect(() => {
    const savedToken = sessionStorage.getItem(TOKEN_KEY)
    if (!savedToken) return

    let active = true
    const controller = new AbortController()
    apiRequest('/api/auth/me', { token: savedToken, signal: controller.signal })
      .then((authenticatedProfile) => {
        if (!active) return
        sessionStorage.setItem(ACCOUNT_EMAIL_KEY, authenticatedProfile.email)
        setToken(savedToken)
        setProfile(authenticatedProfile)
      })
      .catch((requestError) => {
        if (!active || requestError?.name === 'AbortError') return
        if (requestError instanceof ApiError && requestError.status === 401) {
          sessionStorage.removeItem(TOKEN_KEY)
          setToken(null)
          setNotice('Your session expired. Please log in again.')
        } else {
          setError(requestError.message)
        }
      })
      .finally(() => {
        if (active) setCheckingSession(false)
      })

    return () => {
      active = false
      controller.abort()
    }
  }, [])

  const updateField = useCallback((event) => {
    const { name, value } = event.target
    setForm((current) => ({ ...current, [name]: value }))
  }, [])

  const selectDiet = useCallback((diet) => {
    setForm((current) => ({ ...current, diet }))
  }, [])

  const toggleAllergen = useCallback((allergen) => {
    setForm((current) => ({
      ...current,
      allergens: current.allergens.includes(allergen)
        ? current.allergens.filter((item) => item !== allergen)
        : [...current.allergens, allergen],
    }))
  }, [])

  const changeMode = useCallback((nextMode) => {
    setMode(nextMode)
    setError('')
    setNotice('')
  }, [])

  async function authenticate(email, password) {
    const result = await apiRequest('/api/auth/login', {
      method: 'POST',
      body: { email, password },
    })
    const priorEmail = sessionStorage.getItem(ACCOUNT_EMAIL_KEY)
    if (!priorEmail || priorEmail.toLowerCase() !== email.toLowerCase()) {
      sessionStorage.removeItem(CONVERSATION_KEY)
      sessionStorage.removeItem(CHAT_MESSAGES_KEY)
    }
    sessionStorage.setItem(ACCOUNT_EMAIL_KEY, email)
    sessionStorage.setItem(TOKEN_KEY, result.access_token)

    try {
      const authenticatedProfile = await apiRequest('/api/auth/me', {
        token: result.access_token,
      })
      setToken(result.access_token)
      setProfile(authenticatedProfile)
    } catch (requestError) {
      sessionStorage.removeItem(TOKEN_KEY)
      setToken(null)
      throw requestError
    }
  }

  async function handleSubmit(event) {
    event.preventDefault()
    setError('')
    setNotice('')
    setBusy(true)

    try {
      if (mode === 'signup') {
        await apiRequest('/api/auth/signup', {
          method: 'POST',
          body: {
            name: form.name.trim(),
            email: form.email.trim(),
            password: form.password,
            city: form.city.trim(),
            diet: form.diet,
            allergens: form.allergens,
          },
        })
      }
      await authenticate(form.email.trim(), form.password)
    } catch (requestError) {
      setError(requestError.message)
    } finally {
      setBusy(false)
    }
  }

  const signOut = useCallback((message = '') => {
    setProfile((currentProfile) => {
      if (currentProfile?.id !== undefined) {
        sessionStorage.removeItem(userConversationKey(currentProfile.id))
      }
      return null
    })
    sessionStorage.removeItem(TOKEN_KEY)
    sessionStorage.removeItem(CONVERSATION_KEY)
    sessionStorage.removeItem(CHAT_MESSAGES_KEY)
    sessionStorage.removeItem(ACCOUNT_EMAIL_KEY)
    setToken(null)
    setForm(EMPTY_FORM)
    setMode('login')
    setError('')
    setNotice(message)
  }, [])

  if (!checkingSession && profile && token) {
    return (
      <ThemeContext.Provider value={themeState}>
        <ChatScreen
          key={profile.id}
          onProfileUpdated={setProfile}
          onSignOut={signOut}
          profile={profile}
          token={token}
        />
      </ThemeContext.Provider>
    )
  }

  return (
    <ThemeContext.Provider value={themeState}>
      <AuthScreen
        busy={busy}
        checkingSession={checkingSession}
        error={error}
        form={form}
        mode={mode}
        notice={notice}
        onChangeMode={changeMode}
        onSelectDiet={selectDiet}
        onSubmit={handleSubmit}
        onToggleAllergen={toggleAllergen}
        onUpdateField={updateField}
      />
    </ThemeContext.Provider>
  )
}

export default App
