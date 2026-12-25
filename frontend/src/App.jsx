import { useCallback, useEffect, useState } from 'react'
import ChatScreen from './components/ChatScreen.jsx'
import { apiRequest, ApiError } from './lib/api.js'
import { CHAT_MESSAGES_KEY, CONVERSATION_KEY, TOKEN_KEY } from './lib/session.js'
const DIET_OPTIONS = [
  { label: 'Veg', value: 'veg' },
  { label: 'Non-veg', value: 'nonveg' },
  { label: 'Jain', value: 'jain' },
  { label: 'Eggetarian', value: 'eggetarian' },
]
const ALLERGEN_OPTIONS = ['Peanuts', 'Dairy', 'Gluten', 'Soy', 'Shellfish']
const ACCOUNT_EMAIL_KEY = 'twiggy_account_email'

function FormField({ label, htmlFor, children, error }) {
  return (
    <div className="space-y-1.5">
      <label className="block text-[12px] leading-4 text-[#625a54]" htmlFor={htmlFor}>
        {label}
      </label>
      {children}
      {error && <p className="text-xs text-red-700">{error}</p>}
    </div>
  )
}

function ChoiceChip({ selected, variant = 'diet', children, ...props }) {
  const selectedStyle =
    variant === 'allergen'
      ? 'border-[#df1742] bg-white text-[#c5163b]'
      : 'border-[#287653] bg-[#edf5ef] text-[#216544]'

  return (
    <button
      aria-pressed={selected}
      className={`rounded-full border px-3 py-1.5 text-[12px] leading-4 transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#bf501d] ${
        selected
          ? selectedStyle
          : 'border-[#e9e2da] bg-white text-[#2e2925] hover:bg-[#faf7f4]'
      }`}
      type="button"
      {...props}
    >
      {children}
    </button>
  )
}

function TextInput({ className = '', ...props }) {
  return (
    <input
      className={`h-[42px] w-full rounded-xl border border-[#e9e1d9] bg-white px-3 text-sm text-[#302a26] outline-none placeholder:text-[#a39a92] focus:border-[#c45320] focus:ring-2 focus:ring-[#c45320]/15 ${className}`}
      {...props}
    />
  )
}

