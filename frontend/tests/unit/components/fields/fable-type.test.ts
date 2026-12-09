/*
 * (C) Copyright 2026- ECMWF and individual contributors.
 *
 * This software is licensed under the terms of the Apache Licence Version 2.0
 * which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
 * In applying this licence, ECMWF does not waive the privileges and immunities
 * granted to it by virtue of its status as an intergovernmental organisation nor
 * does it submit to any jurisdiction.
 */

import { describe, expect, it } from 'vitest'
import {
  acceptsValue,
  artifactType,
  closedEnum,
  dateType,
  datetimeType,
  floatType,
  geodomainType,
  gridType,
  intType,
  listOf,
  noneType,
  openEnum,
  paramType,
  parseFableType,
  serializeValueType,
  stringType,
  timedeltaType,
  unionOf,
  withTraits,
} from '@/components/base/fields/fable-type'

describe('serializeValueType', () => {
  // Pinned to the exact strings fiab-core's FableType.serialize() emits —
  // if one of these fails, the backend grammar moved and the whole module
  // needs re-alignment, not just the test.
  it('serializes atoms to the backend wire strings', () => {
    expect(serializeValueType(stringType)).toBe('str')
    expect(serializeValueType(intType)).toBe('int')
    expect(serializeValueType(floatType)).toBe('float')
    expect(serializeValueType(dateType)).toBe('date')
    expect(serializeValueType(datetimeType)).toBe('datetime')
    expect(serializeValueType(timedeltaType)).toBe('timedelta')
    expect(serializeValueType(noneType)).toBe('none')
    expect(serializeValueType(geodomainType)).toBe('geodomain')
    expect(serializeValueType(gridType)).toBe('grid')
    expect(serializeValueType(artifactType)).toBe('artifact')
    expect(serializeValueType(paramType)).toBe('param')
  })

  // fiab-core `_serialize_enum_item` dispatches on the declared subtype.
  it('leaves date and datetime enum items unquoted', () => {
    expect(serializeValueType(closedEnum(['2026-01-01'], dateType))).toBe(
      'enumClosed[date](2026-01-01)',
    )
    expect(
      serializeValueType(openEnum(['2026-01-01T00:00:00'], datetimeType)),
    ).toBe('enumOpen[datetime](2026-01-01T00:00:00)')
    // GridType.value_to_str items (ecmwf#667).
    expect(
      serializeValueType(
        openEnum(['auto', '0.25', '0.5', '1', 'O96', 'O320', 'N320'], gridType),
      ),
    ).toBe('enumOpen[grid](auto,0.25,0.5,1,O96,O320,N320)')
    // str-ish subtypes stay quoted, including artifact and param.
    expect(serializeValueType(closedEnum(['fc:t:step0'], artifactType))).toBe(
      "enumClosed[artifact]('fc:t:step0')",
    )
  })

  // Real emitters from fiab-plugin-ecmwf blocks.py / anemoi blocks.py.
  it('serializes enums exactly like the backend emitters', () => {
    expect(serializeValueType(closedEnum(['mars', 'ecmwf-open-data']))).toBe(
      "enumClosed[str]('mars','ecmwf-open-data')",
    )
    expect(serializeValueType(closedEnum(['png', 'pdf', 'svg']))).toBe(
      "enumClosed[str]('png','pdf','svg')",
    )
    expect(serializeValueType(openEnum(['mars', 'opendata', 'polytope']))).toBe(
      "enumOpen[str]('mars','opendata','polytope')",
    )
  })

  it('serializes numeric enums with inferred subtype and unquoted items', () => {
    expect(serializeValueType(closedEnum([1, 2, 3]))).toBe(
      'enumClosed[int](1,2,3)',
    )
    expect(serializeValueType(openEnum([0.5, 1.5]))).toBe(
      'enumOpen[float](0.5,1.5)',
    )
  })

  it('quotes by the subtype, whatever the item was built from', () => {
    expect(serializeValueType(closedEnum([1, 2], stringType))).toBe(
      "enumClosed[str]('1','2')",
    )
    expect(serializeValueType(closedEnum(['1.0', 2.5], floatType))).toBe(
      'enumClosed[float](1.0,2.5)',
    )
  })

  it('appends traits after the type they decorate', () => {
    expect(
      serializeValueType(withTraits(intType, [{ name: 'positive' }])),
    ).toBe('int{positive}')
    expect(
      serializeValueType(
        withTraits(floatType, [
          { name: 'finite' },
          { name: 'divisibleBy', arg: '0.5' },
        ]),
      ),
    ).toBe('float{finite,divisibleBy(0.5)}')
    expect(
      serializeValueType(
        withTraits(
          listOf(withTraits(timedeltaType, [{ name: 'nonNegative' }])),
          [{ name: 'positive' }],
        ),
      ),
    ).toBe('list[timedelta{nonNegative}]{positive}')
  })

  it('serializes lists and unions recursively', () => {
    expect(serializeValueType(listOf(stringType))).toBe('list[str]')
    expect(serializeValueType(listOf(closedEnum(['2t', 'msl'])))).toBe(
      "list[enumClosed[str]('2t','msl')]",
    )
    expect(serializeValueType(unionOf([intType, stringType]))).toBe(
      'union[int,str]',
    )
  })
})

