# (C) Copyright 2026- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""
FableType: Type system for Forecast As BLock Expression (Fable) configuration values.

Provides parsing, validation, and conversion for a small set of type expressions:
- str, int, float (common primitive types)
- date, datetime, timedelta (ISO 8601 duration, converted to datetime.timedelta)
- generic types and helpers:
  - enumClosed[subtype](...), enumOpen[subtype](...) (enumeration types, e.g. enumClosed[int](1,2))
  - list[FableType] (container type)
  - union[FableType, ...] (union types)
  - none (the type whose only value is an explicit null, to express optionality via union[?, none])
- domain specific types:
  - country (string subtype)
  - bboxWSEN (bounding box: exactly four integers, west-south-east-north, obeying constraints)
  - geodomain (bounding box or region/country names; the frontend renders a map/region picker)
- traits: extra validations mixed into any type via a ``{}`` suffix, e.g. ``int{positive}`` or
  ``float{finite, nonNegative, divisibleBy(3)}`` (see fiab_core.types.traits)

There is a second implementation of the Fable type language in the frontend, in
`<repo-root>/frontend/src/components/base/fields/fable-type.ts`. When changing the grammar,
a trait or value validation, add rows to `python/fiab-core/tests/conformance/*.jsonl`.
The frontend runs that corpus in its own tests and needs an update when a new row fails there.
"""

from fiab_core.types.definitions import *  # noqa: F403
from fiab_core.types.exceptions import *  # noqa: F403
from fiab_core.types.parser import *  # noqa: F403
from fiab_core.types.traits import *  # noqa: F403

__all__ = []
import fiab_core.types.definitions as definitions
import fiab_core.types.exceptions as exceptions
import fiab_core.types.parser as parser
import fiab_core.types.traits as traits

for mod in (parser, definitions, exceptions, traits):
    __all__.extend((attr for attr in dir(mod) if not attr.startswith("_")))
