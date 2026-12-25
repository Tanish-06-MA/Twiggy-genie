import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  ArrowDown,
  Flame,
  MapPin,
  Search,
  SendHorizontal,
  ShieldCheck,
  ShoppingBag,
  Sparkles,
  Square,
  SquarePen,
  UtensilsCrossed,
} from 'lucide-react'
import { ApiError, apiRequest, clearCart as clearCartApi, streamAgentChat } from '../lib/api.js'
import {
  CHAT_MESSAGES_KEY,
  CONVERSATION_KEY,
  firstName,
  formatDietLabel,
  formatMoney,
  greetingForHour,
  readStoredJson,
  writeStoredJson,
} from '../lib/session.js'
import AccountModal from './AccountModal.jsx'
import CartPanel from './CartPanel.jsx'
import ChatMessage, { PREVIEW_CONFIRMATION_TEXT } from './ChatMessage.jsx'

function loadInitialMessages() {
  const saved = readStoredJson(CHAT_MESSAGES_KEY, [])
  if (!Array.isArray(saved)) return []
  return saved.map((message) => ({
    ...message,
    id: message.id ?? crypto.randomUUID(),
    streaming: false,
    tools: [],
  }))
}

function normalizeToolsList(rawTools) {
  if (!Array.isArray(rawTools)) return []
  return rawTools.map((item) =>
    typeof item === 'string' ? { name: item, status: 'done' } : item,
  )
}

function SafetyPill({ icon: Icon, children }) {
  return (
    <span className="inline-flex items-center gap-1 rounded-full border border-[#d6e9dc] bg-[#eff8f2]/90 px-2.5 py-1 text-[11.5px] font-medium text-[#1c6645]">
      <Icon aria-hidden="true" size={12.5} strokeWidth={2.2} />
      <span className="truncate">{children}</span>
    </span>
  )
}

