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
other domains to execute and inspect workflow jobs.

Depends on utility config, utility logs (log layout of launched gateways) and Cascade runtime bindings. Loosely coupled with the Notification domain
through dispatcher events emitted when a gateway stop operation completes.
Depended on by Run domain and gateway/status routes.
"""
