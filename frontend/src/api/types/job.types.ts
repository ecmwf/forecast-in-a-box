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
 * Job & Execution Types & Schemas
 */

import { z } from 'zod'
import i18n from 'i18next'
import { mimeParam } from '@/features/executions/outputs/mime'

// ---------------------------------------------------------------------------
// Schemas — must match backend models in routes/run.py
// ---------------------------------------------------------------------------

// A status added later degrades to 'unknown' instead of failing whole lists.
export const JobStatusSchema = z
  .enum([
    'submitted',
    'preparing',
    'running',
    'stopping',
    'stopped',
    'completed',
    'failed',
    'unknown',
  ])
  .catch('unknown')

/** routes/run.py: JobExecuteResponse */
export const JobExecuteResponseSchema = z.object({
  run_id: z.string(),
  attempt_count: z.number(),
})

/** fiab_core.fable UrlDataFormat */
const UrlDataFormatSchema = z.enum(['gribdir', 'zarr'])

/** Runs stored before #904 carry these fields as `fiab-*` parameters of a text/plain mime. */
function foldLegacyMime<
  T extends {
    mime_type: string
    fetchable?: boolean
    url_dataformat?: z.infer<typeof UrlDataFormatSchema> | null
  },
>(meta: T): T {
  const base = meta.mime_type.split(';', 1)[0].trim()
  const format = mimeParam(meta.mime_type, 'fiab-format')
  const fetchable = mimeParam(meta.mime_type, 'fiab-fetchable')
  if (base.toLowerCase() !== 'text/plain') return meta
  if (format === undefined && fetchable === undefined) return meta
  return {
    ...meta,
    mime_type: base,
    fetchable: meta.fetchable ?? fetchable === '1',
    url_dataformat:
      meta.url_dataformat ?? UrlDataFormatSchema.safeParse(format).data ?? null,
  }
}

/** routes/run.py: RunOutputDetail; the #798 labels are absent on older runs. */
export const RunOutputMetadataSchema = z
  .object({
    mime_type: z.string(),
    /** Value is a path the backend can zip. */
    fetchable: z.boolean().optional(),
    url_dataformat: UrlDataFormatSchema.nullish().catch(null),
    /** Why SkinnyWMS shows this output incorrectly (#905). */
    skinnywms_issue: z.string().nullish().catch(null),
    display_name: z.string().nullish().catch(null),
    dimension_kvs: z
      .array(z.tuple([z.string(), z.string()]))
      .nullish()
      .catch(null),
    original_block: z.string(),
    is_available: z.boolean(),
  })
  .transform(foldLegacyMime)

/** routes/run.py: RunOutputsResponse — backend wraps the dict in `{ outputs: ... }`;
 * we flatten on parse so consumers can access `details.outputs[taskId]` directly. */
export const RunOutputsSchema = z
  .object({
    outputs: z.record(z.string(), RunOutputMetadataSchema),
  })
  .transform((wrapper) => wrapper.outputs)

/** routes/run.py: JobExecutionDetail. `*_block_ids` are only set on
 * /run/get and clear to `null` on terminal status, so both `null` and
 * `undefined` are valid wire shapes. `lost_task_ids` was added after older
 * backend versions, so an omitted field is treated as an empty map. */
export const JobExecutionDetailSchema = z.object({
  run_id: z.string(),
  attempt_count: z.number(),
  status: JobStatusSchema,
  created_at: z.string(),
  updated_at: z.string(),
  blueprint_id: z.string(),
  blueprint_version: z.number(),
  error: z.string().nullable(),
  progress: z.string().nullable(),
  cascade_job_id: z.string().nullable(),
  lost_task_ids: z.record(z.string(), z.string()).default({}),
  outputs: RunOutputsSchema.nullable(),
  completed_block_ids: z.array(z.string()).nullable().optional(),
  planned_block_ids: z.array(z.string()).nullable().optional(),
  /** As-run values of glyphed options, by block then option; absent pre-#640.
   * A value is null only for an explicitly null option (#691). */
  resolution: z
    .record(z.string(), z.record(z.string(), z.string().nullable()))
    .nullable()
    .optional(),
})

