/*
 * (C) Copyright 2026- ECMWF and individual contributors.
 *
 * This software is licensed under the terms of the Apache Licence Version 2.0
 * which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
 * In applying this licence, ECMWF does not waive the privileges and immunities
 * granted to it by virtue of its status as an intergovernmental organisation nor
 * does it submit to any jurisdiction.
 */

/**
 * StoredOutputsCard Integration Tests
 *
 * Exercises the disk-written-sink card against the MSW job + lens handlers:
 * - rows derive from GribSink marker outputs (one per sink block, deduped
 *   across that sink's tasks) with the directory resolved from the payload
 * - unavailable markers hide the WMS action
 * - Visualise navigates to /visualise with the output pinned solo
 * - Start WMS server boots the lens on the resolved directory → poll until
 *   running → Copy + Stop controls appear → Stop tears it down
 */

import { useEffect, useState } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { userEvent } from 'vitest/browser'
import { render } from 'vitest-browser-react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { I18nextProvider } from 'react-i18next'
import {
  Outlet,
  RouterProvider,
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
} from '@tanstack/react-router'
import {
  injectMockLens,
  listMockLenses,
  resetLensState,
} from '@tests/../mocks/data/lens.data'
import {
  getExecution,
  injectMockExecution,
  resetJobsState,
  setMockGribDir,
} from '@tests/../mocks/data/job.data'
import type { ReactNode } from 'react'
import type { JobStatus, RunOutputs } from '@/api/types/job.types'
import type { LensInstanceDetailResponse } from '@/api/types/lens.types'
import { StoredOutputsCard } from '@/features/executions/components/StoredOutputsCard'
import { useExecutionHoverStore } from '@/features/executions/stores/executionHoverStore'
import { lensOwner } from '@/features/visualise/lens-owners'
import { showToast } from '@/lib/toast'
import i18n from '@/lib/i18n'
import { useConfigStore } from '@/stores/configStore'

// Matches the job-completed-001 seed: its `task-out-grib` marker output's
// payload resolves to /data/output/job-completed-001_1 (mockBlobForOutput).
const GRIB_DIR = { mime_type: 'text/plain', url_dataformat: 'gribdir' } as const

const outputsWithMarkers: RunOutputs = {
  'task-out-1': {
    mime_type: 'image/png',
    original_block: 'sink_temperature_map',
    is_available: true,
  },
  // Two marker tasks of the same sink block — must collapse into one row.
  'task-out-grib': {
    ...GRIB_DIR,
    original_block: 'block_sink_1',
    is_available: true,
  },
  'task-out-grib-2': {
    ...GRIB_DIR,
    original_block: 'block_sink_1',
    is_available: true,
  },
}

/** Clears the run selection on mount, as the run page does. */
function ResettingPage({ children }: { children: ReactNode }) {
  const reset = useExecutionHoverStore((s) => s.resetExecutionSelection)
  useEffect(() => reset(), [reset])
  return children
}

async function renderCard(
  outputs: RunOutputs | null,
  runName?: string,
  status: JobStatus = 'completed',
  {
    inRunPage = false,
    earlierAttempt = false,
  }: { inRunPage?: boolean; earlierAttempt?: boolean } = {},
) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  })
  // Lets a test hand the mounted card new outputs, as a run poll does.
  const live = { setOutputs: (_next: RunOutputs | null) => {} }
  // Memory router: the card renders at '/', Visualise navigates away.
  const rootRoute = createRootRoute({ component: () => <Outlet /> })
  const indexRoute = createRoute({
    getParentRoute: () => rootRoute,
    path: '/',
    component: () => {
      const [current, setCurrent] = useState(outputs)
      useEffect(() => {
        live.setOutputs = setCurrent
      }, [])
      const card = (
        <StoredOutputsCard
          jobId="job-completed-001"
          status={status}
          attempt={1}
          earlierAttempt={earlierAttempt}
          outputs={current}
          runName={runName}
        />
      )
      return inRunPage ? <ResettingPage>{card}</ResettingPage> : card
    },
  })
  const visualiseRoute = createRoute({
    getParentRoute: () => rootRoute,
    path: '/visualise',
    component: () => null,
  })
  const router = createRouter({
    routeTree: rootRoute.addChildren([indexRoute, visualiseRoute]),
    history: createMemoryHistory({ initialEntries: ['/'] }),
  })
  const screen = await render(
    <QueryClientProvider client={queryClient}>
      <I18nextProvider i18n={i18n}>
        <RouterProvider router={router} />
      </I18nextProvider>
    </QueryClientProvider>,
  )
  return {
    screen,
    router,
    setOutputs: (next: RunOutputs | null) => live.setOutputs(next),
  }
}

