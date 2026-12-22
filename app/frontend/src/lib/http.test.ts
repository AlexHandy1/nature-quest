import { test, expect } from 'vitest'
import { readJsonSafely } from './http'

test('returns the parsed body for a JSON response', async () => {
  const response = new Response(JSON.stringify({ error: 'internal_error', message: 'Oops' }), {
    status: 500,
    headers: { 'Content-Type': 'application/json' },
  })

  expect(await readJsonSafely(response)).toEqual({ error: 'internal_error', message: 'Oops' })
})

test('returns null for a plain-text body', async () => {
  const response = new Response('Internal Server Error', { status: 500 })

  expect(await readJsonSafely(response)).toBeNull()
})
