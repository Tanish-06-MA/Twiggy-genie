import {
  Check,
  LockKeyhole,
  ShieldCheck,
  ShoppingBag,
  Sparkles,
} from 'lucide-react'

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
    body: 'Refine quantities or swap dishes conversationally and watch your cart update.',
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
      <label className="block text-xs font-medium text-[#5c5048]" htmlFor={htmlFor}>
        {label}
      </label>
      {children}
    </div>
  )
}

function TextInput({ className = '', ...props }) {
  return (
    <input
      className={`h-11 w-full rounded-xl border border-[#e3d9cf] bg-white/90 px-3.5 text-sm text-[#211b17] shadow-[inset_0_1px_2px_rgba(33,27,23,0.03)] outline-none transition-all placeholder:text-[#9c8f85] focus:border-[#d9521e] focus:bg-white focus:ring-4 focus:ring-[#d9521e]/12 ${className}`}
      {...props}
    />
  )
}

function ChoiceChip({ selected, variant = 'diet', children, ...props }) {
  const selectedClass =
    variant === 'allergen'
      ? 'border-[#d34053] bg-[#fff1f3] text-[#a52235] shadow-[0_1px_3px_rgba(211,64,83,0.12)]'
      : 'border-[#1f724d] bg-[#ecf7f1] text-[#185b3d] shadow-[0_1px_3px_rgba(31,114,77,0.12)]'

  return (
    <button
      aria-pressed={selected}
      className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium transition-all focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#c04314] ${
        selected
          ? selectedClass
          : 'border-[#e4dbd2] bg-white/85 text-[#493f37] hover:border-[#d4c8bc] hover:bg-white'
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
    <div className="atelier-bg flex min-h-screen items-center justify-center px-4 py-8 sm:px-6 lg:px-10">
      <div className="grid w-full max-w-[1040px] items-center gap-10 lg:grid-cols-[1.08fr_0.92fr] lg:gap-14">
        {/* Editorial brand column (desktop) */}
        <section className="hidden space-y-8 lg:block">
          <div className="inline-flex items-center gap-2.5 rounded-full border border-white/80 bg-white/65 px-3.5 py-1.5 text-xs font-semibold text-[#9d350f] shadow-[0_2px_12px_rgba(48,32,18,0.05)] backdrop-blur-md">
            <Sparkles aria-hidden="true" className="text-[#d9521e]" size={14} />
            AI Restaurant Concierge
          </div>

          <div className="space-y-4">
            <h1 className="font-serif text-[58px] leading-[1.03] tracking-[-0.02em] text-[#211b17]">
              Dinner, curated with <span className="italic text-[#c04314]">quiet precision.</span>
            </h1>
            <p className="max-w-md text-[15px] leading-7 text-[#5c5048]">
              Tell Twiggy Genie what you’re craving in plain language. Discover matching restaurants, inspect menus, customize your cart, and confirm every order safely.
            </p>
          </div>

          <div className="grid gap-3">
            {HIGHLIGHTS.map(({ icon: Icon, title, body }) => (
              <div
                className="glass-surface flex items-start gap-3.5 rounded-2xl p-4"
                key={title}
              >
                <div className="grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-gradient-to-br from-[#fff2ea] to-[#fce1d0] text-[#c04314]">
                  <Icon aria-hidden="true" size={17} strokeWidth={2.1} />
                </div>
                <div>
                  <h2 className="text-sm font-semibold text-[#211b17]">{title}</h2>
                  <p className="mt-0.5 text-xs leading-5 text-[#66594f]">{body}</p>
                </div>
              </div>
            ))}
          </div>
        </section>

        {/* Glass authentication card */}
        <section className="glass-surface animate-fade-up mx-auto w-full max-w-[448px] rounded-[28px] p-6 shadow-[0_24px_60px_rgba(48,32,18,0.1)] sm:p-8">
          <div className="flex items-center gap-3">
            <div className="grid h-10 w-10 shrink-0 place-items-center rounded-2xl bg-gradient-to-br from-[#e56831] to-[#b93d12] text-white shadow-[0_8px_18px_rgba(191,66,20,0.28)]">
              <Sparkles aria-hidden="true" size={19} strokeWidth={2.1} />
            </div>
            <div>
              <h1 className="text-xl font-bold tracking-[-0.02em] text-[#211b17]">Twiggy Genie</h1>
              <p className="text-xs text-[#6f6258]">Your personal food ordering assistant</p>
            </div>
          </div>

          {checkingSession ? (
            <div aria-live="polite" className="py-12 text-center">
              <div className="inline-flex items-center gap-1.5">
                <span className="genie-dot h-2 w-2 rounded-full bg-[#d9521e]" />
                <span className="genie-dot h-2 w-2 rounded-full bg-[#d9521e]" />
                <span className="genie-dot h-2 w-2 rounded-full bg-[#d9521e]" />
              </div>
              <p className="mt-3 text-sm text-[#63564d]">Checking your session…</p>
            </div>
          ) : (
            <>
              <div
                aria-label="Account action"
                className="mt-6 grid grid-cols-2 gap-1 rounded-2xl border border-[#e7ddd3] bg-[#f4eee7]/80 p-1"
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
                      className={`rounded-xl px-3 py-2 text-xs font-semibold transition-all focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#c04314] ${
                        active
                          ? 'bg-white text-[#211b17] shadow-[0_2px_8px_rgba(48,32,18,0.08)]'
                          : 'text-[#6c5f55] hover:text-[#211b17]'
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
                  className="mt-4 rounded-xl border border-[#f0d8b4] bg-[#fff8ed] px-3.5 py-2.5 text-xs leading-5 text-[#7c5216]"
                  role="status"
                >
                  {notice}
                </p>
              )}
              {error && (
                <p
                  className="mt-4 rounded-xl border border-[#f2cec6] bg-[#fff3f0] px-3.5 py-2.5 text-xs leading-5 text-[#a12f19]"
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
                      <legend className="text-xs font-medium text-[#5c5048]">Diet preference</legend>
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
                        <p className="text-[11.5px] text-[#9b3420]">Select a diet preference to continue.</p>
                      )}
                    </fieldset>

                    <fieldset className="space-y-2">
                      <legend className="text-xs font-medium text-[#5c5048]">
                        Allergens <span className="font-normal text-[#8e8075]">(optional)</span>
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

                    <p className="rounded-xl bg-[#f5efe8]/80 px-3 py-2 text-[11.5px] leading-5 text-[#6d6056]">
                      Budget and delivery address aren’t supported by account setup yet.
                    </p>
                  </>
                )}

                <button
                  className="saffron-btn w-full rounded-xl px-4 py-3 text-sm font-semibold text-white disabled:opacity-60"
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
