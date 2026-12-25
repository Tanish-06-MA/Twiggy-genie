import { memo, useCallback, useEffect, useState } from 'react'
import {
  Bike,
  CheckCircle2,
  ChefHat,
  Clock3,
  PackageCheck,
  RefreshCw,
  XCircle,
} from 'lucide-react'
import { ApiError, cancelOrderRequest, fetchOrderStatus } from '../lib/api.js'
import { formatMoney } from '../lib/session.js'

const STATUS_STEPS = [
  { key: 'placed', label: 'Placed', icon: Clock3 },
  { key: 'accepted', label: 'Accepted', icon: CheckCircle2 },
  { key: 'preparing', label: 'Preparing', icon: ChefHat },
  { key: 'out_for_delivery', label: 'On the way', icon: Bike },
  { key: 'delivered', label: 'Delivered', icon: PackageCheck },
]

const TERMINAL_STATUSES = new Set(['delivered', 'cancelled'])
const CANCELLABLE_STATUSES = new Set(['placed', 'accepted'])

const OrderStatusCard = memo(function OrderStatusCard({ initialOrder, token, onUnauthorized }) {
  const [order, setOrder] = useState(initialOrder)
  const [refreshing, setRefreshing] = useState(false)
  const [cancelling, setCancelling] = useState(false)
  const [confirmCancel, setConfirmCancel] = useState(false)
  const [error, setError] = useState('')

  const orderId = order?.order_id
  const currentStatus = (order?.status ?? 'placed').toLowerCase()
  const isTerminal = TERMINAL_STATUSES.has(currentStatus)
  const canCancel = CANCELLABLE_STATUSES.has(currentStatus)

  const refresh = useCallback(async (signal) => {
    if (!orderId || !token) return
    setRefreshing(true)
    setError('')
    try {
      const latest = await fetchOrderStatus(orderId, token, signal)
      setOrder(latest)
    } catch (err) {
      if (err?.name === 'AbortError') return
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized?.()
        return
      }
      setError(err.message)
    } finally {
      setRefreshing(false)
    }
  }, [orderId, token, onUnauthorized])

  useEffect(() => {
    if (!orderId || !token || isTerminal) return
    const controller = new AbortController()
    const timer = window.setInterval(() => {
      if (!document.hidden) refresh(controller.signal)
    }, 15000)
    return () => {
      window.clearInterval(timer)
      controller.abort()
    }
  }, [orderId, token, isTerminal, refresh])

  async function handleCancel() {
    setCancelling(true)
    setError('')
    try {
      const updated = await cancelOrderRequest(orderId, token)
      setOrder(updated)
      setConfirmCancel(false)
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized?.()
        return
      }
      setError(err.message)
    } finally {
      setCancelling(false)
    }
  }

  if (!orderId) return null

  const activeIndex = STATUS_STEPS.findIndex((step) => step.key === currentStatus)
  const restaurantName = order?.restaurant?.name ?? 'Restaurant'
  const items = Array.isArray(order?.items) ? order.items : []

  return (
    <div className="mt-3 overflow-hidden rounded-2xl border border-[#dce8df] bg-gradient-to-br from-[#f6fbf7] via-white to-[#fcf8f3] p-4 shadow-[0_6px_18px_rgba(31,114,77,0.06)]">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <div
            className={`grid h-9 w-9 shrink-0 place-items-center rounded-xl ${
              currentStatus === 'cancelled'
                ? 'bg-[#fceae6] text-[#a9321b]'
                : 'bg-[#e3f3e9] text-[#1c6d49]'
            }`}
          >
            {currentStatus === 'cancelled' ? (
              <XCircle aria-hidden="true" size={18} />
            ) : (
              <CheckCircle2 aria-hidden="true" size={18} />
            )}
          </div>
          <div>
            <div className="flex items-center gap-2">
              <span className="text-sm font-semibold text-[#211b17]">
                {currentStatus === 'cancelled' ? 'Order cancelled' : 'Order confirmed'}
              </span>
              <span className="rounded-full border border-[#e3dbd1] bg-white px-2 py-0.5 font-mono text-[11px] font-medium text-[#52463e]">
                #{orderId}
              </span>
            </div>
            <p className="text-xs text-[#695d54]">{restaurantName}</p>
          </div>
        </div>

        <button
          aria-label="Refresh order status"
          className="inline-flex items-center gap-1 rounded-full border border-[#e2d8ce] bg-white px-2.5 py-1 text-[11.5px] font-medium text-[#534840] transition-colors hover:bg-[#faf6f1] disabled:opacity-50"
          disabled={refreshing}
          onClick={() => refresh()}
          type="button"
        >
          <RefreshCw aria-hidden="true" className={refreshing ? 'animate-spin' : ''} size={12} />
          Refresh
        </button>
      </div>

      {currentStatus !== 'cancelled' && (
        <ol aria-label="Order progress" className="mt-4 grid grid-cols-5 gap-1">
          {STATUS_STEPS.map((step, index) => {
            const Icon = step.icon
            const isDone = activeIndex >= index
            const isCurrent = activeIndex === index
            return (
              <li className="flex flex-col items-center gap-1.5 text-center" key={step.key}>
                <div className="relative flex w-full items-center justify-center">
                  {index > 0 && (
                    <span
                      aria-hidden="true"
                      className={`absolute left-0 right-1/2 top-1/2 h-[2px] -translate-y-1/2 rounded-full ${
                        activeIndex >= index ? 'bg-[#2a865c]' : 'bg-[#e6ddd4]'
                      }`}
                    />
                  )}
                  {index < STATUS_STEPS.length - 1 && (
                    <span
                      aria-hidden="true"
                      className={`absolute left-1/2 right-0 top-1/2 h-[2px] -translate-y-1/2 rounded-full ${
                        activeIndex > index ? 'bg-[#2a865c]' : 'bg-[#e6ddd4]'
                      }`}
                    />
                  )}
                  <span
                    className={`relative z-10 grid h-6 w-6 place-items-center rounded-full border transition-all ${
                      isCurrent
                        ? 'border-[#1f724d] bg-[#1f724d] text-white shadow-[0_0_0_3px_rgba(31,114,77,0.16)]'
                        : isDone
                          ? 'border-[#2a865c] bg-[#e3f3e9] text-[#1c6d49]'
                          : 'border-[#e0d6cb] bg-white text-[#a19489]'
                    }`}
                  >
                    <Icon aria-hidden="true" size={12} strokeWidth={2.2} />
                  </span>
                </div>
                <span
                  className={`text-[10px] leading-tight ${
                    isCurrent
                      ? 'font-semibold text-[#185b3d]'
                      : isDone
                        ? 'font-medium text-[#3b322b]'
                        : 'text-[#8c7f75]'
                  }`}
                >
                  {step.label}
                </span>
              </li>
            )
          })}
        </ol>
      )}

      {items.length > 0 && (
        <ul className="mt-3.5 divide-y divide-[#eee6dd] rounded-xl border border-[#ece3da] bg-white/80 px-3 py-1 text-xs">
          {items.map((item, idx) => (
            <li className="flex items-center justify-between gap-2 py-1.5" key={item.dish_id ?? idx}>
              <span className="truncate text-[#332a24]">
                <span className="font-semibold tabular-nums text-[#75685e]">{item.quantity}×</span>{' '}
                {item.name}
              </span>
              <span className="shrink-0 font-mono tabular-nums text-[#52463e]">
                {formatMoney(item.line_total)}
              </span>
            </li>
          ))}
          {order?.subtotal !== undefined && (
            <li className="flex items-center justify-between py-2 font-semibold text-[#211b17]">
              <span>Total</span>
              <span className="font-mono tabular-nums">{formatMoney(order.subtotal)}</span>
            </li>
          )}
        </ul>
      )}

      {error && (
        <p className="mt-2.5 rounded-lg bg-[#fff0ec] px-2.5 py-1.5 text-xs text-[#9e2f19]" role="alert">
          {error}
        </p>
      )}

      {canCancel && (
        <div className="mt-3 flex items-center justify-end gap-2">
          {confirmCancel ? (
            <>
              <span className="text-xs text-[#695d54]">Cancel this order?</span>
              <button
                className="rounded-lg bg-[#b93319] px-3 py-1.5 text-xs font-semibold text-white hover:bg-[#9c2812] disabled:opacity-50"
                disabled={cancelling}
                onClick={handleCancel}
                type="button"
              >
                {cancelling ? 'Cancelling…' : 'Yes, cancel'}
              </button>
              <button
                className="rounded-lg border border-[#dfd5ca] bg-white px-2.5 py-1.5 text-xs font-medium text-[#4a4038] hover:bg-[#faf6f1]"
                disabled={cancelling}
                onClick={() => setConfirmCancel(false)}
                type="button"
              >
                Keep
              </button>
            </>
          ) : (
            <button
              className="rounded-lg border border-[#edd2cb] bg-white px-3 py-1.5 text-xs font-medium text-[#a3321b] transition-colors hover:bg-[#fff3ef]"
              onClick={() => setConfirmCancel(true)}
              type="button"
            >
              Cancel order
            </button>
          )}
        </div>
      )}
    </div>
  )
})

export default OrderStatusCard
