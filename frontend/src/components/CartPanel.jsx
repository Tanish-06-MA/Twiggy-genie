import { memo, useState } from 'react'
import {
  ArrowRight,
  Minus,
  Plus,
  ShieldCheck,
  ShoppingBag,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react'
import { formatMoney } from '../lib/session.js'

const CartItemRow = memo(function CartItemRow({ item, disabled, onQuantityChange }) {
  const isSingle = item.quantity <= 1

  return (
    <li className="group flex items-center gap-3 py-3.5 transition-colors">
      <div className="min-w-0 flex-1">
        <p className="truncate text-[13.5px] font-medium text-[var(--text-primary)]">
          {item.name}
        </p>
        <p className="mt-0.5 font-mono text-[11px] tabular-nums text-[var(--text-muted)]">
          {formatMoney(item.unit_price)} each
        </p>
      </div>

      <div
        aria-label={`${item.name} quantity`}
        className="inline-flex shrink-0 items-center rounded-full border border-[var(--border-subtle)] bg-[var(--surface-input)] p-0.5 backdrop-blur-md"
      >
        <button
          aria-label={isSingle ? `Remove ${item.name}` : `Decrease ${item.name} quantity`}
          className={`grid h-7 w-7 place-items-center rounded-full transition-colors disabled:opacity-40 ${
            isSingle
              ? 'text-[var(--danger-text)] hover:bg-[var(--danger-bg)]'
              : 'text-[var(--text-secondary)] hover:bg-[var(--surface-hover)] hover:text-[var(--text-primary)]'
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
        <span className="min-w-6 text-center font-mono text-xs font-semibold tabular-nums text-[var(--text-primary)]">
          {item.quantity}
        </span>
        <button
          aria-label={`Increase ${item.name} quantity`}
          className="grid h-7 w-7 place-items-center rounded-full text-[var(--text-secondary)] transition-colors hover:bg-[var(--surface-hover)] hover:text-[var(--text-primary)] disabled:opacity-40"
          disabled={disabled}
          onClick={() => onQuantityChange(item, item.quantity + 1)}
          type="button"
        >
          <Plus aria-hidden="true" size={12.5} />
        </button>
      </div>

      <span className="w-[62px] shrink-0 text-right font-mono text-[13px] font-semibold tabular-nums text-[var(--text-primary)]">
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
      <div className="flex items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-5 py-4">
        <div className="flex items-center gap-2.5">
          <div className="tone-accent grid h-8 w-8 place-items-center rounded-xl">
            <ShoppingBag aria-hidden="true" size={16} strokeWidth={2.2} />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h2 className="text-[15px] font-bold tracking-[-0.015em] text-[var(--text-primary)]">
                Your cart
              </h2>
              {totalQuantity > 0 && (
                <span className="tone-info rounded-full px-2 py-0.5 text-[11px] font-semibold tabular-nums">
                  {totalQuantity}
                </span>
              )}
            </div>
            {cartLoading && cart?.cart_id && (
              <p className="text-[10.5px] text-[var(--text-muted)]">Syncing…</p>
            )}
          </div>
        </div>

        <div className="flex items-center gap-1.5">
          {items.length > 0 && onClearCart && (
            confirmClear ? (
              <div className="flex items-center gap-1">
                <button
                  className="rounded-lg bg-red-600 px-2 py-1 text-[11px] font-semibold text-white transition-colors hover:bg-red-700 disabled:opacity-50"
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
                  className="rounded-lg px-2 py-1 text-[11px] font-medium text-[var(--text-secondary)] hover:bg-[var(--surface-hover)]"
                  onClick={() => setConfirmClear(false)}
                  type="button"
                >
                  Cancel
                </button>
              </div>
            ) : (
              <button
                aria-label="Clear cart"
                className="rounded-lg px-2 py-1 text-[11.5px] font-medium text-[var(--text-muted)] transition-colors hover:bg-[var(--danger-bg)] hover:text-[var(--danger-text)]"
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
              className="grid h-8 w-8 place-items-center rounded-full text-[var(--text-secondary)] transition-colors hover:bg-[var(--surface-hover)] hover:text-[var(--text-primary)]"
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
            <div className="skeleton-block h-4 w-1/2 animate-pulse rounded-lg" />
            <div className="skeleton-block h-14 animate-pulse rounded-2xl" />
            <div className="skeleton-block h-14 animate-pulse rounded-2xl" />
            <div className="skeleton-block h-14 animate-pulse rounded-2xl" />
          </div>
        ) : items.length === 0 ? (
          <div className="relative flex h-full min-h-[280px] flex-col items-center justify-center overflow-hidden px-4 py-12 text-center">
            <div
              aria-hidden="true"
              className="empty-cart-halo pointer-events-none absolute h-52 w-52 rounded-full blur-2xl"
            />
            <div className="relative mb-5">
              <div className="glass-surface grid h-20 w-20 place-items-center rounded-[26px]">
                <div className="tone-accent grid h-12 w-12 place-items-center rounded-2xl shadow-[0_8px_22px_var(--accent-glow)]">
                  <ShoppingBag aria-hidden="true" size={23} strokeWidth={1.85} />
                </div>
              </div>
              <span
                aria-hidden="true"
                className="saffron-btn absolute -right-1.5 -top-1.5 grid h-6 w-6 place-items-center rounded-full border border-[var(--border-glass)]"
              >
                <Sparkles size={11} strokeWidth={2.4} />
              </span>
            </div>
            <p className="relative text-[15px] font-bold tracking-[-0.015em] text-[var(--text-primary)]">
              Your cart is empty
            </p>
            <p className="relative mt-1.5 max-w-[235px] text-[12.5px] leading-[1.55] text-[var(--text-muted)]">
              Ask Genie to find dishes or swap items — your live cart and totals appear right here.
            </p>
            <div className="relative mt-5 flex flex-wrap items-center justify-center gap-1.5">
              <span className="glass-pill rounded-full px-2.5 py-1 text-[10.5px] font-medium">
                Live sync
              </span>
              <span className="glass-pill rounded-full px-2.5 py-1 text-[10.5px] font-medium">
                Diet-safe
              </span>
              <span className="glass-pill rounded-full px-2.5 py-1 text-[10.5px] font-medium">
                Budget check
              </span>
            </div>
          </div>
        ) : (
          <>
            <div className="glass-card mb-2 flex items-center justify-between gap-2 rounded-2xl px-3.5 py-2.5">
              <div className="min-w-0">
                <p className="text-[10.5px] font-medium uppercase tracking-[0.06em] text-[var(--text-muted)]">
                  Ordering from
                </p>
                <h3 className="truncate text-sm font-bold text-[var(--text-primary)]">
                  {cart.restaurant?.name ?? 'Restaurant'}
                </h3>
              </div>
              <span className="tone-info shrink-0 rounded-full px-2.5 py-1 text-[10.5px] font-semibold">
                {items.length} {items.length === 1 ? 'dish' : 'dishes'}
              </span>
            </div>

            <ul className="divide-y divide-[var(--border-subtle)]">
              {items.map((item) => (
                <CartItemRow
                  disabled={cartLoading || clearing || disabledItemId === item.dish_id}
                  item={item}
                  key={item.dish_id}
                  onQuantityChange={onQuantityChange}
                />
              ))}
            </ul>

            <div className="tone-success mt-3 flex items-start gap-2 rounded-2xl px-3 py-2.5 text-[11.5px] leading-[1.45]">
              <ShieldCheck aria-hidden="true" className="mt-0.5 shrink-0" size={14} strokeWidth={2.2} />
              <span>Dietary and allergen guardrails apply automatically to your saved preferences.</span>
            </div>
          </>
        )}

        {error && (
          <p
            className="tone-danger mt-3 rounded-xl px-3 py-2 text-xs leading-5"
            role="alert"
          >
            {error}
          </p>
        )}
      </div>

      {/* Footer totals & CTA */}
      <div className="border-t border-[var(--border-subtle)] bg-[var(--surface-header)] px-5 py-4 backdrop-blur-xl">
        {hasBudget && (
          <div className="mb-3.5">
            <div className="mb-1.5 flex items-center justify-between text-[11.5px]">
              <span className="font-medium text-[var(--text-secondary)]">Budget usage</span>
              <span
                className={`font-mono font-medium tabular-nums ${
                  overBudget
                    ? 'text-[var(--danger-text)]'
                    : nearBudget
                      ? 'text-[var(--warning-text)]'
                      : 'text-[var(--success-text)]'
                }`}
              >
                {overBudget
                  ? `${formatMoney(Math.abs(remaining))} over`
                  : `${formatMoney(remaining)} left`}
              </span>
            </div>
            <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--surface-subtle)]">
              <div
                className={`h-full rounded-full transition-all duration-300 ${
                  overBudget
                    ? 'bg-red-500'
                    : nearBudget
                      ? 'bg-amber-400'
                      : 'bg-gradient-to-r from-[var(--accent-cyan)] to-[var(--accent-start)]'
                }`}
                style={{ width: `${budgetPct}%` }}
              />
            </div>
          </div>
        )}

        <dl className="mb-4 space-y-1.5 text-sm">
          <div className="flex items-center justify-between">
            <dt className="text-[var(--text-secondary)]">Subtotal</dt>
            <dd className="font-mono text-base font-bold tabular-nums text-[var(--text-primary)]">
              {formatMoney(cart?.subtotal ?? 0)}
            </dd>
          </div>
          {hasBudget && (
            <div className="flex items-center justify-between text-xs text-[var(--text-muted)]">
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
        className="fixed inset-0 z-40 flex justify-end bg-[var(--surface-overlay)] backdrop-blur-[3px] lg:hidden"
        onClick={(event) => {
          if (event.target === event.currentTarget) onCloseDrawer?.()
        }}
        role="dialog"
      >
        <aside className="glass-surface-strong animate-drawer-in h-full w-full max-w-[380px] rounded-none border-y-0 border-r-0">
          {content}
        </aside>
      </div>
    )
  }

  return (
    <aside
      aria-label="Your cart"
      className="glass-rail hidden h-[calc(100vh-64px)] lg:block"
    >
      {content}
    </aside>
  )
})

export default CartPanel
