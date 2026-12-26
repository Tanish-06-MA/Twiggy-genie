import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  ArrowDown,
  Flame,
  History,
  MapPin,
  Mic,
  MicOff,
  Search,
  SendHorizontal,
  ShieldCheck,
  ShoppingBag,
  Square,
  SquarePen,
  Users,
  UtensilsCrossed,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react'
import {
  ApiError,
  apiRequest,
  clearCart as clearCartApi,
  createConversation as createConversationApi,
  deleteConversation as deleteConversationApi,
  getConversation as getConversationApi,
  listConversations as listConversationsApi,
  renameConversation as renameConversationApi,
  streamAgentChat,
} from '../lib/api.js'
import {
  createViewGuard,
  mapServerMessages,
  removeConversation,
  sortConversations,
  upsertConversation,
  userConversationKey,
} from '../lib/conversations.js'
import {
  CHAT_MESSAGES_KEY,
  CONVERSATION_KEY,
  firstName,
  formatDietLabel,
  formatMoney,
  greetingForHour,
} from '../lib/session.js'
import { SPEECH_LANGUAGES, appendTranscript } from '../lib/speech.js'
import { useVoiceInput } from '../lib/useVoiceInput.js'
import { useVoiceOutput } from '../lib/useVoiceOutput.js'
import { extractInviteCodeFromUrl } from '../lib/groupOrders.js'
import AccountModal from './AccountModal.jsx'
import BrandMark from './BrandMark.jsx'
import CartPanel from './CartPanel.jsx'
import ChatMessage, { PREVIEW_CONFIRMATION_TEXT } from './ChatMessage.jsx'
import ConversationSidebar from './ConversationSidebar.jsx'
import GroupOrderPanel from './GroupOrderPanel.jsx'
import ThemeToggle from './ThemeToggle.jsx'

function normalizeToolsList(rawTools) {
  if (!Array.isArray(rawTools)) return []
  return rawTools.map((item) =>
    typeof item === 'string' ? { name: item, status: 'done' } : item,
  )
}

function SafetyPill({ icon: Icon, children }) {
  return (
    <span className="tone-success inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11.5px] font-medium">
      <Icon aria-hidden="true" size={12.5} strokeWidth={2.2} />
      <span className="truncate">{children}</span>
    </span>
  )
}

