import { memo, useMemo, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { Check, Copy, ExternalLink } from 'lucide-react'
import { normalizeStreamingMarkdown, sanitizeUrl } from '../lib/markdown.js'

const REMARK_PLUGINS = [remarkGfm]

function CodeBlock({ children }) {
  const [copied, setCopied] = useState(false)

  // Extract language and raw code text from the nested <code> element.
  let language = ''
  let codeText = ''
  if (children && typeof children === 'object' && children.props) {
    const className = children.props.className || ''
    const match = className.match(/language-([\w-]+)/)
    language = match ? match[1] : ''
    codeText = String(children.props.children ?? '').replace(/\n$/, '')
  } else {
    codeText = String(children ?? '').replace(/\n$/, '')
  }

  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(codeText)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1600)
    } catch {
      // Clipboard may be unavailable in restricted contexts.
    }
  }

  return (
    <div className="my-3 overflow-hidden rounded-2xl border border-[#2f2722]/15 bg-[#231d19] text-[#f4ede6] shadow-[0_6px_18px_rgba(33,27,23,0.08)]">
      <div className="flex items-center justify-between border-b border-white/10 bg-white/[0.04] px-3.5 py-1.5">
        <span className="font-mono text-[10.5px] font-medium uppercase tracking-[0.06em] text-[#c7b8aa]">
          {language || 'code'}
        </span>
        <button
          aria-label={copied ? 'Copied code' : 'Copy code'}
          className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[10.5px] font-medium text-[#d8cbc0] transition-colors hover:bg-white/10 hover:text-white"
          onClick={handleCopy}
          type="button"
        >
          {copied ? (
            <>
              <Check aria-hidden="true" size={11} />
              Copied
            </>
          ) : (
            <>
              <Copy aria-hidden="true" size={11} />
              Copy
            </>
          )}
        </button>
      </div>
      <pre className="atelier-scroll overflow-x-auto px-3.5 py-3 font-mono text-[12.5px] leading-relaxed">
        {children}
      </pre>
    </div>
  )
}

function alignClass(style) {
  if (style?.textAlign === 'right') return 'text-right'
  if (style?.textAlign === 'center') return 'text-center'
  return 'text-left'
}

