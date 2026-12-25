export const TOKEN_KEY = 'twiggy_access_token'
export const CONVERSATION_KEY = 'twiggy_conversation_id'
export const CHAT_MESSAGES_KEY = 'twiggy_chat_messages'
export const ACCOUNT_EMAIL_KEY = 'twiggy_account_email'

export function readStoredJson(key, fallback) {
  try {
    const raw = sessionStorage.getItem(key)
    return raw ? JSON.parse(raw) : fallback
  } catch {
    return fallback
  }
}

export function writeStoredJson(key, value) {
  try {
    sessionStorage.setItem(key, JSON.stringify(value))
  } catch {
    // Ignore storage quota or privacy-mode errors so UI stays responsive.
  }
}

export function formatMoney(value) {
  const amount = Number(value)
  if (!Number.isFinite(amount)) return '—'
  return new Intl.NumberFormat('en-IN', {
    style: 'currency',
    currency: 'INR',
    maximumFractionDigits: Number.isInteger(amount) ? 0 : 2,
  }).format(amount)
}

export function formatDietLabel(diet) {
  if (!diet) return 'Standard'
  const normalized = diet.toLowerCase()
  if (normalized === 'nonveg') return 'Non-veg'
  return normalized.charAt(0).toUpperCase() + normalized.slice(1)
}

export function firstName(name) {
  if (!name || typeof name !== 'string') return ''
  return name.trim().split(/\s+/)[0] ?? ''
}

export function greetingForHour(hour = new Date().getHours()) {
  if (hour < 12) return 'Good morning'
  if (hour < 17) return 'Good afternoon'
  return 'Good evening'
}
