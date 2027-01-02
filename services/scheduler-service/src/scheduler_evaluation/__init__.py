"""Evaluation-side records that read both the planner and the independent validator.

The planner package never imports ``schedule_validator`` (it cannot certify itself) and
the validator imports nothing from the planner. Code that needs both therefore lives
here, beside them, and is not part of either.
"""