// Defined once at module scope so ReactMarkdown never remounts nodes across streaming frames.
const MARKDOWN_COMPONENTS = {
  h1: ({ children }) => (
    <h1 className="mb-2 mt-4 font-serif text-[22px] font-normal leading-tight tracking-[-0.01em] text-[#211b17]">
      {children}
    </h1>
  ),
  h2: ({ children }) => (
    <h2 className="mb-2 mt-3.5 text-[15.5px] font-bold leading-snug tracking-[-0.01em] text-[#211b17]">
      {children}
    </h2>
  ),
  h3: ({ children }) => (
    <h3 className="mb-1.5 mt-3 text-[14px] font-semibold leading-snug text-[#2c241f]">
      {children}
    </h3>
  ),
  h4: ({ children }) => (
    <h4 className="mb-1 mt-2.5 text-[13px] font-semibold uppercase tracking-[0.04em] text-[#66594f]">
      {children}
    </h4>
  ),
  p: ({ children }) => (
    <p className="my-2 text-[14px] leading-[1.62] text-[#2a231e]">
      {children}
    </p>
  ),
  ul: ({ children }) => (
    <ul className="my-2 list-disc space-y-1 pl-5 text-[14px] leading-[1.6] text-[#2a231e] marker:text-[#c85b2c]">
      {children}
    </ul>
  ),
  ol: ({ children }) => (
    <ol className="my-2 list-decimal space-y-1 pl-5 text-[14px] leading-[1.6] text-[#2a231e] marker:font-semibold marker:text-[#b64e21]">
      {children}
    </ol>
  ),
  li: ({ children }) => (
    <li className="pl-0.5">
      {children}
    </li>
  ),
  blockquote: ({ children }) => (
    <blockquote className="my-3 rounded-r-xl border-l-[3px] border-[#df6d38] bg-[#fff5ee]/75 py-2 pl-3.5 pr-3 text-[13.5px] italic leading-relaxed text-[#574a40]">
      {children}
    </blockquote>
  ),
  hr: () => (
    <hr className="my-4 border-0 border-t border-[#e8dfd5]" />
  ),
  strong: ({ children }) => (
    <strong className="font-semibold text-[#1d1713]">{children}</strong>
  ),
  em: ({ children }) => (
    <em className="italic text-[#3b322c]">{children}</em>
  ),
  del: ({ children }) => (
    <del className="text-[#8a7c71] line-through">{children}</del>
  ),
  a: ({ href, children }) => {
    const safeHref = sanitizeUrl(href)
    if (!safeHref) {
      return <span className="underline decoration-[#c8bbb0]">{children}</span>
    }
    const isExternal = /^https?:\/\//i.test(safeHref)
    return (
      <a
        className="inline-flex items-baseline gap-0.5 font-medium text-[#bf4214] underline decoration-[#bf4214]/35 underline-offset-2 transition-colors hover:text-[#98310c] hover:decoration-[#98310c]"
        href={safeHref}
        {...(isExternal ? { target: '_blank', rel: 'noopener noreferrer' } : {})}
      >
        <span>{children}</span>
        {isExternal && <ExternalLink aria-hidden="true" className="mb-[1px] inline shrink-0" size={11} />}
      </a>
    )
  },
  pre: ({ children }) => <CodeBlock>{children}</CodeBlock>,
  code: ({ className, children, ...props }) => {
    const isBlock = typeof className === 'string' && className.includes('language-')
    if (isBlock) {
      return (
        <code className={className} {...props}>
          {children}
        </code>
      )
    }
    return (
      <code
        className="rounded-md border border-[#e7ddd2] bg-[#f6f0e9] px-1.5 py-[1px] font-mono text-[12.5px] font-medium text-[#8d3311]"
        {...props}
      >
        {children}
      </code>
    )
  },
  table: ({ children }) => (
    <div className="atelier-scroll my-3 overflow-x-auto rounded-2xl border border-[#e5dbd0] bg-white/95 shadow-[0_2px_10px_rgba(48,32,18,0.035)]">
      <table className="w-full min-w-[360px] text-[13px] leading-snug">
        {children}
      </table>
    </div>
  ),
  thead: ({ children }) => (
    <thead className="bg-[#f8f2eb] text-[11px] font-semibold uppercase tracking-[0.05em] text-[#66594f]">
      {children}
    </thead>
  ),
  tbody: ({ children }) => (
    <tbody className="divide-y divide-[#f0e8df] bg-white/90">
      {children}
    </tbody>
  ),
  tr: ({ children }) => (
    <tr className="transition-colors hover:bg-[#fcf8f3]">
      {children}
    </tr>
  ),
  th: ({ children, style }) => (
    <th
      className={`whitespace-nowrap border-b border-[#e7ddd3] px-3 py-2.5 font-semibold text-[#54483f] ${alignClass(style)}`}
    >
      {children}
    </th>
  ),
  td: ({ children, style }) => (
    <td
      className={`px-3 py-2.5 align-top text-[#2b231e] ${alignClass(style)}`}
    >
      {children}
    </td>
  ),
  input: ({ type, checked }) => {
    if (type === 'checkbox') {
      return (
        <input
          checked={Boolean(checked)}
          className="mr-1.5 h-3.5 w-3.5 rounded border-[#cbbeb2] accent-[#c04314]"
          disabled
          readOnly
          type="checkbox"
        />
      )
    }
    return null
  },
}

const MessageMarkdown = memo(function MessageMarkdown({ text, isStreaming = false }) {
  const normalized = useMemo(
    () => normalizeStreamingMarkdown(text, { isStreaming }),
    [text, isStreaming],
  )

  if (!normalized) return null

  return (
    <div className={`genie-markdown break-words ${isStreaming ? 'streaming-cursor' : ''}`}>
      <ReactMarkdown
        components={MARKDOWN_COMPONENTS}
        remarkPlugins={REMARK_PLUGINS}
        urlTransform={(url) => sanitizeUrl(url) ?? ''}
      >
        {normalized}
      </ReactMarkdown>
    </div>
  )
})

export default MessageMarkdown
