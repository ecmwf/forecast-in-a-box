/*
 * (C) Copyright 2026- ECMWF and individual contributors.
 *
 * This software is licensed under the terms of the Apache Licence Version 2.0
 * which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
 * In applying this licence, ECMWF does not waive the privileges and immunities
 * granted to it by virtue of its status as an intergovernmental organisation nor
 * does it submit to any jurisdiction.
 */

/** A run's attempts as chips that switch the page; the full history in a popover. */

import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { TFunction } from 'i18next'
import type { JobExecutionDetail, JobStatus } from '@/api/types/job.types'
import { isTerminalStatus } from '@/api/types/job.types'
import { useServerTime } from '@/api/hooks/useSchedules'
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from '@/components/ui/popover'
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from '@/components/ui/tooltip'
import { useRunAttempts } from '@/features/journal/data/useRunAttempts'
import { formatInZone } from '@/lib/datetime'
import { cn } from '@/lib/utils'

/** Chips shown; older attempts collapse into "+N". */
const STACK_SIZE = 5

const DOT_CLASS: Record<JobStatus, string> = {
  submitted: 'bg-blue-500',
  preparing: 'bg-blue-500',
  running: 'bg-amber-500',
  stopping: 'bg-slate-400',
  stopped: 'bg-slate-400',
  completed: 'bg-emerald-500',
  failed: 'bg-red-500',
  unknown: 'bg-gray-400',
}

interface RunAttemptTimelineProps {
  jobId: string
  /** The latest attempt, as the page already polls it. */
  latest: JobExecutionDetail
  /** Attempt on screen. */
  viewed: number
  onSelect: (attempt: number) => void
}

