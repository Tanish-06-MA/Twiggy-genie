import { useEffect, useMemo, useState } from 'react'
import { Check, LogOut, MapPin, Pencil, ShieldCheck, UserRound, Wallet, X } from 'lucide-react'
import { updateProfile } from '../lib/api.js'
import { formatDietLabel, formatMoney } from '../lib/session.js'

const DIET_OPTIONS = [
  { label: 'Veg', value: 'veg' },
  { label: 'Non-veg', value: 'nonveg' },
  { label: 'Jain', value: 'jain' },
  { label: 'Eggetarian', value: 'eggetarian' },
]

const STANDARD_ALLERGENS = ['Peanuts', 'Dairy', 'Gluten', 'Soy', 'Shellfish']

function buildDraft(profile, fallbackBudget) {
  const rawBudget = profile?.budget ?? fallbackBudget
  const parsed = Number(rawBudget)
  return {
    name: profile?.name ?? '',
    city: profile?.city ?? '',
    diet: (profile?.diet ?? 'nonveg').toLowerCase(),
    allergens: Array.isArray(profile?.allergens) ? [...profile.allergens] : [],
    budget: Number.isFinite(parsed) && parsed > 0 ? String(parsed) : '',
  }
}

function AccountModalContent({
  profile,
  budget,
  token,
  onClose,
  onProfileUpdated,
  onSignOut,
}) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(() => buildDraft(profile, budget))
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const [savedNotice, setSavedNotice] = useState('')

  useEffect(() => {
    function onKeyDown(event) {
      if (event.key === 'Escape' && !saving) onClose()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [saving, onClose])

  const allergenOptions = useMemo(() => {
    const merged = [...STANDARD_ALLERGENS]
    const seen = new Set(merged.map((item) => item.toLowerCase()))
    for (const item of draft.allergens) {
      const cleaned = String(item).trim()
      if (cleaned && !seen.has(cleaned.toLowerCase())) {
        seen.add(cleaned.toLowerCase())
        merged.push(cleaned)
      }
    }
    return merged
  }, [draft.allergens])

  const effectiveBudget = profile.budget ?? budget
  const dietLabel = formatDietLabel(profile.diet)
  const allergensText = profile.allergens?.length ? profile.allergens.join(', ') : 'None listed'
  const initials = (profile.name || profile.email || 'U')
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase() ?? '')
    .join('')

  const rows = [
    { icon: UserRound, label: 'Name', value: profile.name },
    { icon: MapPin, label: 'City', value: profile.city },
    { icon: ShieldCheck, label: 'Diet', value: dietLabel },
    { icon: ShieldCheck, label: 'Allergens avoided', value: allergensText },
    ...(effectiveBudget !== undefined && Number.isFinite(Number(effectiveBudget)) && Number(effectiveBudget) > 0
      ? [{ icon: Wallet, label: 'Default budget', value: formatMoney(effectiveBudget) }]
      : []),
  ]

  function toggleAllergen(option) {
    setDraft((current) => {
      const exists = current.allergens.some(
        (item) => item.toLowerCase() === option.toLowerCase(),
      )
      return {
        ...current,
        allergens: exists
          ? current.allergens.filter((item) => item.toLowerCase() !== option.toLowerCase())
          : [...current.allergens, option],
      }
    })
  }

  function startEdit() {
    setDraft(buildDraft(profile, budget))
    setError('')
    setSavedNotice('')
    setEditing(true)
  }

  function cancelEdit() {
    setDraft(buildDraft(profile, budget))
    setError('')
    setEditing(false)
  }

  async function handleSave(event) {
    event.preventDefault()
    setError('')
    setSavedNotice('')

    const name = draft.name.trim()
    const city = draft.city.trim()
    const budgetNumber = Number(draft.budget)

    if (!name) {
      setError('Name cannot be blank.')
      return
    }
    if (!city) {
      setError('City cannot be blank.')
      return
    }
    if (!draft.diet) {
      setError('Please select a diet preference.')
      return
    }
    if (!draft.budget.trim() || !Number.isFinite(budgetNumber) || budgetNumber <= 0) {
      setError('Default budget must be a positive amount.')
      return
    }

    setSaving(true)
    try {
      const updated = await updateProfile(
        {
          name,
          city,
          diet: draft.diet,
          allergens: draft.allergens,
          budget: Number(budgetNumber.toFixed(2)),
        },
        token,
      )
      if (onProfileUpdated) {
        await onProfileUpdated(updated)
      }
      setEditing(false)
      setSavedNotice('Profile updated. New preferences apply to your next search, cart update, and chat.')
    } catch (requestError) {
      setError(requestError?.message || 'Could not update your profile. Please try again.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div
      aria-labelledby="account-modal-title"
      aria-modal="true"
      className="fixed inset-0 z-50 flex items-center justify-center bg-[#211811]/30 p-4 backdrop-blur-sm"
      onClick={(event) => {
        if (event.target === event.currentTarget && !saving) onClose()
      }}
      role="dialog"
    >
      <section className="animate-modal-in max-h-[92vh] w-full max-w-md overflow-y-auto rounded-3xl border border-white/80 bg-[#fffdfa]/95 shadow-[0_24px_64px_rgba(33,24,17,0.18)] backdrop-blur-2xl">
        <div className="flex items-start justify-between border-b border-[#efe6dd] bg-gradient-to-br from-[#fff3ea] via-white to-[#f2f8f4] px-6 py-5">
          <div className="flex items-center gap-3.5">
            <div className="grid h-12 w-12 shrink-0 place-items-center rounded-2xl bg-gradient-to-br from-[#e05d28] to-[#b93d12] text-base font-bold text-white shadow-[0_6px_16px_rgba(191,66,20,0.24)]">
              {initials}
            </div>
            <div className="min-w-0">
              <h2 className="truncate text-lg font-bold tracking-[-0.02em] text-[#211b17]" id="account-modal-title">
                {profile.name}
              </h2>
              <p className="truncate text-xs text-[#6e6157]">{profile.email}</p>
            </div>
          </div>
          <button
            aria-label="Close account modal"
            className="grid h-8 w-8 place-items-center rounded-full text-[#6e6157] transition-colors hover:bg-black/5 hover:text-[#211b17] disabled:opacity-50"
            disabled={saving}
            onClick={onClose}
            type="button"
          >
            <X aria-hidden="true" size={18} />
          </button>
        </div>

        <div className="px-6 py-5">
          {savedNotice && (
            <p
              className="mb-3 rounded-xl border border-[#cce7d7] bg-[#eff8f3] px-3 py-2 text-xs leading-relaxed text-[#1f6a48]"
              role="status"
            >
              {savedNotice}
            </p>
          )}
          {error && (
            <p
              className="mb-3 rounded-xl border border-[#f2cec6] bg-[#fff3f0] px-3 py-2 text-xs leading-relaxed text-[#a12f19]"
              role="alert"
            >
              {error}
            </p>
          )}

          {editing ? (
            <form className="space-y-4" onSubmit={handleSave}>
              <div className="space-y-1.5">
                <label className="block text-xs font-medium text-[#5c5048]" htmlFor="profile-name">
                  Name
                </label>
                <input
                  className="h-10 w-full rounded-xl border border-[#e3d9cf] bg-white px-3 text-sm text-[#211b17] outline-none transition-all focus:border-[#d9521e] focus:ring-4 focus:ring-[#d9521e]/12"
                  disabled={saving}
                  id="profile-name"
                  maxLength={100}
                  onChange={(event) => setDraft((current) => ({ ...current, name: event.target.value }))}
                  required
                  type="text"
                  value={draft.name}
                />
              </div>

              <div className="space-y-1.5">
                <label className="block text-xs font-medium text-[#5c5048]" htmlFor="profile-city">
                  City
                </label>
                <input
                  className="h-10 w-full rounded-xl border border-[#e3d9cf] bg-white px-3 text-sm text-[#211b17] outline-none transition-all focus:border-[#d9521e] focus:ring-4 focus:ring-[#d9521e]/12"
                  disabled={saving}
                  id="profile-city"
                  maxLength={50}
                  onChange={(event) => setDraft((current) => ({ ...current, city: event.target.value }))}
                  required
                  type="text"
                  value={draft.city}
                />
              </div>

              <div className="space-y-1.5">
                <label className="block text-xs font-medium text-[#5c5048]" htmlFor="profile-budget">
                  Default budget (INR)
                </label>
                <input
                  className="h-10 w-full rounded-xl border border-[#e3d9cf] bg-white px-3 text-sm text-[#211b17] outline-none transition-all focus:border-[#d9521e] focus:ring-4 focus:ring-[#d9521e]/12"
                  disabled={saving}
                  id="profile-budget"
                  min="1"
                  onChange={(event) => setDraft((current) => ({ ...current, budget: event.target.value }))}
                  required
                  step="0.01"
                  type="number"
                  value={draft.budget}
                />
              </div>

              <fieldset className="space-y-2">
                <legend className="text-xs font-medium text-[#5c5048]">Diet preference</legend>
                <div className="flex flex-wrap gap-2">
                  {DIET_OPTIONS.map((option) => {
                    const selected = draft.diet === option.value
                    return (
                      <button
                        aria-pressed={selected}
                        className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium transition-all ${
                          selected
                            ? 'border-[#1f724d] bg-[#ecf7f1] text-[#185b3d]'
                            : 'border-[#e4dbd2] bg-white text-[#493f37] hover:border-[#d4c8bc]'
                        }`}
                        disabled={saving}
                        key={option.value}
                        onClick={() => setDraft((current) => ({ ...current, diet: option.value }))}
                        type="button"
                      >
                        {selected && <Check aria-hidden="true" size={12} strokeWidth={2.6} />}
                        {option.label}
                      </button>
                    )
                  })}
                </div>
              </fieldset>

              <fieldset className="space-y-2">
                <legend className="text-xs font-medium text-[#5c5048]">Allergens avoided</legend>
                <div className="flex flex-wrap gap-2">
                  {allergenOptions.map((option) => {
                    const selected = draft.allergens.some(
                      (item) => item.toLowerCase() === option.toLowerCase(),
                    )
                    return (
                      <button
                        aria-pressed={selected}
                        className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium transition-all ${
                          selected
                            ? 'border-[#d34053] bg-[#fff1f3] text-[#a52235]'
                            : 'border-[#e4dbd2] bg-white text-[#493f37] hover:border-[#d4c8bc]'
                        }`}
                        disabled={saving}
                        key={option}
                        onClick={() => toggleAllergen(option)}
                        type="button"
                      >
                        {selected && <Check aria-hidden="true" size={12} strokeWidth={2.6} />}
                        {option}
                      </button>
                    )
                  })}
                </div>
              </fieldset>

              <p className="rounded-xl bg-[#f5efe8]/80 px-3 py-2 text-[11.5px] leading-5 text-[#6d6056]">
                Email cannot be changed here. Orders above ₹2,000 still require extra confirmation regardless of budget.
              </p>

              <div className="mt-4 flex gap-2.5">
                <button
                  className="flex-1 rounded-xl border border-[#e5dbd1] bg-white px-4 py-2.5 text-sm font-semibold text-[#332a24] transition-colors hover:bg-[#faf6f1] disabled:opacity-60"
                  disabled={saving}
                  onClick={cancelEdit}
                  type="button"
                >
                  Cancel
                </button>
                <button
                  className="saffron-btn flex-1 rounded-xl px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-60"
                  disabled={saving}
                  type="submit"
                >
                  {saving ? 'Saving…' : 'Save changes'}
                </button>
              </div>
            </form>
          ) : (
            <>
              <div className="mb-3 flex items-center justify-between gap-2">
                <p className="text-[11px] font-semibold uppercase tracking-[0.08em] text-[#8a7c71]">
                  Saved ordering preferences
                </p>
                <button
                  className="inline-flex items-center gap-1 rounded-full border border-[#e5dbd1] bg-white px-2.5 py-1 text-xs font-semibold text-[#473c34] transition-colors hover:bg-[#faf6f1]"
                  onClick={startEdit}
                  type="button"
                >
                  <Pencil aria-hidden="true" size={12} />
                  Edit profile
                </button>
              </div>

              <dl className="divide-y divide-[#f0e8df] rounded-2xl border border-[#ece3d9] bg-white px-4">
                {rows.map(({ icon: Icon, label, value }) => (
                  <div className="flex items-center justify-between gap-4 py-3" key={label}>
                    <dt className="inline-flex items-center gap-2 text-sm text-[#706359]">
                      <Icon aria-hidden="true" className="text-[#9e8f83]" size={15} />
                      <span>{label}</span>
                    </dt>
                    <dd className="break-words text-right text-sm font-semibold text-[#2a221d]">
                      {value}
                    </dd>
                  </div>
                ))}
              </dl>

              <p className="mt-3 rounded-xl bg-[#eff8f3] px-3 py-2 text-xs leading-relaxed text-[#1f6a48]">
                These restrictions are enforced on the server for every restaurant search, menu view, and cart update.
              </p>

              <div className="mt-5 flex gap-2.5">
                <button
                  className="flex-1 rounded-xl border border-[#e5dbd1] bg-white px-4 py-2.5 text-sm font-semibold text-[#332a24] transition-colors hover:bg-[#faf6f1]"
                  onClick={onClose}
                  type="button"
                >
                  Done
                </button>
                <button
                  className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-[#f0d2cb] bg-[#fff4f1] px-4 py-2.5 text-sm font-semibold text-[#a5311a] transition-colors hover:bg-[#fde8e2]"
                  onClick={() => {
                    onClose()
                    onSignOut()
                  }}
                  type="button"
                >
                  <LogOut aria-hidden="true" size={15} />
                  Sign out
                </button>
              </div>
            </>
          )}
        </div>
      </section>
    </div>
  )
}

function AccountModal(props) {
  if (!props.open || !props.profile) return null
  return <AccountModalContent {...props} />
}

export default AccountModal
