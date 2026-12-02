/*
 * (C) Copyright 2026- ECMWF and individual contributors.
 *
 * This software is licensed under the terms of the Apache Licence Version 2.0
 * which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
 * In applying this licence, ECMWF does not waive the privileges and immunities
 * granted to it by virtue of its status as an intergovernmental organisation nor
 * does it submit to any jurisdiction.
 */

import type { ComparisonEntry } from '../entry-ref'
import { useJobStatus } from '@/api/hooks/useJobs'

/** Backend's map display issue for an output entry (#905), else null. */
export function useSkinnyWmsIssue(
  entry: ComparisonEntry | undefined,
): string | null {
  const output = entry?.kind === 'output' ? entry : undefined
  // Same query the lens start uses, so this comes from the cache.
  const outputs = useJobStatus(output?.jobId).data?.outputs
  if (!output || !outputs || !(output.taskId in outputs)) return null
  return outputs[output.taskId].skinnywms_issue ?? null
}
