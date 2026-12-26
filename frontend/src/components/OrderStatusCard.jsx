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
import {
  ApiError,
  cancelOrderRequest,
  fetchGroupPlacedOrder,
  fetchOrderStatus,
  streamGroupPlacedOrderStatus,
  streamOrderStatus,
} from '../lib/api.js'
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
const RECONNECT_DELAYS_MS = [2000, 4000, 8000, 15000]

const OrderStatusCard = memo(function OrderStatusCard({
  initialOrder,
  token,
  onUnauthorized,
  groupId = null,
  allowCancel = true,
}) {
  const [order, setOrder] = useState(initialOrder)
  const [refreshing, setRefreshing] = useState(false)
  const [cancelling, setCancelling] = useState(false)
  const [confirmCancel, setConfirmCancel] = useState(false)
  const [error, setError] = useState('')

  const orderId = initialOrder?.order_id ?? order?.order_id
  const currentStatus = (order?.status ?? 'placed').toLowerCase()
  const isTerminal = TERMINAL_STATUSES.has(currentStatus)
  const canCancel = allowCancel && CANCELLABLE_STATUSES.has(currentStatus)

  const refresh = useCallback(async (signal) => {
    if ((!orderId && !groupId) || !token) return
    setRefreshing(true)
    setError('')
    try {
      const latest = groupId
        ? await fetchGroupPlacedOrder(groupId, token, signal)
        : await fetchOrderStatus(orderId, token, signal)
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
  }, [groupId, orderId, token, onUnauthorized])

  useEffect(() => {
    if ((!orderId && !groupId) || !token || isTerminal) return
    let active = true
    let controller = null
    let reconnectTimer = null
    let attempt = 0
    let reachedTerminal = false

    const scheduleReconnect = () => {
      if (!active || reachedTerminal) return
      const delay = RECONNECT_DELAYS_MS[Math.min(attempt, RECONNECT_DELAYS_MS.length - 1)]
      attempt += 1
      reconnectTimer = window.setTimeout(() => {
        reconnectTimer = null
        connect()
      }, delay)
    }

    const connect = async () => {
      if (!active || reachedTerminal) return
      controller = new AbortController()
      try {
        const streamFn = groupId ? streamGroupPlacedOrderStatus : streamOrderStatus
        const streamTarget = groupId ?? orderId
        await streamFn(streamTarget, token, {
          signal: controller.signal,
          onStatus: (latest) => {
            if (!active) return
            attempt = 0
            setError('')
            setOrder(latest)
            if (TERMINAL_STATUSES.has((latest?.status ?? '').toLowerCase())) {
              reachedTerminal = true
            }
          },
        })
        if (active && !reachedTerminal) {
          scheduleReconnect()
        }
      } catch (err) {
        if (!active || err?.name === 'AbortError') return
        if (err instanceof ApiError && err.status === 401) {
          onUnauthorized?.()
          return
        }
        if (err instanceof ApiError && err.status === 404) {
          setError(err.message)
          return
        }
        setError(err.message)
        scheduleReconnect()
      }
    }

    connect()

    return () => {
      active = false
      if (reconnectTimer !== null) window.clearTimeout(reconnectTimer)
      controller?.abort()
    }
  }, [groupId, orderId, token, isTerminal, onUnauthorized])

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
    <div className="glass-card mt-3 overflow-hidden rounded-2xl p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex items-center gap-2.5">
          <div
            className={`grid h-9 w-9 shrink-0 place-items-center rounded-xl ${
              currentStatus === 'cancelled' ? 'tone-danger' : 'tone-success'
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
              <span className="text-sm font-semibold text-[var(--text-primary)]">
                {currentStatus === 'cancelled'
                  ? 'Order cancelled'
                  : currentStatus === 'delivered'
                    ? 'Order delivered'
                    : 'Order confirmed'}
              </span>
              <span className="glass-pill rounded-full px-2 py-0.5 font-mono text-[11px] font-medium">
                #{orderId}
              </span>
            </div>
            <p className="text-xs text-[var(--text-secondary)]">{restaurantName}</p>
          </div>
        </div>

        <button
          aria-label="Refresh order status"
          className="glass-pill inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11.5px] font-medium disabled:opacity-50"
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
                        activeIndex >= index
                          ? 'bg-gradient-to-r from-[var(--accent-start)] to-[var(--accent-cyan)]'
                          : 'bg-[var(--border-subtle)]'
                      }`}
                    />
                  )}
                  {index < STATUS_STEPS.length - 1 && (
                    <span
                      aria-hidden="true"
                      className={`absolute left-1/2 right-0 top-1/2 h-[2px] -translate-y-1/2 rounded-full ${
                        activeIndex > index
                          ? 'bg-gradient-to-r from-[var(--accent-cyan)] to-[var(--accent-start)]'
                          : 'bg-[var(--border-subtle)]'
                      }`}
                    />
                  )}
                  <span
                    className={`relative z-10 grid h-6 w-6 place-items-center rounded-full border transition-all ${
                      isCurrent
                        ? 'saffron-btn border-transparent text-white shadow-[0_0_0_3px_var(--accent-soft)]'
                        : isDone
                          ? 'tone-success'
                          : 'border-[var(--border-subtle)] bg-[var(--surface-input)] text-[var(--text-muted)]'
                    }`}
                  >
                    <Icon aria-hidden="true" size={12} strokeWidth={2.2} />
                  </span>
                </div>
                <span
                  className={`text-[10px] leading-tight ${
                    isCurrent
                      ? 'font-semibold text-[var(--accent-text)]'
                      : isDone
                        ? 'font-medium text-[var(--text-primary)]'
                        : 'text-[var(--text-muted)]'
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
        <ul className="mt-3.5 divide-y divide-[var(--border-subtle)] rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-subtle)] px-3 py-1 text-xs backdrop-blur-md">
          {items.map((item, idx) => (
            <li className="flex items-center justify-between gap-2 py-1.5" key={item.dish_id ?? idx}>
              <span className="truncate text-[var(--text-primary)]">
                <span className="font-semibold tabular-nums text-[var(--text-muted)]">
                  {item.quantity}×
                </span>{' '}
                {item.name}
              </span>
              <span className="shrink-0 font-mono tabular-nums text-[var(--text-secondary)]">
                {formatMoney(item.line_total)}
              </span>
            </li>
          ))}
          {order?.subtotal !== undefined && (
            <li className="flex items-center justify-between py-2 font-semibold text-[var(--text-primary)]">
              <span>Total</span>
              <span className="font-mono tabular-nums">{formatMoney(order.subtotal)}</span>
            </li>
          )}
        </ul>
      )}

      {error && (
        <p className="tone-danger mt-2.5 rounded-lg px-2.5 py-1.5 text-xs" role="alert">
          {error}
        </p>
      )}

      {canCancel && (
        <div className="mt-3 flex items-center justify-end gap-2">
          {confirmCancel ? (
            <>
              <span className="text-xs text-[var(--text-secondary)]">Cancel this order?</span>
              <button
                className="rounded-lg bg-red-600 px-3 py-1.5 text-xs font-semibold text-white transition-colors hover:bg-red-700 disabled:opacity-50"
                disabled={cancelling}
                onClick={handleCancel}
                type="button"
              >
                {cancelling ? 'Cancelling…' : 'Yes, cancel'}
              </button>
              <button
                className="glass-pill rounded-lg px-2.5 py-1.5 text-xs font-medium"
                disabled={cancelling}
                onClick={() => setConfirmCancel(false)}
                type="button"
              >
                Keep
              </button>
            </>
          ) : (
            <button
              className="tone-danger rounded-lg px-3 py-1.5 text-xs font-medium transition-opacity hover:opacity-85"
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
