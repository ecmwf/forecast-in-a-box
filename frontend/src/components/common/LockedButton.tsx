/*
 * (C) Copyright 2026- ECMWF and individual contributors.
 *
 * This software is licensed under the terms of the Apache Licence Version 2.0
 * which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
 * In applying this licence, ECMWF does not waive the privileges and immunities
 * granted to it by virtue of its status as an intergovernmental organisation nor
 * does it submit to any jurisdiction.
 */

import type { ComponentProps } from 'react'
import { Button } from '@/components/ui/button'
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from '@/components/ui/tooltip'
import { cn } from '@/lib/utils'

/** A button that is off but stays focusable, with the reason in a tooltip. */
export function LockedButton({
  reason,
  className,
  children,
  ...props
}: Omit<ComponentProps<typeof Button>, 'disabled' | 'onClick'> & {
  reason: string
}) {
  return (
    <Tooltip>
      <TooltipTrigger
        render={
          <Button
            disabled
            focusableWhenDisabled
            className={cn(
              'aria-disabled:cursor-not-allowed aria-disabled:opacity-50',
              className,
            )}
            {...props}
          />
        }
      >
        {children}
      </TooltipTrigger>
      <TooltipContent>{reason}</TooltipContent>
    </Tooltip>
  )
}
