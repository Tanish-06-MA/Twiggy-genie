import {
  Check,
  LockKeyhole,
  ShieldCheck,
  ShoppingBag,
  Users,
} from 'lucide-react'
import BrandMark from './BrandMark.jsx'
import ThemeToggle from './ThemeToggle.jsx'

const DIET_OPTIONS = [
  { label: 'Veg', value: 'veg' },
  { label: 'Non-veg', value: 'nonveg' },
  { label: 'Jain', value: 'jain' },
  { label: 'Eggetarian', value: 'eggetarian' },
]

const ALLERGEN_OPTIONS = ['Peanuts', 'Dairy', 'Gluten', 'Soy', 'Shellfish']

const HIGHLIGHTS = [
  {
    icon: ShieldCheck,
    title: 'Server-enforced guardrails',
    body: 'Diet, allergen, and budget rules are verified in code on every tool call.',
  },
  {
    icon: ShoppingBag,
    title: 'Live synchronized cart',
    body: 'Refine quantities or swap dishes by chat or voice and watch totals update live.',
  },
  {
    icon: Users,
    title: 'Shared group ordering',
    body: 'Invite friends with a code, attribute every dish, and lock before checkout.',
  },
  {
    icon: LockKeyhole,
    title: 'Explicit order confirmation',
    body: 'Review every item and total before approving — nothing is placed silently.',
  },
]

function FormField({ label, htmlFor, children }) {
  return (
    <div className="space-y-1.5">
      <label className="block text-xs font-medium text-[var(--text-secondary)]" htmlFor={htmlFor}>
        {label}
      </label>
      {children}
    </div>
  )
}

function TextInput({ className = '', ...props }) {
  return (
    <input
      className={`glass-input h-11 w-full rounded-xl px-3.5 text-sm shadow-[inset_0_1px_2px_rgba(2,10,28,0.08)] ${className}`}
      {...props}
    />
  )
}

