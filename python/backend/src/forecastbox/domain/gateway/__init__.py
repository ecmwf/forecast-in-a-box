# (C) Copyright 2024- ECMWF.
#
# This software is licensed under the terms of the Apache Licence Version 2.0
# which can be obtained at http://www.apache.org/licenses/LICENSE-2.0.
#
# In applying this licence, ECMWF does not waive the privileges and immunities
# granted to it by virtue of its status as an intergovernmental organisation
# nor does it submit to any jurisdiction.

"""
Manages the Gateway domain -- process lifecycle, gateway ids (identifying which gateway a Run was submitted to) and connection URL used by
other domains to execute and inspect workflow jobs. Also hosts `logs.py`, the layout of the log root, utilized by all log-emitting domains
(lens, runs, gateway) and backend itself.

Depends on utility config and Cascade runtime bindings. Lens domains and the entrypoint as well. Loosely coupled with the Notification domain
through dispatcher events emitted when a gateway stop operation completes.
Depended on by Run, Lens and Maintenance domains, and gateway/status routes.
"""