function App() {
  const [mode, setMode] = useState('login')
  const [form, setForm] = useState({ name: '', email: '', password: '', city: '', diet: '', allergens: [] })
  const [profile, setProfile] = useState(null)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [checkingSession, setCheckingSession] = useState(() => Boolean(sessionStorage.getItem(TOKEN_KEY)))

  useEffect(() => {
    const token = sessionStorage.getItem(TOKEN_KEY)
    if (!token) return

    apiRequest('/api/auth/me', { token })
      .then((authenticatedProfile) => {
        sessionStorage.setItem(ACCOUNT_EMAIL_KEY, authenticatedProfile.email)
        setProfile(authenticatedProfile)
      })
      .catch((requestError) => {
        if (requestError instanceof ApiError && requestError.status === 401) {
          sessionStorage.removeItem(TOKEN_KEY)
          setNotice('Your session expired. Please log in again.')
        } else {
          setError(requestError.message)
        }
      })
      .finally(() => setCheckingSession(false))
  }, [])

  function updateField(event) {
    const { name, value } = event.target
    setForm((current) => ({ ...current, [name]: value }))
  }

  function toggleAllergen(allergen) {
    setForm((current) => ({
      ...current,
      allergens: current.allergens.includes(allergen)
        ? current.allergens.filter((item) => item !== allergen)
        : [...current.allergens, allergen],
    }))
  }

  function changeMode(nextMode) {
    setMode(nextMode)
    setError('')
    setNotice('')
  }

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
      setProfile(authenticatedProfile)
    } catch (requestError) {
      sessionStorage.removeItem(TOKEN_KEY)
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
        await authenticate(form.email.trim(), form.password)
      } else {
        await authenticate(form.email.trim(), form.password)
      }
    } catch (requestError) {
      setError(requestError.message)
    } finally {
      setBusy(false)
    }
  }

  const signOut = useCallback((message = '') => {
    sessionStorage.removeItem(TOKEN_KEY)
    setProfile(null)
    setForm({ name: '', email: '', password: '', city: '', diet: '', allergens: [] })
    setMode('login')
    setError('')
    setNotice(message)
  }, [])

  if (!checkingSession && profile) {
    return (
      <ChatScreen
        onSignOut={signOut}
        profile={profile}
        token={sessionStorage.getItem(TOKEN_KEY)}
      />
    )
  }

  return (
    <main className="flex min-h-screen items-center justify-center bg-[#faf7f4] px-4 py-8 text-[#302a26] sm:px-8">
      <section className="w-full max-w-[456px] rounded-[20px] border border-[#ece4dc] bg-white p-6 shadow-[0_12px_32px_rgba(56,39,25,0.08)] sm:p-6">
        <h1 className="text-[23px] font-bold leading-7 tracking-[-0.35px]">Twiggy Genie</h1>

        {checkingSession ? (
          <p aria-live="polite" className="mt-5 text-sm text-[#625a54]">Checking your session…</p>
        ) : (
          <>
            <div aria-label="Account action" className="mt-3 flex gap-2" role="group">
              {['login', 'signup'].map((tab) => (
                <button
                  aria-pressed={mode === tab}
                  className={`rounded-full border px-3 py-1 text-xs leading-4 transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#bf501d] ${
                    mode === tab
                      ? 'border-[#c4511e] bg-[#c4511e] text-white'
                      : 'border-[#e9e1d9] bg-white text-[#302a26] hover:bg-[#faf7f4]'
                  }`}
                  key={tab}
                  onClick={() => changeMode(tab)}
                  type="button"
                >
                  {tab === 'login' ? 'Log in' : 'Sign up'}
                </button>
              ))}
            </div>

            {notice && (
              <p className="mt-4 rounded-lg bg-[#fff5e7] px-3 py-2 text-sm text-[#76501c]" role="status">
                {notice}
              </p>
            )}
            {error && (
              <p className="mt-4 rounded-lg bg-[#fff0ed] px-3 py-2 text-sm text-[#9c321c]" role="alert">
                {error}
              </p>
            )}

            <form className="mt-4 space-y-3.5" onSubmit={handleSubmit}>
              {mode === 'signup' && (
                <FormField htmlFor="name" label="Name">
                  <TextInput
                    autoComplete="name"
                    id="name"
                    maxLength={100}
                    name="name"
                    onChange={updateField}
                    placeholder="Your name"
                    required
                    value={form.name}
                  />
                </FormField>
              )}

              <FormField htmlFor="email" label="Email">
                <TextInput
                  autoComplete="email"
                  id="email"
                  maxLength={255}
                  name="email"
                  onChange={updateField}
                  placeholder="you@example.com"
                  required
                  type="email"
                  value={form.email}
                />
              </FormField>

              <FormField htmlFor="password" label="Password">
                <TextInput
                  autoComplete={mode === 'signup' ? 'new-password' : 'current-password'}
                  id="password"
                  minLength={mode === 'signup' ? 8 : 1}
                  name="password"
                  onChange={updateField}
                  required
                  type="password"
                  value={form.password}
                />
              </FormField>

              {mode === 'signup' && (
                <>
                  <FormField htmlFor="city" label="City">
                    <TextInput
                      autoComplete="address-level2"
                      id="city"
                      maxLength={50}
                      name="city"
                      onChange={updateField}
                      placeholder="Your city"
                      required
                      value={form.city}
                    />
                  </FormField>

                  <fieldset className="space-y-2">
                    <legend className="text-[12px] leading-4 text-[#625a54]">Diet</legend>
                    <div className="flex flex-wrap gap-2">
                      {DIET_OPTIONS.map((diet) => (
                        <ChoiceChip
                          key={diet.value}
                          onClick={() => setForm((current) => ({ ...current, diet: diet.value }))}
                          selected={form.diet === diet.value}
                        >
                          {diet.label}
                        </ChoiceChip>
                      ))}
                    </div>
                    {!form.diet && <p className="text-xs text-[#8a3323]">Choose a diet preference.</p>}
                  </fieldset>

                  <fieldset className="space-y-2">
                    <legend className="text-[12px] leading-4 text-[#625a54]">Allergens</legend>
                    <div className="flex flex-wrap gap-2">
                      {ALLERGEN_OPTIONS.map((allergen) => {
                        const selected = form.allergens.includes(allergen)
                        return (
                          <ChoiceChip
                            key={allergen}
                            onClick={() => toggleAllergen(allergen)}
                            selected={selected}
                            variant="allergen"
                          >
                            {allergen}
                          </ChoiceChip>
                        )
                      })}
                    </div>
                    <p className="text-xs text-[#756b64]">Select any ingredients you need to avoid.</p>
                  </fieldset>

                  <p className="text-xs leading-5 text-[#756b64]">
                    Budget and delivery address aren’t supported by account setup yet.
                  </p>
                </>
              )}

              <button
                className="w-full rounded-xl bg-[#c4511e] px-4 py-3 text-sm font-semibold text-white transition-colors hover:bg-[#ad4519] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#a53d17] disabled:cursor-wait disabled:opacity-70"
                disabled={busy || (mode === 'signup' && !form.diet)}
                type="submit"
              >
                {busy ? 'Please wait…' : mode === 'signup' ? 'Save & continue' : 'Log in'}
              </button>
            </form>
          </>
        )}
      </section>
    </main>
  )
}

export default App
