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
 * Value Type Parser — widget projection over the FableType grammar.
 *
 * fable-type.ts owns the wire grammar (parse/serialize); this module
 * flattens a parsed type onto the field widgets. It also reads the legacy
 * spellings the strict grammar rejects: keyword aliases (`string`, `integer`,
 * `number`, `date-iso8601`, bare `enum`), any keyword casing, `optional[T]`.
 * Traits do not change the widget.
 *
 *
 * - str → string input
 * - int → number input (step=1)
 * - float → number input (step=any)
 * - datetime → datetime-local input
 * - date (legacy alias date-iso8601) → date input
 * - list[str] / list[int] → tag input (badges with add/remove)
 * - enum[str]('a','b','c') → select dropdown (open: suggestions, accept any string)
 * - enumClosed[str]('a','b','c') → select dropdown (closed: must be one of the listed)
 * - list[enumClosed[str]('a','b')] → multi-select restricted to the listed items
 * - list[enum[str]('a','b')] → multi-select with suggestions, accept any string
 * - geodomain → geographic-area picker (presets / countries / draw a box)
 * - grid / enumOpen[grid](...) -> grid picker with validated free entry
 * - artifact / enum[artifact](…) → artifact catalogue picker
 * - param → string input; list[param] → tag input labelled via `lookup`
 * - optional[T] → same widget as T, with optional=true flag (legacy — the
 *   current backend grammar has no optional wrapper)
 *
 * `enum`/`enumList` carry `closed: boolean` (closed vs open);
 * anemoiSource's `input_source` ships the open form.
 *
 * str/int/float/param enum subtypes render as selects over the wire strings;
 * anything else the grammar knows but no widget exists for (other enum
 * subtypes, union, bboxWSEN, …) falls back to `unknown`.
 */

import { GRAMMAR_KEYWORDS, enumValues, parseFableType } from './fable-type'
import { DEFAULT_GRID_SUGGESTIONS } from './fields/grid'
import type { FableType } from './fable-type'
import { getAppTimeZone, todayInZone } from '@/lib/datetime'

/** Values that are ids for a backend lookup, labelled for display. */
export type DisplayLookup = 'param'

export type ParsedValueType =
  | { type: 'string'; optional?: boolean }
  | { type: 'int'; optional?: boolean }
  | { type: 'float'; optional?: boolean }
  | { type: 'datetime'; optional?: boolean }
  | { type: 'date'; optional?: boolean }
  | {
      type: 'list'
      itemType: 'string'
      lookup?: DisplayLookup
      optional?: boolean
    }
  | { type: 'list'; itemType: 'int'; optional?: boolean }
  | {
      type: 'enum'
      options: Array<string>
      /** `enumClosed[…]` ⇒ true (must be in `options`); `enum[…]` ⇒ false. */
      closed: boolean
      lookup?: DisplayLookup
      optional?: boolean
    }
  | {
      type: 'enumList'
      options: Array<string>
      /** `list[enumClosed[…]]` ⇒ true; `list[enum[…]]` ⇒ false. */
      closed: boolean
      lookup?: DisplayLookup
      optional?: boolean
    }
  | { type: 'geodomain'; optional?: boolean }
  | {
      type: 'grid'
      /** Suggested grids; `closed` means no free entry. */
      options: Array<string>
      closed: boolean
      optional?: boolean
    }
  | {
      type: 'artifact'
      /** Wire ids to choose from; absent means the whole catalogue. */
      options?: Array<string>
      optional?: boolean
    }
  | { type: 'unknown'; raw: string; optional?: boolean }

/**
 * Parse a value_type string from the backend catalogue into a structured type
 */
export function parseValueType(valueType: string | undefined): ParsedValueType {
  if (!valueType) {
    return { type: 'string' }
  }

  const trimmed = valueType.trim()

  // Legacy optional wrapper: unwrap "optional[<inner>]" and mark the result
  // optional. Recurses so optional[int], optional[enum[...]] etc. all work.
  const optionalMatch = trimmed.match(/^optional\[(.+)\]$/i)
  if (optionalMatch) {
    const inner = parseValueType(optionalMatch[1])
    return { ...inner, optional: true }
  }

  const parsed = parseFableTypeLenient(trimmed)
  return parsed ? flatten(parsed, trimmed) : { type: 'unknown', raw: trimmed }
}

/** Canonical keyword by its lower-case spelling, legacy aliases included. */
const CANONICAL_KEYWORDS = new Map<string, string>([
  ...GRAMMAR_KEYWORDS.map(
    (keyword) => [keyword.toLowerCase(), keyword] as const,
  ),
  ['string', 'str'],
  ['integer', 'int'],
  ['number', 'float'],
  ['date-iso8601', 'date'],
  // The backend never emitted a bare `enum`; it reads as the open form.
  ['enum', 'enumOpen'],
])

