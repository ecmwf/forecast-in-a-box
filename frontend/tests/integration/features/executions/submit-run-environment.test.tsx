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
 * The "Advanced: run environment" section of the SubmitRunDialog reaches the
 * saved blueprint for both "Run once" and "Run on schedule".
 */

import { useState } from 'react'
import { http } from 'msw'
import { beforeAll, describe, expect, it, vi } from 'vitest'
import { worker } from '@tests/test-extend'
import { renderWithProviders } from '@tests/utils/render'
import type { HttpResponse } from 'msw'
import type { FableBuilderV1 } from '@/api/types/fable.types'
import type { EnvironmentSpecification } from '@/api/types/job.types'
import { API_ENDPOINTS } from '@/api/endpoints'
import { SubmitRunDialog } from '@/features/executions/components/SubmitRunDialog'
import { createEmptyFable } from '@/api/types/fable.types'

vi.mock('@/hooks/useMedia', () => ({
  useMedia: () => true,
}))

function TestHarness({ fable }: { fable: FableBuilderV1 }) {
  const [open, setOpen] = useState(true)
  return (
    <SubmitRunDialog
      open={open}
      onOpenChange={setOpen}
      fable={fable}
      fableId={null}
    />
  )
}

function fableWithVariable(): FableBuilderV1 {
  return {
    ...createEmptyFable(),
    environment: {
      hosts: null,
      workers_per_host: null,
      environment_variables: { FROM_TEMPLATE: 'yes' },
      runtime_artifacts: [],
    },
  }
}

// Records the saved environment; the response never arrives, so nothing navigates.
function captureSavedEnvironment() {
  const saved: { environment?: EnvironmentSpecification | null } = {}
  const received = new Promise<void>((resolve) => {
    worker.use(
      http.post(API_ENDPOINTS.fable.create, async ({ request }) => {
        const body = (await request.json()) as {
          builder: { environment?: EnvironmentSpecification | null }
        }
        saved.environment = body.builder.environment
        resolve()
        return new Promise<HttpResponse<never>>(() => {})
      }),
    )
  })
  return { saved, received }
}

describe('SubmitRunDialog run environment', () => {
  // No app stylesheet in browser-mode tests: restore the dialog stacking.
  beforeAll(() => {
    const style = document.createElement('style')
    style.textContent =
      '[data-slot="alert-dialog-content"]{position:fixed;z-index:50;background:#fff}'
    document.head.appendChild(style)
  })

  it('sends variables entered in the dialog with "Run once"', async () => {
    const { saved, received } = captureSavedEnvironment()
    const screen = await renderWithProviders(
      <TestHarness fable={createEmptyFable()} />,
    )

    await screen.getByText('Advanced: run environment').click()
    await screen.getByRole('button', { name: 'Add variable' }).click()
    await screen.getByPlaceholder('Variable name').fill('UV_FIND_LINKS')
    await screen.getByPlaceholder('Value').fill('/opt/wheelhouse')
    await screen.getByRole('textbox', { name: 'Name' }).fill('env run')
    await screen.getByRole('button', { name: 'Start run' }).click()

    await received
    expect(saved.environment?.environment_variables).toEqual({
      UV_FIND_LINKS: '/opt/wheelhouse',
    })
  })

  it('sends hosts and workers with "Run on schedule"', async () => {
    const { saved, received } = captureSavedEnvironment()
    const screen = await renderWithProviders(
      <TestHarness fable={createEmptyFable()} />,
    )

    await screen.getByRole('button', { name: 'Run on schedule' }).click()
    await screen.getByRole('textbox', { name: 'Name' }).fill('nightly')
    await screen.getByText('Advanced: run environment').click()
    await screen.getByRole('textbox', { name: 'Hosts' }).fill('2')
    await screen.getByRole('textbox', { name: 'Workers per host' }).fill('3')
    await screen.getByRole('button', { name: 'Create schedule' }).click()

    await received
    expect(saved.environment?.hosts).toBe(2)
    expect(saved.environment?.workers_per_host).toBe(3)
  })

  it('keeps variables the blueprint already carries', async () => {
    const { saved, received } = captureSavedEnvironment()
    const screen = await renderWithProviders(
      <TestHarness fable={fableWithVariable()} />,
    )

    await screen.getByText('Advanced: run environment').click()
    await expect
      .element(screen.getByPlaceholder('Variable name'))
      .toHaveValue('FROM_TEMPLATE')
    await screen.getByRole('textbox', { name: 'Name' }).fill('template run')
    await screen.getByRole('button', { name: 'Start run' }).click()

    await received
    expect(saved.environment?.environment_variables).toEqual({
      FROM_TEMPLATE: 'yes',
    })
  })

  it('warns against secrets in bold', async () => {
    const screen = await renderWithProviders(
      <TestHarness fable={createEmptyFable()} />,
    )

    await screen.getByText('Advanced: run environment').click()
    const warning = screen.getByText("Don't enter secrets.")
    await expect.element(warning).toBeVisible()
    expect(warning.element().tagName).toBe('STRONG')
  })

  it('sends no environment when the section is left untouched', async () => {
    const { saved, received } = captureSavedEnvironment()
    const screen = await renderWithProviders(
      <TestHarness fable={createEmptyFable()} />,
    )

    await screen.getByRole('textbox', { name: 'Name' }).fill('plain run')
    await screen.getByRole('button', { name: 'Start run' }).click()

    await received
    expect(saved.environment).toBeNull()
  })

  it('clears the blueprint environment once its variables are removed', async () => {
    const { saved, received } = captureSavedEnvironment()
    const screen = await renderWithProviders(
      <TestHarness fable={fableWithVariable()} />,
    )

    await screen.getByText('Advanced: run environment').click()
    await screen.getByPlaceholder('Variable name').fill('')
    await screen.getByRole('textbox', { name: 'Name' }).fill('cleared run')
    await screen.getByRole('button', { name: 'Start run' }).click()

    await received
    expect(saved.environment).toBeNull()
  })
})
