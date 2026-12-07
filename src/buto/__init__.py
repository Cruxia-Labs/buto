# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Cruxia
"""buto: a ten-minute open research loop.

One episode is: predict, train, test, deliver, conclude. Every step is one
signed entry in a record. The prediction is recorded before the test data can
exist. A stranger recomputes every number offline.
"""

import os as _os

# One thread is enough: buto does not use fast matrix routines. Set before NumPy loads.
for _name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    _os.environ.setdefault(_name, "1")

__version__ = "0.2.0"
RECORD_FORMAT = "buto-record/1"
