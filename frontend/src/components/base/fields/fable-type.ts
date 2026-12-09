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
 * FableType: TypeScript mirror of fiab-core's value-type grammar
 * (python/fiab-core/src/fiab_core/types/fable_types.lark). The wire string
 * is the source of truth; `parseFableType` and `serializeValueType` are a
 * round-trip pair over it, held to fiab-core's conformance corpus by
 * fable-type-conformance.test.ts. Mocks and fixtures build value_type
 * strings through the factories.
 *
 * Parsing is strict: legacy spellings (aliases, casing, `optional[T]`) are
 * not grammar, and value-type-parser.ts normalizes them for the widgets.
 */

import { parseGrid } from './fields/grid'

/** A validation mixed into a type, eg `int{positive}`. */
export type FableTrait =
  | { name: 'positive' }
  | { name: 'nonNegative' }
  | { name: 'finite' }
  /** `arg` is the wire text: a number or an ISO 8601 duration. */
  | { name: 'divisibleBy'; arg: string }

type BareFableType =
  | { kind: 'str' }
  | { kind: 'int' }
  | { kind: 'float' }
  | { kind: 'date' }
  | { kind: 'datetime' }
  | { kind: 'timedelta' }
  | { kind: 'none' }
  | { kind: 'geodomain' }
  | { kind: 'geodomainSingle' }
  | { kind: 'bboxWSEN' }
  | { kind: 'grid' }
  | { kind: 'artifact' }
  | { kind: 'param' }
  | {
      kind: 'enum'
      closed: boolean
      subtype: FableType
      /** Wire items; numbers for canonically spelled int and float items. */
      items: ReadonlyArray<string | number>
    }
  | { kind: 'list'; item: FableType }
  | { kind: 'union'; types: ReadonlyArray<FableType> }

export type FableType = BareFableType & { traits?: ReadonlyArray<FableTrait> }

// -------- Factories (mirror the backend constructors) --------

export const stringType: FableType = { kind: 'str' }
export const intType: FableType = { kind: 'int' }
export const floatType: FableType = { kind: 'float' }
export const dateType: FableType = { kind: 'date' }
export const datetimeType: FableType = { kind: 'datetime' }
export const timedeltaType: FableType = { kind: 'timedelta' }
/** Only valid as a union member: `union[str,none]` admits an explicit null. */
export const noneType: FableType = { kind: 'none' }
export const geodomainType: FableType = { kind: 'geodomain' }
export const gridType: FableType = { kind: 'grid' }
export const artifactType: FableType = { kind: 'artifact' }
export const paramType: FableType = { kind: 'param' }

function inferSubtype(items: ReadonlyArray<string | number>): FableType {
  if (items.length > 0 && items.every((i) => typeof i === 'number')) {
    return items.every((i) => Number.isInteger(i)) ? intType : floatType
  }
  return stringType
}

export function closedEnum(
  items: ReadonlyArray<string | number>,
  subtype?: FableType,
): FableType {
  return {
    kind: 'enum',
    closed: true,
    subtype: subtype ?? inferSubtype(items),
    items,
  }
}

export function openEnum(
  items: ReadonlyArray<string | number>,
  subtype?: FableType,
): FableType {
  return {
    kind: 'enum',
    closed: false,
    subtype: subtype ?? inferSubtype(items),
    items,
  }
}

export function listOf(item: FableType): FableType {
  return { kind: 'list', item }
}

export function unionOf(types: ReadonlyArray<FableType>): FableType {
  return { kind: 'union', types }
}

export function withTraits(
  type: FableType,
  traits: ReadonlyArray<FableTrait>,
): FableType {
  return { ...type, traits }
}

// -------- Serialization (mirrors FableType.serialize) --------

/** Subtypes whose enum items `_serialize_enum_item` quotes. */
const QUOTED_ITEM_KINDS: ReadonlySet<FableType['kind']> = new Set([
  'str',
  'param',
  'artifact',
  'geodomainSingle',
])

