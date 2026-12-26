import assert from 'node:assert/strict'
import test from 'node:test'

import {
  createConversation,
  deleteConversation,
  getConversation,
  listConversations,
  renameConversation,
} from './api.js'
import {
  createViewGuard,
  formatRelativeTime,
  mapServerMessages,
  removeConversation,
  sortConversations,
  upsertConversation,
  userConversationKey,
} from './conversations.js'

test('sortConversations, upsertConversation, and removeConversation keep newest first without duplicates', () => {
  const older = { id: 'c1', title: 'Old chat', last_activity_at: '2026-12-26T08:00:00Z' }
  const newer = { id: 'c2', title: 'New chat', last_activity_at: '2026-12-26T10:00:00Z' }

  const sorted = sortConversations([older, newer])
  assert.deepEqual(sorted.map((c) => c.id), ['c2', 'c1'])

  const renamedOld = { ...older, title: 'Renamed old', last_activity_at: '2026-12-26T11:00:00Z' }
  const upserted = upsertConversation(sorted, renamedOld)
  assert.deepEqual(upserted.map((c) => c.id), ['c1', 'c2'])
  assert.equal(upserted[0].title, 'Renamed old')

  const removed = removeConversation(upserted, 'c1')
  assert.deepEqual(removed.map((c) => c.id), ['c2'])
})

test('createViewGuard rejects stale callbacks after switching conversations', () => {
  const guard = createViewGuard()
  const chatA = guard.next()
  assert.equal(guard.isCurrent(chatA), true)

  // User switches to chat B while chat A is still streaming.
  const chatB = guard.next()
  assert.equal(guard.isCurrent(chatA), false)
  assert.equal(guard.isCurrent(chatB), true)
})

test('mapServerMessages produces stable non-streaming chat message shapes', () => {
  const mapped = mapServerMessages([
    {
      id: 'msg-1',
      role: 'user',
      text: 'Hi',
      created_at: '2026-12-26T10:00:00Z',
      confirmable: false,
    },
    {
      id: 'msg-2',
      role: 'assistant',
      text: 'Preview ready',
      created_at: '2026-12-26T10:00:02Z',
      confirmable: true,
    },
  ])

  assert.equal(mapped.length, 2)
  assert.equal(mapped[0].id, 'msg-1')
  assert.equal(mapped[0].streaming, false)
  assert.equal('confirmable' in mapped[0], false)
  assert.equal(mapped[1].confirmable, true)
  assert.deepEqual(mapped[1].tools, [])
})

test('formatRelativeTime and userConversationKey handle edge cases cleanly', () => {
  const now = Date.parse('2026-12-26T12:00:00Z')
  assert.equal(formatRelativeTime('2026-12-26T11:59:30Z', now), 'Just now')
  assert.equal(formatRelativeTime('2026-12-26T11:55:00Z', now), '5m ago')
  assert.equal(formatRelativeTime('2026-12-26T09:00:00Z', now), '3h ago')
  assert.equal(formatRelativeTime('2026-12-25T12:00:00Z', now), 'Yesterday')
  assert.equal(formatRelativeTime('', now), '')
  assert.notEqual(userConversationKey(1), userConversationKey(2))
})

test('conversation API helpers call the authenticated REST contract', async () => {
  const calls = []
  const originalFetch = globalThis.fetch
  globalThis.fetch = async (url, options = {}) => {
    calls.push({ url, method: options.method ?? 'GET', headers: options.headers, body: options.body })
    if (options.method === 'DELETE') {
      return new Response(null, { status: 204 })
    }
    return new Response(JSON.stringify({ ok: true }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    })
  }

  try {
    await listConversations('tok-a', { limit: 20, offset: 5 })
    await createConversation('tok-a', { title: 'Lunch' })
    await getConversation('conv-1', 'tok-a')
    await renameConversation('conv-1', 'Dinner', 'tok-a')
    const delResult = await deleteConversation('conv-1', 'tok-a')
    assert.equal(delResult, null)

    assert.equal(calls[0].url, '/api/conversations?limit=20&offset=5')
    assert.equal(calls[0].method, 'GET')
    assert.equal(calls[0].headers.Authorization, 'Bearer tok-a')

    assert.equal(calls[1].url, '/api/conversations')
    assert.equal(calls[1].method, 'POST')
    assert.deepEqual(JSON.parse(calls[1].body), { title: 'Lunch' })

    assert.equal(calls[2].url, '/api/conversations/conv-1')
    assert.equal(calls[2].method, 'GET')

    assert.equal(calls[3].url, '/api/conversations/conv-1')
    assert.equal(calls[3].method, 'PATCH')
    assert.deepEqual(JSON.parse(calls[3].body), { title: 'Dinner' })

    assert.equal(calls[4].url, '/api/conversations/conv-1')
    assert.equal(calls[4].method, 'DELETE')
  } finally {
    globalThis.fetch = originalFetch
  }
})
