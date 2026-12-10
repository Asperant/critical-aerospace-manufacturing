"""E2E-01 checkpoint harness (WP-TEST-006).

It binds a scenario to a release, checks whether the real producers are there, drives
the checkpoint steps through a driver port, and checks the recorded observations
against the Item 67 acceptance gates. It holds no manufacturing authority: it never
mutates Core state, never creates an approval and never reads Oracle truth for a
runtime service. No real driver exists yet, so no run can be accepted as formal.
"""
