import assert from 'node:assert/strict'
import test from 'node:test'

import {
  THEME_STORAGE_KEY,
  applyThemeToDocument,
  nextTheme,
  readStoredTheme,
  resolveInitialTheme,
} from './theme.js'

test('resolveInitialTheme honors valid stored preference before system preference', () => {
  assert.equal(resolveInitialTheme({ stored: 'light', prefersLight: false }), 'light')
  assert.equal(resolveInitialTheme({ stored: 'dark', prefersLight: true }), 'dark')
  assert.equal(resolveInitialTheme({ stored: 'invalid', prefersLight: true }), 'light')
  assert.equal(resolveInitialTheme({ stored: null, prefersLight: true }), 'light')
  assert.equal(resolveInitialTheme({ stored: null, prefersLight: false }), 'dark')
  assert.equal(resolveInitialTheme(), 'dark')
})

test('nextTheme toggles strictly between light and dark', () => {
  assert.equal(nextTheme('dark'), 'light')
  assert.equal(nextTheme('light'), 'dark')
  assert.equal(nextTheme('anything-else'), 'light')
})

test('readStoredTheme validates stored values and tolerates throwing storage', () => {
  const validStorage = { getItem: (key) => (key === THEME_STORAGE_KEY ? 'light' : null) }
  assert.equal(readStoredTheme(validStorage), 'light')

  const badValueStorage = { getItem: () => 'sepia' }
  assert.equal(readStoredTheme(badValueStorage), null)

  const throwingStorage = {
    getItem() {
      throw new Error('blocked')
    },
  }
  assert.equal(readStoredTheme(throwingStorage), null)
})

test('applyThemeToDocument updates dataset, colorScheme, and theme-color meta tag', () => {
  let metaColor = null
  const mockDoc = {
    documentElement: {
      dataset: {},
      style: {},
    },
    querySelector(selector) {
      if (selector === 'meta[name="theme-color"]') {
        return {
          setAttribute(name, value) {
            if (name === 'content') metaColor = value
          },
        }
      }
      return null
    },
  }

  applyThemeToDocument('light', mockDoc)
  assert.equal(mockDoc.documentElement.dataset.theme, 'light')
  assert.equal(mockDoc.documentElement.style.colorScheme, 'light')
  assert.equal(metaColor, '#eaf2fc')

  applyThemeToDocument('dark', mockDoc)
  assert.equal(mockDoc.documentElement.dataset.theme, 'dark')
  assert.equal(mockDoc.documentElement.style.colorScheme, 'dark')
  assert.equal(metaColor, '#071022')

  // Safe no-op when document is absent
  assert.doesNotThrow(() => applyThemeToDocument('light', null))
})
