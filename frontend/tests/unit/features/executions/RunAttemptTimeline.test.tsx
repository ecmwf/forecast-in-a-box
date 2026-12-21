/*
 * (C) Copyright 2026- ECMWF and individual contributors.
 *
 * This software is licensed under the terms of the Apache Licence Version 2.0
 * which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
 * In applying this licence, ECMWF does not waive the privileges and immunities
 * granted to it by virtue of its status as an intergovernmental organisation nor
 * does it submit to any jurisdiction.
 */

import { HttpResponse, http } from 'msw'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { worker } from '@tests/test-extend'
import { renderWithProviders } from '@tests/utils/render'
import type { JobExecutionDetail } from '@/api/types/job.types'
import { API_ENDPOINTS } from '@/api/endpoints'
import { RunAttemptTimeline } from '@/features/executions/components/RunAttemptTimeline'

const requested: Array<number> = []

// Attempt n started 10 min after n-1 and ran 90 s; every third one failed.
function serveAttempts() {
  worker.use(
    http.get(API_ENDPOINTS.job.get, ({ request }) => {
      const n = Number(new URL(request.url).searchParams.get('attempt_count'))
      requested.push(n)
      const start = Date.UTC(2026, 8, 25, 8, 0) + n * 600_000
      return HttpResponse.json({
        run_id: 'run-1',
        attempt_count: n,
        status: n % 3 === 0 ? 'failed' : 'completed',
        created_at: new Date(start).toISOString(),
        updated_at: new Date(start + 90_000).toISOString(),
        blueprint_id: 'bp',
        blueprint_version: 1,
        error: null,
        progress: '100',
        cascade_job_id: null,
        lost_task_ids: {},
        outputs: null,
      })
    }),
  )
}

// The latest attempt as the page hands it over; it is not fetched again.
const latest = (n: number): JobExecutionDetail => ({
  run_id: 'run-1',
  attempt_count: n,
  status: n % 3 === 0 ? 'failed' : 'completed',
  created_at: new Date(Date.UTC(2026, 8, 25, 8, 0) + n * 600_000).toISOString(),
  updated_at: new Date(
    Date.UTC(2026, 8, 25, 8, 0) + n * 600_000 + 90_000,
  ).toISOString(),
  blueprint_id: 'bp',
  blueprint_version: 1,
  error: null,
  progress: '100',
  cascade_job_id: null,
  lost_task_ids: {},
  outputs: null,
})

describe('RunAttemptTimeline', () => {
  beforeEach(() => {
    requested.length = 0
    serveAttempts()
  })

  it('renders nothing for a single attempt', async () => {
    const screen = await renderWithProviders(
      <RunAttemptTimeline
        jobId="run-1"
        latest={latest(1)}
        viewed={1}
        onSelect={() => {}}
      />,
    )
    await new Promise((r) => setTimeout(r, 200))
    expect(screen.container.textContent).toBe('')
    expect(requested).toEqual([])
  })

  it('shows the count and failures on one line for a few attempts', async () => {
    const screen = await renderWithProviders(
      <RunAttemptTimeline
        jobId="run-1"
        latest={latest(3)}
        viewed={3}
        onSelect={() => {}}
      />,
    )
    await expect
      .element(screen.getByRole('button', { name: /3 attempts\s*· 1 failed/ }))
      .toBeVisible()
  })

  it('fetches the four attempts before the latest until the history is opened', async () => {
    const screen = await renderWithProviders(
      <RunAttemptTimeline
        jobId="run-1"
        latest={latest(12)}
        viewed={12}
        onSelect={() => {}}
      />,
    )
    const trigger = screen.getByRole('button', { name: /12 attempts/ })
    await expect.element(trigger).toBeVisible()
    await expect.element(screen.getByText('+7')).toBeInTheDocument()
    // The latest attempt comes from the page: no second request for it.
    expect([...new Set(requested)].sort((a, b) => a - b)).toEqual([
      8, 9, 10, 11,
    ])

    await trigger.click()
    await expect.element(screen.getByText('Attempt 1')).toBeInTheDocument()
    const entries = screen
      .getByRole('listitem')
      .all()
      .map((li) => li.element().textContent)
    expect(entries[0]).toMatch(/^Attempt 12 · Failed.*1 m 30 s$/)
    await expect
      .element(screen.getByRole('button', { name: /12 attempts\s*· 4 failed/ }))
      .toBeVisible()
  })

  it('selects an attempt from its chip and from the history', async () => {
    const onSelect = vi.fn()
    const screen = await renderWithProviders(
      <RunAttemptTimeline
        jobId="run-1"
        latest={latest(3)}
        viewed={3}
        onSelect={onSelect}
      />,
    )
    await screen.getByRole('button', { name: 'Show attempt 2' }).click()
    expect(onSelect).toHaveBeenLastCalledWith(2)

    await screen.getByRole('button', { name: /3 attempts/ }).click()
    await screen.getByRole('button', { name: /Attempt 1 · Completed/ }).click()
    expect(onSelect).toHaveBeenLastCalledWith(1)
  })

  it('names the attempt on screen and offers the way back', async () => {
    const onSelect = vi.fn()
    const screen = await renderWithProviders(
      <RunAttemptTimeline
        jobId="run-1"
        latest={latest(3)}
        viewed={2}
        onSelect={onSelect}
      />,
    )
    await expect
      .element(screen.getByRole('button', { name: 'Viewing attempt 2 of 3' }))
      .toBeVisible()
    await expect
      .element(screen.getByRole('button', { name: 'Show attempt 2' }))
      .toHaveAttribute('aria-pressed', 'true')
    await screen.getByRole('button', { name: 'Back to latest' }).click()
    expect(onSelect).toHaveBeenLastCalledWith(3)
  })

  it('keeps the way back out of reach on the latest attempt', async () => {
    const screen = await renderWithProviders(
      <RunAttemptTimeline
        jobId="run-1"
        latest={latest(3)}
        viewed={3}
        onSelect={() => {}}
      />,
    )
    await expect
      .element(screen.getByRole('button', { name: /3 attempts/ }))
      .toBeVisible()
    // No app CSS in unit tests: the class is what hides it.
    await expect
      .element(screen.getByText('Back to latest'))
      .toHaveClass('invisible')
  })

  it('ends loading and says so when an attempt is gone', async () => {
    worker.use(
      http.get(API_ENDPOINTS.job.get, ({ request }) => {
        const n = new URL(request.url).searchParams.get('attempt_count')
        if (n !== '2') return undefined
        return HttpResponse.json({ detail: 'gone' }, { status: 404 })
      }),
    )
    const screen = await renderWithProviders(
      <RunAttemptTimeline
        jobId="run-1"
        latest={latest(4)}
        viewed={4}
        onSelect={() => {}}
      />,
    )
    await screen.getByRole('button', { name: /4 attempts/ }).click()
    await expect
      .element(screen.getByText('1 attempt is no longer available'))
      .toBeVisible()
    expect(screen.getByText('Loading...').query()).toBeNull()
    expect(
      screen.getByRole('button', { name: 'Show attempt 2' }).query(),
    ).toBeNull()
  })
})
