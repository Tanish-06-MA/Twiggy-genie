import { useEffect } from 'react'
import { LogOut, MapPin, ShieldCheck, UserRound, Wallet, X } from 'lucide-react'
import { formatDietLabel, formatMoney } from '../lib/session.js'

function AccountModal({ open, profile, budget, onClose, onSignOut }) {
  useEffect(() => {
    if (!open) return
    function onKeyDown(event) {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [open, onClose])

  if (!open || !profile) return null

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
    ...(budget !== undefined && Number.isFinite(Number(budget)) && Number(budget) > 0
      ? [{ icon: Wallet, label: 'Default budget', value: formatMoney(budget) }]
      : []),
  ]

  return (
    <div
      aria-labelledby="account-modal-title"
      aria-modal="true"
      className="fixed inset-0 z-50 flex items-center justify-center bg-[#211811]/30 p-4 backdrop-blur-sm"
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose()
      }}
      role="dialog"
    >
      <section className="animate-modal-in w-full max-w-md overflow-hidden rounded-3xl border border-white/80 bg-[#fffdfa]/95 shadow-[0_24px_64px_rgba(33,24,17,0.18)] backdrop-blur-2xl">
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
            className="grid h-8 w-8 place-items-center rounded-full text-[#6e6157] transition-colors hover:bg-black/5 hover:text-[#211b17]"
            onClick={onClose}
            type="button"
          >
            <X aria-hidden="true" size={18} />
          </button>
        </div>

        <div className="px-6 py-5">
          <p className="mb-3 text-[11px] font-semibold uppercase tracking-[0.08em] text-[#8a7c71]">
            Saved ordering preferences
          </p>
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
        </div>
      </section>
    </div>
  )
}

export default AccountModal
