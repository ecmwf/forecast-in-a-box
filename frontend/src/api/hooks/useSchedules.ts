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
 * Schedule API Hooks
 */

import { useCallback } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { FableBuilderV1 } from '@/api/types/fable.types'
import type { EnvironmentSpecification } from '@/api/types/job.types'
import type {
  CreateScheduleResponse,
  ScheduleDefinitionResponse,
  ScheduleListResponse,
  ScheduleRunsResponse,
  ScheduleUpdate,
} from '@/api/types/schedule.types'
import { shareRunList } from '@/api/hooks/run-status-sharing'
import {
  createSchedule,
  deleteSchedule,
  getSchedule,
  getScheduleCurrentTime,
  getScheduleNextRun,
  getScheduleRuns,
  getSchedules,
  updateSchedule,
} from '@/api/endpoints/schedule'
import { ApiClientError } from '@/api/client'
import { QUERY_CONSTANTS } from '@/utils/constants'
import { upsertFable } from '@/api/endpoints/fable'
import { useAppTimeZone } from '@/lib/datetime'
import { withOneoffTag } from '@/lib/system-tags'

export const scheduleKeys = {
  all: ['schedules'] as const,
  list: (page: number, pageSize: number, enabled?: boolean) =>
    [...scheduleKeys.all, 'list', page, pageSize, enabled] as const,
  detail: (experimentId: string) =>
    [...scheduleKeys.all, 'detail', experimentId] as const,
  runs: (
    experimentId: string,
    page: number,
    pageSize: number,
    status?: string,
  ) =>
    [
      ...scheduleKeys.all,
      'runs',
      experimentId,
      page,
      pageSize,
      status,
    ] as const,
  nextRun: (experimentId: string) =>
    [...scheduleKeys.all, 'nextRun', experimentId] as const,
  serverTime: [...['schedules'], 'serverTime'] as const,
}

export function useSchedules(
  page: number = 1,
  pageSize: number = 10,
  enabled?: boolean,
) {
  return useQuery<ScheduleListResponse>({
    queryKey: scheduleKeys.list(page, pageSize, enabled),
    queryFn: () => getSchedules(page, pageSize, enabled),
    refetchInterval: 30000,
  })
}

export function useSchedule(experimentId: string | undefined) {
  return useQuery<ScheduleDefinitionResponse>({
    queryKey: scheduleKeys.detail(experimentId ?? ''),
    queryFn: () => getSchedule(experimentId!),
    enabled: !!experimentId,
  })
}

export function useScheduleRuns(
  experimentId: string | undefined,
  page: number = 1,
  pageSize: number = 10,
  status?: string,
) {
  return useQuery<ScheduleRunsResponse>({
    queryKey: scheduleKeys.runs(experimentId ?? '', page, pageSize, status),
    queryFn: () => getScheduleRuns(experimentId!, page, pageSize, status),
    enabled: !!experimentId,
    refetchInterval: 30000,
    structuralSharing: shareRunList,
  })
}

export function useScheduleNextRun(experimentId: string | undefined) {
  return useQuery<string>({
    queryKey: scheduleKeys.nextRun(experimentId ?? ''),
    queryFn: () => getScheduleNextRun(experimentId!),
    enabled: !!experimentId,
    refetchInterval: 60000,
  })
}

export function useUpdateSchedule() {
  const queryClient = useQueryClient()

  return useMutation<
    unknown,
    Error,
    { experimentId: string; version: number; update: ScheduleUpdate }
  >({
    mutationFn: ({ experimentId, version, update }) =>
      updateSchedule(experimentId, version, update),
    retry: (failureCount, error) => {
      if (error instanceof ApiClientError && error.status === 503) {
        return failureCount < QUERY_CONSTANTS.RETRY.ON_503
      }
      return false
    },
    retryDelay: QUERY_CONSTANTS.RETRY_DELAY.ON_503,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: scheduleKeys.all })
    },
  })
}

