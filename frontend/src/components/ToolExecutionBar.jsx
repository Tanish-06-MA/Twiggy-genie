import { memo, useState } from 'react'
import {
  AlertCircle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock3,
  FileText,
  ReceiptText,
  RefreshCw,
  Search,
  ShoppingBag,
  Sparkles,
  XCircle,
} from 'lucide-react'

const TOOL_META = {
  search_restaurants: {
    active: 'Searching restaurants',
    done: 'Searched restaurants',
    icon: Search,
  },
  get_menu: {
    active: 'Reading menu',
    done: 'Loaded menu',
    icon: FileText,
  },
  add_to_cart: {
    active: 'Adding to cart',
    done: 'Added to cart',
    icon: ShoppingBag,
  },
  update_cart_item: {
    active: 'Updating quantity',
    done: 'Updated cart',
    icon: RefreshCw,
  },
  replace_cart_item: {
    active: 'Swapping dish',
    done: 'Swapped dish',
    icon: RefreshCw,
  },
  view_cart: {
    active: 'Checking cart',
    done: 'Checked cart',
    icon: ShoppingBag,
  },
  preview_order: {
    active: 'Preparing preview',
    done: 'Prepared preview',
    icon: ReceiptText,
  },
  place_order: {
    active: 'Placing order',
    done: 'Placed order',
    icon: CheckCircle2,
  },
  track_order: {
    active: 'Tracking order',
    done: 'Tracked order',
    icon: Clock3,
  },
  cancel_order: {
    active: 'Cancelling order',
    done: 'Cancelled order',
    icon: XCircle,
  },
}

function getToolMeta(name) {
  return TOOL_META[name] ?? {
    active: 'Working with Twiggy',
    done: name?.replaceAll('_', ' ') || 'Used tool',
    icon: Sparkles,
  }
}

export const LiveToolStrip = memo(function LiveToolStrip({ tools }) {
  if (!tools || tools.length === 0) return null

  return (
    <div aria-live="polite" className="mb-2.5 flex flex-wrap items-center gap-1.5">
      {tools.map((tool, index) => {
        const meta = getToolMeta(tool.name)
        const Icon = meta.icon
        const isActive = tool.status === 'running'
        return (
          <span
            className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11.5px] font-medium transition-colors ${
              isActive
                ? 'streaming-shimmer border-[#f0c7b0] text-[#9d350f]'
                : 'border-[#dfe9e2] bg-[#f4f9f6] text-[#1f6a48]'
            }`}
            key={`${tool.name}-${index}`}
          >
            {isActive ? (
              <Icon aria-hidden="true" className="animate-pulse" size={12} strokeWidth={2.2} />
            ) : (
              <CheckCircle2 aria-hidden="true" size={12} strokeWidth={2.2} />
            )}
            <span>{isActive ? `${meta.active}…` : meta.done}</span>
          </span>
        )
      })}
    </div>
  )
})

export const TraceSummary = memo(function TraceSummary({ trace }) {
  const [expanded, setExpanded] = useState(false)
  if (!trace) return null

  const toolNames = Array.isArray(trace.tool_names) ? trace.tool_names : []
  const errorCount = Number(trace.tool_error_count ?? 0)
  const latencyMs = Number(trace.request_latency_ms)
  const hasLatency = Number.isFinite(latencyMs) && latencyMs > 0

  if (toolNames.length === 0 && !hasLatency) return null

  const latencyLabel = hasLatency
    ? latencyMs >= 1000
      ? `${(latencyMs / 1000).toFixed(1)}s`
      : `${Math.round(latencyMs)}ms`
    : null

  return (
    <div className="mt-3 border-t border-[#efe7df]/80 pt-2.5">
      <button
        aria-expanded={expanded}
        className="inline-flex items-center gap-1.5 rounded-full border border-[#e7ddd3] bg-[#faf6f1]/90 px-2.5 py-1 text-[11px] font-medium text-[#64574e] transition-colors hover:border-[#d9cbbe] hover:bg-[#f5eee6] hover:text-[#332a24]"
        onClick={() => setExpanded((current) => !current)}
        type="button"
      >
        <Sparkles aria-hidden="true" className="text-[#c84d1a]" size={11} />
        <span>
          {toolNames.length > 0
            ? `${toolNames.length} ${toolNames.length === 1 ? 'tool step' : 'tool steps'}`
            : 'Concierge trace'}
        </span>
        {latencyLabel && (
          <>
            <span aria-hidden="true" className="text-[#bfb3a8]">•</span>
            <span className="font-mono text-[10.5px] tabular-nums">{latencyLabel}</span>
          </>
        )}
        {errorCount > 0 && (
          <span className="inline-flex items-center gap-0.5 text-[#a9321b]">
            <AlertCircle aria-hidden="true" size={11} />
            {errorCount}
          </span>
        )}
        {expanded ? (
          <ChevronUp aria-hidden="true" size={12} />
        ) : (
          <ChevronDown aria-hidden="true" size={12} />
        )}
      </button>

      {expanded && (
        <div className="animate-fade-up mt-2 rounded-xl border border-[#e9dfd5] bg-[#faf7f3]/90 px-3 py-2.5 text-[11.5px] text-[#564b43]">
          {toolNames.length > 0 && (
            <ol className="flex flex-wrap gap-1.5">
              {toolNames.map((name, index) => {
                const meta = getToolMeta(name)
                const Icon = meta.icon
                return (
                  <li
                    className="inline-flex items-center gap-1 rounded-lg border border-[#e5dbd0] bg-white px-2 py-1 font-mono text-[10.5px] text-[#3a3029]"
                    key={`${name}-${index}`}
                  >
                    <Icon aria-hidden="true" className="text-[#c84d1a]" size={11} />
                    <span>{name}</span>
                  </li>
                )
              })}
            </ol>
          )}
          <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[10.5px] text-[#7a6d63]">
            {Number.isFinite(trace.llm_call_count) && trace.llm_call_count > 0 && (
              <span>LLM calls: <strong className="font-medium text-[#3a3029]">{trace.llm_call_count}</strong></span>
            )}
            {Number.isFinite(trace.total_tokens) && (
              <span>Tokens: <strong className="font-mono font-medium text-[#3a3029]">{trace.total_tokens.toLocaleString()}</strong></span>
            )}
            {latencyLabel && (
              <span>Latency: <strong className="font-mono font-medium text-[#3a3029]">{latencyLabel}</strong></span>
            )}
            {errorCount > 0 && (
              <span className="text-[#a9321b]">Tool errors: <strong>{errorCount}</strong></span>
            )}
          </div>
        </div>
      )}
    </div>
  )
})
