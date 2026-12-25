import { useCallback, useEffect, useRef, useState } from 'react'
import {
  Circle,
  ArrowLeft,
  MapPin,
  Minus,
  Plus,
  Send,
  ShieldCheck,
  ShoppingBag,
  UserRound,
} from 'lucide-react'
import { ApiError, apiRequest, streamAgentChat } from '../lib/api.js'
import { CHAT_MESSAGES_KEY, CONVERSATION_KEY } from '../lib/session.js'

const PREVIEW_CONFIRMATION_TEXT = 'Reply YES to place this exact order, or NO to discard this preview.'

const TOOL_LABELS = {
  search_restaurants: 'Searching restaurants',
  get_menu: 'Looking up menu',
  add_to_cart: 'Updating cart',
  update_cart_item: 'Updating cart',
  replace_cart_item: 'Updating cart',
  view_cart: 'Checking cart',
  preview_order: 'Preparing order preview',
  track_order: 'Tracking order',
  cancel_order: 'Cancelling order',
}

function initialMessages() {
  try {
    const saved = sessionStorage.getItem(CHAT_MESSAGES_KEY)
    return saved ? JSON.parse(saved).map((message) => ({
      ...message,
      id: message.id ?? crypto.randomUUID(),
    })) : []
  } catch {
    return []
  }
}

function money(value) {
  const amount = Number(value)
  if (!Number.isFinite(amount)) return '—'
  return new Intl.NumberFormat('en-IN', {
    style: 'currency',
    currency: 'INR',
    maximumFractionDigits: 2,
  }).format(amount)
}

function SafetyBadge({ children }) {
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full bg-[#edf5f0] px-2.5 py-1 text-xs text-[#286d50]">
      <ShieldCheck aria-hidden="true" size={14} strokeWidth={2.4} />
      {children}
    </span>
  )
}

function PreviewActions({ onReply, disabled }) {
  return (
    <div className="mt-4 flex gap-2 border-t border-[#eee7e0] pt-3">
      <button
        className="flex-1 rounded-xl bg-[#c4511e] px-4 py-2.5 text-sm font-semibold text-white hover:bg-[#ad4519] disabled:opacity-60"
        disabled={disabled}
        onClick={() => onReply('YES')}
        type="button"
      >
        Confirm order
      </button>
      <button
        className="rounded-xl border border-[#e9e1d9] px-4 py-2.5 text-sm font-medium text-[#302a26] hover:bg-[#faf7f4] disabled:opacity-60"
        disabled={disabled}
        onClick={() => onReply('NO')}
        type="button"
      >
        No, thanks
      </button>
    </div>
  )
}

function ChatMessage({ message, onReply, onRetry, busy }) {
  const isUser = message.role === 'user'
  const isPreview =
    !isUser && message.confirmable && message.text.includes(PREVIEW_CONFIRMATION_TEXT)

  return (
    <div className={`flex ${isUser ? 'justify-end' : 'justify-start'}`}>
      <article
        className={`max-w-[min(620px,92%)] rounded-2xl px-4 py-3 text-sm leading-6 ${
          isUser
            ? 'rounded-br-md bg-[#fbe9df] text-[#302a26]'
            : 'rounded-bl-md border border-[#eee7e0] bg-white text-[#302a26] shadow-[0_3px_12px_rgba(56,39,25,0.035)]'
        }`}
      >
        {message.text ? <MessageContent text={message.text} /> : null}
        {message.streaming && !message.text && <ThinkingIndicator />}
        {message.tools?.length > 0 && (
          <div aria-live="polite" className="mt-2 flex flex-wrap gap-1.5">
            {message.tools.map((tool, index) => (
              <span className="rounded-full bg-[#fcfaf7] px-2 py-1 text-[11px] text-[#756b64]" key={`${tool}-${index}`}>
                {TOOL_LABELS[tool] ?? 'Working with Twiggy'}
              </span>
            ))}
          </div>
        )}
        {message.trace?.tool_names?.length > 0 && (
          <div aria-label="Tools used" className="mt-3 flex flex-wrap gap-1.5">
            {message.trace.tool_names.map((name, index) => (
              <span
                className="inline-flex items-center gap-1 rounded-full border border-[#eee7e0] bg-[#fcfaf7] px-2 py-1 text-[11px] leading-4 text-[#756b64]"
                key={`${name}-${index}`}
              >
                <Circle aria-hidden="true" size={12} />
                {TOOL_LABELS[name] ?? 'Used a tool'}
              </span>
            ))}
          </div>
        )}
        {isPreview && <PreviewActions disabled={busy} onReply={onReply} />}
        {message.failed && message.clientRequestId && message.userMessageId && (
          <button
            className="mt-3 text-xs font-semibold text-[#9c321c] underline disabled:opacity-50"
            disabled={busy}
            onClick={() => onRetry(message)}
            type="button"
          >
            Retry this message
          </button>
        )}
      </article>
    </div>
  )
}