const ChatComposer = memo(function ChatComposer({
  busy,
  onSend,
  onStop,
  onBeforeVoiceStart,
  onVoiceLangChange,
  abortVoiceRef,
  ttsSupported,
  autoSpeak,
  onToggleAutoSpeak,
}) {
  const [draft, setDraft] = useState('')
  const textareaRef = useRef(null)
  const draftRef = useRef(draft)
  const busyRef = useRef(busy)

  useEffect(() => {
    draftRef.current = draft
  }, [draft])

  useEffect(() => {
    busyRef.current = busy
  }, [busy])

  const resize = useCallback(() => {
    const el = textareaRef.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 136)}px`
  }, [])

  const handleFinalTranscript = useCallback(
    (transcript) => {
      const combined = appendTranscript(draftRef.current, transcript).trim()
      if (!combined) return
      if (busyRef.current) {
        // Never interrupt an active stream; keep finalized speech in the draft.
        setDraft(combined)
        draftRef.current = combined
        requestAnimationFrame(() => resize())
        return
      }
      setDraft('')
      draftRef.current = ''
      if (textareaRef.current) textareaRef.current.style.height = 'auto'
      onSend(combined)
    },
    [onSend, resize],
  )

  const voice = useVoiceInput({
    onFinalTranscript: handleFinalTranscript,
    onBeforeStart: onBeforeVoiceStart,
  })

  useEffect(() => {
    if (abortVoiceRef) abortVoiceRef.current = voice.abort
    return () => {
      if (abortVoiceRef?.current === voice.abort) abortVoiceRef.current = null
    }
  }, [abortVoiceRef, voice.abort])

  useEffect(() => {
    onVoiceLangChange?.(voice.lang)
  }, [onVoiceLangChange, voice.lang])

  const submit = useCallback(() => {
    const trimmed = draft.trim()
    if (!trimmed || busy) return
    voice.abort()
    setDraft('')
    draftRef.current = ''
    if (textareaRef.current) textareaRef.current.style.height = 'auto'
    onSend(trimmed)
  }, [draft, busy, onSend, voice])

  const activeLangMeta = SPEECH_LANGUAGES.find((item) => item.id === voice.lang) ?? SPEECH_LANGUAGES[0]

  return (
    <div className="space-y-1.5">
      {voice.error && (
        <div
          className="tone-danger flex items-center justify-between gap-2 rounded-2xl px-3 py-1.5 text-[11.5px] leading-snug"
          role="alert"
        >
          <span>{voice.error}</span>
          <button
            aria-label="Dismiss voice error"
            className="shrink-0 rounded-md p-0.5 opacity-80 hover:bg-[var(--surface-hover)] hover:opacity-100"
            onClick={voice.clearError}
            type="button"
          >
            <X aria-hidden="true" size={12.5} />
          </button>
        </div>
      )}

      {voice.listening && (
        <div
          aria-live="polite"
          className="flex items-center gap-2 px-2 text-[11.5px] text-[var(--accent-text)]"
        >
          <span className="inline-block h-2 w-2 animate-pulse rounded-full bg-[var(--accent-cyan)]" />
          <span className="font-medium">
            Listening ({activeLangMeta.shortLabel})…
          </span>
          {voice.interimText && (
            <span className="truncate italic text-[var(--text-secondary)]">“{voice.interimText}”</span>
          )}
        </div>
      )}

      <form
        className={`glass-composer flex items-end gap-1.5 rounded-[24px] p-2 pl-3.5 ${
          voice.listening ? 'border-[var(--accent-cyan)] ring-2 ring-[var(--accent-soft)]' : ''
        }`}
        onSubmit={(event) => {
          event.preventDefault()
          submit()
        }}
      >
        <textarea
          aria-label="Message Twiggy Genie"
          className="atelier-scroll max-h-[136px] min-h-[26px] flex-1 resize-none bg-transparent py-1.5 text-[14px] leading-[1.45] text-[var(--text-primary)] outline-none placeholder:text-[var(--text-muted)]"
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

        {voice.supported && (
          <div
            aria-label="Voice input language"
            className="hidden shrink-0 items-center rounded-full border border-[var(--border-subtle)] bg-[var(--surface-subtle)] p-0.5 text-[10.5px] font-semibold sm:flex"
            role="group"
          >
            {SPEECH_LANGUAGES.map((item) => {
              const selected = voice.lang === item.id
              return (
                <button
                  aria-label={item.label}
                  aria-pressed={selected}
                  className={`rounded-full px-2 py-1 transition-colors ${
                    selected
                      ? 'bg-[var(--surface-card-hover)] text-[var(--accent-text)] shadow-xs'
                      : 'text-[var(--text-muted)] hover:text-[var(--text-primary)]'
                  }`}
                  disabled={busy || voice.listening}
                  key={item.id}
                  onClick={() => voice.setLang(item.id)}
                  title={`${item.label} — ${item.note}`}
                  type="button"
                >
                  {item.shortLabel}
                </button>
              )
            })}
          </div>
        )}

        <button
          aria-label={
            !voice.supported
              ? 'Voice input not supported in this browser'
              : voice.listening
                ? 'Stop listening'
                : `Start voice input (${activeLangMeta.label})`
          }
          aria-pressed={voice.listening}
          className={`grid h-10 w-10 shrink-0 place-items-center rounded-full border transition-colors disabled:opacity-40 ${
            voice.listening
              ? 'saffron-btn border-transparent'
              : 'glass-pill'
          }`}
          disabled={busy || !voice.supported}
          onClick={voice.toggle}
          title={
            !voice.supported
              ? 'Voice input is not supported in this browser (use Chrome or Edge).'
              : voice.listening
                ? 'Stop listening'
                : `Speak in ${activeLangMeta.label} (${activeLangMeta.note})`
          }
          type="button"
        >
          {voice.supported ? (
            <Mic aria-hidden="true" size={16} strokeWidth={2.1} />
          ) : (
            <MicOff aria-hidden="true" size={15} strokeWidth={2.1} />
          )}
        </button>

        {busy ? (
          <button
            aria-label="Stop generating"
            className="tone-danger grid h-10 w-10 shrink-0 place-items-center rounded-full transition-all hover:brightness-110"
            onClick={onStop}
            type="button"
          >
            <Square aria-hidden="true" className="fill-current" size={13} />
          </button>
        ) : (
          <button
            aria-label="Send message"
            className="saffron-btn grid h-10 w-10 shrink-0 place-items-center rounded-full disabled:opacity-40 disabled:shadow-none"
            disabled={!draft.trim()}
            type="submit"
          >
            <SendHorizontal aria-hidden="true" size={17} strokeWidth={2.2} />
          </button>
        )}
      </form>

      <div className="flex flex-wrap items-center justify-between gap-2 px-1.5 text-[11px] text-[var(--text-muted)]">
        <div className="flex items-center gap-2">
          {voice.supported && (
            <button
              aria-label={`Switch voice language (current: ${activeLangMeta.label})`}
              className="glass-pill rounded-full px-2 py-0.5 text-[10.5px] font-semibold sm:hidden"
              disabled={busy || voice.listening}
              onClick={() =>
                voice.setLang(voice.lang === 'en-IN' ? 'hi-IN' : 'en-IN')
              }
              type="button"
            >
              Mic: {activeLangMeta.shortLabel}
            </button>
          )}
          <span className="hidden sm:inline">
            Genie verifies diet, allergens, and prices with live tools.{' '}
            <kbd className="rounded border border-[var(--border-subtle)] bg-[var(--surface-subtle)] px-1 font-mono text-[10px] text-[var(--text-secondary)]">
              Enter
            </kbd>{' '}
            send ·{' '}
            <kbd className="rounded border border-[var(--border-subtle)] bg-[var(--surface-subtle)] px-1 font-mono text-[10px] text-[var(--text-secondary)]">
              Shift+Enter
            </kbd>{' '}
            new line.
          </span>
        </div>

        {ttsSupported && (
          <button
            aria-label={autoSpeak ? 'Disable auto-speak replies' : 'Enable auto-speak replies'}
            aria-pressed={autoSpeak}
            className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-[10.5px] font-semibold transition-colors ${
              autoSpeak
                ? 'tone-accent'
                : 'glass-pill'
            }`}
            onClick={() => onToggleAutoSpeak?.(!autoSpeak)}
            title="Auto-speak new completed replies (review before ordering)"
            type="button"
          >
            {autoSpeak ? (
              <Volume2 aria-hidden="true" size={11.5} />
            ) : (
              <VolumeX aria-hidden="true" size={11.5} />
            )}
            <span>Auto-speak {autoSpeak ? 'on' : 'off'}</span>
          </button>
        )}
      </div>
    </div>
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
    <div className="animate-fade-up mx-auto flex min-h-full max-w-[680px] flex-col items-center justify-center px-2 py-8 text-center sm:py-12">
      <div className="glass-surface mb-5 rounded-[24px] p-2 shadow-[0_14px_36px_var(--accent-glow)]">
        <BrandMark sizeClass="h-14 w-14 rounded-[18px]" variant="icon" />
      </div>

      <p className="text-xs font-semibold uppercase tracking-[0.12em] text-[var(--accent-text)]">
        {greeting}
        {name ? `, ${name}` : ''}
      </p>
      <h2 className="mt-1.5 text-[32px] font-extrabold leading-[1.1] tracking-[-0.03em] text-[var(--text-primary)] sm:text-[42px]">
        What are you craving today?
      </h2>
      <p className="mt-2.5 max-w-[460px] text-[14.5px] leading-6 text-[var(--text-secondary)]">
        Ask by chat or voice in English, Hindi, or Hinglish. I’ll enforce your saved preferences and sync your cart live.
      </p>

      <div className="mt-7 grid w-full gap-2.5 text-left sm:grid-cols-2">
        {starters.map(({ icon: Icon, title, prompt }) => (
          <button
            className="glass-card-interactive group flex items-start gap-3 rounded-2xl p-3.5 text-left"
            key={title}
            onClick={() => onStarter(prompt)}
            type="button"
          >
            <span className="tone-accent grid h-9 w-9 shrink-0 place-items-center rounded-xl transition-transform group-hover:scale-105">
              <Icon aria-hidden="true" size={16} strokeWidth={2.1} />
            </span>
            <span className="min-w-0">
              <span className="block text-[13px] font-bold text-[var(--text-primary)]">{title}</span>
              <span className="mt-0.5 line-clamp-1 block text-[11.5px] text-[var(--text-muted)]">
                {prompt}
              </span>
            </span>
          </button>
        ))}
      </div>
    </div>
  )
}

