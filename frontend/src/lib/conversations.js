export function formatRelativeTime(isoString, nowMs = Date.now()) {
  if (!isoString) return ''
  const timestamp = Date.parse(isoString)
  if (!Number.isFinite(timestamp)) return ''
  const diffSeconds = Math.max(0, Math.floor((nowMs - timestamp) / 1000))
  if (diffSeconds < 60) return 'Just now'
  const diffMinutes = Math.floor(diffSeconds / 60)
  if (diffMinutes < 60) return `${diffMinutes}m ago`
  const diffHours = Math.floor(diffMinutes / 60)
  if (diffHours < 24) return `${diffHours}h ago`
  const diffDays = Math.floor(diffHours / 24)
  if (diffDays === 1) return 'Yesterday'
  if (diffDays < 7) return `${diffDays}d ago`
  return new Intl.DateTimeFormat('en-IN', {
    day: 'numeric',
    month: 'short',
  }).format(new Date(timestamp))
}

function activityTimestamp(item) {
  const value = item?.last_activity_at ?? item?.updated_at ?? item?.created_at ?? ''
  const parsed = Date.parse(value)
  return Number.isFinite(parsed) ? parsed : 0
}

export function sortConversations(list) {
  return [...list].sort((a, b) => {
    const diff = activityTimestamp(b) - activityTimestamp(a)
    if (diff !== 0) return diff
    return String(b?.id ?? '').localeCompare(String(a?.id ?? ''))
  })
}

export function upsertConversation(list, item) {
  if (!item?.id) return Array.isArray(list) ? list : []
  const current = Array.isArray(list) ? list : []
  const without = current.filter((entry) => entry.id !== item.id)
  return sortConversations([item, ...without])
}

export function removeConversation(list, conversationId) {
  if (!Array.isArray(list)) return []
  return list.filter((entry) => entry.id !== conversationId)
}

export function mapServerMessages(serverMessages) {
  if (!Array.isArray(serverMessages)) return []
  return serverMessages.map((msg) => ({
    id: msg.id,
    role: msg.role,
    text: msg.text,
    createdAt: msg.created_at,
    streaming: false,
    tools: [],
    ...(msg.confirmable ? { confirmable: true } : {}),
    ...(msg.order_result?.order_id ? { orderResult: msg.order_result } : {}),
  }))
}

export function createViewGuard() {
  let token = 0
  return {
    next() {
      token += 1
      return token
    },
    current() {
      return token
    },
    isCurrent(capturedToken) {
      return capturedToken === token
    },
  }
}

export function userConversationKey(userId) {
  return `twiggy_conversation_id:${userId ?? 'anon'}`
}
