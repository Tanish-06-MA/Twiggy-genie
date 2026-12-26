import { memo, useMemo, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { Check, Copy, ExternalLink } from 'lucide-react'
import { normalizeStreamingMarkdown, sanitizeUrl } from '../lib/markdown.js'

const REMARK_PLUGINS = [remarkGfm]

function CodeBlock({ children }) {
  const [copied, setCopied] = useState(false)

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
    <div
      className="my-3 overflow-hidden rounded-2xl border border-[var(--border-subtle)] shadow-[0_8px_22px_rgba(2,10,28,0.22)]"
      style={{ background: 'var(--surface-code)', color: 'var(--text-code)' }}
    >
      <div className="flex items-center justify-between border-b border-white/10 bg-white/[0.04] px-3.5 py-1.5">
        <span className="font-mono text-[10.5px] font-medium uppercase tracking-[0.06em] text-blue-200/75">
          {language || 'code'}
        </span>
        <button
          aria-label={copied ? 'Copied code' : 'Copy code'}
          className="inline-flex items-center gap-1 rounded-md px-2 py-0.5 text-[10.5px] font-medium text-blue-100/80 transition-colors hover:bg-white/10 hover:text-white"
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

const MARKDOWN_COMPONENTS = {
  h1: ({ children }) => (
    <h1 className="mb-2 mt-4 text-[19px] font-bold leading-tight tracking-[-0.02em] text-[var(--text-primary)]">
      {children}
    </h1>
  ),
  h2: ({ children }) => (
    <h2 className="mb-2 mt-3.5 text-[15.5px] font-bold leading-snug tracking-[-0.015em] text-[var(--text-primary)]">
      {children}
    </h2>
  ),
  h3: ({ children }) => (
    <h3 className="mb-1.5 mt-3 text-[14px] font-semibold leading-snug text-[var(--text-primary)]">
      {children}
    </h3>
  ),
  h4: ({ children }) => (
    <h4 className="mb-1 mt-2.5 text-[12.5px] font-semibold uppercase tracking-[0.05em] text-[var(--text-muted)]">
      {children}
    </h4>
  ),
  p: ({ children }) => (
    <p className="my-2 text-[14px] leading-[1.64] text-[var(--text-primary)]">
      {children}
    </p>
  ),
  ul: ({ children }) => (
    <ul className="my-2 list-disc space-y-1 pl-5 text-[14px] leading-[1.6] text-[var(--text-primary)] marker:text-[var(--accent-cyan)]">
      {children}
    </ul>
  ),
  ol: ({ children }) => (
    <ol className="my-2 list-decimal space-y-1 pl-5 text-[14px] leading-[1.6] text-[var(--text-primary)] marker:font-semibold marker:text-[var(--accent-text)]">
      {children}
    </ol>
  ),
  li: ({ children }) => <li className="pl-0.5">{children}</li>,
  blockquote: ({ children }) => (
    <blockquote className="my-3 rounded-r-xl border-l-[3px] border-[var(--accent-cyan)] bg-[var(--accent-soft)] py-2 pl-3.5 pr-3 text-[13.5px] italic leading-relaxed text-[var(--text-secondary)]">
      {children}
    </blockquote>
  ),
  hr: () => <hr className="my-4 border-0 border-t border-[var(--border-subtle)]" />,
  strong: ({ children }) => (
    <strong className="font-semibold text-[var(--text-primary)]">{children}</strong>
  ),
  em: ({ children }) => (
    <em className="italic text-[var(--text-secondary)]">{children}</em>
  ),
  del: ({ children }) => (
    <del className="text-[var(--text-muted)] line-through">{children}</del>
  ),
  a: ({ href, children }) => {
    const safeHref = sanitizeUrl(href)
    if (!safeHref) {
      return <span className="underline decoration-[var(--border-strong)]">{children}</span>
    }
    const isExternal = /^https?:\/\//i.test(safeHref)
    return (
      <a
        className="inline-flex items-baseline gap-0.5 font-medium text-[var(--accent-text)] underline decoration-[var(--accent-border)] underline-offset-2 transition-colors hover:brightness-110"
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
        className="tone-accent rounded-md px-1.5 py-[1px] font-mono text-[12.5px] font-medium"
        {...props}
      >
        {children}
      </code>
    )
  },
  table: ({ children }) => (
    <div className="atelier-scroll my-3 overflow-x-auto rounded-2xl border border-[var(--border-subtle)] bg-[var(--surface-input)]">
      <table className="w-full min-w-[360px] text-[13px] leading-snug">
        {children}
      </table>
    </div>
  ),
  thead: ({ children }) => (
    <thead
      className="text-[11px] font-semibold uppercase tracking-[0.05em] text-[var(--text-secondary)]"
      style={{ background: 'var(--table-head)' }}
    >
      {children}
    </thead>
  ),
  tbody: ({ children }) => (
    <tbody className="divide-y divide-[var(--border-subtle)]">
      {children}
    </tbody>
  ),
  tr: ({ children }) => (
    <tr className="transition-colors hover:bg-[var(--table-row-hover)]">
      {children}
    </tr>
  ),
  th: ({ children, style }) => (
    <th
      className={`whitespace-nowrap border-b border-[var(--border-subtle)] px-3 py-2.5 font-semibold text-[var(--text-secondary)] ${alignClass(style)}`}
    >
      {children}
    </th>
  ),
  td: ({ children, style }) => (
    <td className={`px-3 py-2.5 align-top text-[var(--text-primary)] ${alignClass(style)}`}>
      {children}
    </td>
  ),
  input: ({ type, checked }) => {
    if (type === 'checkbox') {
      return (
        <input
          checked={Boolean(checked)}
          className="mr-1.5 h-3.5 w-3.5 rounded border-[var(--border-strong)] accent-[#3b82f6]"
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
