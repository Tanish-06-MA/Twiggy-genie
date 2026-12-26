export function buildGroupInviteLink(inviteCode, origin = typeof window !== 'undefined' ? window.location.origin : '') {
  const code = typeof inviteCode === 'string' ? inviteCode.trim().toUpperCase() : ''
  if (!code || !origin) return ''
  return `${origin.replace(/\/+$/, '')}/?group=${encodeURIComponent(code)}`
}

export function extractInviteCodeFromUrl(search = typeof window !== 'undefined' ? window.location.search : '') {
  if (!search) return ''
  try {
    const params = new URLSearchParams(search)
    const raw = params.get('group') ?? ''
    return raw.trim().toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 16)
  } catch {
    return ''
  }
}

export function normalizeInviteCode(value) {
  if (typeof value !== 'string') return ''
  return value.trim().toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 16)
}

export function groupStatusMeta(status) {
  switch (String(status ?? '').toLowerCase()) {
    case 'open':
      return { label: 'Open', className: 'tone-success' }
    case 'locked':
      return { label: 'Locked', className: 'tone-warning' }
    case 'placed':
      return { label: 'Placed', className: 'tone-accent' }
    case 'cancelled':
      return { label: 'Cancelled', className: 'tone-danger' }
    default:
      return { label: 'Unknown', className: 'glass-pill' }
  }
}

export function groupItemsByMember(items = [], members = []) {
  const byUser = new Map()
  for (const member of members) {
    byUser.set(member.user_id, { member, items: [] })
  }
  for (const item of items) {
    if (!byUser.has(item.member_user_id)) {
      byUser.set(item.member_user_id, {
        member: {
          user_id: item.member_user_id,
          name: item.member_name,
          role: 'member',
          item_count: 0,
          subtotal: '0',
        },
        items: [],
      })
    }
    byUser.get(item.member_user_id).items.push(item)
  }
  return [...byUser.values()]
}
