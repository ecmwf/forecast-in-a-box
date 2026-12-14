# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

import dataclasses
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, TypeVar, dataclass_transform

_T = TypeVar("_T")


def freeze_recursively(value: object) -> object:
    """Recursively copy common containers into immutable equivalents."""
    if isinstance(value, Mapping):
        return MappingProxyType({key: freeze_recursively(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(freeze_recursively(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return frozenset(freeze_recursively(item) for item in value)
    return value


@dataclass_transform(frozen_default=True, eq_default=True)
def frozendc(cls: type[_T]) -> type[_T]:
    """Frozen dataclass decorator that creates immutable, slotted, hashable dataclasses.

    Equivalent to `@dataclass(frozen=True, eq=True, slots=True)`, and understood by type checkers as such.
    Only use on classes without inheritance and that don't need post-init mutation.
    """
    return dataclasses.dataclass(frozen=True, eq=True, slots=True)(cls)


def deep_union(dict1: dict[str, Any], dict2: dict[str, Any]) -> dict[str, Any]:
    """Recursively merges two dictionaries. In case of conflicts, values from dict2 are preferred. Copies the first."""
    merged = dict1.copy()
    for key, value in dict2.items():
        if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = deep_union(merged[key], value)
        else:
            merged[key] = value
    return merged
