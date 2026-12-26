import { memo, useState } from 'react'
import {
  Check,
  CheckCircle2,
  Copy,
  RotateCcw,
  ShieldAlert,
  Volume2,
  VolumeX,
  X,
} from 'lucide-react'
import BrandMark from './BrandMark.jsx'
import MessageMarkdown from './MessageMarkdown.jsx'
import OrderStatusCard from './OrderStatusCard.jsx'
import { LiveToolStrip, TraceSummary } from './ToolExecutionBar.jsx'

export const PREVIEW_CONFIRMATION_TEXT =
  'Reply YES to place this exact order, or NO to discard this preview.'

function ThinkingState() {
  return (
    <span
      aria-label="Twiggy Genie is thinking"
      className="inline-flex items-center gap-2 py-0.5 text-xs font-medium text-[var(--text-secondary)]"
    >
      <span className="inline-flex items-center gap-1">
        <span className="genie-dot h-1.5 w-1.5 rounded-full bg-[var(--accent-cyan)]" />
        <span className="genie-dot h-1.5 w-1.5 rounded-full bg-[var(--accent-start)]" />
        <span className="genie-dot h-1.5 w-1.5 rounded-full bg-[var(--accent-indigo)]" />
      </span>
      <span>Curating your answer…</span>
    </span>
  )
}

function PreviewConfirmationActions({ disabled, onReply }) {
  return (
    <div className="mt-3.5 rounded-2xl border border-[var(--accent-border)] bg-[var(--accent-soft)] p-3.5">
      <div className="mb-2.5 flex items-center gap-2 text-xs font-semibold text-[var(--accent-text)]">
        <ShieldAlert aria-hidden="true" size={14} strokeWidth={2.2} />
        <span>Review the summary above before placing your order</span>
      </div>
      <div className="flex flex-wrap gap-2">
        <button
          className="saffron-btn inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl px-4 py-2.5 text-sm font-semibold disabled:opacity-55"
          disabled={disabled}
          onClick={() => onReply('YES')}
          type="button"
        >
          <CheckCircle2 aria-hidden="true" size={15} strokeWidth={2.2} />
          Confirm order
        </button>
        <button
          className="glass-pill inline-flex items-center justify-center gap-1.5 rounded-xl px-4 py-2.5 text-sm font-semibold disabled:opacity-55"
          disabled={disabled}
          onClick={() => onReply('NO')}
          type="button"
        >
          <X aria-hidden="true" size={15} />
          Discard
        </button>
      </div>
    </div>
  )
}

const ChatMessage = memo(function ChatMessage({
  message,
  token,
  busy,
  onReply,
  onRetry,
  onUnauthorized,
  ttsSupported = false,
  isSpeaking = false,
  onSpeak,
  onStopSpeaking,
}) {
  const [copied, setCopied] = useState(false)
  const isUser = message.role === 'user'
  const isPreview =
    !isUser &&
    !message.streaming &&
    message.confirmable &&
    message.text?.includes(PREVIEW_CONFIRMATION_TEXT)

  async function handleCopyMessage() {
    if (!message.text) return
    try {
      await navigator.clipboard.writeText(message.text)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1600)
    } catch {
      // Clipboard may be unavailable.
    }
  }

  if (isUser) {
    return (
      <div className="animate-fade-up flex justify-end pl-10">
        <article className="user-bubble max-w-[min(520px,88%)] rounded-[22px] rounded-br-[6px] px-4 py-3 text-[14px] leading-relaxed tracking-[-0.005em]">
          <p className="whitespace-pre-wrap break-words">{message.text}</p>
        </article>
      </div>
    )
  }

  return (
    <div className="animate-fade-up group flex items-start gap-2.5 pr-4 sm:gap-3 sm:pr-8">
      <BrandMark
        alt="Genie"
        className="mt-1 rounded-xl border border-[var(--border-glass)] shadow-[0_6px_18px_var(--accent-glow)]"
        sizeClass="h-8 w-8"
        variant="icon"
      />

      <div className="min-w-0 max-w-[min(740px,calc(100%-44px))] flex-1">
        <div className="mb-1 flex items-center gap-1.5 pl-1">
          <span className="text-[11px] font-semibold tracking-[0.01em] text-[var(--text-secondary)]">
            Genie
          </span>
          <span aria-hidden="true" className="h-1 w-1 rounded-full bg-[var(--accent-cyan)] opacity-80" />
          <span className="text-[10.5px] font-medium text-[var(--text-muted)]">
            AI concierge
          </span>
        </div>

        <article
          className={`assistant-bubble rounded-[22px] rounded-tl-[6px] px-4 py-3.5 sm:px-5 sm:py-4 ${
            message.failed ? '!border-[var(--danger-border)]' : ''
          }`}
        >
          {message.streaming && <LiveToolStrip tools={message.tools} />}

          {message.text ? (
            <MessageMarkdown isStreaming={Boolean(message.streaming)} text={message.text} />
          ) : message.streaming ? (
            <ThinkingState />
          ) : null}

          {message.orderResult?.order_id && (
            <OrderStatusCard
              initialOrder={message.orderResult}
              key={message.orderResult.order_id}
              onUnauthorized={onUnauthorized}
              token={token}
            />
          )}

          {isPreview && (
            <PreviewConfirmationActions disabled={busy} onReply={onReply} />
          )}

          {message.failed && (
            <div className="mt-3 flex flex-wrap items-center gap-3 border-t border-[var(--danger-border)] pt-2.5">
              {message.clientRequestId && message.userMessageId && (
                <button
                  className="tone-danger inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition-all hover:brightness-110 disabled:opacity-50"
                  disabled={busy}
                  onClick={() => onRetry(message)}
                  type="button"
                >
                  <RotateCcw aria-hidden="true" size={12.5} />
                  Retry message
                </button>
              )}
            </div>
          )}

          {!message.streaming && <TraceSummary trace={message.trace} />}
        </article>

        {!message.streaming && message.text && (
          <div
            className={`mt-1 flex items-center gap-1.5 pl-1 transition-opacity ${
              isSpeaking
                ? 'opacity-100'
                : 'opacity-0 group-hover:opacity-100 focus-within:opacity-100'
            }`}
          >
            {ttsSupported && !message.failed && (
              <button
                aria-label={isSpeaking ? 'Stop speaking response' : 'Listen to response'}
                className={`inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] font-medium transition-colors ${
                  isSpeaking
                    ? 'tone-accent'
                    : 'text-[var(--text-muted)] hover:bg-[var(--surface-hover)] hover:text-[var(--text-primary)]'
                }`}
                onClick={() => {
                  if (isSpeaking) {
                    onStopSpeaking?.()
                  } else {
                    onSpeak?.(message.id, message.text)
                  }
                }}
                type="button"
              >
                {isSpeaking ? (
                  <>
                    <VolumeX aria-hidden="true" size={11.5} />
                    Stop
                  </>
                ) : (
                  <>
                    <Volume2 aria-hidden="true" size={11.5} />
                    Listen
                  </>
                )}
              </button>
            )}
            <button
              aria-label={copied ? 'Copied response' : 'Copy response'}
              className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] font-medium text-[var(--text-muted)] transition-colors hover:bg-[var(--surface-hover)] hover:text-[var(--text-primary)]"
              onClick={handleCopyMessage}
              type="button"
            >
              {copied ? <Check aria-hidden="true" size={11} /> : <Copy aria-hidden="true" size={11} />}
              {copied ? 'Copied' : 'Copy'}
            </button>
          </div>
        )}
      </div>
    </div>
  )
})

export default ChatMessage
