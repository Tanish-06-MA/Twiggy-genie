import assert from 'node:assert/strict'
import test from 'node:test'

import {
  addGroupOrderItem,
  cancelGroupOrder,
  confirmHighValueGroupOrder,
  createGroupOrder,
  fetchGroupPlacedOrder,
  joinGroupOrder,
  listGroupOrders,
  lockGroupOrder,
  placeGroupOrder,
  previewGroupOrder,
  removeGroupOrderItem,
  streamGroupPlacedOrderStatus,
  updateGroupOrderItem,
} from './api.js'
import {
  buildGroupInviteLink,
  extractInviteCodeFromUrl,
  groupItemsByMember,
  groupStatusMeta,
  normalizeInviteCode,
} from './groupOrders.js'

test('invite helpers build, parse, and normalize codes safely', () => {
  assert.equal(normalizeInviteCode('  ab3k-9p2q '), 'AB3K9P2Q')
  assert.equal(buildGroupInviteLink('ab3k9p2q', 'https://twiggy.example/'), 'https://twiggy.example/?group=AB3K9P2Q')
  assert.equal(extractInviteCodeFromUrl('?group=ab3k9p2q&foo=1'), 'AB3K9P2Q')
  assert.equal(extractInviteCodeFromUrl(''), '')
})

test('groupStatusMeta and groupItemsByMember map participants and attribution cleanly', () => {
  assert.equal(groupStatusMeta('open').label, 'Open')
  assert.equal(groupStatusMeta('locked').label, 'Locked')
  assert.equal(groupStatusMeta('placed').label, 'Placed')
  assert.equal(groupStatusMeta('cancelled').label, 'Cancelled')

  const members = [
    { user_id: 1, name: 'Organizer', role: 'organizer', item_count: 1, subtotal: '120' },
    { user_id: 2, name: 'Friend', role: 'member', item_count: 0, subtotal: '0' },
  ]
  const items = [
    { id: 10, member_user_id: 1, member_name: 'Organizer', name: 'Idli Sambhar', quantity: 1 },
  ]
  const grouped = groupItemsByMember(items, members)
  assert.equal(grouped.length, 2)
  assert.equal(grouped[0].items.length, 1)
  assert.equal(grouped[1].items.length, 0)
})

test('group order API helpers hit the authenticated REST contract', async () => {
  const calls = []
  const originalFetch = globalThis.fetch
  globalThis.fetch = async (url, options = {}) => {
    calls.push({ url, method: options.method ?? 'GET', headers: options.headers, body: options.body })
    return new Response(JSON.stringify({ ok: true }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    })
  }

  try {
    await listGroupOrders('tok')
    await createGroupOrder({ restaurant_id: 'R1', name: 'Team' }, 'tok')
    await joinGroupOrder('AB3K9P2Q', 'tok')
    await addGroupOrderItem(5, 'D1', 2, 'tok')
    await updateGroupOrderItem(5, 9, 3, 'tok')
    await removeGroupOrderItem(5, 9, 'tok')
    await lockGroupOrder(5, 'tok')
    await previewGroupOrder(5, 'tok')
    await confirmHighValueGroupOrder(5, 'cid-1', 'tok')
    await placeGroupOrder(5, 'cid-1', 'tok')
    await cancelGroupOrder(5, 'tok')

    assert.equal(calls[0].url, '/api/group-orders')
    assert.equal(calls[1].method, 'POST')
    assert.equal(calls[2].url, '/api/group-orders/join')
    assert.equal(calls[3].url, '/api/group-orders/5/items')
    assert.equal(calls[4].method, 'PATCH')
    assert.equal(calls[5].method, 'DELETE')
    assert.equal(calls[6].url, '/api/group-orders/5/lock')
    assert.equal(calls[7].url, '/api/group-orders/5/preview')
    assert.equal(calls[8].url, '/api/group-orders/5/confirm-high-value')
    assert.equal(calls[9].url, '/api/group-orders/5/place')
    assert.equal(calls[10].url, '/api/group-orders/5/cancel')
    assert.ok(calls.every((c) => c.headers.Authorization === 'Bearer tok'))
  } finally {
    globalThis.fetch = originalFetch
  }
})

test('group placed-order refresh and SSE helpers hit membership-authorized endpoints', async () => {
  const originalFetch = globalThis.fetch
  const seenUrls = []
  const seenOrders = []

  globalThis.fetch = async (url, options = {}) => {
    seenUrls.push({ url, auth: options.headers?.Authorization })
    if (url.endsWith('/stream')) {
      const encoder = new TextEncoder()
      const stream = new ReadableStream({
        start(controller) {
          controller.enqueue(
            encoder.encode(
              'data: {"type":"status","order":{"order_id":99,"status":"delivered"}}\n\n',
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
    return new Response(JSON.stringify({ order_id: 99, status: 'preparing' }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    })
  }

  try {
    const refreshed = await fetchGroupPlacedOrder(12, 'member-jwt')
    assert.equal(refreshed.status, 'preparing')

    await streamGroupPlacedOrderStatus(12, 'member-jwt', {
      onStatus: (order) => seenOrders.push(order),
    })

    assert.deepEqual(seenUrls, [
      { url: '/api/group-orders/12/order', auth: 'Bearer member-jwt' },
      { url: '/api/group-orders/12/order/stream', auth: 'Bearer member-jwt' },
    ])
    assert.equal(seenOrders[0].order_id, 99)
    assert.equal(seenOrders[0].status, 'delivered')
  } finally {
    globalThis.fetch = originalFetch
  }
})