beforeEach(() => {
  resetJobsState()
  resetLensState()
  useExecutionHoverStore.getState().resetExecutionSelection()
  useExecutionHoverStore.setState({
    compareSides: null,
    compareSidesShown: false,
  })
})

afterEach(() => {
  vi.restoreAllMocks()
})

/** A running server on the job-completed-001 GRIB folder. */
function runningLens(id: string): LensInstanceDetailResponse {
  return {
    lens_instance_id: id,
    status: 'running',
    lens_name: 'skinnyWMS',
    lens_params: { local_path: '/data/output/job-completed-001_1' },
    ports: [54300],
  }
}

describe('StoredOutputsCard', () => {
  it('renders one row per sink block and resolves the directory from the payload', async () => {
    const { screen } = await renderCard(outputsWithMarkers)
    await expect.element(screen.getByText('job-completed-001_1')).toBeVisible()
    // Two marker tasks, one sink block — exactly one row.
    expect(screen.getByText('block_sink_1').elements()).toHaveLength(1)
    // Non-marker outputs are not listed.
    expect(screen.getByText('sink_temperature_map').elements()).toHaveLength(0)
    // The folder carries the run ID: not shared.
    expect(
      screen.getByText('Folder shared with other runs').elements(),
    ).toHaveLength(0)
  })

  it('rings the selected sink and fades the others while a block is selected', async () => {
    const { screen } = await renderCard({
      ...outputsWithMarkers,
      'task-out-grib-b': {
        ...GRIB_DIR,
        original_block: 'block_sink_2',
        is_available: true,
      },
    })
    // The compare bar repeats the titles; the rows come first.
    const row = (title: string) =>
      screen.getByText(title).first().element().closest('li')
    await expect.element(screen.getByText('block_sink_2').first()).toBeVisible()
    for (const title of ['block_sink_1', 'block_sink_2']) {
      expect(row(title)?.className).not.toContain('opacity-40')
      expect(row(title)?.className).not.toContain('ring-2')
    }

    useExecutionHoverStore.getState().setSelectedBlockId('block_sink_2')
    await expect
      .poll(() => row('block_sink_1')?.className)
      .toContain('opacity-40')
    expect(row('block_sink_1')?.className).not.toContain('ring-2')
    expect(row('block_sink_2')?.className).toContain('ring-2')
    expect(row('block_sink_2')?.className).not.toContain('opacity-40')

    useExecutionHoverStore.getState().setSelectedBlockId(null)
    await expect
      .poll(() => row('block_sink_1')?.className)
      .not.toContain('opacity-40')
    expect(row('block_sink_2')?.className).not.toContain('ring-2')
  })

  it('lists fetchable markers', async () => {
    const { screen } = await renderCard({
      'task-out-grib': {
        ...GRIB_DIR,
        fetchable: true,
        original_block: 'block_sink_1',
        is_available: true,
      },
    })
    await expect.element(screen.getByText('job-completed-001_1')).toBeVisible()
    await expect
      .element(screen.getByRole('button', { name: 'Visualise' }))
      .toBeVisible()
  })

  it('warns on a sink whose fields the map server cannot all show', async () => {
    const { screen } = await renderCard({
      'task-out-grib': {
        ...GRIB_DIR,
        skinnywms_issue: 'offending dimension: number, time',
        original_block: 'block_sink_1',
        is_available: true,
      },
      'task-out-grib-b': {
        ...GRIB_DIR,
        original_block: 'block_sink_2',
        is_available: true,
      },
    })
    const warning = screen.getByRole('button', {
      name: 'Map shows only some of these fields',
    })
    await expect.element(warning).toBeVisible()
    expect(warning.elements()).toHaveLength(1)
    // Keyboard focus opens the details.
    ;(warning.element() as HTMLElement).focus()
    await expect
      .element(screen.getByText('offending dimension: number, time'))
      .toBeVisible()
  })

  it('flags a folder without the run ID as shared with other runs', async () => {
    setMockGribDir('job-completed-001', '/data/output/latest')
    const { screen } = await renderCard(outputsWithMarkers)
    await expect.element(screen.getByText('latest')).toBeVisible()
    const note = screen.getByRole('button', {
      name: 'Folder shared with other runs',
    })
    await expect.element(note).toBeVisible()
    ;(note.element() as HTMLElement).focus()
    await expect
      .element(screen.getByText(/^Other runs write here too/))
      .toBeVisible()
  })

  it('renders nothing without marker outputs', async () => {
    const { screen } = await renderCard({
      'task-out-1': {
        mime_type: 'image/png',
        original_block: 'sink_temperature_map',
        is_available: true,
      },
    })
    expect(screen.getByText('Stored outputs').elements()).toHaveLength(0)
  })

  it('shows no WMS action while the marker output is unavailable', async () => {
    const { screen } = await renderCard({
      'task-out-grib': {
        ...GRIB_DIR,
        original_block: 'block_sink_1',
        is_available: false,
      },
    })
    await expect
      .element(screen.getByText('File not yet written by the run'))
      .toBeVisible()
    // No server controls until the files are generated.
    expect(
      screen.getByRole('button', { name: /start wms server/i }).elements(),
    ).toHaveLength(0)
  })

  it('holds lens actions until the sink has written every file', async () => {
    const writing: RunOutputs = {
      ...outputsWithMarkers,
      'task-out-grib-2': {
        ...outputsWithMarkers['task-out-grib-2'],
        is_available: false,
      },
    }
    const { screen } = await renderCard(writing, undefined, 'running')
    await expect.element(screen.getByText('job-completed-001_1')).toBeVisible()
    await expect.element(screen.getByText('1 of 2 files written')).toBeVisible()
    await expect
      .element(screen.getByRole('button', { name: /^visualise$/i }))
      .toBeDisabled()
    await expect
      .element(screen.getByRole('button', { name: /start wms server/i }))
      .toBeDisabled()
  })

  it('enables lens actions once the run ends, even with a file missing', async () => {
    const partial: RunOutputs = {
      ...outputsWithMarkers,
      'task-out-grib-2': {
        ...outputsWithMarkers['task-out-grib-2'],
        is_available: false,
      },
    }
    const { screen } = await renderCard(partial, undefined, 'failed')
    await expect.element(screen.getByText('2 files')).toBeVisible()
    await expect
      .element(screen.getByRole('button', { name: /^visualise$/i }))
      .toBeEnabled()
  })

  it('disables lens actions when SkinnyWMS is not installed on the server', async () => {
    resetLensState({ skinnyWmsInstalled: false })
    const { screen } = await renderCard(outputsWithMarkers)
    // Rows still render (the path is useful information on its own) …
    await expect.element(screen.getByText('job-completed-001_1')).toBeVisible()
    // … but the Start WMS action is disabled with an explanatory title.
    const startButton = screen.getByRole('button', {
      name: /start wms server/i,
    })
    await expect.element(startButton).toBeDisabled()
    await expect
      .element(startButton)
      .toHaveAttribute('title', expect.stringContaining('not available'))
    await expect
      .element(screen.getByRole('button', { name: /^visualise$/i }))
      .toBeDisabled()
  })

  it('Start WMS server boots the lens; Copy/Stop appear; Stop tears it down', async () => {
    const { screen } = await renderCard(outputsWithMarkers)
    // Wait for the payload-resolved directory (enables the Start button).
    await expect.element(screen.getByText('job-completed-001_1')).toBeVisible()

    await screen.getByRole('button', { name: /start wms server/i }).click()

    // Once running, Copy + Stop replace the Start button.
    await expect
      .element(screen.getByRole('button', { name: /copy wms url/i }))
      .toBeVisible()
    expect(listMockLenses()).toHaveLength(1)
    expect(listMockLenses()[0].status).toBe('running')
    // The lens serves the run-private directory from the payload.
    expect(listMockLenses()[0].lens_params.local_path).toBe(
      '/data/output/job-completed-001_1',
    )
    // Recorded as this run attempt's lens.
    expect(lensOwner(listMockLenses()[0].lens_instance_id)).toBe(
      'job-completed-001#1',
    )

    // Copy writes the WMS URL to the clipboard (no throw).
    await screen.getByRole('button', { name: /copy wms url/i }).click()

    // Stop tears the server down and restores the Start button.
    await screen.getByRole('button', { name: /stop wms server/i }).click()
    await expect
      .element(screen.getByRole('button', { name: /start wms server/i }))
      .toBeVisible()
    await expect.poll(() => listMockLenses()).toHaveLength(0)
  })

  it('adopts a server already running on its folder', async () => {
    // A fresh mount: the server was started elsewhere or before a reload.
    injectMockLens(runningLens('lens-earlier'))
    const { screen } = await renderCard(outputsWithMarkers)
    await expect
      .element(screen.getByRole('button', { name: /copy wms url/i }))
      .toBeVisible()
    await expect
      .element(screen.getByRole('button', { name: /start wms server/i }))
      .not.toBeInTheDocument()
  })

  it('stops adopted duplicates one by one without a failure toast', async () => {
    const error = vi.spyOn(showToast, 'error')
    injectMockLens(runningLens('lens-1'))
    injectMockLens(runningLens('lens-2'))
    const { screen } = await renderCard(outputsWithMarkers)
    const stopButton = screen.getByRole('button', { name: /stop wms server/i })

    await stopButton.click()
    await expect.poll(() => listMockLenses()).toHaveLength(1)
    // The second server takes over the row.
    await expect.element(stopButton).toBeEnabled()
    await stopButton.click()
    await expect
      .element(screen.getByRole('button', { name: /start wms server/i }))
      .toBeVisible()
    await expect.poll(() => listMockLenses()).toHaveLength(0)
    expect(error).not.toHaveBeenCalled()
  })

  it('Visualise opens /visualise with the output pinned as a single view', async () => {
    const { screen, router } = await renderCard(outputsWithMarkers)
    await expect.element(screen.getByText('job-completed-001_1')).toBeVisible()

    await screen.getByRole('button', { name: /^visualise$/i }).click()
    await expect.poll(() => router.state.location.pathname).toBe('/visualise')
    expect(router.state.location.search).toEqual({
      a: 'run:job-completed-001~task-out-grib',
      b: 'off',
    })
  })
})