export function useDeleteSchedule() {
  const queryClient = useQueryClient()

  return useMutation<unknown, Error, { experimentId: string; version: number }>(
    {
      mutationFn: ({ experimentId, version }) =>
        deleteSchedule(experimentId, version),
      retry: (failureCount, error) => {
        if (error instanceof ApiClientError && error.status === 503) {
          return failureCount < QUERY_CONSTANTS.RETRY.ON_503
        }
        return false
      },
      retryDelay: QUERY_CONSTANTS.RETRY_DELAY.ON_503,
      onSuccess: () => {
        queryClient.invalidateQueries({ queryKey: scheduleKeys.all })
      },
    },
  )
}

/**
 * Parse a datetime string from the backend.
 *
 * The backend returns UTC datetimes with an explicit "+00:00" offset
 * (e.g. "2024-01-15T10:30:45+00:00"). We parse consistently with new Date()
 * so the offset calculation and conversion use the same parsing.
 */
function parseServerTime(dateStr: string): number {
  return new Date(dateStr.trim()).getTime()
}

/**
 * Fetches the scheduler's current time and computes the offset from the client clock.
 *
 * The offset lets us translate UTC datetime strings returned by the server
 * into correct client-local Dates.
 *
 * Formula: correctEpoch = new Date(serverTimeStr).getTime() - offsetMs
 */
export function useServerTime() {
  const { data: offsetMs } = useQuery<number>({
    queryKey: scheduleKeys.serverTime,
    queryFn: async () => {
      const serverTimeStr = await getScheduleCurrentTime()
      const serverParsed = parseServerTime(serverTimeStr)
      const clientNow = Date.now()
      const rawOffset = serverParsed - clientNow
      // Round to nearest minute — cron has minute precision, and network
      // latency introduces sub-minute jitter that corrupts exact cron times
      return Math.round(rawOffset / 60_000) * 60_000
    },
    staleTime: 5 * 60 * 1000,
    refetchOnWindowFocus: false,
  })

  const timeZone = useAppTimeZone()

  const serverTimeToLocal = useCallback(
    (serverTimeStr: string, { roundMinute = false } = {}): Date => {
      const parsed = parseServerTime(serverTimeStr)
      let epoch = offsetMs == null ? parsed : parsed - offsetMs
      if (roundMinute) {
        epoch = Math.round(epoch / 60_000) * 60_000
      }
      return new Date(epoch)
    },
    [offsetMs],
  )

  return {
    offsetMs: offsetMs ?? null,
    isLoaded: offsetMs != null,
    serverTimeToLocal,
    timeZone,
  }
}

interface CreateScheduleParams {
  fable: FableBuilderV1
  name: string
  description: string
  tags: Array<string>
  fableId: string | null
  cronExpr: string
  maxAcceptableDelayHours: number
  /** Replaces the blueprint's environment; null keeps the server's defaults. */
  environment: EnvironmentSpecification | null
}

export function useCreateSchedule() {
  const queryClient = useQueryClient()

  return useMutation<CreateScheduleResponse, Error, CreateScheduleParams>({
    mutationFn: async ({
      fable,
      name,
      description,
      tags,
      fableId,
      cronExpr,
      maxAcceptableDelayHours,
      environment,
    }) => {
      // Upsert the fable to get a persisted id/version
      const { blueprint_id, version } = await upsertFable({
        builder: { ...fable, environment },
        display_name: name,
        display_description: description,
        // The blueprint backs an execution, not a preset — mark it out of the
        // presets list. The schedule entity itself keeps plain tags (below).
        tags: withOneoffTag(tags),
        parent_id: fableId ?? undefined,
      })

      return createSchedule({
        blueprint_id,
        blueprint_version: version,
        cron_expr: cronExpr,
        max_acceptable_delay_hours: maxAcceptableDelayHours,
        display_name: name,
        display_description: description,
        tags,
      })
    },
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: scheduleKeys.all })
    },
  })
}
