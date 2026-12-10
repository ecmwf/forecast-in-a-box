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
 * fiab-core's types conformance suite, run against the frontend mirror.
 * The corpus and its checks are those of
 * python/fiab-core/scripts/run_types_conformance.py.
 */

import { describe, expect, it } from 'vitest'
import invalidCorpus from '../../../../../python/fiab-core/tests/conformance/invalid_types.jsonl?raw'
import validCorpus from '../../../../../python/fiab-core/tests/conformance/valid_types.jsonl?raw'
import type { FableTrait, FableType } from '@/components/base/fields/fable-type'
import {
  acceptsValue,
  parseFableType,
  serializeValueType,
} from '@/components/base/fields/fable-type'

/** A node of the AST that fiab-core's AstDumpTransformer emits. */
interface AstNode {
  name: string
  item?: AstNode
  types?: Array<AstNode>
  subtype?: AstNode
  items?: Array<string>
  traits?: Array<{ name: string; arg?: string }>
}

interface ValidCase {
  term: string
  ast: AstNode
  value_valid: unknown
  value_invalid: unknown
}

interface InvalidCase {
  term: string
}

function readJsonl<T>(corpus: string): Array<T> {
  return corpus
    .split('\n')
    .filter((line) => line.trim())
    .map((line) => JSON.parse(line) as T)
}

const validCases = readJsonl<ValidCase>(validCorpus)
const invalidCases = readJsonl<InvalidCase>(invalidCorpus)

/** fiab-core class names, without their `Type` suffix, by frontend kind. */
const ATOM_NAMES: Partial<Record<FableType['kind'], string>> = {
  str: 'String',
  int: 'Int',
  float: 'Float',
  date: 'Date',
  datetime: 'Datetime',
  timedelta: 'TimeDelta',
  none: 'None',
  param: 'Parameter',
  artifact: 'Artifact',
  geodomainSingle: 'GeoDomainSingle',
  geodomain: 'GeoDomain',
  bboxWSEN: 'BoundingBoxWSEN',
  grid: 'Grid',
}

const TRAIT_NAMES: Record<FableTrait['name'], string> = {
  positive: 'Positive',
  nonNegative: 'NonNegative',
  finite: 'Finite',
  divisibleBy: 'DivisibleBy',
}

function bareAst(type: FableType): AstNode {
  switch (type.kind) {
    case 'enum':
      return {
        name: type.closed ? 'ClosedEnum' : 'OpenEnum',
        subtype: toAst(type.subtype),
        items: type.items.map(String),
      }
    case 'list':
      return { name: 'List', item: toAst(type.item) }
    case 'union':
      return { name: 'Union', types: type.types.map(toAst) }
    default:
      return { name: ATOM_NAMES[type.kind] ?? type.kind }
  }
}

function toAst(type: FableType): AstNode {
  const node = bareAst(type)
  if (!type.traits?.length) return node
  const traits = type.traits.map((trait) => ({
    name: TRAIT_NAMES[trait.name],
    ...(trait.name === 'divisibleBy' && { arg: trait.arg }),
  }))
  return { ...node, traits }
}

function parseValid(term: string): FableType {
  const parsed = parseFableType(term)
  if (!parsed) throw new Error(`${JSON.stringify(term)} does not parse`)
  return parsed
}

describe('fiab-core types conformance', () => {
  it('reads both corpus files', () => {
    expect(validCases.length).toBeGreaterThan(0)
    expect(invalidCases.length).toBeGreaterThan(0)
  })

  it.for(validCases)('parses $term to the backend AST', ({ term, ast }) => {
    expect(toAst(parseValid(term))).toEqual(ast)
  })

  it.for(validCases)('serializes $term back to itself', ({ term }) => {
    expect(serializeValueType(parseValid(term))).toBe(term)
  })

  it.for(invalidCases)('rejects %j', ({ term }) => {
    expect(parseFableType(term)).toBeNull()
  })

  describe('values', () => {
    const verdicts = validCases.map((valid) => {
      const type = parseValid(valid.term)
      return {
        ...valid,
        accepted: acceptsValue(type, valid.value_valid),
        rejected: acceptsValue(type, valid.value_invalid),
      }
    })

    it.for(verdicts.filter((verdict) => verdict.accepted !== null))(
      'takes $value_valid and not $value_invalid for $term',
      ({ accepted, rejected }) => {
        expect(accepted).toBe(true)
        expect(rejected).toBe(false)
      },
    )

    // The skip list: remove a name once acceptsValue covers that type.
    it('leaves unchecked only the types without a frontend validator', () => {
      const unchecked = verdicts
        .filter((verdict) => verdict.accepted === null)
        .map((verdict) => verdict.ast.name)
      expect([...new Set(unchecked)].sort()).toEqual([
        'Artifact',
        'BoundingBoxWSEN',
        'ClosedEnum',
        'GeoDomain',
        'GeoDomainSingle',
        'List',
        'Parameter',
        'Union',
      ])
    })
  })
})
