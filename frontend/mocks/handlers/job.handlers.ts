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
 * MSW Handlers for Job & Execution API
 */

import { HttpResponse, delay, http } from 'msw'
import { strToU8, zipSync } from 'fflate'
import {
  addExecution,
  deleteExecution,
  getAllExecutions,
  getCompilationDetailFixture,
  getEarlierAttempt,
  getExecution,
  mockBlobForOutput,
  restartExecution,
  stopExecution,
} from '../data/job.data'
import type {
  JobExecuteRequest,
  JobExecutionDetail,
  JobStatus,
  RunOutputMetadata,
} from '@/api/types/job.types'
import { API_ENDPOINTS } from '@/api/endpoints'

/** The `GET /run/logs` zip; no run files without a cascade job id. */
/** Python logging's timestamp format. */
function logStamp(ms: number): string {
  const d = new Date(ms)
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())},${String(d.getMilliseconds()).padStart(3, '0')}`
}

export function mockRunLogArchive(
  cascadeJobId: string | null,
  run: { run_id: string; created_at: string } = {
    run_id: 'run',
    created_at: new Date().toISOString(),
  },
): Uint8Array {
  const created = Date.parse(run.created_at)
  const at = (s: string) => `2026-11-07 13:17:${s}`
  const files: Record<string, Uint8Array> = {
    'db_entity.json': strToU8('{"status": "failed"}'),
    'gw_state.json': strToU8('{"progresses": {}}'),
    // Before, during and after the run, then the logs request.
    'backend.logs.txt': strToU8(
      [
        `${logStamp(created - 3_600_000)}:INFO:uvicorn.error:7946:Started server process`,
        `${logStamp(created + 1_000)}:DEBUG:forecastbox.domain.run.background:7946:starting background compilation of run_id='${run.run_id}'`,
        `${logStamp(Date.now())}:INFO:forecastbox.routes.run:7946:will fetch logs for run_id='${run.run_id}'`,
      ].join('\n'),
    ),
    'lens.65e780a2.stdout.txt': new Uint8Array(),
  }
  if (cascadeJobId) {
    const job = `job_${cascadeJobId}`
    files[`${job}.controller.logs.txt`] = strToU8(
      [
        `${at('14,008')}:DEBUG:cascade.controller.report:27432:initialising reporter`,
        `${at('30,197')}:INFO:cascade.executor.bridge:27432:about to start receiving registrations`,
        `${at('30,246')}:WARNING:cascade.executor.bridge:27432:double registration of l0`,
      ].join('\n'),
    )
    files[`${job}.host_0.worker_w0.logs.txt`] = strToU8(
      [
        `${at('40,001')}:INFO:cascade.executor.runner:27461:running task plot`,
        `${at('41,051')}:ERROR:cascade.executor.runner:27461:command failed with 1`,
        'Traceback (most recent call last):',
        '  File "runner.py", line 12, in run',
        'RuntimeError: plot failed',
        `${at('42,000')}:INFO:cascade.executor.runner:27461:worker exiting`,
      ].join('\n'),
    )
    files[`${job}.host_0.worker_w1.logs.txt`] = strToU8(
      [
        `${at('20,500')}:DEBUG:cascade.executor.runner:27462:starting _get_initial_conditions`,
        `${at('25,694')}:WARNING:multiurl.retry:27462:Recovering from HTTP error [503 Service Unavailable], attempt 1 of 500`,
        `${at('25,695')}:WARNING:multiurl.retry:27462:Retrying in 120 seconds`,
      ].join('\n'),
    )
  }
  return zipSync(files)
}

type JobExecutionDetailWire = Omit<JobExecutionDetail, 'outputs'> & {
  outputs: { outputs: Record<string, RunOutputMetadata> } | null
}

/**
 * Backend wraps the outputs map in `{ outputs: ... }` on the wire (mirrors
 * Pydantic's RunOutputsResponse). Mock seed data lives in the parsed flat
 * shape (`Record<string, RunOutputMetadata>`); this helper re-wraps at the
 * MSW boundary so the FE's Zod parse round-trips correctly.
 */
function toWireDetail(detail: JobExecutionDetail): JobExecutionDetailWire {
  return {
    ...detail,
    outputs: detail.outputs === null ? null : { outputs: detail.outputs },
  }
}

export const jobHandlers = [
  http.post(API_ENDPOINTS.job.create, async ({ request }) => {
    await delay(400)

    let body: JobExecuteRequest
    try {
      body = (await request.json()) as JobExecuteRequest
    } catch {
      return HttpResponse.json(
        { message: 'Invalid request body' },
        { status: 400 },
      )
    }

    const result = addExecution(body)
    return HttpResponse.json(result)
  }),

  http.get(API_ENDPOINTS.job.list, async ({ request }) => {
    await delay(200)

    const url = new URL(request.url)
    const page = parseInt(url.searchParams.get('page') ?? '1', 10)
    const pageSize = parseInt(url.searchParams.get('page_size') ?? '10', 10)
    const statusFilter = url.searchParams.get('status') as JobStatus | null

    let executions = getAllExecutions()
    if (statusFilter) {
      executions = executions.filter((e) => e.status === statusFilter)
    }

    const total = executions.length
    const totalPages = Math.max(1, Math.ceil(total / pageSize))
    const start = (page - 1) * pageSize
    const pageExecutions = executions.slice(start, start + pageSize)

    return HttpResponse.json({
      runs: pageExecutions.map(toWireDetail),
      total,
      page,
      page_size: pageSize,
      total_pages: totalPages,
    })
  }),

  http.get(API_ENDPOINTS.job.get, async ({ request }) => {
    await delay(150)

    const url = new URL(request.url)
    const executionId = url.searchParams.get('run_id')

    if (!executionId) {
      return HttpResponse.json(
        { detail: 'Missing run_id parameter' },
        { status: 400 },
      )
    }

    const exec = getExecution(executionId)
    const attempt = Number(url.searchParams.get('attempt_count') ?? 0)

    if (!exec || attempt > exec.attempt_count) {
      return HttpResponse.json(
        { detail: 'Execution not found' },
        { status: 404 },
      )
    }

    if (attempt > 0 && attempt < exec.attempt_count) {
      return HttpResponse.json(toWireDetail(getEarlierAttempt(exec, attempt)))
    }

    return HttpResponse.json(toWireDetail(exec))
  }),

  http.get(API_ENDPOINTS.job.compilationDetail, async ({ request }) => {
    await delay(120)

    const url = new URL(request.url)
    const runId = url.searchParams.get('run_id')
    const blockId = url.searchParams.get('block_id')

    if (!runId) {
      return HttpResponse.json(
        { detail: 'Missing run_id parameter' },
        { status: 400 },
      )
    }

    const fixture = getCompilationDetailFixture(runId)
    if (!fixture) {
      return HttpResponse.json(
        { detail: `Compilation detail for run '${runId}' not found.` },
        { status: 404 },
      )
    }

    const tasks = blockId
      ? fixture.tasks.filter((task) => task.block === blockId)
      : fixture.tasks

    return HttpResponse.json({ tasks })
  }),

  http.post(API_ENDPOINTS.job.restart, async ({ request }) => {
    await delay(400)

    const body = (await request.json()) as {
      run_id: string
      attempt_count: number
    }
    const executionId = body.run_id
    const result = restartExecution(executionId)

    if (!result) {
      return HttpResponse.json(
        { detail: 'Execution not found' },
        { status: 404 },
      )
    }

    return HttpResponse.json(result)
  }),

  http.get(API_ENDPOINTS.job.outputContent, async ({ request }) => {
    await delay(300)

    const url = new URL(request.url)
    const executionId = url.searchParams.get('run_id')
    const datasetId = url.searchParams.get('dataset_id')

    if (!executionId) {
      return HttpResponse.json(
        { detail: 'Missing run_id parameter' },
        { status: 400 },
      )
    }

    const latest = getExecution(executionId)
    const attempt = Number(url.searchParams.get('attempt_count') ?? 0)
    // An earlier attempt answers with its own outputs.
    const exec =
      latest && attempt > 0 && attempt < latest.attempt_count
        ? getEarlierAttempt(latest, attempt)
        : latest

    if (!exec) {
      return HttpResponse.json(
        { detail: 'Execution not found' },
        { status: 404 },
      )
    }

    if (!datasetId) {
      return HttpResponse.json(
        { detail: 'Missing dataset_id parameter' },
        { status: 400 },
      )
    }

    // Mirror backend #443: stored mime drives Content-Type; missing metadata
    // is a "Result mime lookup failed: …" 500.
    if (exec.outputs === null) {
      return HttpResponse.json(
        {
          detail: `Result mime lookup failed: Run '${executionId}' has no recorded outputs yet`,
        },
        { status: 500 },
      )
    }
    // Cast to surface runtime undefined (no noUncheckedIndexedAccess).
    const stored = exec.outputs[datasetId] as RunOutputMetadata | undefined
    if (!stored) {
      return HttpResponse.json(
        {
          detail: `Result mime lookup failed: Output '${datasetId}' not found for run '${executionId}'`,
        },
        { status: 500 },
      )
    }

    const blob = mockBlobForOutput(
      stored,
      executionId,
      datasetId,
      exec.attempt_count,
    )
    return new HttpResponse(blob, {
      headers: {
        'Content-Type': stored.mime_type.split(';')[0].trim(),
        'Content-Length': String(blob.size),
      },
    })
  }),

  http.get(API_ENDPOINTS.job.logs, async ({ request }) => {
    await delay(200)

    const url = new URL(request.url)
    const executionId = url.searchParams.get('run_id')

    if (!executionId) {
      return HttpResponse.json(
        { detail: 'Missing run_id parameter' },
        { status: 400 },
      )
    }

    const latest = getExecution(executionId)
    const attempt = Number(url.searchParams.get('attempt_count') ?? 0)
    // An earlier attempt answers with the archive of its own record.
    const exec =
      latest && attempt > 0 && attempt < latest.attempt_count
        ? getEarlierAttempt(latest, attempt)
        : latest

    if (!exec) {
      return HttpResponse.json(
        { detail: 'Execution not found' },
        { status: 404 },
      )
    }

    const zipBytes = mockRunLogArchive(exec.cascade_job_id, exec)
    return new HttpResponse(zipBytes, {
      headers: {
        'Content-Type': 'application/zip',
        'Content-Disposition': `attachment; filename="${executionId}-logs.zip"`,
      },
    })
  }),

  http.post(API_ENDPOINTS.job.stop, async ({ request }) => {
    await delay(200)

    const body = (await request.json()) as {
      run_id: string
      attempt_count: number
    }
    const result = stopExecution(body.run_id)
    if (result === 'notFound') {
      return HttpResponse.json(
        { detail: `Run ${body.run_id} not found.` },
        { status: 404 },
      )
    }
    if (result === 'notStoppable') {
      return HttpResponse.json(
        { detail: `Run ${body.run_id} cannot be stopped.` },
        { status: 409 },
      )
    }
    return new HttpResponse(null, { status: 200 })
  }),

  http.post(API_ENDPOINTS.job.delete, async ({ request }) => {
    await delay(200)

    const body = (await request.json()) as {
      run_id: string
      attempt_count: number
    }
    const executionId = body.run_id

    if (!executionId) {
      return HttpResponse.json(
        { detail: 'Missing run_id parameter' },
        { status: 400 },
      )
    }

    const status = getExecution(executionId)?.status
    if (status && !['completed', 'failed', 'stopped'].includes(status)) {
      return HttpResponse.json(
        {
          detail: `Run ${executionId} has status '${status}', only completed, failed or stopped runs can be deleted.`,
        },
        { status: 409 },
      )
    }

    const deleted = deleteExecution(executionId)

    if (!deleted) {
      return HttpResponse.json(
        { detail: 'Execution not found' },
        { status: 404 },
      )
    }

    return new HttpResponse(null, { status: 200 })
  }),
]
