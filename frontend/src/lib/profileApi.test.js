import assert from 'node:assert/strict'
import test from 'node:test'
import { ApiError, updateProfile } from './api.js'

test('updateProfile sends PATCH /api/auth/me with bearer token and JSON body', async () => {
  const originalFetch = globalThis.fetch
  const calls = []
  globalThis.fetch = async (url, options) => {
    calls.push({ url, options })
    return {
      ok: true,
      status: 200,
      json: async () => ({
        id: 1,
        name: 'Alice',
        email: 'alice@example.com',
        city: 'Pune',
        diet: 'jain',
        allergens: ['Dairy'],
        budget: '750.00',
        is_active: true,
      }),
    }
  }
  try {
    const payload = {
      name: 'Alice',
      city: 'Pune',
      diet: 'jain',
      allergens: ['Dairy'],
      budget: 750,
    }
    const result = await updateProfile(payload, 'jwt-abc')
    assert.equal(calls.length, 1)
    assert.equal(calls[0].url, '/api/auth/me')
    assert.equal(calls[0].options.method, 'PATCH')
    assert.equal(calls[0].options.headers.Authorization, 'Bearer jwt-abc')
    assert.equal(calls[0].options.headers['Content-Type'], 'application/json')
    assert.deepEqual(JSON.parse(calls[0].options.body), payload)
    assert.equal(result.budget, '750.00')
    assert.equal(result.city, 'Pune')
  } finally {
    globalThis.fetch = originalFetch
  }
})

test('updateProfile surfaces server validation errors as ApiError', async () => {
  const originalFetch = globalThis.fetch
  globalThis.fetch = async () => ({
    ok: false,
    status: 422,
    json: async () => ({ detail: 'budget cannot be null' }),
  })
  try {
    await assert.rejects(
      () => updateProfile({ budget: null }, 'jwt-abc'),
      (error) => error instanceof ApiError && error.status === 422 && /budget/i.test(error.message),
    )
  } finally {
    globalThis.fetch = originalFetch
  }
})
