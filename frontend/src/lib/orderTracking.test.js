import assert from 'node:assert/strict'
import test from 'node:test'

import { ApiError, apiRequest, streamOrderStatus } from './api.js'
import { mapServerMessages } from './conversations.js'

test('mapServerMessages restores authoritative orderResult without inventing one', () => {
  const mapped = mapServerMessages([
    {
      id: 'msg-1',
      role: 'user',
      text: 'YES',
      created_at: '2026-12-26T10:00:00Z',
    },
    {
      id: 'msg-2',
      role: 'assistant',
      text: 'Your order was placed successfully. Order ID: 42.',
      created_at: '2026-12-26T10:00:01Z',
      order_result: {
        order_id: 42,
        status: 'preparing',
        restaurant: { id: 'R1', name: 'MTR' },
        items: [],
        subtotal: '150.00',
      },
    },
    {
      id: 'msg-3',
      role: 'assistant',
      text: 'No order attached here.',
      created_at: '2026-12-26T10:00:02Z',
      order_result: null,
    },
  ])

  assert.equal('orderResult' in mapped[0], false)
  assert.deepEqual(mapped[1].orderResult.order_id, 42)
  assert.equal(mapped[1].orderResult.status, 'preparing')
  assert.equal('orderResult' in mapped[2], false)
})

test('streamOrderStatus uses Bearer header (no token in URL) and parses status events', async () => {
  const originalFetch = globalThis.fetch
  const seen = []
  const requests = []

  globalThis.fetch = async (url, options = {}) => {
    requests.push({ url, headers: options.headers })
    const encoder = new TextEncoder()
    const stream = new ReadableStream({
      start(controller) {
        controller.enqueue(
          encoder.encode(
            'data: {"type":"status","order":{"order_id":7,"status":"placed"}}\r\n\r\n',
          ),
        )
        controller.enqueue(encoder.encode(': keep-alive\n\n'))
        controller.enqueue(
          encoder.encode(
            'data: {"type":"status","order":{"order_id":7,"status":"delivered"}}\n\n',
          ),
        )
        controller.close()
      },
    })
    return new Response(stream, {
      status: 200,
      headers: { 'Content-Type': 'text/event-stream' },
    })
  }

  try {
    await streamOrderStatus(7, 'jwt-secret-token', {
      onStatus: (order) => seen.push(order),
    })

    assert.equal(requests[0].url, '/api/orders/7/stream')
    assert.equal(requests[0].url.includes('jwt-secret-token'), false)
    assert.equal(requests[0].headers.Authorization, 'Bearer jwt-secret-token')
    assert.deepEqual(
      seen.map((o) => o.status),
      ['placed', 'delivered'],
    )
  } finally {
    globalThis.fetch = originalFetch
  }
})

test('streamOrderStatus surfaces HTTP 401/404 and SSE error frames as ApiError', async () => {
  const originalFetch = globalThis.fetch
  globalThis.fetch = async () =>
    new Response(JSON.stringify({ detail: 'Order not found.' }), {
      status: 404,
      headers: { 'Content-Type': 'application/json' },
    })

  try {
    await assert.rejects(
      () => streamOrderStatus(999, 'tok', {}),
      (err) => err instanceof ApiError && err.status === 404,
    )

    globalThis.fetch = async () => {
      const encoder = new TextEncoder()
      const stream = new ReadableStream({
        start(controller) {
          controller.enqueue(
            encoder.encode(
              'data: {"type":"error","status":401,"message":"Could not validate credentials"}\n\n',
            ),
          )
          controller.close()
        },
      })
      return new Response(stream, {
        status: 200,
        headers: { 'Content-Type': 'text/event-stream' },
      })
    }

    await assert.rejects(
      () => streamOrderStatus(7, 'expired-tok', {}),
      (err) => err instanceof ApiError && err.status === 401,
    )
  } finally {
    globalThis.fetch = originalFetch
  }
})

test('apiRequest times out hung requests with ApiError so loading states recover', async () => {
  const originalFetch = globalThis.fetch
  globalThis.fetch = async (_url, { signal }) =>
    new Promise((_resolve, reject) => {
      signal.addEventListener('abort', () => {
        const err = new Error('Aborted')
        err.name = 'AbortError'
        reject(err)
      })
    })

  try {
    await assert.rejects(
      () => apiRequest('/api/auth/me', { token: 'tok', timeoutMs: 25 }),
      (err) => err instanceof ApiError && /timed out/i.test(err.message),
    )

    const external = new AbortController()
    const promise = apiRequest('/api/auth/me', {
      token: 'tok',
      signal: external.signal,
      timeoutMs: 5000,
    })
    external.abort()
    await assert.rejects(
      () => promise,
      (err) => err?.name === 'AbortError',
    )
  } finally {
    globalThis.fetch = originalFetch
  }
})