function ThinkingIndicator() {
  return <span aria-label="Twiggy Genie is thinking" className="inline-flex items-center gap-2 text-xs text-[#756b64]">
    <span className="h-2 w-2 animate-pulse rounded-full bg-[#c4511e]" /> Thinking…
  </span>
}

function MessageContent({ text }) {
  const cleaned = text.replace(/\\([|*_#])/g, '$1')
  return <div className="space-y-2 break-words text-sm leading-6">
    {cleaned.split('\n').map((line, index) => {
      const heading = line.match(/^#{1,3}\s+(.+)$/)
      const bullet = line.match(/^\s*[-*]\s+(.+)$/)
      const pieces = (value) => value.split(/(\*\*[^*]+\*\*)/g).map((part, partIndex) =>
        part.startsWith('**') && part.endsWith('**')
          ? <strong key={partIndex}>{part.slice(2, -2)}</strong>
          : part)
      if (heading) return <h3 className="font-semibold" key={index}>{pieces(heading[1])}</h3>
      if (bullet) return <p className="pl-3 before:mr-2 before:content-['•']" key={index}>{pieces(bullet[1])}</p>
      return line ? <p key={index}>{pieces(line)}</p> : <div className="h-1" key={index} />
    })}
  </div>
}

function CartItemRow({ item, disabled, onQuantityChange }) {
  return (
    <li className="flex items-center gap-3 py-3">
      <span className="min-w-0 flex-1 truncate text-sm text-[#302a26]">{item.name}</span>
      <div aria-label={`${item.name} quantity`} className="flex items-center rounded-full border border-[#e9e1d9]">
        <button
          aria-label={`Decrease ${item.name} quantity`}
          className="grid h-8 w-8 place-items-center rounded-l-full text-[#625a54] hover:bg-[#faf7f4] disabled:opacity-40"
          disabled={disabled}
          onClick={() => onQuantityChange(item, item.quantity - 1)}
          type="button"
        >
          <Minus aria-hidden="true" size={13} />
        </button>
        <span className="min-w-6 text-center text-xs tabular-nums">{item.quantity}</span>
        <button
          aria-label={`Increase ${item.name} quantity`}
          className="grid h-8 w-8 place-items-center rounded-r-full text-[#625a54] hover:bg-[#faf7f4] disabled:opacity-40"
          disabled={disabled}
          onClick={() => onQuantityChange(item, item.quantity + 1)}
          type="button"
        >
          <Plus aria-hidden="true" size={13} />
        </button>
      </div>
      <span className="w-16 text-right text-sm font-semibold tabular-nums text-[#302a26]">
        {money(item.line_total)}
      </span>
    </li>
  )
}

function CartPanel({ cart, cartLoading, error, disabledItemId, onQuantityChange, onPreview }) {
  return (
    <aside aria-label="Your cart" className="border-t border-[#eee7e0] bg-white px-5 py-5 sm:px-6 lg:min-h-0 lg:overflow-y-auto lg:border-l lg:border-t-0 lg:px-5 lg:py-5">
      <div className="mb-5 flex items-center justify-between">
        <h2 className="text-lg font-semibold tracking-[-0.2px] text-[#302a26]">Your cart</h2>
        {cart.items.length > 0 && (
          <span className="rounded-full bg-[#edf5f0] px-2.5 py-1 text-xs text-[#286d50]">
            {cart.items.length} {cart.items.length === 1 ? 'item' : 'items'}
          </span>
        )}
        {cartLoading && cart.cart_id && <span className="text-xs text-[#756b64]">Refreshing…</span>}
      </div>

      {cartLoading && !cart.cart_id ? (
        <div aria-live="polite" className="space-y-3">
          <div className="h-4 w-2/3 animate-pulse rounded bg-[#f1ede8]" />
          <div className="h-12 animate-pulse rounded-xl bg-[#f7f4f1]" />
          <div className="h-12 animate-pulse rounded-xl bg-[#f7f4f1]" />
        </div>
      ) : cart.items.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-[#e9e1d9] px-4 py-8 text-center">
          <ShoppingBag aria-hidden="true" className="mx-auto mb-2 text-[#998d82]" size={22} />
          <p className="text-sm font-medium text-[#4a423c]">Your cart is empty</p>
          <p className="mt-1 text-xs leading-5 text-[#756b64]">Ask Genie to find something you’d like.</p>
        </div>
      ) : (
        <>
          <div className="flex items-start justify-between gap-3">
            <div>
              <h3 className="font-semibold text-[#302a26]">{cart.restaurant?.name ?? 'Restaurant'}</h3>
            </div>
          </div>
          <ul className="mt-3 divide-y divide-[#f0ebe6]">
            {cart.items.map((item) => (
              <CartItemRow
                disabled={cartLoading || disabledItemId === item.dish_id}
                item={item}
                key={item.dish_id}
                onQuantityChange={onQuantityChange}
              />
            ))}
          </ul>

          <div className="my-3 rounded-xl bg-[#edf5f0] px-3 py-2.5 text-xs leading-5 text-[#286d50]">
            <span className="inline-flex items-center gap-1.5">
              <ShieldCheck aria-hidden="true" size={14} />
              Dietary and allergen checks use your saved preferences.
            </span>
          </div>

          <dl className="space-y-3 border-t border-[#eee7e0] pt-4 text-sm">
            <div className="flex justify-between text-[#756b64]">
              <dt>Subtotal</dt>
              <dd className="tabular-nums text-[#302a26]">{money(cart.subtotal)}</dd>
            </div>
            <div className="flex justify-between text-xs text-[#756b64]">
              <dt>Budget</dt>
              <dd className="tabular-nums">{money(cart.budget)}</dd>
            </div>
          </dl>
        </>
      )}

      {error && <p className="mt-3 text-sm text-[#9c321c]" role="alert">{error}</p>}
      <button
        className="mt-5 w-full rounded-xl bg-[#c4511e] px-4 py-3 text-sm font-semibold text-white hover:bg-[#ad4519] disabled:cursor-not-allowed disabled:opacity-50"
        disabled={cartLoading || cart.items.length === 0}
        onClick={onPreview}
        type="button"
      >
        Review &amp; Preview Order
      </button>
    </aside>
  )
}

function ChatScreen({ profile, token, onSignOut }) {
  const [cart, setCart] = useState({ cart_id: null, restaurant: null, items: [], subtotal: '0', budget: '0' })
  const [cartLoading, setCartLoading] = useState(true)
  const [cartError, setCartError] = useState('')
  const [disabledItemId, setDisabledItemId] = useState('')
  const [messages, setMessages] = useState(initialMessages)
  const [conversationId, setConversationId] = useState(() => sessionStorage.getItem(CONVERSATION_KEY))
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [accountOpen, setAccountOpen] = useState(false)
  const [requestError, setRequestError] = useState('')
  const messageListRef = useRef(null)

  const refreshCart = useCallback(async () => {
    try {
      const currentCart = await apiRequest('/api/cart', { token })
      setCart(currentCart)
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        onSignOut('Your session expired. Please log in again.')
      } else {
        setCartError(error.message)
      }
    } finally {
      setCartLoading(false)
    }
  }, [onSignOut, token])

  useEffect(() => {
    let active = true
    apiRequest('/api/cart', { token })
      .then((currentCart) => {
        if (active) setCart(currentCart)
      })
      .catch((error) => {
        if (!active) return
        if (error instanceof ApiError && error.status === 401) {
          onSignOut('Your session expired. Please log in again.')
        } else {
          setCartError(error.message)
        }
      })
      .finally(() => {
        if (active) setCartLoading(false)
      })
    return () => {
      active = false
    }
  }, [onSignOut, token])

  useEffect(() => {
    messageListRef.current?.scrollTo({ top: messageListRef.current.scrollHeight, behavior: 'smooth' })
  }, [messages, busy])

  function storeMessages(nextMessages) {
    setMessages(nextMessages)
    sessionStorage.setItem(CHAT_MESSAGES_KEY, JSON.stringify(nextMessages))
  }

  function updateMessage(id, update) {
    setMessages((current) => {
      const next = current.map((item) => item.id === id ? update(item) : item)
      sessionStorage.setItem(CHAT_MESSAGES_KEY, JSON.stringify(next))
      return next
    })
  }

  function resetConversation() {
    setConversationId(null)
    sessionStorage.removeItem(CONVERSATION_KEY)
    storeMessages([])
  }

  async function sendMessage(rawMessage, clientRequestId = crypto.randomUUID(), retryMessage = null) {
    const message = rawMessage.trim()
    if (!message || busy) return
    setBusy(true)
    setRequestError('')
    const userId = retryMessage?.userMessageId ?? crypto.randomUUID()
    const assistantId = retryMessage?.id ?? crypto.randomUUID()
    const nextMessages = retryMessage
      ? messages.map((item) => item.id === assistantId
        ? { ...item, text: '', tools: [], streaming: true, failed: false }
        : item)
      : [
        ...messages.map((item) => ({ ...item, confirmable: false })),
        { id: userId, role: 'user', text: message, createdAt: new Date().toISOString() },
        {
          id: assistantId,
          role: 'assistant',
          text: '',
          tools: [],
          streaming: true,
          createdAt: new Date().toISOString(),
          clientRequestId,
          userMessageId: userId,
        },
      ]
    storeMessages(nextMessages)
    try {
      await streamAgentChat({
        token,
        body: {
          message,
          request_id: clientRequestId,
          ...(conversationId ? { conversation_id: conversationId } : {}),
        },
        onEvent: (event) => {
          if (event.type === 'started') {
            if (event.conversation_id) {
              setConversationId(event.conversation_id)
              sessionStorage.setItem(CONVERSATION_KEY, event.conversation_id)
            }
          } else if (event.type === 'delta') {
            updateMessage(assistantId, (item) => ({ ...item, text: item.text + event.text }))
          } else if (event.type === 'tool_start') {
            updateMessage(assistantId, (item) => ({ ...item, tools: [...item.tools, event.tool] }))
          } else if (event.type === 'final') {
            setConversationId(event.conversation_id)
            sessionStorage.setItem(CONVERSATION_KEY, event.conversation_id)
            updateMessage(assistantId, (item) => ({
              ...item,
              text: event.response,
              trace: event.trace,
              confirmable: event.response.includes(PREVIEW_CONFIRMATION_TEXT),
              streaming: false,
            }))
          } else if (event.type === 'error') {
            updateMessage(assistantId, (item) => ({
              ...item,
              text: item.text || event.message,
              streaming: false,
              failed: true,
            }))
            throw new ApiError(event.message, event.status)
          }
        },
      })
      setCartLoading(true)
      setCartError('')
      await refreshCart()
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        updateMessage(assistantId, (item) => ({ ...item, text: item.text || 'Session expired. Sign in again to continue; this visible conversation is preserved.', streaming: false, failed: true }))
        onSignOut('Your session expired. Please log in again.')
      } else if (error instanceof ApiError && error.status === 404 && conversationId) {
        updateMessage(assistantId, (item) => ({ ...item, text: 'This conversation cannot be restored after a server restart. Start a new conversation; your visible messages are kept on this device.', streaming: false, failed: true }))
        setConversationId(null)
        sessionStorage.removeItem(CONVERSATION_KEY)
      } else {
        updateMessage(assistantId, (item) => ({ ...item, text: item.text || 'The stream stopped before a complete answer arrived. Check your cart or orders before retrying.', streaming: false, failed: true }))
        setRequestError(error.message)
      }
    } finally {
      setBusy(false)
    }
  }

  function submitMessage(event) {
    event.preventDefault()
    const message = draft
    setDraft('')
    sendMessage(message)
  }

  function retryMessage(message) {
    const userMessage = messages.find((item) => item.id === message.userMessageId)
    if (userMessage) sendMessage(userMessage.text, message.clientRequestId, message)
  }

  async function changeQuantity(item, quantity) {
    setDisabledItemId(item.dish_id)
    setCartError('')
    try {
      if (quantity < 1) {
        await apiRequest(`/api/cart/items/${encodeURIComponent(item.dish_id)}`, {
          method: 'DELETE',
          token,
        })
      } else {
        await apiRequest(`/api/cart/items/${encodeURIComponent(item.dish_id)}`, {
          method: 'PATCH',
          token,
          body: { quantity },
        })
      }
      storeMessages(messages.map((message) => ({ ...message, confirmable: false })))
      setCartLoading(true)
      await refreshCart()
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        onSignOut('Your session expired. Please log in again.')
      } else {
        setCartError(error.message)
      }
    } finally {
      setDisabledItemId('')
    }
  }

  const dietLabel = profile.diet === 'nonveg'
    ? 'Non-veg'
    : profile.diet.charAt(0).toUpperCase() + profile.diet.slice(1)

  return (
    <div className="flex min-h-screen flex-col bg-[#faf7f4] text-[#302a26]">
      <header className="z-10 flex min-h-14 flex-wrap items-center justify-between gap-3 border-b border-[#e9e1d9] bg-white px-4 py-2.5 sm:px-6">
        <div className="flex min-w-0 items-center gap-3">
          <h1 className="shrink-0 text-lg font-bold tracking-[-0.35px]">Twiggy Genie</h1>
          <span className="inline-flex min-w-0 items-center gap-1.5 truncate rounded-full border border-[#eee7e0] px-2.5 py-1 text-xs text-[#514942]">
            <MapPin aria-hidden="true" className="shrink-0" size={14} />
            <span className="truncate">{profile.city}</span>
          </span>
        </div>
        <div className="flex items-center gap-2">
          <SafetyBadge>{dietLabel}</SafetyBadge>
          {profile.allergens.length > 0 && (
            <SafetyBadge>Avoids {profile.allergens.join(', ')}</SafetyBadge>
          )}
          {!cartLoading && <SafetyBadge>Budget {money(cart.budget)}</SafetyBadge>}
          <button
            aria-label={accountOpen ? 'Close account' : 'Open account'}
            className="grid h-9 w-9 place-items-center rounded-full text-[#302a26] hover:bg-[#faf7f4]"
            onClick={() => setAccountOpen((current) => !current)}
            type="button"
          >
            <UserRound aria-hidden="true" size={19} />
          </button>
        </div>
      </header>

      {accountOpen ? (
        <main className="flex flex-1 justify-center px-4 py-8 sm:px-6">
          <section aria-labelledby="account-heading" className="h-fit w-full max-w-xl rounded-2xl border border-[#e9e1d9] bg-white p-5 shadow-[0_8px_28px_rgba(56,39,25,0.06)] sm:p-7">
            <button
              className="mb-5 inline-flex items-center gap-2 rounded-lg px-2 py-1.5 text-sm font-medium text-[#625a54] hover:bg-[#faf7f4]"
              onClick={() => setAccountOpen(false)}
              type="button"
            >
              <ArrowLeft aria-hidden="true" size={16} />
              Back to chat
            </button>
            <h2 className="text-xl font-semibold tracking-[-0.2px]" id="account-heading">Account &amp; preferences</h2>
            <dl className="mt-5 divide-y divide-[#f0ebe6] rounded-xl border border-[#eee7e0] px-4">
              {[
                ['Name', profile.name],
                ['Email', profile.email],
                ['City', profile.city],
                ['Diet', dietLabel],
                ['Allergens', profile.allergens.length ? profile.allergens.join(', ') : 'None listed'],
              ].map(([label, value]) => (
                <div className="flex flex-col gap-1 py-3 sm:flex-row sm:justify-between sm:gap-4" key={label}>
                  <dt className="text-sm text-[#756b64]">{label}</dt>
                  <dd className="break-words text-sm font-medium text-[#302a26] sm:text-right">{value}</dd>
                </div>
              ))}
            </dl>
            <button
              className="mt-5 min-h-11 w-full rounded-xl border border-[#e9e1d9] px-4 py-2.5 text-sm font-semibold text-[#302a26] hover:bg-[#faf7f4]"
              onClick={() => onSignOut()}
              type="button"
            >
              Sign out
            </button>
          </section>
        </main>
      ) : (
      <main className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[minmax(0,1fr)_minmax(390px,35vw)]">
        <section aria-label="Conversation" className="flex min-h-[66vh] flex-col px-4 pb-4 pt-5 sm:px-6 lg:h-[calc(100vh-56px)] lg:min-h-0 lg:px-8 lg:pb-6">
          <div aria-live="polite" className="min-h-0 flex-1 space-y-4 overflow-y-auto pb-5" ref={messageListRef}>
            {messages.length === 0 ? (
              <div className="flex h-full min-h-48 items-start justify-end pt-1">
                  <p className="max-w-[min(440px,88%)] rounded-2xl rounded-bl-md border border-[#eee7e0] bg-white px-4 py-3 text-sm leading-6 text-[#302a26]">
                  What would you like to eat today?
                </p>
              </div>
            ) : (
              messages.map((message, index) => (
                <ChatMessage
                  busy={busy}
                  key={message.id ?? `${message.role}-${index}`}
                  message={message}
                  onReply={sendMessage}
                  onRetry={retryMessage}
                />
              ))
            )}
          </div>

          {requestError && (
            <div className="mb-3 flex items-center justify-between gap-3 rounded-xl border border-[#efd3cc] bg-[#fff5f2] px-3 py-2 text-sm text-[#943b28]" role="alert">
              <span>{requestError}</span>
              {requestError.includes('Start a new conversation') && (
                <button className="shrink-0 font-semibold underline" onClick={resetConversation} type="button">
                  Clear
                </button>
              )}
            </div>
          )}

          <form className="flex min-h-[54px] items-center gap-2 rounded-2xl border border-[#e9e1d9] bg-white p-1.5 pl-3 shadow-[0_2px_10px_rgba(56,39,25,0.035)]" onSubmit={submitMessage}>
            <textarea
              aria-label="Message Twiggy Genie"
              className="max-h-28 min-h-9 flex-1 resize-none bg-transparent py-2 text-sm leading-5 text-[#302a26] outline-none placeholder:text-[#857b72]"
              disabled={busy}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter' && !event.shiftKey) {
                  event.preventDefault()
                  submitMessage(event)
                }
              }}
              placeholder="Ask Genie for food…"
              value={draft}
            />
            <button
              aria-label="Send message"
              className="grid h-10 w-10 shrink-0 place-items-center rounded-full bg-[#c4511e] text-white hover:bg-[#ad4519] disabled:opacity-50"
              disabled={busy || !draft.trim()}
              type="submit"
            >
              <Send aria-hidden="true" size={17} />
            </button>
          </form>
        </section>

        <CartPanel
          cart={cart}
          disabledItemId={disabledItemId}
          error={cartError}
          cartLoading={cartLoading}
          onPreview={() => sendMessage('Please prepare an order preview for my current cart.')}
          onQuantityChange={changeQuantity}
        />
      </main>
      )}
    </div>
  )
}

export default ChatScreen
