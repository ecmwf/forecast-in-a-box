# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Periodic jobs-database maintenance: a managed long-lived thread that periodically (or on admin
trigger) runs a sequence of cleanup categories, each deleting rows of some table according to config
(`db_cleaner.py`), and finally returns freed pages of the database file to the filesystem (`db.py`).

Also hosts log rotation: a managed thread deleting old entities from the log root, bounded by age and count
(`log_rotation.py`).

Depends on:
  - the Blueprint, Experiment and Run domains (`maintenance_*` delete queries),
  - Run, Lens, and Gateway domains (log rotatation).
Depended on by Admin domain (direct calls from `routes/admin.py`)

Self-invokes via long running thread, registered in the entrypoint.
"""
