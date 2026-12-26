const API_BASE_URL = (import.meta.env?.VITE_API_BASE_URL ?? '').replace(/\/+$/, '')

function apiUrl(path) {
  if (/^https?:\/\//i.test(path)) return path
  const relativePath = path.startsWith('/') ? path : `/${path}`
  const baseWithoutApi = API_BASE_URL.endsWith('/api') && relativePath.startsWith('/api/')
    ? API_BASE_URL.slice(0, -4)
    : API_BASE_URL
  return `${baseWithoutApi}${relativePath}`
}

export class ApiError extends Error {
  constructor(message, status) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

function validationMessage(detail) {
  if (!Array.isArray(detail)) return null
  return detail
    .map((item) => {
      const field = Array.isArray(item.loc) ? item.loc.at(-1) : null
      return field ? `${field}: ${item.msg}` : item.msg
    })
    .filter(Boolean)
    .join(' ')
}

async function responseMessage(response, path = '') {
  let body
  try {
    body = await response.json()
  } catch {
    body = null
  }

  const detail = typeof body?.detail === 'string' && body.detail.trim() ? body.detail.trim() : null

  if (response.status === 401) {
    if (path.includes('/auth/login')) return detail ?? 'Email or password is incorrect.'
    return detail ?? 'Your session has expired. Please log in again.'
  }
  if (response.status === 409) {
    if (path.includes('/auth/signup')) return detail ?? 'An account with this email already exists.'
    return detail ?? 'This action conflicts with the current state. Please refresh and try again.'
  }
  if (response.status === 422) {
    return detail ?? validationMessage(body?.detail) ?? 'Please check the information and try again.'
  }
  if (response.status === 413) {
    return detail ?? 'This conversation is too large. Start a new chat or send a shorter request.'
  }
  if (response.status === 429) {
    return detail ?? 'The AI service is busy. Please wait a moment and try again.'
  }
  if (response.status >= 500) {
    return detail ?? 'Twiggy Genie could not complete the request. Please try again.'
  }
  if (detail) return detail
  return `The request failed (${response.status}). Please try again.`
}

export async function apiRequest(path, { method = 'GET', body, token, signal } = {}) {
  const headers = { Accept: 'application/json' }
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  if (token) headers.Authorization = `Bearer ${token}`

  let response
  try {
    response = await fetch(apiUrl(path), {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
    })
  } catch (error) {
    if (error?.name === 'AbortError') throw error
    throw new ApiError('Could not reach Twiggy Genie. Check your connection and try again.')
  }

  if (!response.ok) {
    throw new ApiError(await responseMessage(response, path), response.status)
  }
  if (response.status === 204) return null
  return response.json()
}

export async function updateProfile(payload, token) {
  return apiRequest('/api/auth/me', {
    method: 'PATCH',
    body: payload,
    token,
  })
}

export async function clearCart(token) {
  return apiRequest('/api/cart', { method: 'DELETE', token })
}

export async function fetchOrderStatus(orderId, token, signal) {
  return apiRequest(`/api/orders/${encodeURIComponent(orderId)}`, { token, signal })
}

export async function cancelOrderRequest(orderId, token) {
  return apiRequest(`/api/orders/${encodeURIComponent(orderId)}/cancel`, {
    method: 'POST',
    token,
  })
}

export async function listConversations(token, { limit = 50, offset = 0, signal } = {}) {
  const params = new URLSearchParams({ limit: String(limit), offset: String(offset) })
  return apiRequest(`/api/conversations?${params.toString()}`, { token, signal })
}

export async function createConversation(token, { title } = {}) {
  return apiRequest('/api/conversations', {
    method: 'POST',
    token,
    ...(title !== undefined ? { body: { title } } : {}),
  })
}

export async function getConversation(conversationId, token, signal) {
  return apiRequest(`/api/conversations/${encodeURIComponent(conversationId)}`, {
    token,
    signal,
  })
}

export async function renameConversation(conversationId, title, token) {
  return apiRequest(`/api/conversations/${encodeURIComponent(conversationId)}`, {
    method: 'PATCH',
    body: { title },
    token,
  })
}

export async function deleteConversation(conversationId, token) {
  return apiRequest(`/api/conversations/${encodeURIComponent(conversationId)}`, {
    method: 'DELETE',
    token,
  })
}

export async function streamAgentChat({ token, body, onEvent, signal }) {
  const path = '/api/agent/chat/stream'
  let response
  try {
    response = await fetch(apiUrl(path), {
      method: 'POST',
      headers: {
        Accept: 'text/event-stream',
        'Content-Type': 'application/json',
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify(body),
      signal,
    })
  } catch (error) {
    if (error?.name === 'AbortError') throw error
    throw new ApiError('Could not connect to Twiggy Genie. Your message is still visible; please retry when connected.')
  }

  if (!response.ok) throw new ApiError(await responseMessage(response, path), response.status)
  if (!response.body) throw new ApiError('The chat stream could not be opened.')

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  const processFrame = (frame) => {
    const data = frame
      .split('\n')
      .filter((line) => line.startsWith('data:'))
      .map((line) => line.slice(5).trimStart())
      .join('\n')
    if (!data) return
    let parsed
    try {
      parsed = JSON.parse(data)
    } catch {
      return
    }
    onEvent(parsed)
  }

  try {
    while (true) {
      const { value, done } = await reader.read()
      buffer += decoder.decode(value ?? new Uint8Array(), { stream: !done })
      // Normalize CRLF SSE line endings before splitting frames.
      if (buffer.includes('\r')) {
        buffer = buffer.replace(/\r\n/g, '\n').replace(/\r/g, '\n')
      }
      const frames = buffer.split('\n\n')
      buffer = frames.pop() ?? ''
      for (const frame of frames) {
        processFrame(frame)
      }
      if (done) {
        if (buffer.trim()) processFrame(buffer)
        break
      }
    }
  } finally {
    reader.releaseLock()
  }
}
