import { memo, useState } from 'react'
import {
  Check,
  CheckCircle2,
  Copy,
  RotateCcw,
  ShieldAlert,
  Sparkles,
  X,
} from 'lucide-react'
import MessageMarkdown from './MessageMarkdown.jsx'
import OrderStatusCard from './OrderStatusCard.jsx'
import { LiveToolStrip, TraceSummary } from './ToolExecutionBar.jsx'

export const PREVIEW_CONFIRMATION_TEXT =
  'Reply YES to place this exact order, or NO to discard this preview.'

function ThinkingState() {
  return (
    <span
      aria-label="Twiggy Genie is thinking"
      className="inline-flex items-center gap-2 py-0.5 text-xs font-medium text-[#75675c]"
    >
      <span className="inline-flex items-center gap-1">
        <span className="genie-dot h-1.5 w-1.5 rounded-full bg-[#d9521e]" />
        <span className="genie-dot h-1.5 w-1.5 rounded-full bg-[#d9521e]" />
        <span className="genie-dot h-1.5 w-1.5 rounded-full bg-[#d9521e]" />
      </span>
      <span>Curating your answer…</span>
    </span>
  )
}

function PreviewConfirmationActions({ disabled, onReply }) {
  return (
    <div className="mt-3.5 rounded-2xl border border-[#f2d2be] bg-gradient-to-br from-[#fff7f2] to-[#fffcfa] p-3.5">
      <div className="mb-2.5 flex items-center gap-2 text-xs font-medium text-[#8b3816]">
        <ShieldAlert aria-hidden="true" size={14} strokeWidth={2.2} />
        <span>Review the summary above before placing your order</span>
      </div>
      <div className="flex flex-wrap gap-2">
        <button
          className="saffron-btn inline-flex flex-1 items-center justify-center gap-1.5 rounded-xl px-4 py-2.5 text-sm font-semibold text-white disabled:opacity-55"
          disabled={disabled}
          onClick={() => onReply('YES')}
          type="button"
        >
          <CheckCircle2 aria-hidden="true" size={15} strokeWidth={2.2} />
          Confirm order
        </button>
        <button
          className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-[#e3d7cb] bg-white px-4 py-2.5 text-sm font-medium text-[#4a3f37] transition-colors hover:bg-[#faf6f1] disabled:opacity-55"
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
      <div className="animate-fade-up flex justify-end">
        <article className="max-w-[min(560px,86%)] rounded-[20px] rounded-br-md bg-gradient-to-br from-[#e2612b] to-[#c44517] px-4 py-3 text-[14px] leading-relaxed text-white shadow-[0_8px_20px_rgba(191,66,20,0.2)]">
          <p className="whitespace-pre-wrap break-words">{message.text}</p>
        </article>
      </div>
    )
  }

  return (
    <div className="animate-fade-up group flex items-start gap-2.5 sm:gap-3">
      <div
        aria-hidden="true"
        className="mt-0.5 grid h-8 w-8 shrink-0 place-items-center rounded-xl border border-white/90 bg-gradient-to-br from-[#fff2e9] to-[#f9d8c3] text-[#c04314] shadow-[0_3px_10px_rgba(191,66,20,0.12)]"
      >
        <Sparkles size={15} strokeWidth={2.2} />
      </div>

      <div className="min-w-0 max-w-[min(760px,calc(100%-44px))] flex-1">
        <article
          className={`glass-card rounded-[22px] rounded-tl-md px-4 py-3.5 sm:px-5 sm:py-4 ${
            message.failed ? 'border-[#efc9c0] bg-[#fffaf8]/95' : ''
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
              onUnauthorized={onUnauthorized}
              token={token}
            />
          )}

          {isPreview && (
            <PreviewConfirmationActions disabled={busy} onReply={onReply} />
          )}

          {message.failed && (
            <div className="mt-3 flex flex-wrap items-center gap-3 border-t border-[#f0dcd7] pt-2.5">
              {message.clientRequestId && message.userMessageId && (
                <button
                  className="inline-flex items-center gap-1.5 rounded-lg border border-[#ecc4bb] bg-[#fff2ee] px-3 py-1.5 text-xs font-semibold text-[#9e2f19] transition-colors hover:bg-[#fce4dd] disabled:opacity-50"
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
          <div className="mt-1 flex items-center gap-2 pl-1 opacity-0 transition-opacity group-hover:opacity-100 focus-within:opacity-100">
            <button
              aria-label={copied ? 'Copied response' : 'Copy response'}
              className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] font-medium text-[#8a7c71] transition-colors hover:bg-black/5 hover:text-[#332a24]"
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
