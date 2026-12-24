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

async function responseMessage(response) {
  let body
  try {
    body = await response.json()
  } catch {
    body = null
  }

  if (response.status === 401) return 'Email or password is incorrect.'
  if (response.status === 409) return 'An account with this email already exists.'
  if (response.status === 422) {
    return validationMessage(body?.detail) ?? 'Please check the information and try again.'
  }
  if (response.status >= 500) return 'Twiggy Genie could not complete the request. Please try again.'
  if (typeof body?.detail === 'string') return body.detail
  return `The request failed (${response.status}). Please try again.`
}

export async function apiRequest(path, { method = 'GET', body, token } = {}) {
  const headers = { Accept: 'application/json' }
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  if (token) headers.Authorization = `Bearer ${token}`

  let response
  try {
    response = await fetch(path, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new ApiError('Could not reach Twiggy Genie. Check your connection and try again.')
  }

  if (!response.ok) {
    throw new ApiError(await responseMessage(response), response.status)
  }
  if (response.status === 204) return null
  return response.json()
}
