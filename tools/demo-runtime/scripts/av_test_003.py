#!/usr/bin/env python3
"""Evaluate supplied AV-SCEN-01…04 execution reports for WP-TEST-003."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/demo-runtime/src"))

from cap_demo_runtime.wp_test_003 import main  # noqa: E402

raise SystemExit(main())
