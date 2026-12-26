import { useContext } from 'react'
import { Moon, Sun } from 'lucide-react'
import { ThemeContext } from '../lib/theme.js'

function ThemeToggle({ className = '', showLabel = false }) {
  const { theme, toggleTheme } = useContext(ThemeContext)
  const isLight = theme === 'light'

  return (
    <button
      aria-label={isLight ? 'Switch to dark mode' : 'Switch to light mode'}
      aria-pressed={!isLight}
      className={`glass-pill inline-flex h-9 items-center justify-center gap-1.5 rounded-full text-xs font-semibold ${
        showLabel ? 'px-3' : 'w-9'
      } ${className}`}
      onClick={toggleTheme}
      title={isLight ? 'Switch to dark mode' : 'Switch to light mode'}
      type="button"
    >
      {isLight ? (
        <Moon aria-hidden="true" size={15} strokeWidth={2.1} />
      ) : (
        <Sun aria-hidden="true" className="text-[var(--accent-cyan)]" size={15} strokeWidth={2.1} />
      )}
      {showLabel && <span>{isLight ? 'Dark' : 'Light'}</span>}
    </button>
  )
}

export default ThemeToggle