describe('parseFableType', () => {
  it('round-trips every representative type', () => {
    const representatives = [
      stringType,
      intType,
      floatType,
      dateType,
      datetimeType,
      geodomainType,
      artifactType,
      paramType,
      closedEnum(['mars', 'ecmwf-open-data']),
      closedEnum(['fc:t:step0', 'fc:t:step6'], artifactType),
      closedEnum(['2026-01-01', '2026-01-02'], dateType),
      openEnum(['2026-01-01T00:00:00'], datetimeType),
      listOf(closedEnum(['2026-01-01'], dateType)),
      openEnum(['mars', 'opendata', 'polytope']),
      closedEnum([1, 2, 3]),
      openEnum([0.5, 1.5]),
      listOf(stringType),
      listOf(intType),
      listOf(closedEnum(['2t', 'msl'])),
      unionOf([intType, stringType]),
      unionOf([listOf(intType), closedEnum(['a', 'b'])]),
      // fiab-core #691 (none) and #704 (timedelta) in every documented position.
      timedeltaType,
      listOf(timedeltaType),
      unionOf([timedeltaType, stringType]),
      unionOf([datetimeType, timedeltaType]),
      unionOf([stringType, noneType]),
      closedEnum(['PT3H', 'PT6H'], timedeltaType),
      // fiab-core grid (ecmwf#667).
      gridType,
      listOf(gridType),
      openEnum(['auto', '0.25', '0.25/0.5', 'O96', 'N320'], gridType),
      closedEnum(['auto', 'O96'], gridType),
    ]
    for (const t of representatives) {
      expect(parseFableType(serializeValueType(t))).toEqual(t)
    }
  })

  it('reads the none and timedelta atoms exactly as the backend emits them', () => {
    expect(parseFableType('timedelta')).toEqual(timedeltaType)
    expect(parseFableType('none')).toEqual(noneType)
    expect(parseFableType('union[str,none]')).toEqual(
      unionOf([stringType, noneType]),
    )
    expect(parseFableType('list[timedelta]')).toEqual(listOf(timedeltaType))
    // Longest-match ordering: `timedelta` must not be eaten by `date`.
    expect(parseFableType('union[datetime,timedelta]')).toEqual(
      unionOf([datetimeType, timedeltaType]),
    )
  })

  it('reads whitespace, either quote and trailing commas as the grammar does', () => {
    expect(
      parseFableType(" enumOpen [ str ] ( 'mars' , 'opendata' ) "),
    ).toEqual(openEnum(['mars', 'opendata']))
    expect(parseFableType('enumClosed[str](2t,msl)')).toEqual(
      closedEnum(['2t', 'msl']),
    )
    // A bare item keeps its inner spaces; a quoted one keeps delimiters.
    expect(parseFableType(`enumClosed[str](a b,'c,)]',"d'e",)`)).toEqual(
      closedEnum(['a b', 'c,)]', "d'e"]),
    )
    expect(parseFableType('union[int,str,]')).toEqual(
      unionOf([intType, stringType]),
    )
    expect(parseFableType('int{positive,}')).toEqual(
      withTraits(intType, [{ name: 'positive' }]),
    )
  })

  it('keeps traits on the type they decorate', () => {
    expect(parseFableType('int{positive}')).toEqual(
      withTraits(intType, [{ name: 'positive' }]),
    )
    expect(parseFableType('float{nonNegative, divisibleBy(3)}')).toEqual(
      withTraits(floatType, [
        { name: 'nonNegative' },
        { name: 'divisibleBy', arg: '3' },
      ]),
    )
    expect(
      parseFableType('list[timedelta{divisibleBy(PT6H)}]{finite}'),
    ).toEqual(
      withTraits(
        listOf(
          withTraits(timedeltaType, [{ name: 'divisibleBy', arg: 'PT6H' }]),
        ),
        [{ name: 'finite' }],
      ),
    )
    expect(parseFableType('union[int{positive},str]')).toEqual(
      unionOf([withTraits(intType, [{ name: 'positive' }]), stringType]),
    )
  })

  it('reads a datetime item with a lower-case t, as the backend does', () => {
    expect(parseFableType('enumClosed[datetime](2026-01-01t00:00:00)')).toEqual(
      closedEnum(['2026-01-01t00:00:00'], datetimeType),
    )
  })

  it('reads only canonically spelled numeric items as numbers', () => {
    expect(parseFableType('enumClosed[float](1.0,2.5,1e3)')).toEqual(
      closedEnum(['1.0', 2.5, '1e3'], floatType),
    )
    expect(parseFableType('enumClosed[int](-7,+7)')).toEqual(
      closedEnum([-7, '+7'], intType),
    )
  })

  it('rejects enum items their subtype does not convert', () => {
    expect(parseFableType('enumClosed[int](1,2.5)')).toBeNull()
    expect(parseFableType('enumClosed[float](1,x)')).toBeNull()
    expect(parseFableType('enumClosed[date](2026-02-30)')).toBeNull()
    expect(parseFableType('enumClosed[datetime](2026-01-01)')).toBeNull()
    expect(parseFableType('enumClosed[timedelta](P1M)')).toBeNull()
    expect(parseFableType('enumOpen[grid](O97)')).toBeNull()
    expect(parseFableType("enumClosed[grid](' O96 ')")).toBeNull()
    // The subtype's traits apply to the items too.
    expect(parseFableType('enumClosed[int{positive}](1,0)')).toBeNull()
    expect(
      parseFableType('enumOpen[timedelta{divisibleBy(PT6H)}](PT12H,PT3H)'),
    ).toBeNull()
  })

  it('rejects the legacy spellings the widget projection still reads', () => {
    expect(parseFableType('date-iso8601')).toBeNull()
    expect(parseFableType('Integer')).toBeNull()
    expect(parseFableType('number')).toBeNull()
    expect(parseFableType('List[String]')).toBeNull()
    expect(parseFableType("enum[str]('a')")).toBeNull()
  })

  it('rejects malformed traits', () => {
    expect(parseFableType('int{}')).toBeNull()
    expect(parseFableType('int{even}')).toBeNull()
    expect(parseFableType('int{divisibleBy(x)}')).toBeNull()
    expect(parseFableType('int{positive}{finite}')).toBeNull()
  })

  it('rejects strings outside the grammar', () => {
    expect(parseFableType('foobar')).toBeNull()
    expect(parseFableType('enumClosed[str]()')).toBeNull()
    expect(parseFableType('list[foobar]')).toBeNull()
    expect(parseFableType('str trailing')).toBeNull()
    expect(parseFableType('union[]')).toBeNull()
    // optional[] left the canonical grammar in #570 — the widget
    // projection peels it, the grammar itself does not.
    expect(parseFableType('optional[int]')).toBeNull()
  })
})