function ChatScreen({ profile, token, onProfileUpdated, onSignOut }) {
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

  const storageKey = useMemo(() => userConversationKey(profile?.id), [profile?.id])
  const [conversations, setConversations] = useState([])
  const [conversationsLoading, setConversationsLoading] = useState(true)
  const [conversationsError, setConversationsError] = useState('')
  const [creatingConversation, setCreatingConversation] = useState(false)
  const [historyDrawerOpen, setHistoryDrawerOpen] = useState(false)

  const [messages, setMessages] = useState([])
  const [messagesLoading, setMessagesLoading] = useState(false)
  const [conversationId, setConversationId] = useState(null)
  const [busy, setBusy] = useState(false)
  const [accountOpen, setAccountOpen] = useState(false)
  const [groupInviteCode] = useState(() => extractInviteCodeFromUrl())
  const [groupOpen, setGroupOpen] = useState(() => Boolean(extractInviteCodeFromUrl()))
  const [requestError, setRequestError] = useState('')
  const [showJumpButton, setShowJumpButton] = useState(false)
  const [voiceLang, setVoiceLang] = useState('en-IN')

  const voiceOutput = useVoiceOutput({ preferredLang: voiceLang })
  const stopSpeakingRef = useRef(voiceOutput.stop)
  const speakRef = useRef(voiceOutput.speak)
  const autoSpeakRef = useRef(voiceOutput.autoSpeak)
  const abortVoiceRef = useRef(null)

  useEffect(() => {
    stopSpeakingRef.current = voiceOutput.stop
    speakRef.current = voiceOutput.speak
    autoSpeakRef.current = voiceOutput.autoSpeak
  }, [voiceOutput.autoSpeak, voiceOutput.speak, voiceOutput.stop])

  const messageListRef = useRef(null)
  const messagesRef = useRef(messages)
  const conversationIdRef = useRef(conversationId)
  const busyRef = useRef(busy)
  const abortRef = useRef(null)
  const detailAbortRef = useRef(null)
  const mountedRef = useRef(true)
  const viewGuardRef = useRef(createViewGuard())
  const stickToBottomRef = useRef(true)
  const deltaBufferRef = useRef({ assistantId: null, text: '', viewToken: 0 })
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

  const saveActiveConversationId = useCallback(
    (nextId) => {
      if (nextId) {
        sessionStorage.setItem(storageKey, nextId)
        sessionStorage.setItem(CONVERSATION_KEY, nextId)
      } else {
        sessionStorage.removeItem(storageKey)
        sessionStorage.removeItem(CONVERSATION_KEY)
      }
      sessionStorage.removeItem(CHAT_MESSAGES_KEY)
    },
    [storageKey],
  )

  const cancelPendingActivity = useCallback(() => {
    abortVoiceRef.current?.()
    stopSpeakingRef.current?.()
    abortRef.current?.abort()
    abortRef.current = null
    detailAbortRef.current?.abort()
    detailAbortRef.current = null
    if (rafRef.current !== null) {
      cancelAnimationFrame(rafRef.current)
      rafRef.current = null
    }
    deltaBufferRef.current = { assistantId: null, text: '', viewToken: viewGuardRef.current.current() }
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
    if (!viewGuardRef.current.isCurrent(buffered.viewToken)) {
      buffered.text = ''
      return
    }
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
    (assistantId, chunk, viewToken) => {
      if (!viewGuardRef.current.isCurrent(viewToken)) return
      if (
        deltaBufferRef.current.assistantId !== assistantId ||
        deltaBufferRef.current.viewToken !== viewToken
      ) {
        deltaBufferRef.current.assistantId = assistantId
        deltaBufferRef.current.viewToken = viewToken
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

  // Clean up SSE streams, detail fetches, and RAF on unmount.
  useEffect(() => {
    const viewGuard = viewGuardRef.current
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      viewGuard.next()
      abortRef.current?.abort()
      detailAbortRef.current?.abort()
      if (rafRef.current !== null) cancelAnimationFrame(rafRef.current)
    }
  }, [])

  const handleUnauthorized = useCallback(() => {
    onSignOut('Your session expired. Please log in again.')
  }, [onSignOut])

  const refreshConversations = useCallback(
    async ({ showLoading = false } = {}) => {
      if (showLoading) setConversationsLoading(true)
      try {
        const data = await listConversationsApi(token)
        if (!mountedRef.current) return null
        const items = sortConversations(data?.conversations ?? [])
        setConversations(items)
        setConversationsError('')
        return items
      } catch (error) {
        if (!mountedRef.current) return null
        if (error instanceof ApiError && error.status === 401) {
          handleUnauthorized()
        } else {
          setConversationsError(error.message || 'Could not load chat history.')
        }
        return null
      } finally {
        if (mountedRef.current) setConversationsLoading(false)
      }
    },
    [handleUnauthorized, token],
  )

  const openConversation = useCallback(
    async (targetId, { skipGuardAdvance = false } = {}) => {
      if (!targetId) return
      const viewToken = skipGuardAdvance
        ? viewGuardRef.current.current()
        : viewGuardRef.current.next()
      cancelPendingActivity()
      const controller = new AbortController()
      detailAbortRef.current = controller

      setBusy(false)
      setRequestError('')
      setShowJumpButton(false)
      setConversationId(targetId)
      saveActiveConversationId(targetId)
      setMessages([])
      setMessagesLoading(true)

      try {
        const detail = await getConversationApi(targetId, token, controller.signal)
        if (!mountedRef.current || !viewGuardRef.current.isCurrent(viewToken)) return
        setMessages(mapServerMessages(detail?.messages))
        if (detail?.id) {
          const summary = {
            id: detail.id,
            title: detail.title,
            custom_title: detail.custom_title ?? null,
            created_at: detail.created_at,
            updated_at: detail.updated_at,
            last_activity_at: detail.last_activity_at ?? detail.updated_at,
            message_count: detail.message_count ?? 0,
            has_pending_confirmation: Boolean(detail.has_pending_confirmation),
            has_summary: Boolean(detail.has_summary),
          }
          setConversations((current) => upsertConversation(current, summary))
        }
        stickToBottomRef.current = true
      } catch (error) {
        if (error?.name === 'AbortError') return
        if (!mountedRef.current || !viewGuardRef.current.isCurrent(viewToken)) return
        if (error instanceof ApiError && error.status === 401) {
          handleUnauthorized()
        } else if (error instanceof ApiError && error.status === 404) {
          setConversations((current) => removeConversation(current, targetId))
          setConversationId(null)
          saveActiveConversationId(null)
          setMessages([])
          setRequestError('That conversation is no longer available.')
        } else {
          setRequestError(error.message || 'Could not open that conversation.')
        }
      } finally {
        if (detailAbortRef.current === controller) detailAbortRef.current = null
        if (mountedRef.current && viewGuardRef.current.isCurrent(viewToken)) {
          setMessagesLoading(false)
        }
      }
    },
    [cancelPendingActivity, handleUnauthorized, saveActiveConversationId, token],
  )

  // Initial load: fetch authenticated user's conversations and restore their
  // saved active chat strictly from the backend.
  useEffect(() => {
    let active = true
    const storedId = sessionStorage.getItem(storageKey)
    listConversationsApi(token)
      .then((data) => {
        if (!active) return
        const items = sortConversations(data?.conversations ?? [])
        setConversations(items)
        setConversationsError('')
        setConversationsLoading(false)
        const restored = storedId && items.find((item) => item.id === storedId)
        if (restored) {
          openConversation(restored.id)
        } else if (storedId) {
          saveActiveConversationId(null)
        }
      })
      .catch((error) => {
        if (!active) return
        if (error instanceof ApiError && error.status === 401) {
          handleUnauthorized()
        } else {
          setConversationsError(error.message || 'Could not load chat history.')
        }
        setConversationsLoading(false)
      })
    return () => {
      active = false
    }
  }, [handleUnauthorized, openConversation, saveActiveConversationId, storageKey, token])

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
    abortVoiceRef.current?.()
    stopSpeakingRef.current?.()
    abortRef.current?.abort()
    abortRef.current = null
    if (rafRef.current !== null) {
      cancelAnimationFrame(rafRef.current)
      flushBufferedDeltas()
    }
    setMessages((current) =>
      current.map((item) =>
        item.streaming
          ? {
              ...item,
              streaming: false,
              text: item.text || 'Response stopped before completion.',
              tools: [],
            }
          : item,
      ),
    )
    setBusy(false)
    refreshConversations()
  }, [flushBufferedDeltas, refreshConversations])

  const startNewChat = useCallback(async () => {
    const viewToken = viewGuardRef.current.next()
    cancelPendingActivity()
    setConversationId(null)
    saveActiveConversationId(null)
    setMessages([])
    setMessagesLoading(false)
    setRequestError('')
    setBusy(false)
    setShowJumpButton(false)

    setCreatingConversation(true)
    try {
      const created = await createConversationApi(token)
      if (!mountedRef.current) return
      setConversations((current) => upsertConversation(current, created))
      if (
        viewGuardRef.current.isCurrent(viewToken) &&
        created?.id &&
        !conversationIdRef.current &&
        !busyRef.current
      ) {
        setConversationId(created.id)
        saveActiveConversationId(created.id)
      }
    } catch (error) {
      if (!mountedRef.current) return
      if (error instanceof ApiError && error.status === 401) {
        handleUnauthorized()
      } else if (viewGuardRef.current.isCurrent(viewToken)) {
        // Sending a message will still lazily create a conversation on the server.
        setRequestError(error.message || 'Could not create a new chat yet.')
      }
    } finally {
      if (mountedRef.current) setCreatingConversation(false)
    }
  }, [cancelPendingActivity, handleUnauthorized, saveActiveConversationId, token])

  const handleSelectConversation = useCallback(
    (targetId) => {
      if (!targetId) return
      if (targetId === conversationIdRef.current && !messagesLoading) return
      openConversation(targetId)
    },
    [messagesLoading, openConversation],
  )

  const handleRenameConversation = useCallback(
    async (targetId, nextTitle) => {
      try {
        const updated = await renameConversationApi(targetId, nextTitle, token)
        if (!mountedRef.current) return
        setConversations((current) => upsertConversation(current, updated))
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) {
          handleUnauthorized()
        }
        throw error
      }
    },
    [handleUnauthorized, token],
  )

  const handleDeleteConversation = useCallback(
    async (targetId) => {
      try {
        await deleteConversationApi(targetId, token)
        if (!mountedRef.current) return
        setConversations((current) => removeConversation(current, targetId))
        if (conversationIdRef.current === targetId) {
          viewGuardRef.current.next()
          cancelPendingActivity()
          setConversationId(null)
          saveActiveConversationId(null)
          setMessages([])
          setMessagesLoading(false)
          setBusy(false)
          setRequestError('')
          setShowJumpButton(false)
        }
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) {
          handleUnauthorized()
        }
        throw error
      }
    },
    [cancelPendingActivity, handleUnauthorized, saveActiveConversationId, token],
  )

  const sendMessage = useCallback(
    async (rawMessage, clientRequestId = crypto.randomUUID(), retryMessage = null) => {
      const message = rawMessage.trim()
      if (!message || busyRef.current || messagesLoading) return

      const capturedViewToken = viewGuardRef.current.current()
      abortVoiceRef.current?.()
      stopSpeakingRef.current?.()
      setBusy(true)
      setRequestError('')
      stickToBottomRef.current = true

      const controller = new AbortController()
      abortRef.current = controller

      const userId = retryMessage?.userMessageId ?? crypto.randomUUID()
      const assistantId = retryMessage?.id ?? crypto.randomUUID()
      const activeConversationId = conversationIdRef.current

      setMessages((current) =>
        retryMessage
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
            ],
      )

      const isActive = () =>
        mountedRef.current && viewGuardRef.current.isCurrent(capturedViewToken)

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
            if (!isActive()) return
            if (event.type === 'started') {
              if (event.conversation_id) {
                setConversationId(event.conversation_id)
                saveActiveConversationId(event.conversation_id)
              }
            } else if (event.type === 'delta') {
              if (event.text) enqueueDelta(assistantId, event.text, capturedViewToken)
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
              deltaBufferRef.current = { assistantId: null, text: '', viewToken: capturedViewToken }
              if (event.conversation_id) {
                setConversationId(event.conversation_id)
                saveActiveConversationId(event.conversation_id)
              }
              setMessages((current) =>
                current.map((item) =>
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
                ),
              )
              if (autoSpeakRef.current && event.response) {
                speakRef.current?.(assistantId, event.response)
              }
            } else if (event.type === 'error') {
              if (rafRef.current !== null) {
                cancelAnimationFrame(rafRef.current)
                rafRef.current = null
              }
              deltaBufferRef.current = { assistantId: null, text: '', viewToken: capturedViewToken }
              setMessages((current) =>
                current.map((item) =>
                  item.id === assistantId
                    ? {
                        ...item,
                        text: item.text || event.message,
                        tools: [],
                        streaming: false,
                        failed: true,
                      }
                    : item,
                ),
              )
              throw new ApiError(event.message, event.status)
            }
          },
        })
        await refreshConversations()
        if (isActive()) {
          setCartLoading(true)
          await refreshCart()
        }
      } catch (error) {
        if (error?.name === 'AbortError') return
        if (!isActive()) {
          refreshConversations()
          return
        }

        if (rafRef.current !== null) {
          cancelAnimationFrame(rafRef.current)
          rafRef.current = null
        }
        deltaBufferRef.current = { assistantId: null, text: '', viewToken: capturedViewToken }

        if (error instanceof ApiError && error.status === 401) {
          setMessages((current) =>
            current.map((item) =>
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
            ),
          )
          handleUnauthorized()
        } else if (error instanceof ApiError && error.status === 404 && activeConversationId) {
          setConversations((current) => removeConversation(current, activeConversationId))
          setMessages((current) =>
            current.map((item) =>
              item.id === assistantId
                ? {
                    ...item,
                    text: 'This conversation could not be restored. Start a new conversation to keep ordering.',
                    tools: [],
                    streaming: false,
                    failed: true,
                  }
                : item,
            ),
          )
          setConversationId(null)
          saveActiveConversationId(null)
          setRequestError('This conversation expired. Start a new conversation to continue.')
        } else {
          setMessages((current) =>
            current.map((item) =>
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
            ),
          )
          setRequestError(error.message)
          refreshConversations()
        }
      } finally {
        if (abortRef.current === controller) abortRef.current = null
        if (isActive()) setBusy(false)
      }
    },
    [
      enqueueDelta,
      handleUnauthorized,
      messagesLoading,
      refreshCart,
      refreshConversations,
      saveActiveConversationId,
      token,
    ],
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
        setMessages((current) =>
          current.map((msg) => ({ ...msg, confirmable: false })),
        )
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
    [handleUnauthorized, refreshCart, token],
  )

  const handleClearCart = useCallback(async () => {
    setClearingCart(true)
    setCartError('')
    try {
      await clearCartApi(token)
      setMessages((current) =>
        current.map((msg) => ({ ...msg, confirmable: false })),
      )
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
  }, [handleUnauthorized, refreshCart, token])

  const dietLabel = formatDietLabel(profile.diet)
  const itemCount = cart.items.reduce((sum, item) => sum + Number(item.quantity || 0), 0)
  const initials = (profile.name || profile.email || 'U')
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase() ?? '')
    .join('')

  return (
    <div className="atelier-bg flex h-screen flex-col overflow-hidden text-[var(--text-primary)]">
      {/* Frosted blue glass top header */}
      <header className="glass-header z-20 flex h-16 shrink-0 items-center justify-between gap-2 px-3.5 sm:px-5 lg:px-6">
        <div className="flex min-w-0 items-center gap-2.5 sm:gap-3">
          <div className="hidden sm:block">
            <BrandMark sizeClass="h-8" variant="logo" />
          </div>
          <div className="sm:hidden">
            <BrandMark sizeClass="h-9 w-9" variant="icon" />
          </div>
          <p className="hidden items-center gap-1 rounded-full border border-[var(--border-subtle)] bg-[var(--surface-subtle)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--text-secondary)] xl:flex">
            <MapPin aria-hidden="true" className="text-[var(--accent-text)]" size={11} />
            <span className="truncate">{profile.city}</span>
          </p>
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
          <button
            aria-label="Open chat history"
            className="glass-pill inline-flex h-9 items-center gap-1.5 rounded-full px-2.5 text-xs font-semibold lg:hidden"
            onClick={() => setHistoryDrawerOpen(true)}
            type="button"
          >
            <History aria-hidden="true" className="text-[var(--accent-text)]" size={15} />
            <span className="hidden sm:inline">Chats</span>
          </button>

          {messages.length > 0 && (
            <button
              aria-label="Start new chat"
              className="glass-pill inline-flex h-9 items-center gap-1.5 rounded-full px-3 text-xs font-semibold lg:hidden"
              disabled={creatingConversation}
              onClick={startNewChat}
              title="New chat"
              type="button"
            >
              <SquarePen aria-hidden="true" size={14} />
              <span className="hidden sm:inline">New chat</span>
            </button>
          )}

          {/* Group ordering drawer trigger */}
          <button
            aria-label="Open group ordering"
            className="glass-pill inline-flex h-9 items-center gap-1.5 rounded-full px-2.5 text-xs font-semibold sm:px-3"
            onClick={() => setGroupOpen(true)}
            title="Group ordering"
            type="button"
          >
            <Users aria-hidden="true" className="text-[var(--accent-text)]" size={15} />
            <span className="hidden sm:inline">Group</span>
          </button>

          <ThemeToggle />

          {/* Mobile / tablet cart drawer trigger */}
          <button
            aria-label="Open cart"
            className="glass-pill relative inline-flex h-9 items-center gap-1.5 rounded-full px-3 text-xs font-semibold lg:hidden"
            onClick={() => setCartDrawerOpen(true)}
            type="button"
          >
            <ShoppingBag aria-hidden="true" className="text-[var(--accent-text)]" size={15} />
            <span className="hidden sm:inline">Cart</span>
            {itemCount > 0 && (
              <span className="saffron-btn grid h-5 min-w-5 place-items-center rounded-full px-1 font-mono text-[10.5px] font-bold">
                {itemCount}
              </span>
            )}
          </button>

          <button
            aria-label="Open account preferences"
            className="saffron-btn grid h-9 w-9 place-items-center rounded-full text-xs font-bold transition-transform hover:scale-[1.04]"
            onClick={() => setAccountOpen(true)}
            title={profile.name}
            type="button"
          >
            {initials}
          </button>
        </div>
      </header>

      {/* Main workspace: chat history rail + conversation + cart rail */}
      <main className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[260px_minmax(0,1fr)_360px] xl:grid-cols-[276px_minmax(0,1fr)_390px]">
        <ConversationSidebar
          activeConversationId={conversationId}
          busy={busy}
          conversations={conversations}
          creating={creatingConversation}
          error={conversationsError}
          loading={conversationsLoading}
          onDeleteConversation={handleDeleteConversation}
          onNewChat={startNewChat}
          onRenameConversation={handleRenameConversation}
          onRetry={() => refreshConversations({ showLoading: true })}
          onSelectConversation={handleSelectConversation}
        />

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
            {messagesLoading ? (
              <div
                aria-label="Loading conversation"
                className="mx-auto flex w-full max-w-[820px] flex-col gap-4 py-8"
              >
                <div className="skeleton-block ml-auto h-12 w-2/3 animate-pulse rounded-2xl" />
                <div className="skeleton-block h-24 w-4/5 animate-pulse rounded-2xl" />
                <div className="skeleton-block ml-auto h-10 w-1/2 animate-pulse rounded-2xl" />
              </div>
            ) : messages.length === 0 ? (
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
                    isSpeaking={voiceOutput.speakingMessageId === message.id}
                    key={message.id ?? `${message.role}-${index}`}
                    message={message}
                    onReply={sendMessage}
                    onRetry={retryMessage}
                    onSpeak={voiceOutput.speak}
                    onStopSpeaking={voiceOutput.stop}
                    onUnauthorized={handleUnauthorized}
                    token={token}
                    ttsSupported={voiceOutput.supported}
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
                className="glass-surface pointer-events-auto inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-semibold text-[var(--text-primary)] transition-all hover:brightness-105"
                onClick={() => scrollToBottom('smooth')}
                type="button"
              >
                <ArrowDown aria-hidden="true" size={13} />
                Latest
              </button>
            </div>
          )}

          {/* Composer footer */}
          <div className="composer-footer-fade shrink-0 px-3.5 pb-4 pt-2 sm:px-6 sm:pb-5 lg:px-8">
            <div className="mx-auto w-full max-w-[820px]">
              {requestError && (
                <div
                  className="tone-danger mb-2.5 flex items-center justify-between gap-3 rounded-2xl px-3.5 py-2 text-xs leading-5 shadow-sm backdrop-blur-sm"
                  role="alert"
                >
                  <span>{requestError}</span>
                  {requestError.toLowerCase().includes('new conversation') && (
                    <button
                      className="shrink-0 font-semibold underline"
                      onClick={startNewChat}
                      type="button"
                    >
                      New chat
                    </button>
                  )}
                </div>
              )}

              {voiceOutput.notice && (
                <div
                  className="tone-warning mb-2 flex items-center justify-between gap-2 rounded-2xl px-3 py-1.5 text-[11.5px] leading-snug"
                  role="status"
                >
                  <span>{voiceOutput.notice}</span>
                  <button
                    aria-label="Dismiss playback notice"
                    className="shrink-0 rounded-md p-0.5 opacity-80 hover:bg-[var(--surface-hover)] hover:opacity-100"
                    onClick={voiceOutput.clearNotice}
                    type="button"
                  >
                    <X aria-hidden="true" size={12.5} />
                  </button>
                </div>
              )}

              <ChatComposer
                abortVoiceRef={abortVoiceRef}
                autoSpeak={voiceOutput.autoSpeak}
                busy={busy || messagesLoading}
                onBeforeVoiceStart={voiceOutput.stop}
                onSend={sendMessage}
                onStop={stopStreaming}
                onToggleAutoSpeak={voiceOutput.setAutoSpeak}
                onVoiceLangChange={setVoiceLang}
                ttsSupported={voiceOutput.supported}
              />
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

      {/* Mobile / tablet slide-over chat history drawer */}
      {historyDrawerOpen && (
        <ConversationSidebar
          activeConversationId={conversationId}
          busy={busy}
          conversations={conversations}
          creating={creatingConversation}
          error={conversationsError}
          isDrawer
          loading={conversationsLoading}
          onCloseDrawer={() => setHistoryDrawerOpen(false)}
          onDeleteConversation={handleDeleteConversation}
          onNewChat={startNewChat}
          onRenameConversation={handleRenameConversation}
          onRetry={() => refreshConversations({ showLoading: true })}
          onSelectConversation={handleSelectConversation}
        />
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

      {/* Group ordering drawer */}
      <GroupOrderPanel
        initialInviteCode={groupInviteCode}
        onClose={() => setGroupOpen(false)}
        onUnauthorized={handleUnauthorized}
        open={groupOpen}
        profile={profile}
        token={token}
      />

      {/* Account preferences modal */}
      <AccountModal
        budget={profile.budget ?? cart.budget}
        onClose={() => setAccountOpen(false)}
        onProfileUpdated={async (updatedProfile) => {
          if (onProfileUpdated) onProfileUpdated(updatedProfile)
          await refreshCart()
        }}
        onSignOut={onSignOut}
        open={accountOpen}
        profile={profile}
        token={token}
      />
    </div>
  )
}

export default ChatScreen