describe('StoredOutputsCard zip download', () => {
  const FETCHABLE = { ...GRIB_DIR, fetchable: true } as const
  const fetchableOutputs: RunOutputs = {
    'task-out-grib': {
      ...FETCHABLE,
      original_block: 'block_sink_1',
      is_available: true,
    },
  }
  const ZIP_URL =
    '/api/v1/run/outputZipped?run_id=job-completed-001&dataset_id=task-out-grib'

  afterEach(() => {
    vi.restoreAllMocks()
    useConfigStore.getState().resetConfig()
  })

  it('hands the zip URL to the browser download', async () => {
    const hrefs: Array<string> = []
    vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      hrefs.push(this.href)
    })
    const { screen } = await renderCard(fetchableOutputs)
    await expect.element(screen.getByText('job-completed-001_1')).toBeVisible()

    await screen.getByRole('button', { name: 'Download .zip' }).click()
    expect(hrefs).toHaveLength(1)
    expect(hrefs[0]).toContain(ZIP_URL)
  })

  it('offers no zip for markers the backend cannot zip', async () => {
    const { screen } = await renderCard(outputsWithMarkers)
    await expect
      .element(screen.getByRole('button', { name: /^visualise$/i }))
      .toBeVisible()
    expect(
      screen.getByRole('button', { name: 'Download .zip' }).elements(),
    ).toHaveLength(0)
  })

  it('holds the zip until the sink has written every file', async () => {
    const writing: RunOutputs = {
      ...fetchableOutputs,
      'task-out-grib-2': {
        ...FETCHABLE,
        original_block: 'block_sink_1',
        is_available: false,
      },
    }
    const { screen } = await renderCard(writing, undefined, 'running')
    await expect.element(screen.getByText('1 of 2 files written')).toBeVisible()
    await expect
      .element(screen.getByRole('button', { name: 'Download .zip' }))
      .toBeDisabled()
    await expect
      .element(screen.getByRole('button', { name: 'More download options' }))
      .toBeDisabled()
  })

  it('copies a curl command without sign-in', async () => {
    const writeText = vi
      .spyOn(navigator.clipboard, 'writeText')
      .mockResolvedValue()
    const { screen } = await renderCard(fetchableOutputs)
    await expect.element(screen.getByText('job-completed-001_1')).toBeVisible()

    await screen.getByRole('button', { name: 'More download options' }).click()
    await screen
      .getByRole('menuitem', { name: /^Copy download command/ })
      .click()
    await expect.poll(() => writeText.mock.calls.length).toBe(1)
    const copied = writeText.mock.calls[0][0]
    expect(copied.startsWith('curl -fOJ "http')).toBe(true)
    expect(copied).toContain(ZIP_URL)
  })

  it('copies the plain link when signed in', async () => {
    useConfigStore.getState().setConfig(
      {
        language_iso639_1: 'en',
        authType: 'authenticated',
        loginEndpoint: null,
      },
      'api',
    )
    const writeText = vi
      .spyOn(navigator.clipboard, 'writeText')
      .mockResolvedValue()
    const { screen } = await renderCard(fetchableOutputs)
    await expect.element(screen.getByText('job-completed-001_1')).toBeVisible()

    await screen.getByRole('button', { name: 'More download options' }).click()
    await screen.getByRole('menuitem', { name: /^Copy download link/ }).click()
    await expect.poll(() => writeText.mock.calls.length).toBe(1)
    const copied = writeText.mock.calls[0][0]
    expect(copied.startsWith('http')).toBe(true)
    expect(copied).toContain(ZIP_URL)
  })
})

