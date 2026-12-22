// Returns null instead of throwing when the body isn't JSON (e.g. a plain-text
// 500 from an unhandled server error), so callers can always leave their
// loading state.
export async function readJsonSafely(response: Response): Promise<Record<string, unknown> | null> {
  try {
    return await response.json()
  } catch {
    return null
  }
}