describe('acceptsValue', () => {
  const accepts = (expr: string, value: unknown) => {
    const type = parseFableType(expr)
    if (!type) throw new Error(`${expr} is not a type`)
    return acceptsValue(type, value)
  }

  it('reads numbers as Python does', () => {
    expect(accepts('int', ' 1_000 ')).toBe(true)
    expect(accepts('int', '1.0')).toBe(false)
    expect(accepts('int', '')).toBe(false)
    expect(accepts('float', '.5')).toBe(true)
    expect(accepts('float', '5.')).toBe(true)
    expect(accepts('float', '1e-3')).toBe(true)
    expect(accepts('float', '-Infinity')).toBe(true)
    expect(accepts('float', 'NaN')).toBe(true)
    expect(accepts('float', '.')).toBe(false)
    expect(accepts('float', '0x10')).toBe(false)
    expect(accepts('float', 1.5)).toBe(false)
  })

  it('reads dates and datetimes as strptime does', () => {
    expect(accepts('date', '2024-02-29')).toBe(true)
    expect(accepts('date', '2026-02-29')).toBe(false)
    expect(accepts('date', '2026-5-8')).toBe(true)
    expect(accepts('date', '26-05-08')).toBe(false)
    expect(accepts('datetime', '2026-05-08T10:30:45Z')).toBe(true)
    expect(accepts('datetime', '2026-05-08T10:30:45.5-0130')).toBe(true)
    expect(accepts('datetime', '2026-05-08T24:00:00')).toBe(false)
    expect(accepts('datetime', '2026-05-08 10:30:45')).toBe(false)
    // The T reads in either case, the Z in upper case only.
    expect(accepts('datetime', '2026-05-08t10:30:45')).toBe(true)
    expect(accepts('datetime', '2026-05-08T10:30:45z')).toBe(false)
    // An offset stays under 24 hours.
    expect(accepts('datetime', '2026-05-08T10:30:45-23:59:59.999999')).toBe(
      true,
    )
    expect(accepts('datetime', '2026-05-08T10:30:45+24:00')).toBe(false)
    expect(accepts('datetime', '2026-05-08T10:30:45-2400')).toBe(false)
  })

  it('reads durations as dt_util.parse_timedelta does', () => {
    expect(accepts('timedelta', 'P1W2DT3H4M5.5S')).toBe(true)
    expect(accepts('timedelta', '3DT1M')).toBe(true)
    expect(accepts('timedelta', 'P')).toBe(false)
    expect(accepts('timedelta', 'T')).toBe(false)
    expect(accepts('timedelta', 'PT1H30')).toBe(false)
    // A timedelta stays under a thousand million days.
    expect(accepts('timedelta', 'P999999999DT23H59M59.999999S')).toBe(true)
    expect(accepts('timedelta', 'P1000000000D')).toBe(false)
    expect(accepts('timedelta', 'P142857142W6D')).toBe(false)
    expect(accepts('timedelta', 'PT86400000000000S')).toBe(false)
  })

  it('applies traits to numbers and durations', () => {
    expect(accepts('float{finite}', 'inf')).toBe(false)
    expect(accepts('int{divisibleBy(0)}', '4')).toBe(false)
    expect(accepts('timedelta{divisibleBy(PT6H)}', 'P1D')).toBe(true)
    expect(accepts('timedelta{divisibleBy(6)}', 'P1D')).toBe(false)
    expect(accepts('timedelta{finite}', 'P1D')).toBe(false)
    // An open enum checks by its subtype, under both sets of traits.
    expect(accepts('enumOpen[int{positive}](2,4){divisibleBy(2)}', '6')).toBe(
      true,
    )
    expect(accepts('enumOpen[int{positive}](2,4){divisibleBy(2)}', '3')).toBe(
      false,
    )
    expect(accepts('enumOpen[int{positive}](2,4){divisibleBy(2)}', '-2')).toBe(
      false,
    )
  })

  it('divides ints and durations exactly, as Python does', () => {
    expect(accepts('int{divisibleBy(3)}', '9007199254740993')).toBe(true)
    expect(accepts('int{divisibleBy(3)}', '9007199254740992')).toBe(false)
    expect(accepts('int{finite}', '9'.repeat(400))).toBe(true)
    expect(accepts('int{divisibleBy(0.5)}', '9')).toBe(true)
    expect(accepts('float{divisibleBy(0.1)}', '0.3')).toBe(false)
    expect(accepts('timedelta{divisibleBy(PT0.1S)}', 'PT0.3S')).toBe(true)
    expect(accepts('timedelta{divisibleBy(PT0.2S)}', 'PT0.3S')).toBe(false)
    expect(
      parseFableType('enumClosed[int{divisibleBy(3)}](9007199254740993)'),
    ).not.toBeNull()
  })

  it('has no verdict where Python reads a value this mirror cannot', () => {
    // Digits of another script.
    expect(accepts('int', '\u0663')).toBeNull()
    expect(accepts('date', '2026-05-0\u0668')).toBeNull()
    expect(parseFableType('enumClosed[int](\u0663)')).not.toBeNull()
    expect(accepts('int{divisibleBy(\u0663)}', '6')).toBeNull()
    expect(
      parseFableType('enumClosed[int{divisibleBy(\u0663)}](6)'),
    ).not.toBeNull()
    // Seconds finer than a microsecond, which Python rounds.
    expect(accepts('timedelta', 'PT0.1234567S')).toBe(true)
    expect(accepts('timedelta{positive}', 'PT0.1234567S')).toBeNull()
    expect(accepts('grid', '1_0')).toBeNull()
  })

  it('rejects a long malformed number without backtracking', () => {
    expect(accepts('float', `${'1'.repeat(200_000)}x`)).toBe(false)
  })

  it('strips whitespace around a grid resolution only', () => {
    expect(accepts('grid', ' 0.25 ')).toBe(true)
    expect(accepts('grid', '0.25 / 0.5')).toBe(true)
    expect(accepts('grid', ' O96 ')).toBe(false)
    expect(accepts('grid', ' auto ')).toBe(false)
  })

  it('takes a grid as numbers too', () => {
    expect(accepts('grid', 0.25)).toBe(true)
    expect(accepts('grid', [0.25, 0.5])).toBe(true)
    expect(accepts('grid', 0.01)).toBe(false)
    expect(accepts('grid', [0.25])).toBe(false)
    expect(accepts('grid', true)).toBe(false)
  })

  it('has no verdict where the backend needs its own data or a converted value', () => {
    expect(accepts('param', '167')).toBeNull()
    expect(accepts('artifact', 'store:checkpoint')).toBeNull()
    expect(accepts('geodomain', 'global')).toBeNull()
    expect(accepts('list[int]', '1,2')).toBeNull()
    expect(accepts('union[int,none]', null)).toBeNull()
    expect(accepts("enumClosed[str]('a')", 'a')).toBeNull()
    expect(accepts('str{positive}', 'a')).toBeNull()
  })
})