describe('StoredOutputsCard compare', () => {
  const RUN = 'job-completed-001'
  const marker = (block: string, available = true) => ({
    ...GRIB_DIR,
    original_block: block,
    is_available: available,
  })
  const twoSinks: RunOutputs = {
    'task-out-grib': marker('block_sink_1'),
    'task-out-grib-b': marker('block_sink_2'),
  }

  /** Give the seeded run two more GRIB sinks the result endpoint can serve. */
  function seedMoreSinks() {
    const exec = getExecution(RUN)
    if (!exec) throw new Error('seed run missing')
    injectMockExecution({
      ...exec,
      outputs: {
        ...exec.outputs,
        'task-out-grib-b': marker('block_sink_2'),
        'task-out-grib-c': marker('block_sink_3'),
      },
    })
  }

  function separateFolders() {
    setMockGribDir(RUN, `/data/output/${RUN}_1/AIFS`, 'task-out-grib')
    setMockGribDir(RUN, `/data/output/${RUN}_1/IFS`, 'task-out-grib-b')
  }

  type Screen = Awaited<ReturnType<typeof renderCard>>['screen']
  // An anchor with the button role once the pair is ready, so it opens in a new tab too.
  const compareButton = (screen: Screen) =>
    screen.getByRole('button', { name: 'Compare', exact: true })

  beforeEach(seedMoreSinks)

  it('keeps the map links off for an earlier attempt, with the reason', async () => {
    const { screen, router } = await renderCard(
      twoSinks,
      undefined,
      'completed',
      { earlierAttempt: true },
    )
    await expect
      .element(
        screen.getByText(
          'The map reads the latest attempt only. Go back to the latest attempt to compare.',
        ),
      )
      .toBeVisible()
    await expect.element(compareButton(screen)).toBeDisabled()
    const visualise = screen.getByRole('button', { name: 'Visualise' }).first()
    await expect.element(visualise).toHaveAttribute('aria-disabled', 'true')
    ;(visualise.element() as HTMLElement).click()
    expect(router.state.location.pathname).toBe('/')
  })
  it('offers no comparison for a single GRIB output', async () => {
    const { screen } = await renderCard(outputsWithMarkers)
    await expect.element(screen.getByText('job-completed-001_1')).toBeVisible()
    expect(
      screen.getByRole('group', { name: 'Compare on the map' }).elements(),
    ).toHaveLength(0)
  })

  it('opens two outputs in separate folders side by side', async () => {
    separateFolders()
    const { screen, router } = await renderCard(twoSinks)
    // Folder names label the sides once they differ, on the bar and the rows.
    await expect.element(screen.getByLabelText('A: AIFS')).toBeVisible()
    await expect.element(screen.getByLabelText('B: IFS')).toBeVisible()
    const row = (side: string) =>
      screen.getByLabelText(side, { exact: true }).element().closest('li')
    expect(row('Side A')?.textContent).toContain('AIFSblock_sink_1')
    expect(row('Side B')?.textContent).toContain('IFSblock_sink_2')
    expect(
      screen
        .getByText('Folder shared with another output of this run')
        .elements(),
    ).toHaveLength(0)

    // A real link: it can be opened in a new tab.
    expect(compareButton(screen).element().getAttribute('href')).toContain(
      '/visualise?',
    )
    await compareButton(screen).click()
    await expect.poll(() => router.state.location.pathname).toBe('/visualise')
    expect(router.state.location.search).toEqual({
      a: `run:${RUN}~task-out-grib`,
      b: `run:${RUN}~task-out-grib-b`,
    })
  })

  it('swaps the sides', async () => {
    separateFolders()
    const { screen, router } = await renderCard(twoSinks)
    await expect.element(screen.getByLabelText('A: AIFS')).toBeVisible()

    await screen.getByRole('button', { name: 'Swap sides' }).click()
    await expect.element(screen.getByLabelText('A: IFS')).toBeVisible()
    await compareButton(screen).click()
    await expect.poll(() => router.state.location.pathname).toBe('/visualise')
    expect(router.state.location.search).toEqual({
      a: `run:${RUN}~task-out-grib-b`,
      b: `run:${RUN}~task-out-grib`,
    })
  })

  it('tells the graph which sinks are on which side', async () => {
    separateFolders()
    const sides = () => useExecutionHoverStore.getState().compareSides
    const { screen } = await renderCard(twoSinks)
    await expect.poll(sides).toEqual({ a: 'block_sink_1', b: 'block_sink_2' })

    await screen.getByRole('button', { name: 'Swap sides' }).click()
    await expect.poll(sides).toEqual({ a: 'block_sink_2', b: 'block_sink_1' })

    // Nothing to mark once the card is gone.
    await screen.unmount()
    expect(sides()).toBeNull()
  })

  it('keeps the graph sides when the run page clears its selection on mount', async () => {
    separateFolders()
    const sides = () => useExecutionHoverStore.getState().compareSides
    const { screen } = await renderCard(twoSinks, undefined, 'completed', {
      inRunPage: true,
    })
    await expect.element(screen.getByLabelText('A: AIFS')).toBeVisible()
    expect(sides()).toEqual({ a: 'block_sink_1', b: 'block_sink_2' })
  })

  it('marks no side on the graph for a single output', async () => {
    const { screen } = await renderCard(outputsWithMarkers)
    await expect.element(screen.getByText('job-completed-001_1')).toBeVisible()
    expect(useExecutionHoverStore.getState().compareSides).toBeNull()
  })

  it('refuses two outputs in one folder and flags both rows', async () => {
    const { screen } = await renderCard(twoSinks)
    await expect
      .element(screen.getByText('Both outputs are in the same folder'))
      .toBeVisible()
    await expect.element(compareButton(screen)).toBeDisabled()
    await expect
      .poll(
        () =>
          screen
            .getByText('Folder shared with another output of this run')
            .elements().length,
      )
      .toBe(2)
  })

  it('waits until both outputs are written', async () => {
    separateFolders()
    const { screen } = await renderCard(
      { ...twoSinks, 'task-out-grib-b': marker('block_sink_2', false) },
      undefined,
      'running',
    )
    await expect
      .element(screen.getByText('Available once both outputs are written.'))
      .toBeVisible()
    await expect.element(compareButton(screen)).toBeDisabled()
  })

  it('reports an output the finished run never wrote', async () => {
    separateFolders()
    const { screen } = await renderCard({
      ...twoSinks,
      'task-out-grib-b': marker('block_sink_2', false),
    })
    await expect
      .element(screen.getByText('An output is no longer available.'))
      .toBeVisible()
    await expect.element(compareButton(screen)).toBeDisabled()
  })

  it('holds the comparison when SkinnyWMS is not installed', async () => {
    resetLensState({ skinnyWmsInstalled: false })
    separateFolders()
    const { screen } = await renderCard(twoSinks)
    await expect
      .element(screen.getByText('The map server (SkinnyWMS) is not installed.'))
      .toBeVisible()
    await expect.element(compareButton(screen)).toBeDisabled()
  })

  it('reports a folder that could not be read', async () => {
    setMockGribDir(RUN, `/data/output/${RUN}_1/AIFS`, 'task-out-grib')
    // The run records no such output, so the folder lookup fails.
    const { screen } = await renderCard({
      'task-out-grib': marker('block_sink_1'),
      'task-out-grib-gone': marker('block_sink_2'),
    })
    await expect
      .element(screen.getByText('The folder of an output could not be read.'), {
        timeout: 5000,
      })
      .toBeVisible()
    await expect.element(compareButton(screen)).toBeDisabled()
    await expect
      .element(screen.getByText('Folder could not be read'))
      .toBeVisible()
  })

  it('tells equally named folders apart by their parents', async () => {
    setMockGribDir(RUN, `/data/output/${RUN}_1/aifs/grib`, 'task-out-grib')
    setMockGribDir(RUN, `/data/output/${RUN}_1/ifs/grib`, 'task-out-grib-b')
    const { screen } = await renderCard(twoSinks)
    await expect.element(screen.getByLabelText('A: aifs/grib')).toBeVisible()
    await expect.element(screen.getByLabelText('B: ifs/grib')).toBeVisible()
  })

  it('keeps the sides fixed for two outputs', async () => {
    separateFolders()
    const { screen } = await renderCard(twoSinks)
    await expect.element(screen.getByLabelText('A: AIFS')).toBeVisible()
    expect(screen.getByRole('combobox').elements()).toHaveLength(0)
  })

  describe('with more than two outputs', () => {
    const threeSinks: RunOutputs = {
      ...twoSinks,
      'task-out-grib-c': marker('block_sink_3'),
    }
    const picker = (screen: Screen, slot: 'A' | 'B') =>
      screen.getByRole('combobox', { name: `Output on side ${slot}` })
    // Read the text: toHaveTextContent never matches a combobox.
    const expectSide = (screen: Screen, slot: 'A' | 'B', name: string) =>
      expect
        .poll(() => picker(screen, slot).element().textContent)
        .toContain(`${slot}${name}`)
    // Scoped to the rows: an open picker marks the sides as well.
    const sideRow = (screen: Screen, side: 'A' | 'B') =>
      screen
        .getByRole('listitem')
        .getByLabelText(`Side ${side}`, { exact: true })
        .element()
        .closest('li')

    it('picks the sides on the compare row', async () => {
      separateFolders()
      setMockGribDir(RUN, `/data/output/${RUN}_1/BRIS`, 'task-out-grib-c')
      const { screen, router } = await renderCard(threeSinks)
      await expectSide(screen, 'A', 'AIFS')
      await expectSide(screen, 'B', 'IFS')
      // Rows carry no controls: the two chosen ones are marked, the third is not.
      expect(screen.getByRole('listitem').elements()).toHaveLength(3)
      expect(
        screen.getByRole('img', { name: /^Side/ }).elements(),
      ).toHaveLength(2)

      await picker(screen, 'B').click()
      await screen.getByRole('option', { name: /BRIS/ }).click()
      await expectSide(screen, 'B', 'BRIS')
      expect(sideRow(screen, 'B')?.textContent).toContain('BRIS')

      // Taking the other side's output swaps the two.
      await picker(screen, 'A').click()
      await screen.getByRole('option', { name: /BRIS/ }).click()
      await expectSide(screen, 'A', 'BRIS')
      await expectSide(screen, 'B', 'AIFS')

      await compareButton(screen).click()
      await expect.poll(() => router.state.location.pathname).toBe('/visualise')
      expect(router.state.location.search).toEqual({
        a: `run:${RUN}~task-out-grib-c`,
        b: `run:${RUN}~task-out-grib`,
      })
    })

    it('starts on the first pair that can be compared', async () => {
      // The first two outputs share the run folder.
      setMockGribDir(RUN, `/data/output/${RUN}_1/BRIS`, 'task-out-grib-c')
      const { screen } = await renderCard(threeSinks)
      await expectSide(screen, 'B', 'BRIS')
      await expectSide(screen, 'A', 'block_sink_1')
      await expect.element(compareButton(screen)).toBeEnabled()
    })

    it('prefers two written outputs and keeps them once the earlier one is written', async () => {
      setMockGribDir(RUN, `/data/output/${RUN}_1/AIFS`, 'task-out-grib')
      setMockGribDir(RUN, `/data/output/${RUN}_1/IFS`, 'task-out-grib-b')
      setMockGribDir(RUN, `/data/output/${RUN}_1/BRIS`, 'task-out-grib-c')
      const { screen, setOutputs } = await renderCard(
        { ...threeSinks, 'task-out-grib': marker('block_sink_1', false) },
        undefined,
        'running',
      )
      // Sink titles while a folder is unresolved.
      await expectSide(screen, 'A', 'block_sink_2')
      await expectSide(screen, 'B', 'block_sink_3')
      await expect.element(compareButton(screen)).toBeEnabled()

      // Folder names once every folder is known; the sides stay.
      setOutputs(threeSinks)
      await expectSide(screen, 'A', 'IFS')
      await expectSide(screen, 'B', 'BRIS')
    })

    it('refuses an output in the other side folder', async () => {
      setMockGribDir(RUN, `/data/output/${RUN}_1/BRIS`, 'task-out-grib-c')
      const { screen } = await renderCard(threeSinks)
      await expectSide(screen, 'B', 'BRIS')

      await picker(screen, 'B').click()
      const shared = screen.getByRole('option', { name: /block_sink_2/ })
      await expect
        .element(shared.getByText('Same folder as side A'))
        .toBeInTheDocument()
      await expect.element(shared).toHaveAttribute('aria-disabled', 'true')
    })
  })

  it('shows the sides on the graph only while the row is in use', async () => {
    separateFolders()
    const shown = () => useExecutionHoverStore.getState().compareSidesShown
    const { screen } = await renderCard(twoSinks)
    await expect.element(screen.getByLabelText('A: AIFS')).toBeVisible()
    // The pointer may still rest where an earlier test left it.
    await screen.getByText('Stored outputs').hover()
    await expect.poll(shown).toBe(false)

    await screen.getByRole('group', { name: 'Compare on the map' }).hover()
    await expect.poll(shown).toBe(true)
    await screen.getByText('Stored outputs').hover()
    await expect.poll(shown).toBe(false)

    // Keyboard focus counts too; focus left behind by a click does not.
    compareButton(screen).element().focus()
    expect(shown()).toBe(false)
    await userEvent.keyboard('{Shift>}{Tab}{/Shift}')
    await expect
      .element(screen.getByRole('button', { name: 'Swap sides' }))
      .toHaveFocus()
    await expect.poll(shown).toBe(true)
    await screen.unmount()
    expect(shown()).toBe(false)
  })
})
