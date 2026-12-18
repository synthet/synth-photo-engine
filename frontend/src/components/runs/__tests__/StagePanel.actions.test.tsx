/** @vitest-environment jsdom */
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, screen, fireEvent, cleanup, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { StagePanel } from '@/components/runs/StagePanel'
import { runsApi } from '@/api/runs'
import { ApiError } from '@/api/client'
import { RUNS_QUERY_ROOT, runDetailQueryKey, runStagesQueryKey } from '@/queryKeys/runs'
import type { Stage } from '@/types/api'

vi.mock('@/api/runs', () => ({
  runsApi: {
    retryStage: vi.fn(),
    skipStage: vi.fn(),
    cancel: vi.fn(),
    getSteps: vi.fn(),
    getWorkItems: vi.fn(),
  },
}))

const stage = (state: string) => ({ phase_code: 'scoring', state }) as unknown as Stage

function renderPanel(state: string) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  const invalidate = vi.spyOn(qc, 'invalidateQueries')
  render(
    <QueryClientProvider client={qc}>
      <MemoryRouter>
        <StagePanel runId={5} stage={stage(state)} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
  return invalidate
}

describe('StagePanel stage actions', () => {
  beforeEach(() => {
    vi.mocked(runsApi.getSteps).mockResolvedValue([])
  })
  afterEach(() => {
    cleanup()
    vi.clearAllMocks()
  })

  it('shows the reason when a Re-run is refused', async () => {
    vi.mocked(runsApi.retryStage).mockRejectedValue(
      new ApiError(409, JSON.stringify({ detail: "Nothing to re-run: stage 'scoring' has no stale or missing work" })),
    )
    renderPanel('completed')
    fireEvent.click(screen.getByRole('button', { name: /re-run/i }))
    expect(await screen.findByRole('alert')).toHaveTextContent("Nothing to re-run: stage 'scoring'")
  })

  it('shows the reason when a Skip is refused', async () => {
    vi.mocked(runsApi.skipStage).mockRejectedValue(
      new ApiError(409, JSON.stringify({ detail: 'Invalid manual transition of delegated work; control the child run' })),
    )
    renderPanel('failed')
    fireEvent.click(screen.getByRole('button', { name: /skip/i }))
    expect(await screen.findByRole('alert')).toHaveTextContent('control the child run')
  })

  it('refreshes the run itself after a successful Re-run', async () => {
    vi.mocked(runsApi.retryStage).mockResolvedValue(undefined)
    const invalidate = renderPanel('completed')
    fireEvent.click(screen.getByRole('button', { name: /re-run/i }))
    await waitFor(() => expect(invalidate).toHaveBeenCalledWith({ queryKey: runDetailQueryKey(5) }))
    expect(invalidate).toHaveBeenCalledWith({ queryKey: runStagesQueryKey(5) })
    expect(invalidate).toHaveBeenCalledWith({ queryKey: RUNS_QUERY_ROOT })
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('clears a refusal when another stage is selected', async () => {
    vi.mocked(runsApi.retryStage).mockRejectedValue(
      new ApiError(409, JSON.stringify({ detail: "Nothing to re-run: stage 'scoring' has no stale or missing work" })),
    )
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
    const panel = (s: Stage) => (
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <StagePanel runId={5} stage={s} />
        </MemoryRouter>
      </QueryClientProvider>
    )
    // RunDetailPage reuses one panel for every stage, so switch stages with a rerender.
    const { rerender } = render(panel(stage('completed')))
    fireEvent.click(screen.getByRole('button', { name: /re-run/i }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Nothing to re-run')
    rerender(panel({ phase_code: 'tagging', state: 'completed' } as unknown as Stage))
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull())
  })
})