function serializeTrait(trait: FableTrait): string {
  return trait.name === 'divisibleBy' ? `divisibleBy(${trait.arg})` : trait.name
}

function serializeBare(t: FableType): string {
  switch (t.kind) {
    case 'enum': {
      const keyword = t.closed ? 'enumClosed' : 'enumOpen'
      const quoted = QUOTED_ITEM_KINDS.has(t.subtype.kind)
      const items = t.items.map((item) => (quoted ? `'${item}'` : String(item)))
      return `${keyword}[${serializeValueType(t.subtype)}](${items.join(',')})`
    }
    case 'list':
      return `list[${serializeValueType(t.item)}]`
    case 'union':
      return `union[${t.types.map(serializeValueType).join(',')}]`
    // An atom's kind is its wire keyword.
    default:
      return t.kind
  }
}

export function serializeValueType(t: FableType): string {
  const bare = serializeBare(t)
  if (!t.traits?.length) return bare
  return `${bare}{${t.traits.map(serializeTrait).join(',')}}`
}

// -------- Values (mirrors FableType.validate_convert) --------

const PY_INT = /^\s*[+-]?\d+(?:_\d+)*\s*$/
const PY_DIGITS = String.raw`\d+(?:_\d+)*`
const PY_FLOAT = new RegExp(
  String.raw`^\s*[+-]?(?:(?:${PY_DIGITS}(?:\.(?:${PY_DIGITS})?)?|\.${PY_DIGITS})(?:e[+-]?${PY_DIGITS})?|inf(?:inity)?|nan)\s*$`,
  'i',
)
/** Python reads digits of any script, which the patterns here do not. */
const NON_ASCII = /[^\t\n\r -~]/

/** Python's `int(raw)`; null where it raises. */
function pyInt(raw: string): bigint | null {
  return PY_INT.test(raw) ? BigInt(raw.trim().replaceAll('_', '')) : null
}

/** Python's `float(raw)`; null where it raises. */
function pyFloat(raw: string): number | null {
  if (!PY_FLOAT.test(raw)) return null
  const text = raw.trim().replaceAll('_', '').toLowerCase()
  const special = /^([+-]?)(inf|nan)/.exec(text)
  if (!special) return Number(text)
  if (special[2] === 'nan') return NaN
  return special[1] === '-' ? -Infinity : Infinity
}

/** A timedelta stays under a thousand million days. */
const DURATION_LIMIT_SECONDS = 1_000_000_000n * 86_400n
const DURATION =
  /^P?(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)(?:\.(\d+))?S)?)?$/

/** `dt_util.parse_timedelta(raw)` in microseconds, 'inexact' past its float precision; null where it raises. */
function durationMicros(raw: string): bigint | 'inexact' | null {
  const match = DURATION.exec(raw.trim())
  const parts: Array<string | undefined> = match?.slice(1) ?? []
  if (parts.slice(0, 5).every((part) => part === undefined)) return null
  const [weeks, days, hours, minutes, seconds] = parts.map((part) =>
    BigInt(part ?? 0),
  )
  const fraction = parts[5] ?? ''
  const whole =
    ((weeks * 7n + days) * 24n + hours) * 3600n + minutes * 60n + seconds
  if (whole >= DURATION_LIMIT_SECONDS) return null
  // Python rounds the float seconds to a microsecond.
  if (fraction.length > 6 || seconds >= 1_000_000_000n) return 'inexact'
  return whole * 1_000_000n + BigInt(fraction.padEnd(6, '0'))
}

const DATE = String.raw`(\d{4})-(\d{1,2})-(\d{1,2})`
const PY_DATE = new RegExp(`^${DATE}$`)
/** An offset stays under 24 hours; `strptime` reads the Z in upper case only. */
const PY_UTC_OFFSET = String.raw`Z|[+-](?:[01]\d|2[0-3]):?[0-5]\d(?::?[0-5]\d(?:\.\d{1,6})?)?`
/** `strptime` reads the T in either case. */
const PY_DATETIME = new RegExp(
  String.raw`^${DATE}[Tt](\d{1,2}):(\d{1,2}):(\d{1,2})(?:\.\d{1,6})?(?:${PY_UTC_OFFSET})?$`,
)

