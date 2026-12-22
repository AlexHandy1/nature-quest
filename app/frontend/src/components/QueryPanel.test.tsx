import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { vi, test, expect } from 'vitest'
import QueryPanel, { GENERIC_ERROR_MESSAGE } from './QueryPanel'

function baseProps(overrides = {}) {
  return {
    query: '',
    onQueryChange: vi.fn(),
    loading: false,
    result: null,
    onSubmit: vi.fn((event) => event.preventDefault()),
    ...overrides,
  }
}

function renderPanel(overrides = {}) {
  const props = baseProps(overrides)
  render(<QueryPanel {...props} />)
  return props
}

test('renders the label, input, and submit button', () => {
  renderPanel()

  expect(
    screen.getByLabelText('What would you want to see on a walk?')
  ).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /create walk/i })).toBeInTheDocument()
})

test('calls onSubmit when the form is submitted', async () => {
  const user = userEvent.setup()
  const props = renderPanel({ query: 'birds' })

  await user.click(screen.getByRole('button', { name: /create walk/i }))

  expect(props.onSubmit).toHaveBeenCalledTimes(1)
})

test('calls onQueryChange as the user types', async () => {
  const user = userEvent.setup()
  const props = renderPanel()

  await user.type(screen.getByLabelText('What would you want to see on a walk?'), 'b')

  expect(props.onQueryChange).toHaveBeenCalledWith('b')
})

test('disables the input and button and shows a loading message while searching', () => {
  renderPanel({ loading: true })

  expect(screen.getByRole('button', { name: /searching/i })).toBeDisabled()
  expect(screen.getByLabelText('What would you want to see on a walk?')).toBeDisabled()
  expect(screen.getByText(/searching for species in your area/i)).toBeInTheDocument()
})

test('shows the outcome message for a non-resolved outcome', () => {
  renderPanel({
    result: { outcome: 'unresolved', message: "couldn't match that" },
  })

  expect(screen.getByText("couldn't match that")).toBeInTheDocument()
  expect(screen.queryByRole('list')).not.toBeInTheDocument()
})

test.each([
  ['rate_limited', 'Slow down a moment.'],
  ['daily_limit_reached', "That's all for today."],
  ['unresolved', "Couldn't match that."],
  ['no_results', 'Nothing found here.'],
])('the %s outcome renders its plain message', (outcome, message) => {
  renderPanel({ result: { outcome, message } })

  expect(screen.getByText(message)).toBeInTheDocument()
})

test('a stale result is hidden while a new query is loading', () => {
  renderPanel({
    loading: true,
    result: { outcome: 'unresolved', message: 'last time it was unresolved' },
  })

  expect(screen.getByText(/searching for species in your area/i)).toBeInTheDocument()
  expect(screen.queryByText(/last time it was unresolved/i)).not.toBeInTheDocument()
})

test('hides the outcome message for a resolved outcome — results speak for themselves', () => {
  renderPanel({
    result: { outcome: 'resolved', message: 'Early preview message' },
  })

  expect(screen.queryByText('Early preview message')).not.toBeInTheDocument()
})

test('keeps the form enabled and resubmittable after a resolved result', () => {
  renderPanel({
    result: { outcome: 'resolved', message: 'ok' },
    loading: false,
  })

  expect(screen.getByLabelText('What would you want to see on a walk?')).not.toBeDisabled()
  expect(screen.getByRole('button', { name: /create walk/i })).not.toBeDisabled()
})

test('keeps the form enabled and resubmittable after a non-resolved outcome', () => {
  renderPanel({
    result: { outcome: 'unresolved', message: "couldn't match that" },
    loading: false,
  })

  expect(screen.getByLabelText('What would you want to see on a walk?')).not.toBeDisabled()
  expect(screen.getByRole('button', { name: /create walk/i })).not.toBeDisabled()
})

test.each(['invalid_request', 'internal_error', 'error'] as const)(
  'renders the %s outcome with error styling and its message',
  (outcome) => {
    renderPanel({ result: { outcome, message: 'Something went wrong here.' } })

    expect(screen.getByText('Something went wrong here.')).toHaveClass('form-message--error')
  }
)

test('an unknown outcome with no message still renders a non-empty error', () => {
  renderPanel({ result: { outcome: 'something_new', message: '' } })

  const message = screen.getByText(GENERIC_ERROR_MESSAGE)
  expect(message).toHaveClass('form-message--error')
})
