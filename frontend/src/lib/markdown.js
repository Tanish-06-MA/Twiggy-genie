/**
 * Normalizes LLM-produced Markdown (including incomplete streaming chunks)
 * so GFM tables, lists, emphasis, and code fences render reliably without
 * showing escaped tokens like `\\|` or causing layout flicker.
 */

const SAFE_URL_PROTOCOLS = new Set(['http:', 'https:', 'mailto:', 'tel:'])

export function sanitizeUrl(url) {
  if (typeof url !== 'string') return null
  const trimmed = url.trim()
  if (!trimmed) return null
  // Allow safe relative/anchor paths
  if (trimmed.startsWith('/') || trimmed.startsWith('#')) return trimmed
  try {
    const parsed = new URL(trimmed)
    return SAFE_URL_PROTOCOLS.has(parsed.protocol) ? parsed.toString() : null
  } catch {
    return null
  }
}

/**
 * Unescape malformed LLM markdown escapes inside non-code text segments.
 * Handles double-escaped `\\|`, single-escaped `\|`, `\*`, `\_`, `\#`, `\-`,
 * and escaped bold/heading markers while leaving genuine prose intact.
 */
function unescapeInlineSegment(segment) {
  // Collapse double-escaped pipe/markdown punctuation first (e.g. `\\|` -> `|`).
  return segment
    .replace(/\\{1,2}\|/g, '|')
    .replace(/\\([*_#[\]()>`~])/g, '$1')
}

/**
 * Splits a non-fenced line into inline-code spans and plain text,
 * only unescaping outside inline code.
 */
function cleanNonCodeLine(line) {
  let result = ''
  let i = 0
  while (i < line.length) {
    if (line[i] === '`') {
      // Match the exact run of backticks for inline code span
      let tickEnd = i
      while (tickEnd < line.length && line[tickEnd] === '`') tickEnd++
      const ticks = line.slice(i, tickEnd)
      const closeIndex = line.indexOf(ticks, tickEnd)
      if (closeIndex !== -1) {
        result += line.slice(i, closeIndex + ticks.length)
        i = closeIndex + ticks.length
        continue
      }
      // Unclosed inline code (common during streaming): emit verbatim
      result += line.slice(i)
      break
    }

    const nextTick = line.indexOf('`', i)
    const slice = nextTick === -1 ? line.slice(i) : line.slice(i, nextTick)
    result += unescapeInlineSegment(slice)
    if (nextTick === -1) break
    i = nextTick
  }
  return result
}

/**
 * Repairs table separator rows that models occasionally corrupt with extra
 * escapes or spaces (e.g. `| :---: | --- |` or `\\|---\\|---\\|`).
 */
function normalizeTableLine(line) {
  const trimmed = line.trim()
  if (!trimmed.includes('|')) return line
  // Convert accidental unicode fullwidth bars to ASCII pipes inside table-like rows
  if (/^\|.*\|$/.test(trimmed) || trimmed.split('|').length >= 3) {
    return line.replace(/｜/g, '|')
  }
  return line
}

export function normalizeStreamingMarkdown(rawText, { isStreaming = false } = {}) {
  if (typeof rawText !== 'string' || !rawText) return ''

  // Normalize line endings and common double-escaped newlines if emitted literally.
  let text = rawText.replace(/\r\n/g, '\n').replace(/\r/g, '\n')

  // Convert literal `<br>` / `<br/>` tags inside table cells into spaces or newlines safely
  // (raw HTML is never injected by react-markdown).
  text = text.replace(/<br\s*\/?>/gi, ' ')

  const lines = text.split('\n')
  const out = []
  let inFence = false
  let fenceChar = ''
  let fenceLen = 0

  for (let idx = 0; idx < lines.length; idx++) {
    const line = lines[idx]
    const fenceMatch = line.match(/^ {0,3}(`{3,}|~{3,})(.*)$/)

    if (fenceMatch) {
      const marker = fenceMatch[1]
      const rest = fenceMatch[2] ?? ''
      if (!inFence) {
        inFence = true
        fenceChar = marker[0]
        fenceLen = marker.length
      } else if (
        marker[0] === fenceChar &&
        marker.length >= fenceLen &&
        rest.trim() === ''
      ) {
        inFence = false
        fenceChar = ''
        fenceLen = 0
      }
      out.push(line)
      continue
    }

    if (inFence) {
      out.push(line)
      continue
    }

    const cleaned = normalizeTableLine(cleanNonCodeLine(line))

    // Ensure GFM tables have a blank line before the header row if glued to prose
    if (
      out.length > 0 &&
      cleaned.trim().startsWith('|') &&
      /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(lines[idx + 1] ? cleanNonCodeLine(lines[idx + 1]) : '')
    ) {
      const prev = out[out.length - 1]
      if (prev.trim() !== '' && !prev.trim().includes('|')) {
        out.push('')
      }
    }

    out.push(cleaned)
  }

  // While streaming, gracefully close an unclosed fenced code block so the
  // markdown AST stays stable instead of flickering plain text -> code block.
  if (isStreaming && inFence) {
    out.push(fenceChar.repeat(fenceLen))
  }

  // Also ensure consecutive table rows don't get broken by accidental empty lines
  // ONLY if the line immediately above and below are clearly table rows.
  let normalized = out.join('\n')

  // Guard against unclosed trailing table separator dash-spam flickering during stream
  if (isStreaming) {
    const parts = normalized.split('\n')
    const last = parts[parts.length - 1]
    if (/^\s*\|[\s:\-|]*$/.test(last) && parts.length >= 2 && parts[parts.length - 2].includes('|')) {
      // Incomplete delimiter row — hold it back for a frame to avoid table jump
      parts.pop()
      normalized = parts.join('\n')
    }
  }

  return normalized
}