function isCalendarDate(year: number, month: number, day: number): boolean {
  const date = new Date(Date.UTC(2000, month - 1, day))
  date.setUTCFullYear(year)
  return (
    year >= 1 && date.getUTCMonth() === month - 1 && date.getUTCDate() === day
  )
}

/** `strptime` with DateType's format, or with DatetimeType's four. */
function isDateOrDatetime(raw: string, withTime: boolean): boolean {
  const match = (withTime ? PY_DATETIME : PY_DATE).exec(raw)
  if (!match) return false
  const [year, month, day, hour = 0, minute = 0, second = 0] = match
    .slice(1)
    .map(Number)
  return (
    isCalendarDate(year, month, day) && hour < 24 && minute < 60 && second < 60
  )
}

/** Only a resolution may carry whitespace, which Python's float strips. */
function isGridString(value: string): boolean {
  const parsed = parseGrid(value)
  return parsed.ok && (parsed.spec.kind === 'latlon' || value === value.trim())
}

/** GridType also takes a resolution, or a pair of them, as numbers. */
function isGridNumbers(value: unknown): boolean {
  const resolutions =
    Array.isArray(value) && value.length === 2 ? value : [value]
  return resolutions.every(
    (resolution) =>
      typeof resolution === 'number' && parseGrid(String(resolution)).ok,
  )
}

/** A converted value that traits apply to, in Python's own arithmetic. */
type Amount =
  | { unit: 'int'; value: bigint }
  | { unit: 'float'; value: number }
  | { unit: 'micros'; value: bigint | 'inexact' }

/** A verdict that holds for certain, or null where this mirror cannot tell. */
type Verdict = boolean | null

/** Python's `value % divisor == 0`. */
function isDivisible(amount: Amount, arg: string): Verdict {
  if (NON_ASCII.test(arg)) return null
  if (amount.unit === 'micros') {
    const divisor = durationMicros(arg)
    if (divisor === 'inexact' || amount.value === 'inexact') return null
    return divisor !== null && divisor !== 0n && amount.value % divisor === 0n
  }
  // DivisibleBy reads its argument as an int first, and ints divide exactly.
  const whole = pyInt(arg)
  if (amount.unit === 'int' && whole !== null) {
    return whole !== 0n && amount.value % whole === 0n
  }
  const divisor = pyFloat(arg)
  return (
    divisor !== null && divisor !== 0 && Number(amount.value) % divisor === 0
  )
}

function satisfiesTrait(trait: FableTrait, amount: Amount): Verdict {
  if (trait.name === 'divisibleBy') return isDivisible(amount, trait.arg)
  // `math.isfinite` holds for every int and raises on a timedelta.
  if (trait.name === 'finite') {
    return amount.unit === 'float'
      ? Number.isFinite(amount.value)
      : amount.unit === 'int'
  }
  if (amount.value === 'inexact') return null
  return trait.name === 'positive' ? amount.value > 0 : amount.value >= 0
}

/** The kinds whose string conversion is mirrored here. */
const CONVERTED_KINDS: ReadonlySet<FableType['kind']> = new Set([
  'int',
  'float',
  'timedelta',
  'date',
  'datetime',
  'grid',
])

/** The value as an amount, or the verdict itself where traits cannot apply. */
function convert(kind: FableType['kind'], value: unknown): Amount | Verdict {
  if (kind === 'str') return typeof value === 'string'
  if (kind === 'none') return value === null
  if (!CONVERTED_KINDS.has(kind)) return null
  if (kind === 'grid' && typeof value !== 'string') return isGridNumbers(value)
  if (typeof value !== 'string') return false
  if (NON_ASCII.test(value)) return null
  switch (kind) {
    case 'int': {
      const whole = pyInt(value)
      return whole !== null && { unit: 'int', value: whole }
    }
    case 'float': {
      const float = pyFloat(value)
      return float !== null && { unit: 'float', value: float }
    }
    case 'timedelta': {
      const micros = durationMicros(value)
      return micros !== null && { unit: 'micros', value: micros }
    }
    case 'date':
    case 'datetime':
      return isDateOrDatetime(value, kind === 'datetime')
    // Python's float also reads `_` between a resolution's digits.
    default:
      return value.includes('_') ? null : isGridString(value)
  }
}

