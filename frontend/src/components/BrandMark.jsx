import { useContext } from 'react'
import { ThemeContext } from '../lib/theme.js'

/**
 * Renders the official Twiggy Genie SVG brand assets from frontend/public/assets/svg/,
 * switching automatically between light and dark variants while preserving aspect ratio.
 */
function BrandMark({
  variant = 'icon',
  className = '',
  alt = 'Twiggy Genie',
  sizeClass,
}) {
  const { theme } = useContext(ThemeContext)
  const isLight = theme === 'light'

  if (variant === 'logo') {
    const src = isLight ? '/assets/svg/logo-light.svg' : '/assets/svg/logo-dark.svg'
    return (
      <img
        alt={alt}
        className={`block w-auto select-none object-contain ${sizeClass ?? 'h-9'} ${className}`}
        decoding="async"
        src={src}
      />
    )
  }

  const iconSrc = isLight ? '/assets/svg/icon-light.svg' : '/assets/svg/icon-dark.svg'
  return (
    <img
      alt={alt}
      className={`block aspect-square shrink-0 select-none rounded-xl object-contain shadow-[0_4px_14px_rgba(37,99,235,0.22)] ${
        sizeClass ?? 'h-9 w-9'
      } ${className}`}
      decoding="async"
      src={iconSrc}
    />
  )
}

export default BrandMark
