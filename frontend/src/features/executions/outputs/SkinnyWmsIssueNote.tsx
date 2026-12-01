/*
 * (C) Copyright 2026- ECMWF and individual contributors.
 *
 * This software is licensed under the terms of the Apache Licence Version 2.0
 * which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
 * In applying this licence, ECMWF does not waive the privileges and immunities
 * granted to it by virtue of its status as an intergovernmental organisation nor
 * does it submit to any jurisdiction.
 */

import { AlertCircle } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { P } from '@/components/base/typography'
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from '@/components/ui/tooltip'

/** Warning for an output the map server is known to display incorrectly (#905). */
export function SkinnyWmsIssueNote({
  issue,
  compact = false,
}: {
  /** Backend explanation, e.g. "offending dimension: number". */
  issue: string
  /** Icon only. */
  compact?: boolean
}) {
  const { t } = useTranslation('executions')
  const label = t('storedOutputs.displayIssue')
  return (
    <TooltipProvider delay={120}>
      <Tooltip>
        <TooltipTrigger
          render={
            compact ? (
              <button
                type="button"
                aria-label={label}
                className="inline-flex shrink-0 items-center rounded-sm"
              />
            ) : (
              <button
                type="button"
                className="flex w-fit items-center gap-1.5 text-left text-sm text-muted-foreground"
              />
            )
          }
        >
          <AlertCircle
            className={
              compact
                ? 'h-4 w-4 text-amber-600 dark:text-amber-400'
                : 'h-3.5 w-3.5 shrink-0 text-amber-600 dark:text-amber-400'
            }
          />
          {!compact && label}
        </TooltipTrigger>
        <TooltipContent>
          <div className="flex max-w-xs flex-col gap-1">
            <P className="text-sm text-inherit">
              {t('storedOutputs.displayIssueHint')}
            </P>
            <P className="font-mono text-xs text-inherit opacity-70">{issue}</P>
          </div>
        </TooltipContent>
      </Tooltip>
    </TooltipProvider>
  )
}