/**
 * Whether the backend takes `value` for `type`, traits included. A boolean is
 * certain; null is for what this mirror cannot check: lists, unions, closed
 * enums, the types the backend validates against its own data, and values
 * Python reads differently from the patterns here.
 */
export function acceptsValue(type: FableType, value: unknown): Verdict {
  const traits = type.traits ?? []
  if (type.kind === 'enum' && !type.closed) {
    const subtypeTraits = type.subtype.traits ?? []
    return acceptsValue(
      withTraits(type.subtype, [...subtypeTraits, ...traits]),
      value,
    )
  }
  const converted = convert(type.kind, value)
  if (converted === null || converted === false) return converted
  // Traits apply Python operators, mirrored for amounts only.
  if (converted === true) return traits.length > 0 ? null : true
  const verdicts = traits.map((trait) => satisfiesTrait(trait, converted))
  if (verdicts.includes(false)) return false
  return verdicts.includes(null) ? null : true
}

export type FableEnumType = Extract<FableType, { kind: 'enum' }>

const PLAIN_DECIMAL = /^-?\d+(\.\d+)?$/

/** An enum's items as the values a field holds: a plain decimal in its shortest spelling, any other item as spelled. */
export function enumValues(type: FableEnumType): Array<string> {
  const kind = type.subtype.kind
  return type.items.map((item) => {
    if (typeof item === 'number') return String(item)
    if (!PLAIN_DECIMAL.test(item)) return item
    if (kind === 'int') return pyInt(item)?.toString() ?? item
    return kind === 'float' ? String(Number(item)) : item
  })
}

// -------- Parsing (mirrors fable_types.lark) --------

const ATOM_KEYWORDS = [
  'str',
  'int',
  'float',
  'date',
  'datetime',
  'timedelta',
  'none',
  'param',
  'artifact',
  'geodomainSingle',
  'geodomain',
  'bboxWSEN',
  'grid',
] as const
const GENERIC_KEYWORDS = ['enumClosed', 'enumOpen', 'list', 'union'] as const
const TRAIT_KEYWORDS = [
  'positive',
  'nonNegative',
  'finite',
  'divisibleBy',
] as const

/** Every keyword of the grammar, in its canonical spelling. */
export const GRAMMAR_KEYWORDS: ReadonlyArray<string> = [
  ...ATOM_KEYWORDS,
  ...GENERIC_KEYWORDS,
  ...TRAIT_KEYWORDS,
]

/** The lexer takes the longest keyword: `datetime` before `date`. */
function longestFirst<T extends string>(words: ReadonlyArray<T>): Array<T> {
  return [...words].sort((a, b) => b.length - a.length)
}

const TYPE_KEYWORDS = longestFirst([...ATOM_KEYWORDS, ...GENERIC_KEYWORDS])
const TRAITS_LONGEST_FIRST = longestFirst(TRAIT_KEYWORDS)

const WHITESPACE = /[ \t\f\r\n]*/y
const BARE_ITEM = /[^\s,()'"](?:[^,()'"]*[^\s,()'"])?/y
const QUOTED_ITEM = /'[^']*'|"[^"]*"/y
const TRAIT_ARG = /[^\s,(){}[\]]+/y

/** A cursor over the expression; whitespace between tokens is skipped. */
class Reader {
  private readonly text: string
  private position = 0

  constructor(text: string) {
    this.text = text
  }

