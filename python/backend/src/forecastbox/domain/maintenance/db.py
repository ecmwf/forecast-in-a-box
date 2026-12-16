# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""Database-file level maintenance of the jobs database."""

import forecastbox.schemata.jobs as _jobs_module
from forecastbox.utility.db import dbRetry


def maintenance_incremental_vacuum(*, max_pages: int) -> int:
    """Return up to `max_pages` pages of the freelist to the filesystem, in a single short transaction, and return the number of pages freed.

    DO NOT USE from any other domain than maintenance. Returns 0 on a database whose auto_vacuum mode is not incremental.
    """

    def function(i: int) -> int:
        with _jobs_module.sync_session_maker() as session:
            before = session.connection().exec_driver_sql("PRAGMA freelist_count").scalar_one()
            # NOTE the pragma frees one page per step of the statement, and sqlalchemy does not step a statement
            # that returns no rows, hence we exhaust the dbapi cursor directly
            cursor = session.connection().connection.cursor()
            try:
                cursor.execute(f"PRAGMA incremental_vacuum({int(max_pages)})")
                cursor.fetchall()
            finally:
                cursor.close()
            session.commit()
            after = session.connection().exec_driver_sql("PRAGMA freelist_count").scalar_one()
            return int(before) - int(after)

    return dbRetry(function)
