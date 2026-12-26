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

const DEFAULT_REQUEST_TIMEOUT_MS = 15000

export async function apiRequest(
  path,
  { method = 'GET', body, token, signal, timeoutMs = DEFAULT_REQUEST_TIMEOUT_MS } = {},
) {
  const headers = { Accept: 'application/json' }
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  if (token) headers.Authorization = `Bearer ${token}`

  const controller = new AbortController()
  let timedOut = false
  const forwardAbort = () => controller.abort(signal?.reason)
  if (signal) {
    if (signal.aborted) {
      controller.abort(signal.reason)
    } else {
      signal.addEventListener('abort', forwardAbort, { once: true })
    }
  }
  const timer =
    Number.isFinite(timeoutMs) && timeoutMs > 0
      ? setTimeout(() => {
          timedOut = true
          controller.abort()
        }, timeoutMs)
      : null

  let response
  try {
    response = await fetch(apiUrl(path), {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: controller.signal,
    })
  } catch (error) {
    if (timedOut) {
      throw new ApiError('The request timed out. Please try again.')
    }
    if (error?.name === 'AbortError') throw error
    throw new ApiError('Could not reach Twiggy Genie. Check your connection and try again.')
  } finally {
    if (timer !== null) clearTimeout(timer)
    if (signal) signal.removeEventListener('abort', forwardAbort)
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

async function consumeOrderStatusStream(path, token, { onStatus, signal } = {}) {
  let response
  try {
    response = await fetch(apiUrl(path), {
      method: 'GET',
      headers: {
        Accept: 'text/event-stream',
        Authorization: `Bearer ${token}`,
      },
      signal,
    })
  } catch (error) {
    if (error?.name === 'AbortError') throw error
    throw new ApiError('Could not connect to live order updates.')
  }

  if (!response.ok) throw new ApiError(await responseMessage(response, path), response.status)
  if (!response.body) throw new ApiError('The order status stream could not be opened.')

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
    if (parsed.type === 'status' && parsed.order) {
      onStatus?.(parsed.order)
    } else if (parsed.type === 'error') {
      throw new ApiError(parsed.message || 'Order status stream failed.', parsed.status)
    }
  }

  try {
    while (true) {
      const { value, done } = await reader.read()
      buffer += decoder.decode(value ?? new Uint8Array(), { stream: !done })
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

export async function streamOrderStatus(orderId, token, options = {}) {
  return consumeOrderStatusStream(
    `/api/orders/${encodeURIComponent(orderId)}/stream`,
    token,
    options,
  )
}

export async function fetchGroupPlacedOrder(groupId, token, signal) {
  return apiRequest(`/api/group-orders/${encodeURIComponent(groupId)}/order`, {
    token,
    signal,
  })
}

export async function streamGroupPlacedOrderStatus(groupId, token, options = {}) {
  return consumeOrderStatusStream(
    `/api/group-orders/${encodeURIComponent(groupId)}/order/stream`,
    token,
    options,
  )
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

export async function listGroupOrders(token, { signal } = {}) {
  return apiRequest('/api/group-orders', { token, signal })
}

export async function createGroupOrder(payload, token) {
  return apiRequest('/api/group-orders', { method: 'POST', body: payload, token })
}

export async function joinGroupOrder(inviteCode, token) {
  return apiRequest('/api/group-orders/join', {
    method: 'POST',
    body: { invite_code: inviteCode },
    token,
  })
}

export async function getGroupOrder(groupId, token, { signal } = {}) {
  return apiRequest(`/api/group-orders/${encodeURIComponent(groupId)}`, { token, signal })
}

export async function addGroupOrderItem(groupId, dishId, quantity, token) {
  return apiRequest(`/api/group-orders/${encodeURIComponent(groupId)}/items`, {
    method: 'POST',
    body: { dish_id: dishId, quantity },
    token,
  })
}

export async function updateGroupOrderItem(groupId, itemId, quantity, token) {
  return apiRequest(
    `/api/group-orders/${encodeURIComponent(groupId)}/items/${encodeURIComponent(itemId)}`,
    { method: 'PATCH', body: { quantity }, token },
  )
}

export async function removeGroupOrderItem(groupId, itemId, token) {
  return apiRequest(
    `/api/group-orders/${encodeURIComponent(groupId)}/items/${encodeURIComponent(itemId)}`,
    { method: 'DELETE', token },
  )
}

export async function removeGroupOrderMember(groupId, memberUserId, token) {
  return apiRequest(
    `/api/group-orders/${encodeURIComponent(groupId)}/members/${encodeURIComponent(memberUserId)}`,
    { method: 'DELETE', token },
  )
}

export async function lockGroupOrder(groupId, token) {
  return apiRequest(`/api/group-orders/${encodeURIComponent(groupId)}/lock`, {
    method: 'POST',
    token,
  })
}

export async function unlockGroupOrder(groupId, token) {
  return apiRequest(`/api/group-orders/${encodeURIComponent(groupId)}/unlock`, {
    method: 'POST',
    token,
  })
}

export async function cancelGroupOrder(groupId, token) {
  return apiRequest(`/api/group-orders/${encodeURIComponent(groupId)}/cancel`, {
    method: 'POST',
    token,
  })
}

export async function previewGroupOrder(groupId, token) {
  return apiRequest(`/api/group-orders/${encodeURIComponent(groupId)}/preview`, {
    method: 'POST',
    token,
  })
}

export async function confirmHighValueGroupOrder(groupId, confirmationId, token) {
  return apiRequest(`/api/group-orders/${encodeURIComponent(groupId)}/confirm-high-value`, {
    method: 'POST',
    body: { confirmation_id: confirmationId },
    token,
  })
}

export async function placeGroupOrder(groupId, confirmationId, token) {
  return apiRequest(`/api/group-orders/${encodeURIComponent(groupId)}/place`, {
    method: 'POST',
    body: { confirmation_id: confirmationId },
    token,
  })
}

export async function searchRestaurants(token, { city, availability = 'open', pageSize = 10 } = {}) {
  const params = new URLSearchParams()
  if (city) params.set('city', city)
  if (availability) params.set('availability', availability)
  params.set('page_size', String(pageSize))
  return apiRequest(`/api/restaurants?${params.toString()}`, { token })
}

export async function fetchRestaurantMenu(restaurantId, token) {
  return apiRequest(`/api/restaurants/${encodeURIComponent(restaurantId)}/menu`, { token })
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
