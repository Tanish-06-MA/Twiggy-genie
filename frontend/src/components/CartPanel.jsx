import { memo, useState } from 'react'
import {
  ArrowRight,
  Minus,
  Plus,
  ShieldCheck,
  ShoppingBag,
  Trash2,
  X,
} from 'lucide-react'
import { formatMoney } from '../lib/session.js'

const CartItemRow = memo(function CartItemRow({ item, disabled, onQuantityChange }) {
  const isSingle = item.quantity <= 1

  return (
    <li className="group flex items-center gap-3 py-3.5 transition-colors">
      <div className="min-w-0 flex-1">
        <p className="truncate text-[13.5px] font-medium text-[#241e19]">{item.name}</p>
        <p className="mt-0.5 font-mono text-[11px] tabular-nums text-[#84766b]">
          {formatMoney(item.unit_price)} each
        </p>
      </div>

      <div
        aria-label={`${item.name} quantity`}
        className="inline-flex shrink-0 items-center rounded-full border border-[#e5dbd1] bg-white/95 p-0.5 shadow-[0_1px_2px_rgba(33,27,23,0.03)]"
      >
        <button
          aria-label={isSingle ? `Remove ${item.name}` : `Decrease ${item.name} quantity`}
          className={`grid h-7 w-7 place-items-center rounded-full transition-colors disabled:opacity-40 ${
            isSingle
              ? 'text-[#9e4736] hover:bg-[#fff0ec]'
              : 'text-[#5c5048] hover:bg-[#f4eee7]'
          }`}
          disabled={disabled}
          onClick={() => onQuantityChange(item, item.quantity - 1)}
          type="button"
        >
          {isSingle ? (
            <Trash2 aria-hidden="true" size={12.5} />
          ) : (
            <Minus aria-hidden="true" size={12.5} />
          )}
        </button>
        <span className="min-w-6 text-center font-mono text-xs font-semibold tabular-nums text-[#211b17]">
          {item.quantity}
        </span>
        <button
          aria-label={`Increase ${item.name} quantity`}
          className="grid h-7 w-7 place-items-center rounded-full text-[#5c5048] transition-colors hover:bg-[#f4eee7] disabled:opacity-40"
          disabled={disabled}
          onClick={() => onQuantityChange(item, item.quantity + 1)}
          type="button"
        >
          <Plus aria-hidden="true" size={12.5} />
        </button>
      </div>

      <span className="w-[62px] shrink-0 text-right font-mono text-[13px] font-semibold tabular-nums text-[#211b17]">
        {formatMoney(item.line_total)}
      </span>
    </li>
  )
})

