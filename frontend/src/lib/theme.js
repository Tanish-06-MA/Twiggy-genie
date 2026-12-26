import { createContext, useCallback, useContext, useEffect, useState } from 'react'

export const THEME_STORAGE_KEY = 'twiggy_theme'

export function resolveInitialTheme({ stored = null, prefersLight = false } = {}) {
  if (stored === 'light' || stored === 'dark') return stored
  return prefersLight ? 'light' : 'dark'
}

export function nextTheme(current) {
  return current === 'light' ? 'dark' : 'light'
}

export function readStoredTheme(storage = typeof localStorage !== 'undefined' ? localStorage : null) {
  try {
    const value = storage?.getItem(THEME_STORAGE_KEY)
    return value === 'light' || value === 'dark' ? value : null
  } catch {
    return null
  }
}

export function applyThemeToDocument(theme, doc = typeof document !== 'undefined' ? document : null) {
  if (!doc?.documentElement) return
  const resolved = theme === 'light' ? 'light' : 'dark'
  doc.documentElement.dataset.theme = resolved
  doc.documentElement.style.colorScheme = resolved
  const meta = doc.querySelector?.('meta[name="theme-color"]')
  if (meta) {
    meta.setAttribute('content', resolved === 'light' ? '#eaf2fc' : '#071022')
  }
}

function getInitialBrowserTheme() {
  if (typeof document !== 'undefined') {
    const current = document.documentElement.dataset.theme
    if (current === 'light' || current === 'dark') return current
  }
  const prefersLight =
    typeof window !== 'undefined' &&
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-color-scheme: light)').matches
  return resolveInitialTheme({ stored: readStoredTheme(), prefersLight })
}

export const ThemeContext = createContext({
  theme: 'dark',
  toggleTheme: () => {},
  setTheme: () => {},
})

export function useThemeState() {
  const [theme, setThemeState] = useState(getInitialBrowserTheme)

  useEffect(() => {
    applyThemeToDocument(theme)
  }, [theme])

  const setTheme = useCallback((value) => {
    const resolved = value === 'light' ? 'light' : 'dark'
    setThemeState(resolved)
    applyThemeToDocument(resolved)
    try {
      localStorage.setItem(THEME_STORAGE_KEY, resolved)
    } catch {
      // Ignore storage errors in privacy mode.
    }
  }, [])

  const toggleTheme = useCallback(() => {
    setTheme(nextTheme(theme))
  }, [setTheme, theme])

  return { theme, setTheme, toggleTheme }
}

export function useTheme() {
  return useContext(ThemeContext)
}