export function RunAttemptTimeline({
  jobId,
  latest,
  viewed,
  onSelect,
}: RunAttemptTimelineProps) {
  const { t } = useTranslation(['executions', 'common'])
  const { serverTimeToLocal, timeZone } = useServerTime()
  const [open, setOpen] = useState(false)
  const attemptCount = latest.attempt_count
  const multiple = attemptCount > 1
  // Earlier attempts only: the latest comes from the page, not a second poll.
  const recent = useRunAttempts(
    jobId,
    attemptCount - 1,
    multiple,
    STACK_SIZE - 1,
  )
  const all = useRunAttempts(jobId, attemptCount - 1, multiple && open)
  if (!multiple || recent.isPending) return null

  const byNumber = (a: JobExecutionDetail, b: JobExecutionDetail) =>
    a.attempt_count - b.attempt_count
  const stack = [...recent.attempts, latest].sort(byNumber)
  const hidden = Math.max(0, attemptCount - STACK_SIZE)
  // Every attempt that can still be read, once the history has loaded.
  const everything = open && !all.isPending ? [...all.attempts, latest] : null
  // Exact only once no attempt is left unread.
  const known = everything ?? (hidden === 0 ? stack : null)
  const failed = known
    ? known.filter((a) => a.status === 'failed').length
    : null
  const missing = everything ? attemptCount - everything.length : 0
  const history = [...(everything ?? stack)].sort((a, b) => byNumber(b, a))
  const time = (iso: string) =>
    formatInZone(serverTimeToLocal(iso), timeZone, 'yyyy-MM-dd HH:mm')
  const onLatest = viewed === attemptCount

  return (
    <span className="inline-flex flex-wrap items-center gap-x-2.5 gap-y-1 text-sm">
      <span
        role="group"
        aria-label={t('attempts.title')}
        className="inline-flex items-center gap-1"
      >
        {hidden > 0 && (
          <span className="mr-0.5 font-mono text-xs text-muted-foreground tabular-nums">
            +{hidden}
          </span>
        )}
        {stack.map((attempt) => {
          const number = attempt.attempt_count
          return (
            <Tooltip key={number}>
              <TooltipTrigger
                render={
                  <button
                    type="button"
                    aria-pressed={number === viewed}
                    aria-label={t('attempts.show', { number })}
                    onClick={() => onSelect(number)}
                    className="inline-flex h-6 min-w-8 items-center justify-center gap-1.5 rounded-md border border-transparent px-1.5 text-xs font-medium text-muted-foreground tabular-nums transition-colors hover:bg-muted/60 focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none aria-pressed:border-border aria-pressed:bg-muted aria-pressed:text-foreground"
                  />
                }
              >
                <span
                  className={cn(
                    'size-2 rounded-full',
                    DOT_CLASS[attempt.status],
                  )}
                />
                {number}
              </TooltipTrigger>
              <TooltipContent>
                {t('attempts.attempt', { number })}
                {number === attemptCount && ` (${t('attempts.latest')})`}
                {' · '}
                {t(`status.${attempt.status}`)}
                {' · '}
                {time(attempt.created_at)} · {duration(attempt, t)}
              </TooltipContent>
            </Tooltip>
          )
        })}
      </span>

      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger
          render={
            <button
              type="button"
              className="-mx-1.5 inline-flex w-fit items-center gap-1.5 rounded-md px-1.5 py-0.5 text-sm transition-colors hover:bg-muted/60 focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none"
            />
          }
        >
          {onLatest ? (
            <>
              <span className="font-medium">
                {t('attempts.count', { count: attemptCount })}
              </span>
              {failed !== null && failed > 0 && (
                <span className="text-muted-foreground">
                  {t('attempts.failedCount', { count: failed })}
                </span>
              )}
            </>
          ) : (
            <span className="font-medium">
              {t('attempts.viewing', { number: viewed, total: attemptCount })}
            </span>
          )}
        </PopoverTrigger>

        <PopoverContent align="start" className="w-80 gap-1 p-2">
          <div className="px-2 pt-1 text-sm font-medium">
            {t('attempts.title')}
          </div>
          <ol className="max-h-72 overflow-y-auto">
            {history.map((attempt) => (
              <li key={attempt.attempt_count}>
                <button
                  type="button"
                  aria-current={
                    attempt.attempt_count === viewed ? 'true' : undefined
                  }
                  onClick={() => {
                    onSelect(attempt.attempt_count)
                    setOpen(false)
                  }}
                  className="flex w-full gap-2.5 rounded-md px-2 py-1.5 text-left transition-colors hover:bg-muted/60 focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none aria-[current]:bg-muted"
                >
                  <span
                    className={cn(
                      'mt-1.5 size-2.5 shrink-0 rounded-full',
                      DOT_CLASS[attempt.status],
                    )}
                  />
                  <span className="min-w-0">
                    <span className="block">
                      <span className="font-medium">
                        {t('attempts.attempt', {
                          number: attempt.attempt_count,
                        })}
                      </span>
                      <span className="text-muted-foreground">
                        {' · '}
                        {t(`status.${attempt.status}`)}
                      </span>
                    </span>
                    <span className="block text-muted-foreground tabular-nums">
                      {time(attempt.created_at)} · {duration(attempt, t)}
                    </span>
                  </span>
                </button>
              </li>
            ))}
            {open && all.isPending && (
              <li className="px-2 py-1.5 text-muted-foreground">
                {t('common:loading')}
              </li>
            )}
            {missing > 0 && (
              <li className="px-2 py-1.5 text-muted-foreground">
                {t('attempts.missing', { count: missing })}
              </li>
            )}
          </ol>
        </PopoverContent>
      </Popover>

      {/* Always laid out: nothing moves when it shows. */}
      <button
        type="button"
        onClick={() => onSelect(attemptCount)}
        className={cn(
          'rounded-sm text-sm text-primary underline-offset-4 hover:underline focus-visible:ring-2 focus-visible:ring-ring/50 focus-visible:outline-none',
          onLatest && 'invisible',
        )}
      >
        {t('attempts.backToLatest')}
      </button>
    </span>
  )
}

/** Run time in its two largest units, e.g. "2 m 24 s". */
function duration(attempt: JobExecutionDetail, t: TFunction<'executions'>) {
  const end = isTerminalStatus(attempt.status)
    ? new Date(attempt.updated_at)
    : new Date()
  const secs = Math.max(
    0,
    Math.round((end.getTime() - new Date(attempt.created_at).getTime()) / 1000),
  )
  const [d, h, m, s] = [
    Math.floor(secs / 86400),
    Math.floor(secs / 3600) % 24,
    Math.floor(secs / 60) % 60,
    secs % 60,
  ]
  if (d) return t('attempts.duration.days', { a: d, b: h })
  if (h) return t('attempts.duration.hours', { a: h, b: m })
  if (m) return t('attempts.duration.minutes', { a: m, b: s })
  return t('attempts.duration.seconds', { a: s })
}
