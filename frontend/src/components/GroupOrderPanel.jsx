import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Check,
  Copy,
  Link2,
  Lock,
  Minus,
  Plus,
  RefreshCw,
  ShieldAlert,
  Trash2,
  Unlock,
  UserMinus,
  Users,
  X,
} from 'lucide-react'
import {
  ApiError,
  addGroupOrderItem,
  cancelGroupOrder,
  confirmHighValueGroupOrder,
  createGroupOrder,
  fetchRestaurantMenu,
  getGroupOrder,
  joinGroupOrder,
  listGroupOrders,
  lockGroupOrder,
  placeGroupOrder,
  previewGroupOrder,
  removeGroupOrderItem,
  removeGroupOrderMember,
  searchRestaurants,
  unlockGroupOrder,
  updateGroupOrderItem,
} from '../lib/api.js'
import {
  buildGroupInviteLink,
  groupItemsByMember,
  groupStatusMeta,
  normalizeInviteCode,
} from '../lib/groupOrders.js'
import { formatMoney } from '../lib/session.js'
import OrderStatusCard from './OrderStatusCard.jsx'

function GroupOrderPanelContent({
  open,
  token,
  profile,
  initialInviteCode,
  onClose,
  onUnauthorized,
}) {
  const [groups, setGroups] = useState([])
  const [activeGroup, setActiveGroup] = useState(null)
  const [restaurants, setRestaurants] = useState([])
  const [menuDishes, setMenuDishes] = useState([])
  const [loading, setLoading] = useState(true)
  const [busyAction, setBusyAction] = useState('')
  const [error, setError] = useState('')
  const [copiedMode, setCopiedMode] = useState('')

  const [selectedRestaurantId, setSelectedRestaurantId] = useState('')
  const [groupName, setGroupName] = useState('')
  const [inviteInput, setInviteInput] = useState(initialInviteCode || '')
  const [selectedDishId, setSelectedDishId] = useState('')
  const [dishQty, setDishQty] = useState(1)
  const [preview, setPreview] = useState(null)
  const [confirmCancel, setConfirmCancel] = useState(false)

  const handleError = useCallback(
    (err) => {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized?.()
        return
      }
      setError(err?.message || 'Group order request failed.')
    },
    [onUnauthorized],
  )

  const userCity = profile?.city

  const loadListAndRestaurants = useCallback(async () => {
    setLoading(true)
    setError('')
    try {
      const [groupResp, restResp] = await Promise.all([
        listGroupOrders(token),
        searchRestaurants(token, { city: userCity, availability: 'open', pageSize: 20 }),
      ])
      const list = groupResp?.groups ?? []
      setGroups(list)
      const restList = restResp?.results ?? []
      setRestaurants(restList)
      setSelectedRestaurantId((prev) => prev || (restList[0]?.id ?? ''))
      return list
    } catch (err) {
      handleError(err)
      return []
    } finally {
      setLoading(false)
    }
  }, [handleError, token, userCity])

  const loadGroupDetail = useCallback(
    async (groupId) => {
      setError('')
      try {
        const detail = await getGroupOrder(groupId, token)
        setActiveGroup(detail)
        setPreview(
          detail.active_preview
            ? {
                ...detail.active_preview,
                group_id: detail.id,
              }
            : null,
        )
        if (detail.status === 'open' && detail.restaurant?.id) {
          const menuResp = await fetchRestaurantMenu(detail.restaurant.id, token)
          const dishes = menuResp?.dishes ?? []
          setMenuDishes(dishes)
          setSelectedDishId((prev) =>
            dishes.some((d) => d.id === prev) ? prev : (dishes[0]?.id ?? ''),
          )
        } else {
          setMenuDishes([])
        }
      } catch (err) {
        handleError(err)
      }
    },
    [handleError, token],
  )

  useEffect(() => {
    if (!open) return
    let active = true
    Promise.all([
      listGroupOrders(token),
      searchRestaurants(token, { city: userCity, availability: 'open', pageSize: 20 }),
    ])
      .then(([groupResp, restResp]) => {
        if (!active) return
        setGroups(groupResp?.groups ?? [])
        const restList = restResp?.results ?? []
        setRestaurants(restList)
        setSelectedRestaurantId((prev) => prev || (restList[0]?.id ?? ''))
        setError('')
      })
      .catch((err) => {
        if (active) handleError(err)
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [handleError, open, token, userCity])

  const runAction = useCallback(
    async (label, fn) => {
      setBusyAction(label)
      setError('')
      try {
        const result = await fn()
        return result
      } catch (err) {
        handleError(err)
        return null
      } finally {
        setBusyAction('')
      }
    },
    [handleError],
  )

  async function handleCreate(event) {
    event.preventDefault()
    if (!selectedRestaurantId) return
    const created = await runAction('create', () =>
      createGroupOrder(
        {
          restaurant_id: selectedRestaurantId,
          ...(groupName.trim() ? { name: groupName.trim() } : {}),
        },
        token,
      ),
    )
    if (!created) return
    setGroupName('')
    setActiveGroup(created)
    setPreview(null)
    await loadListAndRestaurants()
    await loadGroupDetail(created.id)
  }

  async function handleJoin(event) {
    event.preventDefault()
    const code = normalizeInviteCode(inviteInput)
    if (!code) return
    const joined = await runAction('join', () => joinGroupOrder(code, token))
    if (!joined) return
    setInviteInput('')
    setActiveGroup(joined)
    setPreview(null)
    await loadListAndRestaurants()
    await loadGroupDetail(joined.id)
  }

  async function handleAddDish(event) {
    event.preventDefault()
    if (!activeGroup || !selectedDishId) return
    const updated = await runAction('add-item', () =>
      addGroupOrderItem(activeGroup.id, selectedDishId, Number(dishQty) || 1, token),
    )
    if (!updated) return
    setActiveGroup(updated)
    setPreview(null)
    setDishQty(1)
  }

  async function handleUpdateItem(item, nextQty) {
    if (!activeGroup) return
    const updated = await runAction(`item-${item.id}`, () =>
      nextQty < 1
        ? removeGroupOrderItem(activeGroup.id, item.id, token)
        : updateGroupOrderItem(activeGroup.id, item.id, nextQty, token),
    )
    if (!updated) return
    setActiveGroup(updated)
    setPreview(null)
  }

  async function handleRemoveMember(memberUserId) {
    if (!activeGroup) return
    const updated = await runAction(`member-${memberUserId}`, () =>
      removeGroupOrderMember(activeGroup.id, memberUserId, token),
    )
    if (!updated) return
    setActiveGroup(updated)
    setPreview(null)
  }

  async function handleCopy(text, mode) {
    if (!text) return
    try {
      await navigator.clipboard.writeText(text)
      setCopiedMode(mode)
      window.setTimeout(() => setCopiedMode(''), 1800)
    } catch {
      // Clipboard may be unavailable.
    }
  }

  const groupedMembers = useMemo(
    () =>
      activeGroup
        ? groupItemsByMember(activeGroup.items, activeGroup.members)
        : [],
    [activeGroup],
  )

  const statusMeta = activeGroup ? groupStatusMeta(activeGroup.status) : null
  const inviteLink = activeGroup ? buildGroupInviteLink(activeGroup.invite_code) : ''

  return (
    <div
      aria-label="Group ordering"
      aria-modal="true"
      className="fixed inset-0 z-50 flex justify-end bg-[var(--surface-overlay)] backdrop-blur-[3px]"
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose()
      }}
      role="dialog"
    >
      <aside className="glass-surface-strong animate-drawer-in flex h-full w-full max-w-[460px] flex-col rounded-none border-y-0 border-r-0">
        {/* Header */}
        <div className="flex items-center justify-between gap-2 border-b border-[var(--border-subtle)] px-5 py-4">
          <div className="flex items-center gap-2.5">
            <div className="tone-accent grid h-9 w-9 place-items-center rounded-xl">
              <Users aria-hidden="true" size={17} strokeWidth={2.2} />
            </div>
            <div>
              <h2 className="text-[15.5px] font-bold text-[var(--text-primary)]">
                Group ordering
              </h2>
              <p className="text-[11px] text-[var(--text-muted)]">
                Share an invite code and order together
              </p>
            </div>
          </div>
          <div className="flex items-center gap-1">
            <button
              aria-label="Refresh group orders"
              className="grid h-8 w-8 place-items-center rounded-full text-[var(--text-secondary)] transition-colors hover:bg-[var(--surface-hover)] hover:text-[var(--text-primary)]"
              onClick={() =>
                activeGroup ? loadGroupDetail(activeGroup.id) : loadListAndRestaurants()
              }
              type="button"
            >
              <RefreshCw aria-hidden="true" size={15} />
            </button>
            <button
              aria-label="Close group ordering"
              className="grid h-8 w-8 place-items-center rounded-full text-[var(--text-secondary)] transition-colors hover:bg-[var(--surface-hover)] hover:text-[var(--text-primary)]"
              onClick={onClose}
              type="button"
            >
              <X aria-hidden="true" size={18} />
            </button>
          </div>
        </div>

        {/* Body */}
        <div className="atelier-scroll min-h-0 flex-1 space-y-4 overflow-y-auto px-5 py-4">
          {error && (
            <div className="tone-danger rounded-xl px-3 py-2 text-xs leading-5" role="alert">
              {error}
            </div>
          )}

          {activeGroup ? (
            <div className="space-y-4">
              <div className="flex items-center justify-between gap-2">
                <button
                  className="text-xs font-semibold text-[var(--accent-text)] transition-opacity hover:underline hover:opacity-90"
                  onClick={() => {
                    setActiveGroup(null)
                    setPreview(null)
                    setConfirmCancel(false)
                    loadListAndRestaurants()
                  }}
                  type="button"
                >
                  ← All groups
                </button>
                <span
                  className={`rounded-full px-2.5 py-0.5 text-[11px] font-semibold ${statusMeta.className}`}
                >
                  {statusMeta.label}
                </span>
              </div>

              <div className="glass-card rounded-2xl p-3.5">
                <h3 className="text-[15px] font-bold text-[var(--text-primary)]">
                  {activeGroup.name || `${activeGroup.restaurant?.name} group`}
                </h3>
                <p className="text-xs text-[var(--text-secondary)]">
                  {activeGroup.restaurant?.name}
                </p>

                {activeGroup.status === 'open' && (
                  <div className="mt-3 flex flex-wrap items-center gap-2 rounded-xl border border-[var(--border-subtle)] bg-[var(--surface-subtle)] p-2.5">
                    <div className="min-w-0 flex-1">
                      <p className="text-[10px] font-semibold uppercase tracking-[0.06em] text-[var(--text-muted)]">
                        Invite code
                      </p>
                      <p className="font-mono text-sm font-bold tracking-[0.08em] text-[var(--text-primary)]">
                        {activeGroup.invite_code}
                      </p>
                    </div>
                    <button
                      className="glass-pill inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-[11px] font-semibold"
                      onClick={() => handleCopy(activeGroup.invite_code, 'code')}
                      type="button"
                    >
                      {copiedMode === 'code' ? <Check size={12} /> : <Copy size={12} />}
                      {copiedMode === 'code' ? 'Copied' : 'Code'}
                    </button>
                    {inviteLink && (
                      <button
                        className="glass-pill inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-[11px] font-semibold"
                        onClick={() => handleCopy(inviteLink, 'link')}
                        type="button"
                      >
                        {copiedMode === 'link' ? <Check size={12} /> : <Link2 size={12} />}
                        {copiedMode === 'link' ? 'Copied' : 'Link'}
                      </button>
                    )}
                  </div>
                )}

                <div className="mt-3 flex items-center justify-between text-xs text-[var(--text-secondary)]">
                  <span>
                    {activeGroup.member_count} participant{activeGroup.member_count === 1 ? '' : 's'} ·{' '}
                    {activeGroup.item_count} item{activeGroup.item_count === 1 ? '' : 's'}
                  </span>
                  <span className="font-mono text-sm font-bold text-[var(--text-primary)]">
                    {formatMoney(activeGroup.subtotal)}
                  </span>
                </div>
                {activeGroup.is_organizer && (
                  <p className="mt-1 text-[11px] text-[var(--text-muted)]">
                    Your budget limit: {formatMoney(activeGroup.organizer_budget)}
                  </p>
                )}
              </div>

              {/* Add dish form (when open) */}
              {activeGroup.status === 'open' && menuDishes.length > 0 && (
                <form className="glass-card rounded-2xl p-3" onSubmit={handleAddDish}>
                  <p className="mb-2 text-[11.5px] font-semibold text-[var(--text-secondary)]">
                    Add your dish (checked against your diet &amp; allergens)
                  </p>
                  <div className="flex gap-2">
                    <select
                      aria-label="Select dish"
                      className="glass-input min-w-0 flex-1 rounded-xl px-2.5 py-2 text-xs"
                      onChange={(e) => setSelectedDishId(e.target.value)}
                      value={selectedDishId}
                    >
                      {menuDishes.map((dish) => (
                        <option key={dish.id} value={dish.id}>
                          {dish.name} — {formatMoney(dish.price)}
                        </option>
                      ))}
                    </select>
                    <input
                      aria-label="Quantity"
                      className="glass-input w-16 rounded-xl px-2 py-2 text-center font-mono text-xs"
                      max={99}
                      min={1}
                      onChange={(e) => setDishQty(Math.max(1, Number(e.target.value) || 1))}
                      type="number"
                      value={dishQty}
                    />
                    <button
                      className="saffron-btn shrink-0 rounded-xl px-3 py-2 text-xs font-semibold text-white disabled:opacity-50"
                      disabled={busyAction === 'add-item' || !selectedDishId}
                      type="submit"
                    >
                      Add
                    </button>
                  </div>
                </form>
              )}

              {/* Participants & shared items */}
              <div className="space-y-2.5">
                <h4 className="text-[11.5px] font-bold uppercase tracking-[0.06em] text-[var(--text-muted)]">
                  Participants &amp; items
                </h4>
                {groupedMembers.map(({ member, items }) => (
                  <div className="glass-card rounded-2xl p-3" key={member.user_id}>
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex min-w-0 items-center gap-2">
                        <span className="truncate text-xs font-bold text-[var(--text-primary)]">
                          {member.name}
                          {member.user_id === profile?.id ? ' (You)' : ''}
                        </span>
                        {member.role === 'organizer' && (
                          <span className="tone-accent rounded-full px-2 py-0.5 text-[10px] font-semibold">
                            Organizer
                          </span>
                        )}
                      </div>
                      <div className="flex items-center gap-2">
                        <span className="font-mono text-xs font-semibold text-[var(--text-primary)]">
                          {formatMoney(member.subtotal)}
                        </span>
                        {activeGroup.is_organizer &&
                          member.role !== 'organizer' &&
                          activeGroup.status !== 'placed' &&
                          activeGroup.status !== 'cancelled' && (
                            <button
                              aria-label={`Remove ${member.name}`}
                              className="rounded-lg p-1 text-[var(--text-muted)] transition-colors hover:bg-[var(--danger-bg)] hover:text-[var(--danger-text)]"
                              disabled={Boolean(busyAction)}
                              onClick={() => handleRemoveMember(member.user_id)}
                              title="Remove participant"
                              type="button"
                            >
                              <UserMinus size={13} />
                            </button>
                          )}
                      </div>
                    </div>

                    {items.length === 0 ? (
                      <p className="mt-1.5 text-[11.5px] italic text-[var(--text-muted)]">
                        No items added yet
                      </p>
                    ) : (
                      <ul className="mt-2 divide-y divide-[var(--border-subtle)]">
                        {items.map((item) => (
                          <li
                            className="flex items-center justify-between gap-2 py-1.5 text-xs"
                            key={item.id}
                          >
                            <div className="min-w-0 flex-1">
                              <p className="truncate font-medium text-[var(--text-primary)]">
                                {item.name}
                              </p>
                              <p className="font-mono text-[10.5px] text-[var(--text-muted)]">
                                {formatMoney(item.unit_price)} each
                              </p>
                            </div>
                            {item.can_edit ? (
                              <div className="inline-flex items-center rounded-full border border-[var(--border-subtle)] bg-[var(--surface-input)] p-0.5">
                                <button
                                  aria-label={`Decrease ${item.name}`}
                                  className={`grid h-6 w-6 place-items-center rounded-full transition-colors ${
                                    item.quantity <= 1
                                      ? 'text-[var(--danger-text)] hover:bg-[var(--danger-bg)]'
                                      : 'text-[var(--text-secondary)] hover:bg-[var(--surface-hover)]'
                                  }`}
                                  disabled={Boolean(busyAction)}
                                  onClick={() => handleUpdateItem(item, item.quantity - 1)}
                                  type="button"
                                >
                                  {item.quantity <= 1 ? <Trash2 size={11} /> : <Minus size={11} />}
                                </button>
                                <span className="min-w-5 text-center font-mono text-[11px] font-semibold text-[var(--text-primary)]">
                                  {item.quantity}
                                </span>
                                <button
                                  aria-label={`Increase ${item.name}`}
                                  className="grid h-6 w-6 place-items-center rounded-full text-[var(--text-secondary)] transition-colors hover:bg-[var(--surface-hover)]"
                                  disabled={Boolean(busyAction)}
                                  onClick={() => handleUpdateItem(item, item.quantity + 1)}
                                  type="button"
                                >
                                  <Plus size={11} />
                                </button>
                              </div>
                            ) : (
                              <span className="font-mono text-[11px] text-[var(--text-secondary)]">
                                ×{item.quantity}
                              </span>
                            )}
                            <span className="w-14 text-right font-mono font-semibold text-[var(--text-primary)]">
                              {formatMoney(item.line_total)}
                            </span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                ))}
              </div>

              {/* Organizer controls */}
              {activeGroup.is_organizer && activeGroup.status !== 'placed' && activeGroup.status !== 'cancelled' && (
                <div className="glass-card space-y-2.5 rounded-2xl border-[var(--accent-border)] p-3.5">
                  <p className="text-[11.5px] font-bold text-[var(--text-primary)]">
                    Organizer controls
                  </p>

                  {activeGroup.status === 'open' && (
                    <button
                      className="saffron-btn inline-flex w-full items-center justify-center gap-1.5 rounded-xl px-4 py-2.5 text-xs font-semibold text-white disabled:opacity-50"
                      disabled={Boolean(busyAction) || activeGroup.item_count === 0}
                      onClick={async () => {
                        const updated = await runAction('lock', () =>
                          lockGroupOrder(activeGroup.id, token),
                        )
                        if (updated) {
                          setActiveGroup(updated)
                          setMenuDishes([])
                        }
                      }}
                      type="button"
                    >
                      <Lock size={13} />
                      Finalize &amp; lock group
                    </button>
                  )}

                  {activeGroup.status === 'locked' && (
                    <>
                      <div className="flex gap-2">
                        <button
                          className="saffron-btn flex-1 rounded-xl px-3 py-2 text-xs font-semibold text-white disabled:opacity-50"
                          disabled={Boolean(busyAction)}
                          onClick={async () => {
                            const p = await runAction('preview', () =>
                              previewGroupOrder(activeGroup.id, token),
                            )
                            if (p) setPreview({ ...p, extra_confirmed: false })
                          }}
                          type="button"
                        >
                          Preview checkout
                        </button>
                        <button
                          className="glass-pill inline-flex items-center gap-1 rounded-xl px-3 py-2 text-xs font-semibold"
                          disabled={Boolean(busyAction)}
                          onClick={async () => {
                            const updated = await runAction('unlock', () =>
                              unlockGroupOrder(activeGroup.id, token),
                            )
                            if (updated) {
                              setPreview(null)
                              await loadGroupDetail(updated.id)
                            }
                          }}
                          type="button"
                        >
                          <Unlock size={13} />
                          Reopen
                        </button>
                      </div>

                      {preview && (
                        <div className="tone-warning space-y-2 rounded-xl p-3">
                          <div className="flex items-start gap-2 text-xs">
                            <ShieldAlert className="mt-0.5 shrink-0" size={14} />
                            <div>
                              <p className="font-semibold text-[var(--text-primary)]">
                                Ready to place {formatMoney(preview.subtotal)}
                              </p>
                              <p className="text-[11px] text-[var(--text-secondary)]">
                                {preview.requires_extra_confirmation && !preview.extra_confirmed
                                  ? 'Above ₹2,000: complete the extra confirmation step first.'
                                  : 'Confirm to place this exact group order.'}
                              </p>
                            </div>
                          </div>
                          {preview.requires_extra_confirmation && !preview.extra_confirmed ? (
                            <button
                              className="w-full rounded-xl bg-amber-500 px-3 py-2 text-xs font-semibold text-slate-950 transition-colors hover:bg-amber-400 disabled:opacity-50"
                              disabled={Boolean(busyAction)}
                              onClick={async () => {
                                const res = await runAction('confirm-hv', () =>
                                  confirmHighValueGroupOrder(
                                    activeGroup.id,
                                    preview.confirmation_id,
                                    token,
                                  ),
                                )
                                if (res) setPreview((curr) => ({ ...curr, extra_confirmed: true }))
                              }}
                              type="button"
                            >
                              Extra confirm (&gt;₹2,000)
                            </button>
                          ) : (
                            <button
                              className="saffron-btn w-full rounded-xl px-3 py-2 text-xs font-semibold text-white disabled:opacity-50"
                              disabled={Boolean(busyAction)}
                              onClick={async () => {
                                const placed = await runAction('place', () =>
                                  placeGroupOrder(
                                    activeGroup.id,
                                    preview.confirmation_id,
                                    token,
                                  ),
                                )
                                if (placed) {
                                  setPreview(null)
                                  await loadGroupDetail(activeGroup.id)
                                }
                              }}
                              type="button"
                            >
                              Confirm &amp; place group order
                            </button>
                          )}
                        </div>
                      )}
                    </>
                  )}

                  {confirmCancel ? (
                    <div className="flex items-center justify-between gap-2 pt-1">
                      <span className="text-[11.5px] text-[var(--danger-text)]">
                        Cancel this group order?
                      </span>
                      <div className="flex gap-1.5">
                        <button
                          className="rounded-lg bg-red-600 px-2.5 py-1 text-[11px] font-semibold text-white transition-colors hover:bg-red-700"
                          disabled={Boolean(busyAction)}
                          onClick={async () => {
                            const updated = await runAction('cancel', () =>
                              cancelGroupOrder(activeGroup.id, token),
                            )
                            if (updated) {
                              setActiveGroup(updated)
                              setPreview(null)
                              setConfirmCancel(false)
                            }
                          }}
                          type="button"
                        >
                          Yes, cancel
                        </button>
                        <button
                          className="glass-pill rounded-lg px-2.5 py-1 text-[11px] font-medium"
                          onClick={() => setConfirmCancel(false)}
                          type="button"
                        >
                          Keep
                        </button>
                      </div>
                    </div>
                  ) : (
                    <button
                      className="tone-danger w-full rounded-xl px-3 py-2 text-xs font-medium transition-opacity hover:opacity-85"
                      disabled={Boolean(busyAction)}
                      onClick={() => setConfirmCancel(true)}
                      type="button"
                    >
                      Cancel group order
                    </button>
                  )}
                </div>
              )}

              {/* Final placed order live SSE tracking card */}
              {activeGroup.placed_order?.order_id && (
                <OrderStatusCard
                  allowCancel={activeGroup.is_organizer}
                  groupId={activeGroup.id}
                  initialOrder={activeGroup.placed_order}
                  key={activeGroup.placed_order.order_id}
                  onUnauthorized={onUnauthorized}
                  token={token}
                />
              )}
            </div>
          ) : (
            <div className="space-y-4">
              {/* Join form */}
              <form className="glass-card rounded-2xl p-3.5" onSubmit={handleJoin}>
                <h3 className="text-xs font-bold uppercase tracking-[0.06em] text-[var(--text-muted)]">
                  Join with invite code
                </h3>
                <div className="mt-2 flex gap-2">
                  <input
                    aria-label="Invite code"
                    className="glass-input min-w-0 flex-1 rounded-xl px-3 py-2 font-mono text-xs uppercase tracking-[0.08em]"
                    maxLength={16}
                    onChange={(e) => setInviteInput(e.target.value)}
                    placeholder="e.g. AB3K9P2Q"
                    type="text"
                    value={inviteInput}
                  />
                  <button
                    className="saffron-btn shrink-0 rounded-xl px-4 py-2 text-xs font-semibold text-white disabled:opacity-50"
                    disabled={busyAction === 'join' || !normalizeInviteCode(inviteInput)}
                    type="submit"
                  >
                    Join
                  </button>
                </div>
              </form>

              {/* Create form */}
              <form className="glass-card space-y-2.5 rounded-2xl p-3.5" onSubmit={handleCreate}>
                <h3 className="text-xs font-bold uppercase tracking-[0.06em] text-[var(--text-muted)]">
                  Start a new group order
                </h3>
                <select
                  aria-label="Restaurant for group order"
                  className="glass-input w-full rounded-xl px-3 py-2 text-xs"
                  onChange={(e) => setSelectedRestaurantId(e.target.value)}
                  value={selectedRestaurantId}
                >
                  {restaurants.length === 0 ? (
                    <option value="">No open restaurants found</option>
                  ) : (
                    restaurants.map((r) => (
                      <option key={r.id} value={r.id}>
                        {r.name} ({r.cuisine})
                      </option>
                    ))
                  )}
                </select>
                <input
                  aria-label="Group name (optional)"
                  className="glass-input w-full rounded-xl px-3 py-2 text-xs"
                  maxLength={100}
                  onChange={(e) => setGroupName(e.target.value)}
                  placeholder="Group name (optional, e.g. Team Lunch)"
                  type="text"
                  value={groupName}
                />
                <button
                  className="saffron-btn w-full rounded-xl px-4 py-2.5 text-xs font-semibold text-white disabled:opacity-50"
                  disabled={busyAction === 'create' || !selectedRestaurantId}
                  type="submit"
                >
                  {busyAction === 'create' ? 'Creating…' : 'Create group & get invite code'}
                </button>
              </form>

              {/* Existing groups */}
              <div className="space-y-2">
                <h3 className="text-xs font-bold uppercase tracking-[0.06em] text-[var(--text-muted)]">
                  Your group orders
                </h3>
                {loading ? (
                  <div className="space-y-2">
                    <div className="skeleton-block h-14 animate-pulse rounded-2xl" />
                    <div className="skeleton-block h-14 animate-pulse rounded-2xl" />
                  </div>
                ) : groups.length === 0 ? (
                  <p className="rounded-2xl border border-dashed border-[var(--border-subtle)] bg-[var(--surface-subtle)] px-4 py-6 text-center text-xs text-[var(--text-muted)]">
                    No group orders yet. Start one above or join with a friend’s code.
                  </p>
                ) : (
                  <ul className="space-y-2">
                    {groups.map((group) => {
                      const meta = groupStatusMeta(group.status)
                      return (
                        <li key={group.id}>
                          <button
                            className="glass-card-interactive flex w-full items-center justify-between gap-2 rounded-2xl px-3.5 py-3 text-left"
                            onClick={() => loadGroupDetail(group.id)}
                            type="button"
                          >
                            <div className="min-w-0">
                              <p className="truncate text-xs font-bold text-[var(--text-primary)]">
                                {group.name || `${group.restaurant?.name} group`}
                              </p>
                              <p className="mt-0.5 text-[11px] text-[var(--text-muted)]">
                                {group.member_count} member{group.member_count === 1 ? '' : 's'} ·{' '}
                                {formatMoney(group.subtotal)}
                              </p>
                            </div>
                            <span
                              className={`shrink-0 rounded-full px-2 py-0.5 text-[10.5px] font-semibold ${meta.className}`}
                            >
                              {meta.label}
                            </span>
                          </button>
                        </li>
                      )
                    })}
                  </ul>
                )}
              </div>
            </div>
          )}
        </div>
      </aside>
    </div>
  )
}

function GroupOrderPanel(props) {
  if (!props.open) return null
  return <GroupOrderPanelContent {...props} />
}

export default GroupOrderPanel