const QUOTED_PAREN_OR_WORD = /'[^']*'|"[^"]*"|[()]|[a-z][a-z0-9-]*/gi

/** Respell keywords canonically; text in parentheses (items, arguments) is kept. */
function canonicalizeKeywords(expr: string): string {
  let depth = 0
  return expr.replace(QUOTED_PAREN_OR_WORD, (token) => {
    if (token === '(') depth++
    else if (token === ')') depth--
    else if (depth === 0) {
      return CANONICAL_KEYWORDS.get(token.toLowerCase()) ?? token
    }
    return token
  })
}

/** The strict grammar first, then its legacy spellings. */
export function parseFableTypeLenient(expr: string): FableType | null {
  return parseFableType(expr) ?? parseFableType(canonicalizeKeywords(expr))
}

/** The labelled leaf kind under any list/enum wrapper. */
export function displayKindOf(
  valueType: string | undefined,
): 'param' | 'artifact' | null {
  let t = valueType ? parseFableTypeLenient(valueType.trim()) : null
  if (t?.kind === 'list') t = t.item
  if (t?.kind === 'enum') t = t.subtype
  return t?.kind === 'param' || t?.kind === 'artifact' ? t.kind : null
}

/** str/int/float/param enums render as selects over the wire strings —
 *  param members serialize quoted like str items. */
function isSelectEnum(t: FableType): t is Extract<FableType, { kind: 'enum' }> {
  return (
    t.kind === 'enum' &&
    (t.subtype.kind === 'str' ||
      t.subtype.kind === 'int' ||
      t.subtype.kind === 'float' ||
      t.subtype.kind === 'param')
  )
}

function lookupOf(t: FableType): { lookup?: DisplayLookup } {
  return t.kind === 'param' ? { lookup: 'param' } : {}
}

function flatten(t: FableType, raw: string): ParsedValueType {
  switch (t.kind) {
    case 'str':
      return { type: 'string' }
    case 'artifact':
      return { type: 'artifact' }
    // Free-text param stays unlabelled (a lookup per keystroke).
    case 'param':
      return { type: 'string' }
    case 'int':
      return { type: 'int' }
    case 'float':
      return { type: 'float' }
    case 'datetime':
      return { type: 'datetime' }
    case 'date':
      return { type: 'date' }
    case 'geodomain':
      return { type: 'geodomain' }
    case 'grid':
      return {
        type: 'grid',
        options: [...DEFAULT_GRID_SUGGESTIONS],
        closed: false,
      }
    case 'enum':
      if (t.subtype.kind === 'artifact') {
        return { type: 'artifact', options: enumValues(t) }
      }
      // Not a select: EnumField has no free entry and ignores `closed`.
      if (t.subtype.kind === 'grid') {
        return { type: 'grid', options: enumValues(t), closed: t.closed }
      }
      if (isSelectEnum(t)) {
        return {
          type: 'enum',
          options: enumValues(t),
          closed: t.closed,
          ...lookupOf(t.subtype),
        }
      }
      return { type: 'unknown', raw }
    case 'list':
      if (t.item.kind === 'str') return { type: 'list', itemType: 'string' }
      if (t.item.kind === 'param') {
        return { type: 'list', itemType: 'string', lookup: 'param' }
      }
      if (t.item.kind === 'int') return { type: 'list', itemType: 'int' }
      if (isSelectEnum(t.item)) {
        return {
          type: 'enumList',
          options: enumValues(t.item),
          closed: t.item.closed,
          ...lookupOf(t.item.subtype),
        }
      }
      return { type: 'unknown', raw }
    // Grammar-valid but widget-less: geodomainSingle, bboxWSEN, union,
    // timedelta, none.
    default:
      return { type: 'unknown', raw }
  }
}

/**
 * Get a default value for a parsed value type
 */
export function getDefaultValueForType(parsedType: ParsedValueType): string {
  switch (parsedType.type) {
    case 'string':
      return ''
    case 'int':
      return '0'
    case 'float':
      return '0.0'
    case 'datetime':
      // Canonical value is naive UTC — default to today's 00:00 UTC (00z run).
      return `${todayInZone('UTC')}T00:00:00`
    case 'date':
      // A calendar date has no instant; use "today" in the app timezone.
      return todayInZone(getAppTimeZone())
    case 'list':
      return ''
    case 'enum':
      return parsedType.options[0] ?? ''
    case 'enumList':
      return ''
    case 'geodomain':
      return ''
    case 'grid':
      return parsedType.options[0] ?? ''
    case 'artifact':
      return parsedType.options?.[0] ?? ''
    case 'unknown':
      return ''
  }
}
