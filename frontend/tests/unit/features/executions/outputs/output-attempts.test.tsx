/*
 * (C) Copyright 2026- ECMWF and individual contributors.
 *
 * This software is licensed under the terms of the Apache Licence Version 2.0
 * which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
 * In applying this licence, ECMWF does not waive the privileges and immunities
 * granted to it by virtue of its status as an intergovernmental organisation nor
 * does it submit to any jurisdiction.
 */

import { useState } from 'react'
import { HttpResponse, http } from 'msw'
import { describe, expect, it } from 'vitest'
import { worker } from '@tests/test-extend'
import { renderWithProviders } from '@tests/utils/render'
import type { OutputItem } from '@/features/executions/outputs/types'
import { API_ENDPOINTS } from '@/api/endpoints'
import { buildOutputZipUrl } from '@/api/endpoints/job'
import { imageRasterAdapter } from '@/features/executions/outputs/adapters/image'
import ImageViewer from '@/features/executions/outputs/viewers/ImageViewer'

const item = (attempt: number): OutputItem => ({
  jobId: 'job-completed-001',
  taskId: 'plot',
  attempt,
  mimeType: 'image/png',
  originalBlock: 'block-plot',
  blockName: 'Map Plot',
  isAvailable: true,
})

async function pngOfWidth(width: number): Promise<Blob> {
  const canvas = new OffscreenCanvas(width, 100)
  canvas.getContext('2d')?.fillRect(0, 0, width, 100)
  return canvas.convertToBlob({ type: 'image/png' })
}

// Attempt 2 is 200 px wide, any other request 400 px.
function serveImagesPerAttempt(seen: Array<string | null>) {
  worker.use(
    http.get(API_ENDPOINTS.job.outputContent, async ({ request }) => {
      const attempt = new URL(request.url).searchParams.get('attempt_count')
      seen.push(attempt)
      return new HttpResponse(await pngOfWidth(attempt === '2' ? 200 : 400), {
        headers: { 'Content-Type': 'image/png' },
      })
    }),
  )
}

function Harness() {
  const [attempt, setAttempt] = useState(1)
  return (
    <>
      <button type="button" onClick={() => setAttempt(2)}>
        restart
      </button>
      <ImageViewer
        item={item(attempt)}
        adapter={imageRasterAdapter}
        onClose={() => {}}
      />
    </>
  )
}

const image = () =>
  document.querySelector<HTMLImageElement>('[role=dialog] img')

describe('outputs of a restarted run', () => {
  it('shows the new attempt, not the cached plot of the old one', async () => {
    const seen: Array<string | null> = []
    serveImagesPerAttempt(seen)
    const screen = await renderWithProviders(<Harness />)
    await expect.poll(() => image()?.naturalWidth).toBe(400)

    await screen.getByRole('button', { name: 'restart' }).click()

    await expect.poll(() => image()?.naturalWidth).toBe(200)
    expect(seen).toEqual(['1', '2'])
  })

  it('names the attempt in the zip link', () => {
    const url = new URL(buildOutputZipUrl('job-1', 'sink', 3))
    expect(url.searchParams.get('attempt_count')).toBe('3')
    expect(
      new URL(buildOutputZipUrl('job-1', 'sink')).searchParams.has(
        'attempt_count',
      ),
    ).toBe(false)
  })
})