/** routes/run.py: CompilationDetailTask */
export const CompilationDetailTaskSchema = z.object({
  task_id: z.string(),
  block: z.string(),
  display_name: z.string(),
  parents: z.array(z.string()),
})

/** routes/run.py: CompilationDetailResponse */
export const CompilationDetailResponseSchema = z.object({
  tasks: z.array(CompilationDetailTaskSchema),
})

/** routes/run.py: JobExecutionList */
export const JobExecutionListSchema = z.object({
  runs: z.array(JobExecutionDetailSchema),
  total: z.number(),
  page: z.number(),
  page_size: z.number(),
  total_pages: z.number(),
})

/** fiab_core/artifacts.py: CompositeArtifactId */
export const CompositeArtifactIdSchema = z.object({
  artifact_store_id: z.string(),
  artifact_local_id: z.string(),
})

/** domain/blueprint/cascade.py: EnvironmentSpecification */
export const EnvironmentSpecificationSchema = z.object({
  hosts: z.number().nullable(),
  workers_per_host: z.number().nullable(),
  environment_variables: z.record(z.string(), z.string()),
  runtime_artifacts: z.array(CompositeArtifactIdSchema).default([]),
})

// ---------------------------------------------------------------------------
// Types (derived from schemas)
// ---------------------------------------------------------------------------

export type JobStatus = z.infer<typeof JobStatusSchema>

export const TERMINAL_STATUSES: ReadonlySet<JobStatus> = new Set([
  'completed',
  'failed',
  'stopped',
])

export function isTerminalStatus(status: JobStatus): boolean {
  return TERMINAL_STATUSES.has(status)
}

/** Statuses `/run/stop` accepts; finished runs are deleted instead. */
export function isStoppableStatus(status: JobStatus): boolean {
  return (
    status === 'submitted' || status === 'preparing' || status === 'running'
  )
}

export type JobExecuteResponse = z.infer<typeof JobExecuteResponseSchema>
export type RunOutputMetadata = z.infer<typeof RunOutputMetadataSchema>
export type RunOutputs = z.infer<typeof RunOutputsSchema>
export type JobExecutionDetail = z.infer<typeof JobExecutionDetailSchema>
export type JobExecutionList = z.infer<typeof JobExecutionListSchema>
export type CompilationDetailTask = z.infer<typeof CompilationDetailTaskSchema>
export type CompilationDetailResponse = z.infer<
  typeof CompilationDetailResponseSchema
>
export type EnvironmentSpecification = z.infer<
  typeof EnvironmentSpecificationSchema
>

/** POST /run/create request (not validated — outbound only) */
export interface JobExecuteRequest {
  blueprint_id: string
  blueprint_version?: number
}

export function createDefaultEnvironment(): EnvironmentSpecification {
  return {
    hosts: null,
    workers_per_host: null,
    environment_variables: {},
    runtime_artifacts: [],
  }
}

/** True when the spec sets nothing, so the server's run defaults apply. */
export function isDefaultEnvironment(env: EnvironmentSpecification): boolean {
  return (
    env.hosts === null &&
    env.workers_per_host === null &&
    Object.keys(env.environment_variables).length === 0 &&
    env.runtime_artifacts.length === 0
  )
}

// `label` is a getter so it resolves through i18next on access (at render),
// keeping this module free of the i18n initialisation side-effect.
export const JOB_STATUS_META: Record<
  JobStatus,
  { label: string; color: string }
> = {
  submitted: {
    get label() {
      return i18n.t('executions:status.submitted')
    },
    color: 'blue',
  },
  preparing: {
    get label() {
      return i18n.t('executions:status.preparing')
    },
    color: 'blue',
  },
  running: {
    get label() {
      return i18n.t('executions:status.running')
    },
    color: 'amber',
  },
  stopping: {
    get label() {
      return i18n.t('executions:status.stopping')
    },
    color: 'gray',
  },
  stopped: {
    get label() {
      return i18n.t('executions:status.stopped')
    },
    color: 'gray',
  },
  completed: {
    get label() {
      return i18n.t('executions:status.completed')
    },
    color: 'green',
  },
  failed: {
    get label() {
      return i18n.t('executions:status.failed')
    },
    color: 'red',
  },
  unknown: {
    get label() {
      return i18n.t('executions:status.unknown')
    },
    color: 'gray',
  },
}