const ChatComposer = memo(function ChatComposer({ busy, onSend, onStop }) {
  const [draft, setDraft] = useState('')
  const textareaRef = useRef(null)

  const resize = useCallback(() => {
    const el = textareaRef.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 136)}px`
  }, [])

  const submit = useCallback(() => {
    const trimmed = draft.trim()
    if (!trimmed || busy) return
    setDraft('')
    if (textareaRef.current) textareaRef.current.style.height = 'auto'
    onSend(trimmed)
  }, [draft, busy, onSend])

  return (
    <form
      className="glass-composer flex items-end gap-2 rounded-[24px] p-2 pl-4"
      onSubmit={(event) => {
        event.preventDefault()
        submit()
      }}
    >
      <textarea
        aria-label="Message Twiggy Genie"
        className="atelier-scroll max-h-[136px] min-h-[26px] flex-1 resize-none bg-transparent py-1.5 text-[14px] leading-[1.45] text-[#211b17] outline-none placeholder:text-[#8c7e73]"
        disabled={busy}
        onChange={(event) => {
          setDraft(event.target.value)
          resize()
        }}
        onKeyDown={(event) => {
          if (event.key === 'Enter' && !event.shiftKey) {
            event.preventDefault()
            submit()
          }
        }}
        placeholder="Ask for spicy dishes, open restaurants, cart swaps…"
        ref={textareaRef}
        rows={1}
        value={draft}
      />

      {busy ? (
        <button
          aria-label="Stop generating"
          className="grid h-10 w-10 shrink-0 place-items-center rounded-full border border-[#e7d6cc] bg-[#fff4ee] text-[#b43c12] transition-colors hover:bg-[#fce5d9]"
          onClick={onStop}
          type="button"
        >
          <Square aria-hidden="true" className="fill-current" size={13} />
        </button>
      ) : (
        <button
          aria-label="Send message"
          className="saffron-btn grid h-10 w-10 shrink-0 place-items-center rounded-full text-white disabled:opacity-40 disabled:shadow-none"
          disabled={!draft.trim()}
          type="submit"
        >
          <SendHorizontal aria-hidden="true" size={17} strokeWidth={2.2} />
        </button>
      )}
    </form>
  )
})

function EmptyConcierge({ profile, budget, onStarter }) {
  const name = firstName(profile?.name)
  const greeting = greetingForHour()
  const dietLabel = formatDietLabel(profile?.diet)
  const city = profile?.city || 'your city'
  const budgetCap = Number(budget) > 0 ? Math.min(350, Number(budget)) : 300

  const starters = useMemo(() => [
    {
      icon: Flame,
      title: `Something spicy under ${formatMoney(budgetCap)}`,
      prompt: `Find me something spicy under ${Math.round(budgetCap)} in ${city}.`,
    },
    {
      icon: Search,
      title: `Open restaurants in ${city}`,
      prompt: `Show me restaurants that are currently open in ${city}.`,
    },
    {
      icon: UtensilsCrossed,
      title: `Popular ${dietLabel.toLowerCase()} picks`,
      prompt: `Recommend highly rated restaurants with ${dietLabel.toLowerCase()} dishes in ${city}.`,
    },
    {
      icon: ShoppingBag,
      title: 'Check my current cart',
      prompt: 'What is currently in my cart?',
    },
  ], [budgetCap, city, dietLabel])

  return (
    <div className="animate-fade-up mx-auto flex min-h-full max-w-[660px] flex-col items-center justify-center px-2 py-8 text-center sm:py-12">
      <div className="mb-5 grid h-14 w-14 place-items-center rounded-[20px] border border-white/90 bg-gradient-to-br from-[#fff2e8] via-[#fde1ce] to-[#f9cab0] text-[#c04314] shadow-[0_12px_28px_rgba(191,66,20,0.16)]">
        <Sparkles aria-hidden="true" size={26} strokeWidth={1.9} />
      </div>

      <h2 className="font-serif text-[34px] leading-[1.08] tracking-[-0.02em] text-[#211b17] sm:text-[42px]">
        {greeting}
        {name ? `, ${name}` : ''}.
      </h2>
      <p className="mt-2.5 max-w-[440px] text-[14.5px] leading-6 text-[#64574d]">
        What are you craving today? I’ll respect your saved preferences and keep your cart in sync as we decide.
      </p>

      <div className="mt-7 grid w-full gap-2.5 text-left sm:grid-cols-2">
        {starters.map(({ icon: Icon, title, prompt }) => (
          <button
            className="glass-card group flex items-start gap-3 rounded-2xl p-3.5 text-left transition-all hover:-translate-y-[1px] hover:border-[#e6beaa] hover:bg-white/95 hover:shadow-[0_10px_24px_rgba(191,66,20,0.08)]"
            key={title}
            onClick={() => onStarter(prompt)}
            type="button"
          >
            <span className="grid h-8 w-8 shrink-0 place-items-center rounded-xl bg-[#fff3eb] text-[#c04314] transition-colors group-hover:bg-[#d9521e] group-hover:text-white">
              <Icon aria-hidden="true" size={15} strokeWidth={2.1} />
            </span>
            <span className="min-w-0">
              <span className="block text-[13px] font-semibold text-[#261f1a]">{title}</span>
              <span className="mt-0.5 line-clamp-1 block text-[11.5px] text-[#807267]">
                {prompt}
              </span>
            </span>
          </button>
        ))}
      </div>
    </div>
  )
}

function ChatScreen({ profile, token, onSignOut }) {
  const [cart, setCart] = useState({
    cart_id: null,
    restaurant: null,
    items: [],
    subtotal: '0',
    budget: '0',
  })
  const [cartLoading, setCartLoading] = useState(true)
  const [cartError, setCartError] = useState('')
  const [disabledItemId, setDisabledItemId] = useState('')
  const [clearingCart, setClearingCart] = useState(false)
  const [cartDrawerOpen, setCartDrawerOpen] = useState(false)

  const [messages, setMessages] = useState(loadInitialMessages)
  const [conversationId, setConversationId] = useState(() =>
    sessionStorage.getItem(CONVERSATION_KEY),
  )
  const [busy, setBusy] = useState(false)
  const [accountOpen, setAccountOpen] = useState(false)
  const [requestError, setRequestError] = useState('')
  const [showJumpButton, setShowJumpButton] = useState(false)

  const messageListRef = useRef(null)
  const messagesRef = useRef(messages)
  const conversationIdRef = useRef(conversationId)
  const busyRef = useRef(busy)
  const abortRef = useRef(null)
  const stickToBottomRef = useRef(true)
  const deltaBufferRef = useRef({ assistantId: null, text: '' })
  const rafRef = useRef(null)

  useEffect(() => {
    messagesRef.current = messages
  }, [messages])

  useEffect(() => {
    conversationIdRef.current = conversationId
  }, [conversationId])

  useEffect(() => {
    busyRef.current = busy
  }, [busy])

  const persistMessages = useCallback((nextMessages) => {
    const clean = nextMessages.map((msg) => ({
      id: msg.id,
      role: msg.role,
      text: msg.text,
      createdAt: msg.createdAt,
      ...(msg.trace ? { trace: msg.trace } : {}),
      ...(msg.confirmable ? { confirmable: true } : {}),
      ...(msg.orderResult ? { orderResult: msg.orderResult } : {}),
      ...(msg.failed ? { failed: true } : {}),
      ...(msg.clientRequestId ? { clientRequestId: msg.clientRequestId } : {}),
      ...(msg.userMessageId ? { userMessageId: msg.userMessageId } : {}),
    }))
    writeStoredJson(CHAT_MESSAGES_KEY, clean)
  }, [])

  const scrollToBottom = useCallback((behavior = 'auto') => {
    const el = messageListRef.current
    if (!el) return
    el.scrollTo({ top: el.scrollHeight, behavior })
    stickToBottomRef.current = true
    setShowJumpButton(false)
  }, [])

  const handleScroll = useCallback(() => {
    const el = messageListRef.current
    if (!el) return
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight
    const nearBottom = distanceFromBottom < 96
    stickToBottomRef.current = nearBottom
    setShowJumpButton(!nearBottom && messagesRef.current.length > 0)
  }, [])

  const flushBufferedDeltas = useCallback(() => {
    rafRef.current = null
    const buffered = deltaBufferRef.current
    if (!buffered.assistantId || !buffered.text) return
    const targetId = buffered.assistantId
    const chunk = buffered.text
    buffered.text = ''

    setMessages((current) =>
      current.map((item) =>
        item.id === targetId ? { ...item, text: item.text + chunk } : item,
      ),
    )

    if (stickToBottomRef.current) {
      requestAnimationFrame(() => scrollToBottom('auto'))
    }
  }, [scrollToBottom])

  const enqueueDelta = useCallback(
    (assistantId, chunk) => {
      if (deltaBufferRef.current.assistantId !== assistantId) {
        deltaBufferRef.current.assistantId = assistantId
        deltaBufferRef.current.text = chunk
      } else {
        deltaBufferRef.current.text += chunk
      }
      if (rafRef.current === null) {
        rafRef.current = requestAnimationFrame(flushBufferedDeltas)
      }
    },
    [flushBufferedDeltas],
  )

  // Clean up SSE stream and RAF on unmount.
  useEffect(() => {
    return () => {
      abortRef.current?.abort()
      if (rafRef.current !== null) cancelAnimationFrame(rafRef.current)
    }
  }, [])

  const handleUnauthorized = useCallback(() => {
    onSignOut('Your session expired. Please log in again.')
  }, [onSignOut])

  const refreshCart = useCallback(async () => {
    try {
      const currentCart = await apiRequest('/api/cart', { token })
      setCart(currentCart)
      setCartError('')
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        handleUnauthorized()
      } else {
        setCartError(error.message)
      }
    } finally {
      setCartLoading(false)
    }
  }, [handleUnauthorized, token])

  useEffect(() => {
    let active = true
    apiRequest('/api/cart', { token })
      .then((currentCart) => {
        if (active) {
          setCart(currentCart)
          setCartError('')
        }
      })
      .catch((error) => {
        if (!active) return
        if (error instanceof ApiError && error.status === 401) {
          handleUnauthorized()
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
  }, [handleUnauthorized, token])

  // Keep scroll anchored cleanly on new message starts.
  useEffect(() => {
    if (stickToBottomRef.current) {
      scrollToBottom('auto')
    }
  }, [messages.length, scrollToBottom])

  const stopStreaming = useCallback(() => {
    abortRef.current?.abort()
    abortRef.current = null
    if (rafRef.current !== null) {
      cancelAnimationFrame(rafRef.current)
      flushBufferedDeltas()
    }
    setMessages((current) => {
      const next = current.map((item) =>
        item.streaming
          ? {
              ...item,
              streaming: false,
              text: item.text || 'Response stopped before completion.',
              tools: [],
            }
          : item,
      )
      persistMessages(next)
      return next
    })
    setBusy(false)
  }, [flushBufferedDeltas, persistMessages])

  const resetConversation = useCallback(() => {
    abortRef.current?.abort()
    abortRef.current = null
    if (rafRef.current !== null) {
      cancelAnimationFrame(rafRef.current)
      rafRef.current = null
    }
    deltaBufferRef.current = { assistantId: null, text: '' }
    setConversationId(null)
    setRequestError('')
    setBusy(false)
    setShowJumpButton(false)
    sessionStorage.removeItem(CONVERSATION_KEY)
    setMessages([])
    persistMessages([])
  }, [persistMessages])

  const sendMessage = useCallback(
    async (rawMessage, clientRequestId = crypto.randomUUID(), retryMessage = null) => {
      const message = rawMessage.trim()
      if (!message || busyRef.current) return

      setBusy(true)
      setRequestError('')
      stickToBottomRef.current = true

      const controller = new AbortController()
      abortRef.current = controller

      const userId = retryMessage?.userMessageId ?? crypto.randomUUID()
      const assistantId = retryMessage?.id ?? crypto.randomUUID()
      const activeConversationId = conversationIdRef.current

      setMessages((current) => {
        const next = retryMessage
          ? current.map((item) =>
              item.id === assistantId
                ? { ...item, text: '', tools: [], streaming: true, failed: false }
                : item,
            )
          : [
              ...current.map((item) => ({ ...item, confirmable: false })),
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
        persistMessages(next)
        return next
      })

      try {
        await streamAgentChat({
          token,
          signal: controller.signal,
          body: {
            message,
            request_id: clientRequestId,
            ...(activeConversationId ? { conversation_id: activeConversationId } : {}),
          },
          onEvent: (event) => {
            if (event.type === 'started') {
              if (event.conversation_id) {
                setConversationId(event.conversation_id)
                sessionStorage.setItem(CONVERSATION_KEY, event.conversation_id)
              }
            } else if (event.type === 'delta') {
              if (event.text) enqueueDelta(assistantId, event.text)
            } else if (event.type === 'tool_start') {
              setMessages((current) =>
                current.map((item) =>
                  item.id === assistantId
                    ? {
                        ...item,
                        tools: [...normalizeToolsList(item.tools), { name: event.tool, status: 'running' }],
                      }
                    : item,
                ),
              )
            } else if (event.type === 'tool_end') {
              setMessages((current) =>
                current.map((item) => {
                  if (item.id !== assistantId) return item
                  const tools = normalizeToolsList(item.tools)
                  const idx = tools.findIndex(
                    (t) => t.name === event.tool && t.status === 'running',
                  )
                  if (idx === -1) return item
                  const updated = [...tools]
                  updated[idx] = { ...updated[idx], status: 'done' }
                  return { ...item, tools: updated }
                }),
              )
            } else if (event.type === 'final') {
              if (rafRef.current !== null) {
                cancelAnimationFrame(rafRef.current)
                rafRef.current = null
              }
              deltaBufferRef.current = { assistantId: null, text: '' }
              if (event.conversation_id) {
                setConversationId(event.conversation_id)
                sessionStorage.setItem(CONVERSATION_KEY, event.conversation_id)
              }
              setMessages((current) => {
                const next = current.map((item) =>
                  item.id === assistantId
                    ? {
                        ...item,
                        text: event.response,
                        trace: event.trace,
                        orderResult: event.order_result ?? null,
                        confirmable:
                          typeof event.response === 'string' &&
                          event.response.includes(PREVIEW_CONFIRMATION_TEXT),
                        tools: [],
                        streaming: false,
                        failed: false,
                      }
                    : item,
                )
                persistMessages(next)
                return next
              })
            } else if (event.type === 'error') {
              if (rafRef.current !== null) {
                cancelAnimationFrame(rafRef.current)
                rafRef.current = null
              }
              deltaBufferRef.current = { assistantId: null, text: '' }
              setMessages((current) => {
                const next = current.map((item) =>
                  item.id === assistantId
                    ? {
                        ...item,
                        text: item.text || event.message,
                        tools: [],
                        streaming: false,
                        failed: true,
                      }
                    : item,
                )
                persistMessages(next)
                return next
              })
              throw new ApiError(event.message, event.status)
            }
          },
        })
        setCartLoading(true)
        await refreshCart()
      } catch (error) {
        if (error?.name === 'AbortError') return

        if (rafRef.current !== null) {
          cancelAnimationFrame(rafRef.current)
          rafRef.current = null
        }
        deltaBufferRef.current = { assistantId: null, text: '' }

        if (error instanceof ApiError && error.status === 401) {
          setMessages((current) => {
            const next = current.map((item) =>
              item.id === assistantId
                ? {
                    ...item,
                    text:
                      item.text ||
                      'Session expired. Sign in again to continue; this conversation is preserved.',
                    tools: [],
                    streaming: false,
                    failed: true,
                  }
                : item,
            )
            persistMessages(next)
            return next
          })
          handleUnauthorized()
        } else if (error instanceof ApiError && error.status === 404 && activeConversationId) {
          setMessages((current) => {
            const next = current.map((item) =>
              item.id === assistantId
                ? {
                    ...item,
                    text: 'This conversation could not be restored. Start a new conversation to keep ordering.',
                    tools: [],
                    streaming: false,
                    failed: true,
                  }
                : item,
            )
            persistMessages(next)
            return next
          })
          setConversationId(null)
          sessionStorage.removeItem(CONVERSATION_KEY)
          setRequestError('This conversation expired. Start a new conversation to continue.')
        } else {
          setMessages((current) => {
            const next = current.map((item) =>
              item.id === assistantId
                ? {
                    ...item,
                    text:
                      item.text ||
                      'The stream stopped before a complete answer arrived. Check your cart or orders before retrying.',
                    tools: [],
                    streaming: false,
                    failed: true,
                  }
                : item,
            )
            persistMessages(next)
            return next
          })
          setRequestError(error.message)
        }
      } finally {
        if (abortRef.current === controller) abortRef.current = null
        setBusy(false)
      }
    },
    [enqueueDelta, handleUnauthorized, persistMessages, refreshCart, token],
  )

  const retryMessage = useCallback(
    (message) => {
      const userMessage = messagesRef.current.find(
        (item) => item.id === message.userMessageId,
      )
      if (userMessage) sendMessage(userMessage.text, message.clientRequestId, message)
    },
    [sendMessage],
  )

  const handlePreview = useCallback(() => {
    sendMessage('Please prepare an order preview for my current cart.')
  }, [sendMessage])

  const changeQuantity = useCallback(
    async (item, quantity) => {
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
        setMessages((current) => {
          const next = current.map((msg) => ({ ...msg, confirmable: false }))
          persistMessages(next)
          return next
        })
        setCartLoading(true)
        await refreshCart()
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) {
          handleUnauthorized()
        } else {
          setCartError(error.message)
        }
      } finally {
        setDisabledItemId('')
      }
    },
    [handleUnauthorized, persistMessages, refreshCart, token],
  )

  const handleClearCart = useCallback(async () => {
    setClearingCart(true)
    setCartError('')
    try {
      await clearCartApi(token)
      setMessages((current) => {
        const next = current.map((msg) => ({ ...msg, confirmable: false }))
        persistMessages(next)
        return next
      })
      setCartLoading(true)
      await refreshCart()
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        handleUnauthorized()
      } else {
        setCartError(error.message)
      }
    } finally {
      setClearingCart(false)
    }
  }, [handleUnauthorized, persistMessages, refreshCart, token])

  const dietLabel = formatDietLabel(profile.diet)
  const itemCount = cart.items.reduce((sum, item) => sum + Number(item.quantity || 0), 0)
  const initials = (profile.name || profile.email || 'U')
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase() ?? '')
    .join('')

  return (
    <div className="atelier-bg flex h-screen flex-col overflow-hidden text-[#211b17]">
      {/* Frosted glass top header */}
      <header className="glass-header z-20 flex h-16 shrink-0 items-center justify-between gap-2 px-3.5 sm:px-5 lg:px-6">
        <div className="flex min-w-0 items-center gap-2.5 sm:gap-3">
          <div className="grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-gradient-to-br from-[#e56831] to-[#b93d12] text-white shadow-[0_6px_14px_rgba(191,66,20,0.24)]">
            <Sparkles aria-hidden="true" size={17} strokeWidth={2.2} />
          </div>
          <div className="min-w-0">
            <h1 className="truncate text-[16px] font-bold leading-tight tracking-[-0.02em] text-[#211b17]">
              Twiggy Genie
            </h1>
            <p className="hidden items-center gap-1 text-[11px] text-[#786b61] sm:flex">
              <MapPin aria-hidden="true" size={11} />
              <span className="truncate">{profile.city}</span>
            </p>
          </div>
        </div>

        {/* Saved safety pills (desktop/tablet) */}
        <div className="hidden min-w-0 items-center gap-1.5 md:flex">
          <SafetyPill icon={ShieldCheck}>{dietLabel}</SafetyPill>
          {profile.allergens?.length > 0 && (
            <SafetyPill icon={ShieldCheck}>
              No {profile.allergens.join(', ')}
            </SafetyPill>
          )}
          {!cartLoading && Number(cart.budget) > 0 && (
            <SafetyPill icon={ShieldCheck}>
              Budget {formatMoney(cart.budget)}
            </SafetyPill>
          )}
        </div>

        {/* Actions */}
        <div className="flex shrink-0 items-center gap-1.5 sm:gap-2">
          {messages.length > 0 && (
            <button
              aria-label="Start new chat"
              className="inline-flex h-9 items-center gap-1.5 rounded-full border border-[#e3d9cf] bg-white/80 px-3 text-xs font-semibold text-[#473c34] transition-colors hover:bg-white hover:text-[#211b17]"
              onClick={resetConversation}
              title="New chat"
              type="button"
            >
              <SquarePen aria-hidden="true" size={14} />
              <span className="hidden sm:inline">New chat</span>
            </button>
          )}

          {/* Mobile / tablet cart drawer trigger */}
          <button
            aria-label="Open cart"
            className="relative inline-flex h-9 items-center gap-1.5 rounded-full border border-[#e3d9cf] bg-white/85 px-3 text-xs font-semibold text-[#332a24] transition-colors hover:bg-white lg:hidden"
            onClick={() => setCartDrawerOpen(true)}
            type="button"
          >
            <ShoppingBag aria-hidden="true" className="text-[#c04314]" size={15} />
            <span className="hidden sm:inline">Cart</span>
            {itemCount > 0 && (
              <span className="grid h-5 min-w-5 place-items-center rounded-full bg-[#d9521e] px-1 font-mono text-[10.5px] font-bold text-white">
                {itemCount}
              </span>
            )}
          </button>

          <button
            aria-label="Open account preferences"
            className="grid h-9 w-9 place-items-center rounded-full border border-[#e2d6ca] bg-gradient-to-br from-[#fff5ee] to-[#f7dfd0] text-xs font-bold text-[#9d350f] shadow-[0_2px_6px_rgba(48,32,18,0.06)] transition-transform hover:scale-[1.03]"
            onClick={() => setAccountOpen(true)}
            title={profile.name}
            type="button"
          >
            {initials}
          </button>
        </div>
      </header>

      {/* Main split workspace */}
      <main className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[minmax(0,1fr)_380px] xl:grid-cols-[minmax(0,1fr)_410px]">
        {/* Conversation column */}
        <section
          aria-label="Conversation"
          className="relative flex min-h-0 flex-col"
        >
          <div
            aria-live="polite"
            className="atelier-scroll min-h-0 flex-1 overflow-y-auto px-3.5 pb-6 pt-5 sm:px-6 lg:px-8"
            onScroll={handleScroll}
            ref={messageListRef}
          >
            {messages.length === 0 ? (
              <EmptyConcierge
                budget={cart.budget}
                onStarter={sendMessage}
                profile={profile}
              />
            ) : (
              <div className="mx-auto flex w-full max-w-[820px] flex-col gap-5 pb-4">
                {messages.map((message, index) => (
                  <ChatMessage
                    busy={busy}
                    key={message.id ?? `${message.role}-${index}`}
                    message={message}
                    onReply={sendMessage}
                    onRetry={retryMessage}
                    onUnauthorized={handleUnauthorized}
                    token={token}
                  />
                ))}
              </div>
            )}
          </div>

          {/* Floating scroll-to-latest pill */}
          {showJumpButton && (
            <div className="pointer-events-none absolute bottom-[104px] left-1/2 z-10 -translate-x-1/2">
              <button
                aria-label="Jump to latest message"
                className="pointer-events-auto inline-flex items-center gap-1.5 rounded-full border border-[#dfd4c8] bg-white/92 px-3 py-1.5 text-xs font-semibold text-[#3a3029] shadow-[0_8px_22px_rgba(48,32,18,0.12)] backdrop-blur-md transition-all hover:bg-white"
                onClick={() => scrollToBottom('smooth')}
                type="button"
              >
                <ArrowDown aria-hidden="true" size={13} />
                Latest
              </button>
            </div>
          )}

          {/* Composer footer */}
          <div className="shrink-0 bg-gradient-to-t from-[#f8f3ed] via-[#f8f3ed]/92 to-transparent px-3.5 pb-4 pt-2 sm:px-6 sm:pb-5 lg:px-8">
            <div className="mx-auto w-full max-w-[820px]">
              {requestError && (
                <div
                  className="mb-2.5 flex items-center justify-between gap-3 rounded-2xl border border-[#f2cec6] bg-[#fff3f0]/95 px-3.5 py-2 text-xs leading-5 text-[#9c321c] shadow-sm backdrop-blur-sm"
                  role="alert"
                >
                  <span>{requestError}</span>
                  {requestError.toLowerCase().includes('new conversation') && (
                    <button
                      className="shrink-0 font-semibold underline"
                      onClick={resetConversation}
                      type="button"
                    >
                      New chat
                    </button>
                  )}
                </div>
              )}

              <ChatComposer busy={busy} onSend={sendMessage} onStop={stopStreaming} />

              <p className="mt-2 text-center text-[11px] text-[#8e8075]">
                Genie verifies diet, allergens, and prices with Twiggy’s live tools. Press{' '}
                <kbd className="rounded border border-[#ded4ca] bg-white/75 px-1 font-mono text-[10px] text-[#5e5249]">
                  Enter
                </kbd>{' '}
                to send ·{' '}
                <kbd className="rounded border border-[#ded4ca] bg-white/75 px-1 font-mono text-[10px] text-[#5e5249]">
                  Shift+Enter
                </kbd>{' '}
                for new line.
              </p>
            </div>
          </div>
        </section>

        {/* Desktop glass cart rail */}
        <CartPanel
          busy={busy}
          cart={cart}
          cartLoading={cartLoading}
          clearing={clearingCart}
          disabledItemId={disabledItemId}
          error={cartError}
          onClearCart={handleClearCart}
          onPreview={handlePreview}
          onQuantityChange={changeQuantity}
        />
      </main>

      {/* Mobile floating cart bar (when cart has items and drawer closed) */}
      {itemCount > 0 && !cartDrawerOpen && (
        <div className="fixed bottom-[106px] right-4 z-30 lg:hidden">
          <button
            className="saffron-btn inline-flex items-center gap-2.5 rounded-full px-4 py-2.5 text-xs font-semibold text-white"
            onClick={() => setCartDrawerOpen(true)}
            type="button"
          >
            <ShoppingBag aria-hidden="true" size={14} />
            <span>{itemCount} in cart</span>
            <span className="h-3.5 w-px bg-white/30" />
            <span className="font-mono tabular-nums">{formatMoney(cart.subtotal)}</span>
          </button>
        </div>
      )}

      {/* Mobile / tablet slide-over cart drawer */}
      {cartDrawerOpen && (
        <CartPanel
          busy={busy}
          cart={cart}
          cartLoading={cartLoading}
          clearing={clearingCart}
          disabledItemId={disabledItemId}
          error={cartError}
          isDrawer
          onClearCart={handleClearCart}
          onCloseDrawer={() => setCartDrawerOpen(false)}
          onPreview={handlePreview}
          onQuantityChange={changeQuantity}
        />
      )}

      {/* Account preferences modal */}
      <AccountModal
        budget={cart.budget}
        onClose={() => setAccountOpen(false)}
        onSignOut={onSignOut}
        open={accountOpen}
        profile={profile}
      />
    </div>
  )
}

export default ChatScreen
