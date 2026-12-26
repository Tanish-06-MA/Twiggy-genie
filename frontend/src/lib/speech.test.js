import assert from 'node:assert/strict'
import test from 'node:test'

import {
  appendTranscript,
  chunkTextForSpeech,
  createVoiceSessionController,
  detectDevanagari,
  isSpeechRecognitionSupported,
  isSpeechSynthesisSupported,
  mapSpeechError,
  selectBestVoice,
  speechToPlainText,
} from './speech.js'

test('speech support detection checks browser constructors safely', () => {
  assert.equal(isSpeechRecognitionSupported(null), false)
  assert.equal(isSpeechRecognitionSupported({}), false)
  assert.equal(isSpeechRecognitionSupported({ webkitSpeechRecognition: function () {} }), true)
  assert.equal(isSpeechSynthesisSupported({}), false)
  assert.equal(
    isSpeechSynthesisSupported({
      speechSynthesis: { speak() {} },
      SpeechSynthesisUtterance: function () {},
    }),
    true,
  )
})

test('speechToPlainText strips markdown, code fences, table separators, URLs, and normalizes currency', () => {
  const input = [
    '## Top Picks',
    '',
    '| Dish | Price |',
    '| --- | ---: |',
    '| **Masala Dosa** | ₹120 |',
    '| _Idli Vada_ | INR 90 |',
    '',
    '- Order from [MTR](https://example.com/menu)',
    '```json',
    '{"tool":"get_menu","internal":true}',
    '```',
    'Visit https://secret.example.com for more.',
  ].join('\n')

  const spoken = speechToPlainText(input)
  assert.ok(!spoken.includes('```'))
  assert.ok(!spoken.includes('internal'))
  assert.ok(!spoken.includes('https://'))
  assert.ok(!spoken.includes('---'))
  assert.ok(!spoken.includes('|'))
  assert.ok(!spoken.includes('**'))
  assert.ok(spoken.includes('Top Picks.'))
  assert.ok(spoken.includes('Masala Dosa, 120 rupees.'))
  assert.ok(spoken.includes('Idli Vada, 90 rupees.'))
  assert.ok(spoken.includes('Order from MTR.'))
})

test('detectDevanagari and selectBestVoice prefer hi-IN for Hindi and en-IN for English', () => {
  assert.equal(detectDevanagari('Paneer tikka ₹220'), false)
  assert.equal(detectDevanagari('पनीर टिक्का ₹220'), true)

  const voices = [
    { name: 'US English', lang: 'en-US', default: true },
    { name: 'India English', lang: 'en-IN', default: false },
    { name: 'India Hindi', lang: 'hi-IN', default: false },
  ]

  assert.equal(
    selectBestVoice(voices, { text: 'Order placed', preferredLang: 'en-IN' }).voice.lang,
    'en-IN',
  )
  assert.equal(
    selectBestVoice(voices, { text: 'आपका ऑर्डर तैयार है', preferredLang: 'en-IN' }).voice.lang,
    'hi-IN',
  )
  assert.equal(
    selectBestVoice(voices, { text: 'Bhai kuch spicy mangwa do', preferredLang: 'hi-IN' }).voice.lang,
    'hi-IN',
  )

  const noHindi = [voices[0], voices[1]]
  const fallback = selectBestVoice(noHindi, { text: 'नमस्ते', preferredLang: 'hi-IN' })
  assert.equal(fallback.voice.lang, 'en-IN')
  assert.equal(fallback.missingHindiVoice, true)
})

test('chunkTextForSpeech splits long responses cleanly at sentence or word boundaries', () => {
  const longText =
    'First sentence about Masala Dosa for 120 rupees. ' +
    'Second sentence about Paneer Butter Masala with mild spice for 240 rupees. ' +
    'Third sentence reminding you about possible peanut cross-contact in the kitchen.'

  const chunks = chunkTextForSpeech(longText, 90)
  assert.ok(chunks.length >= 3)
  assert.ok(chunks.every((chunk) => chunk.length <= 90))
  assert.equal(chunks.join(' '), longText)

  assert.deepEqual(chunkTextForSpeech('Short reply.', 200), ['Short reply.'])
  assert.deepEqual(chunkTextForSpeech('   ', 200), [])
})

test('appendTranscript and mapSpeechError handle edge cases safely', () => {
  assert.equal(appendTranscript('', 'spicy dosa'), 'spicy dosa')
  assert.equal(appendTranscript('Make it', 'two plates'), 'Make it two plates')
  assert.equal(appendTranscript('keep this', '   '), 'keep this')

  assert.equal(mapSpeechError('aborted'), null)
  assert.match(mapSpeechError('not-allowed'), /permission/i)
  assert.match(mapSpeechError('audio-capture'), /microphone/i)
  assert.match(mapSpeechError('no-speech'), /catch/i)
  assert.match(mapSpeechError('network'), /network/i)
  assert.match(mapSpeechError('language-not-supported'), /language/i)
})

test('createVoiceSessionController emits combined final transcript once and blocks empty/cancelled/duplicate sends', () => {
  const sent = []
  const session = createVoiceSessionController({ onComplete: (text) => sent.push(text) })
  session.recordFinal('Order two')
  session.recordFinal('  masala dosa  ')
  assert.equal(session.complete(), true)
  assert.equal(session.complete(), false)
  session.recordFinal('late chunk')
  assert.equal(session.complete(), false)
  assert.deepEqual(sent, ['Order two masala dosa'])

  const emptySent = []
  const emptySession = createVoiceSessionController({ onComplete: (text) => emptySent.push(text) })
  emptySession.recordFinal('   ')
  assert.equal(emptySession.complete(), false)
  assert.deepEqual(emptySent, [])

  const cancelledSent = []
  const cancelledSession = createVoiceSessionController({ onComplete: (text) => cancelledSent.push(text) })
  cancelledSession.recordFinal('Cancel me')
  cancelledSession.cancel()
  cancelledSession.recordFinal('Should be ignored')
  assert.equal(cancelledSession.complete(), false)
  assert.deepEqual(cancelledSent, [])
})