function ChoiceChip({ selected, variant = 'diet', children, ...props }) {
  const selectedClass = variant === 'allergen' ? 'tone-danger' : 'tone-success'

  return (
    <button
      aria-pressed={selected}
      className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-semibold transition-all focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent-start)] ${
        selected
          ? selectedClass
          : 'border-[var(--border-subtle)] bg-[var(--surface-input)] text-[var(--text-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--text-primary)]'
      }`}
      type="button"
      {...props}
    >
      {selected && <Check aria-hidden="true" size={12} strokeWidth={2.6} />}
      {children}
    </button>
  )
}

function AuthScreen({
  mode,
  form,
  busy,
  error,
  notice,
  checkingSession,
  onChangeMode,
  onUpdateField,
  onSelectDiet,
  onToggleAllergen,
  onSubmit,
}) {
  return (
    <div className="atelier-bg relative flex min-h-screen items-center justify-center px-4 py-8 sm:px-6 lg:px-10">
      <div className="fixed right-4 top-4 z-20 sm:right-6 sm:top-6">
        <ThemeToggle showLabel />
      </div>

      <div className="grid w-full max-w-[1060px] items-center gap-10 lg:grid-cols-[1.08fr_0.92fr] lg:gap-14">
        {/* Brand column (desktop) */}
        <section className="hidden space-y-7 lg:block">
          <div className="space-y-4">
            <BrandMark sizeClass="h-12" variant="logo" />
            <div className="tone-accent inline-flex items-center gap-2 rounded-full px-3.5 py-1 text-xs font-semibold">
              AI Food Concierge · Live MCP Ordering
            </div>
          </div>

          <div className="space-y-4">
            <h1 className="text-[46px] font-extrabold leading-[1.08] tracking-[-0.03em] text-[var(--text-primary)]">
              Your cravings,{' '}
              <span className="bg-gradient-to-r from-[#38bdf8] via-[#3b82f6] to-[#818cf8] bg-clip-text text-transparent">
                handled intelligently.
              </span>
            </h1>
            <p className="max-w-md text-[15px] leading-7 text-[var(--text-secondary)]">
              Chat or speak in English, Hindi, or Hinglish. Discover restaurants, verify diet &amp; allergens automatically, order in groups, and track every step live.
            </p>
          </div>

          <div className="grid grid-cols-2 gap-3">
            {HIGHLIGHTS.map(({ icon: Icon, title, body }) => (
              <div className="glass-card rounded-2xl p-4" key={title}>
                <div className="tone-accent mb-2.5 grid h-9 w-9 place-items-center rounded-xl">
                  <Icon aria-hidden="true" size={17} strokeWidth={2.1} />
                </div>
                <h2 className="text-[13px] font-bold text-[var(--text-primary)]">{title}</h2>
                <p className="mt-1 text-[11.5px] leading-[1.5] text-[var(--text-muted)]">{body}</p>
              </div>
            ))}
          </div>
        </section>

        {/* Glass authentication card */}
        <section className="glass-surface-strong animate-fade-up mx-auto w-full max-w-[448px] rounded-[30px] p-6 sm:p-8">
          <div className="flex flex-col items-start gap-2 lg:hidden">
            <BrandMark sizeClass="h-10" variant="logo" />
          </div>
          <div className="mt-2 flex items-center gap-3 lg:mt-0">
            <BrandMark sizeClass="h-11 w-11" variant="icon" />
            <div>
              <h2 className="text-lg font-bold tracking-[-0.02em] text-[var(--text-primary)]">
                {checkingSession
                  ? 'Welcome back'
                  : mode === 'signup'
                    ? 'Create your account'
                    : 'Sign in to continue'}
              </h2>
              <p className="text-xs text-[var(--text-muted)]">
                Your personal AI food ordering assistant
              </p>
            </div>
          </div>

          {checkingSession ? (
            <div aria-live="polite" className="py-12 text-center">
              <div className="inline-flex items-center gap-2">
                <span className="genie-dot h-2.5 w-2.5 rounded-full bg-[var(--accent-cyan)]" />
                <span className="genie-dot h-2.5 w-2.5 rounded-full bg-[var(--accent-start)]" />
                <span className="genie-dot h-2.5 w-2.5 rounded-full bg-[var(--accent-indigo)]" />
              </div>
              <p className="mt-4 text-sm font-medium text-[var(--text-secondary)]">
                Checking your session…
              </p>
            </div>
          ) : (
            <>
              <div
                aria-label="Account action"
                className="mt-6 grid grid-cols-2 gap-1 rounded-2xl border border-[var(--border-subtle)] bg-[var(--surface-subtle)] p-1"
                role="group"
              >
                {[
                  { id: 'login', label: 'Log in' },
                  { id: 'signup', label: 'Create account' },
                ].map((tab) => {
                  const active = mode === tab.id
                  return (
                    <button
                      aria-pressed={active}
                      className={`rounded-xl px-3 py-2 text-xs font-semibold transition-all focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--accent-start)] ${
                        active
                          ? 'bg-[var(--surface-card-hover)] text-[var(--text-primary)] shadow-[0_2px_10px_rgba(37,99,235,0.16)]'
                          : 'text-[var(--text-muted)] hover:text-[var(--text-primary)]'
                      }`}
                      key={tab.id}
                      onClick={() => onChangeMode(tab.id)}
                      type="button"
                    >
                      {tab.label}
                    </button>
                  )
                })}
              </div>

              {notice && (
                <p
                  className="tone-warning mt-4 rounded-xl px-3.5 py-2.5 text-xs leading-5"
                  role="status"
                >
                  {notice}
                </p>
              )}
              {error && (
                <p
                  className="tone-danger mt-4 rounded-xl px-3.5 py-2.5 text-xs leading-5"
                  role="alert"
                >
                  {error}
                </p>
              )}

              <form className="mt-5 space-y-4" onSubmit={onSubmit}>
                {mode === 'signup' && (
                  <FormField htmlFor="name" label="Full name">
                    <TextInput
                      autoComplete="name"
                      id="name"
                      maxLength={100}
                      name="name"
                      onChange={onUpdateField}
                      placeholder="Your name"
                      required
                      value={form.name}
                    />
                  </FormField>
                )}

                <FormField htmlFor="email" label="Email address">
                  <TextInput
                    autoComplete="email"
                    id="email"
                    maxLength={255}
                    name="email"
                    onChange={onUpdateField}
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
                    onChange={onUpdateField}
                    placeholder={mode === 'signup' ? 'At least 8 characters' : 'Enter your password'}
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
                        onChange={onUpdateField}
                        placeholder="e.g. Bengaluru, Mumbai, Delhi"
                        required
                        value={form.city}
                      />
                    </FormField>

                    <fieldset className="space-y-2">
                      <legend className="text-xs font-medium text-[var(--text-secondary)]">
                        Diet preference
                      </legend>
                      <div className="flex flex-wrap gap-2">
                        {DIET_OPTIONS.map((diet) => (
                          <ChoiceChip
                            key={diet.value}
                            onClick={() => onSelectDiet(diet.value)}
                            selected={form.diet === diet.value}
                          >
                            {diet.label}
                          </ChoiceChip>
                        ))}
                      </div>
                      {!form.diet && (
                        <p className="text-[11.5px] text-[var(--danger-text)]">
                          Select a diet preference to continue.
                        </p>
                      )}
                    </fieldset>

                    <fieldset className="space-y-2">
                      <legend className="text-xs font-medium text-[var(--text-secondary)]">
                        Allergens <span className="font-normal text-[var(--text-muted)]">(optional)</span>
                      </legend>
                      <div className="flex flex-wrap gap-2">
                        {ALLERGEN_OPTIONS.map((allergen) => (
                          <ChoiceChip
                            key={allergen}
                            onClick={() => onToggleAllergen(allergen)}
                            selected={form.allergens.includes(allergen)}
                            variant="allergen"
                          >
                            {allergen}
                          </ChoiceChip>
                        ))}
                      </div>
                    </fieldset>

                    <p className="rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-subtle)] px-3 py-2 text-[11.5px] leading-5 text-[var(--text-muted)]">
                      You can customize your default budget anytime in Account preferences after signing in.
                    </p>
                  </>
                )}

                <button
                  className="saffron-btn w-full rounded-xl px-4 py-3 text-sm font-semibold disabled:opacity-55"
                  disabled={busy || (mode === 'signup' && !form.diet)}
                  type="submit"
                >
                  {busy
                    ? 'Please wait…'
                    : mode === 'signup'
                      ? 'Save & continue'
                      : 'Log in to Twiggy Genie'}
                </button>
              </form>
            </>
          )}
        </section>
      </div>
    </div>
  )
}

export default AuthScreen