  /** Consume a sticky pattern's match at the next token. */
  match(pattern: RegExp): string | null {
    WHITESPACE.lastIndex = this.position
    WHITESPACE.exec(this.text)
    pattern.lastIndex = WHITESPACE.lastIndex
    const found = pattern.exec(this.text)?.[0] ?? null
    if (found !== null) this.position = pattern.lastIndex
    return found
  }

  peek(literal: string): boolean {
    WHITESPACE.lastIndex = this.position
    WHITESPACE.exec(this.text)
    return this.text.startsWith(literal, WHITESPACE.lastIndex)
  }

  eat(literal: string): boolean {
    if (!this.peek(literal)) return false
    this.position = WHITESPACE.lastIndex + literal.length
    return true
  }

  /** Consume the first of `words`, which are ordered longest first. */
  eatOneOf<T extends string>(words: ReadonlyArray<T>): T | null {
    return words.find((word) => this.eat(word)) ?? null
  }

  atEnd(): boolean {
    return this.peek('') && WHITESPACE.lastIndex === this.text.length
  }
}

/** `item (',' item)* ','? close`: the shape of unions, enum items and traits. */
function parseSequence<T>(
  reader: Reader,
  close: string,
  parseItem: (reader: Reader) => T | null,
): Array<T> | null {
  const items: Array<T> = []
  do {
    const item = parseItem(reader)
    if (item === null) return null
    items.push(item)
  } while (reader.eat(',') && !reader.peek(close))
  return reader.eat(close) ? items : null
}

function parseEnumItem(reader: Reader): string | null {
  const quoted = reader.match(QUOTED_ITEM)
  return quoted !== null ? quoted.slice(1, -1) : reader.match(BARE_ITEM)
}

/** Canonically spelled numbers become numbers; any other item stays text. */
function readEnumItem(raw: string, subtype: FableType): string | number {
  if (subtype.kind !== 'int' && subtype.kind !== 'float') return raw
  const number = Number(raw)
  return String(number) === raw ? number : raw
}

function parseTrait(reader: Reader): FableTrait | null {
  const name = reader.eatOneOf(TRAITS_LONGEST_FIRST)
  if (name === null) return null
  if (name !== 'divisibleBy') return { name }
  if (!reader.eat('(')) return null
  const arg = reader.match(TRAIT_ARG)
  if (arg === null || !reader.eat(')')) return null
  // DivisibleBy takes a number or a duration.
  const known = pyFloat(arg) !== null || durationMicros(arg) !== null
  return known || NON_ASCII.test(arg) ? { name, arg } : null
}

function parseBare(reader: Reader): FableType | null {
  const keyword = reader.eatOneOf(TYPE_KEYWORDS)
  switch (keyword) {
    case null:
      return null
    case 'list': {
      if (!reader.eat('[')) return null
      const item = parseType(reader)
      return item && reader.eat(']') ? { kind: 'list', item } : null
    }
    case 'union': {
      if (!reader.eat('[')) return null
      const types = parseSequence(reader, ']', parseType)
      return types && { kind: 'union', types }
    }
    case 'enumClosed':
    case 'enumOpen': {
      if (!reader.eat('[')) return null
      const subtype = parseType(reader)
      if (!subtype || !reader.eat(']') || !reader.eat('(')) return null
      const items = parseSequence(reader, ')', parseEnumItem)
      // The backend converts every item by the subtype.
      if (!items?.every((item) => acceptsValue(subtype, item) !== false)) {
        return null
      }
      return {
        kind: 'enum',
        closed: keyword === 'enumClosed',
        subtype,
        items: items.map((item) => readEnumItem(item, subtype)),
      }
    }
    default:
      return { kind: keyword }
  }
}

function parseType(reader: Reader): FableType | null {
  const bare = parseBare(reader)
  if (!bare || !reader.eat('{')) return bare
  const traits = parseSequence(reader, '}', parseTrait)
  return traits && withTraits(bare, traits)
}

/** Parse a complete value_type expression; null when the backend would reject it. */
export function parseFableType(expr: string): FableType | null {
  const reader = new Reader(expr)
  const parsed = parseType(reader)
  return parsed && reader.atEnd() ? parsed : null
}