const CartPanel = memo(function CartPanel({
  cart,
  cartLoading,
  error,
  busy,
  disabledItemId,
  clearing,
  onQuantityChange,
  onClearCart,
  onPreview,
  onCloseDrawer,
  isDrawer = false,
}) {
  const [confirmClear, setConfirmClear] = useState(false)

  const items = cart?.items ?? []
  const subtotalNum = Number(cart?.subtotal ?? 0)
  const budgetNum = Number(cart?.budget ?? 0)
  const hasBudget = Number.isFinite(budgetNum) && budgetNum > 0
  const budgetPct = hasBudget ? Math.min(100, Math.max(0, (subtotalNum / budgetNum) * 100)) : 0
  const remaining = hasBudget ? budgetNum - subtotalNum : 0
  const overBudget = hasBudget && subtotalNum > budgetNum
  const nearBudget = hasBudget && !overBudget && budgetPct >= 80
  const totalQuantity = items.reduce((sum, item) => sum + Number(item.quantity || 0), 0)

  const content = (
    <div className="flex h-full flex-col">
      {/* Header */}
      <div className="flex items-center justify-between gap-2 border-b border-[#ece2d8]/80 px-5 py-4">
        <div className="flex items-center gap-2.5">
          <div className="grid h-8 w-8 place-items-center rounded-xl bg-gradient-to-br from-[#fff1e8] to-[#f9dccb] text-[#c04314]">
            <ShoppingBag aria-hidden="true" size={16} strokeWidth={2.2} />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-[15px] font-bold tracking-[-0.015em] text-[#211b17]">Your cart</h2>
              {totalQuantity > 0 && (
                <span className="rounded-full bg-[#e9f5ee] px-2 py-0.5 text-[11px] font-semibold tabular-nums text-[#1f6a48]">
                  {totalQuantity}
                </span>
              )}
            </div>
            {cartLoading && cart?.cart_id && (
              <p className="text-[10.5px] text-[#8a7c71]">Syncing…</p>
            )}
          </div>
        </div>

        <div className="flex items-center gap-1.5">
          {items.length > 0 && onClearCart && (
            confirmClear ? (
              <div className="flex items-center gap-1">
                <button
                  className="rounded-lg bg-[#b93319] px-2 py-1 text-[11px] font-semibold text-white hover:bg-[#9a2711] disabled:opacity-50"
                  disabled={clearing || cartLoading}
                  onClick={async () => {
                    await onClearCart()
                    setConfirmClear(false)
                  }}
                  type="button"
                >
                  {clearing ? '…' : 'Clear'}
                </button>
                <button
                  className="rounded-lg px-2 py-1 text-[11px] font-medium text-[#6f6258] hover:bg-[#f3ece4]"
                  onClick={() => setConfirmClear(false)}
                  type="button"
                >
                  Cancel
                </button>
              </div>
            ) : (
              <button
                aria-label="Clear cart"
                className="rounded-lg px-2 py-1 text-[11.5px] font-medium text-[#84766b] transition-colors hover:bg-[#fff0ec] hover:text-[#a1321b]"
                disabled={cartLoading || clearing}
                onClick={() => setConfirmClear(true)}
                type="button"
              >
                Clear
              </button>
            )
          )}

          {isDrawer && (
            <button
              aria-label="Close cart"
              className="grid h-8 w-8 place-items-center rounded-full text-[#66594f] hover:bg-black/5 hover:text-[#211b17]"
              onClick={onCloseDrawer}
              type="button"
            >
              <X aria-hidden="true" size={18} />
            </button>
          )}
        </div>
      </div>

      {/* Body */}
      <div className="atelier-scroll min-h-0 flex-1 overflow-y-auto px-5 py-4">
        {cartLoading && !cart?.cart_id ? (
          <div aria-live="polite" className="space-y-3 py-2">
            <div className="h-4 w-1/2 animate-pulse rounded-lg bg-[#ece3da]" />
            <div className="h-14 animate-pulse rounded-2xl bg-[#f3ede6]" />
            <div className="h-14 animate-pulse rounded-2xl bg-[#f3ede6]" />
            <div className="h-14 animate-pulse rounded-2xl bg-[#f3ede6]" />
          </div>
        ) : items.length === 0 ? (
          <div className="flex h-full min-h-[220px] flex-col items-center justify-center rounded-2xl border border-dashed border-[#dfd4c8] bg-white/45 px-5 py-10 text-center">
            <div className="grid h-12 w-12 place-items-center rounded-2xl bg-[#f4ede5] text-[#9b8c7f]">
              <ShoppingBag aria-hidden="true" size={22} strokeWidth={1.8} />
            </div>
            <p className="mt-3.5 text-sm font-semibold text-[#3c322b]">Your cart is empty</p>
            <p className="mt-1 max-w-[220px] text-xs leading-5 text-[#7c6e63]">
              Ask Genie to discover restaurants or add dishes — everything updates here live.
            </p>
          </div>
        ) : (
          <>
            <div className="mb-2 flex items-center justify-between gap-2 rounded-2xl border border-[#ece3d9] bg-white/75 px-3.5 py-2.5">
              <div className="min-w-0">
                <p className="text-[10.5px] font-medium uppercase tracking-[0.06em] text-[#8f8175]">
                  Ordering from
                </p>
                <h3 className="truncate text-sm font-bold text-[#211b17]">
                  {cart.restaurant?.name ?? 'Restaurant'}
                </h3>
              </div>
              <span className="shrink-0 rounded-full bg-[#eff8f3] px-2.5 py-1 text-[10.5px] font-semibold text-[#1f6a48]">
                {items.length} {items.length === 1 ? 'dish' : 'dishes'}
              </span>
            </div>

            <ul className="divide-y divide-[#ede4db]">
              {items.map((item) => (
                <CartItemRow
                  disabled={cartLoading || clearing || disabledItemId === item.dish_id}
                  item={item}
                  key={item.dish_id}
                  onQuantityChange={onQuantityChange}
                />
              ))}
            </ul>

            <div className="mt-3 flex items-start gap-2 rounded-2xl border border-[#dceadf] bg-[#f1f9f4]/90 px-3 py-2.5 text-[11.5px] leading-[1.45] text-[#1e6847]">
              <ShieldCheck aria-hidden="true" className="mt-0.5 shrink-0" size={14} strokeWidth={2.2} />
              <span>Dietary and allergen guardrails apply automatically to your saved preferences.</span>
            </div>
          </>
        )}

        {error && (
          <p
            className="mt-3 rounded-xl border border-[#f2cec6] bg-[#fff3f0] px-3 py-2 text-xs leading-5 text-[#a12f19]"
            role="alert"
          >
            {error}
          </p>
        )}
      </div>

      {/* Footer totals & CTA */}
      <div className="border-t border-[#ece2d8]/85 bg-white/70 px-5 py-4 backdrop-blur-md">
        {hasBudget && (
          <div className="mb-3.5">
            <div className="mb-1.5 flex items-center justify-between text-[11.5px]">
              <span className="font-medium text-[#6f6258]">Budget usage</span>
              <span
                className={`font-mono font-medium tabular-nums ${
                  overBudget
                    ? 'text-[#b43018]'
                    : nearBudget
                      ? 'text-[#9e6210]'
                      : 'text-[#1f6a48]'
                }`}
              >
                {overBudget
                  ? `${formatMoney(Math.abs(remaining))} over`
                  : `${formatMoney(remaining)} left`}
              </span>
            </div>
            <div className="h-1.5 w-full overflow-hidden rounded-full bg-[#ece3da]">
              <div
                className={`h-full rounded-full transition-all duration-300 ${
                  overBudget
                    ? 'bg-[#c93d20]'
                    : nearBudget
                      ? 'bg-[#d48b1e]'
                      : 'bg-gradient-to-r from-[#2c8a5f] to-[#1f724d]'
                }`}
                style={{ width: `${budgetPct}%` }}
              />
            </div>
          </div>
        )}

        <dl className="mb-4 space-y-1.5 text-sm">
          <div className="flex items-center justify-between">
            <dt className="text-[#6d6056]">Subtotal</dt>
            <dd className="font-mono text-base font-bold tabular-nums text-[#211b17]">
              {formatMoney(cart?.subtotal ?? 0)}
            </dd>
          </div>
          {hasBudget && (
            <div className="flex items-center justify-between text-xs text-[#84766b]">
              <dt>Saved budget</dt>
              <dd className="font-mono tabular-nums">{formatMoney(cart.budget)}</dd>
            </div>
          )}
        </dl>

        <button
          className="saffron-btn inline-flex w-full items-center justify-center gap-2 rounded-xl px-4 py-3 text-sm font-semibold text-white disabled:opacity-45 disabled:shadow-none"
          disabled={cartLoading || clearing || busy || items.length === 0}
          onClick={() => {
            onPreview()
            if (isDrawer) onCloseDrawer?.()
          }}
          type="button"
        >
          <span>Review &amp; Preview Order</span>
          <ArrowRight aria-hidden="true" size={16} />
        </button>
      </div>
    </div>
  )

  if (isDrawer) {
    return (
      <div
        aria-label="Your cart drawer"
        aria-modal="true"
        className="fixed inset-0 z-40 flex justify-end bg-[#211811]/28 backdrop-blur-[2px] lg:hidden"
        onClick={(event) => {
          if (event.target === event.currentTarget) onCloseDrawer?.()
        }}
        role="dialog"
      >
        <aside className="animate-drawer-in h-full w-full max-w-[380px] border-l border-white/75 bg-[#fdfaf7]/94 shadow-[0_0_50px_rgba(33,24,17,0.18)] backdrop-blur-2xl">
          {content}
        </aside>
      </div>
    )
  }

  return (
    <aside
      aria-label="Your cart"
      className="hidden h-[calc(100vh-64px)] border-l border-[#e6dcd2]/80 bg-[#fffcfa]/68 backdrop-blur-xl lg:block"
    >
      {content}
    </aside>
  )
})

export default CartPanel
