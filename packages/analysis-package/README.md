# `cap-analysis-package` v1

This package is the versioned deterministic analysis layer for frozen raw
benchmark evidence. Its package identity binds serialization, statistical
procedure, and metric-definition digests. Input identities bind a campaign,
analysis unit, raw artifact references, and their SHA-256 values. Analysis
refuses plan bytes whose exact digests are not in that frozen input.

`SCHEDULE_METRIC_DEFINITIONS_V1` exposes assignment changes, changed machine
memberships, same-machine sequence-pair disruption, median start-time shift,
and changed-assignment percentage. The calculators accept only a baseline and
candidate plan; objective scores and weights are not inputs. For a unioned
operation set, new or removed operations count as changed in the percentage.
Sequence disruption compares only pairs present on the same machine in both
plans; when there are no such pairs its value is undefined (`None`), not zero.

The statistical interface preserves `ScenarioFamily × Seed` pairs, uses the
architecture's 10,000 paired bootstrap resamples and 95% interval, and requires
explicit seed material. Resample indices come from a SHA-256 counter stream so
the algorithm does not depend on a runtime PRNG implementation. `holm_adjust_v1`
applies Holm correction within one caller-declared research-question family.
It does not decide which tests are confirmatory.

Tables and chart-ready figure data are typed immutable results. Canonical JSON
uses sorted keys, compact separators, UTF-8, and decimal values rounded to six
places with half-even rounding. Raw evidence is never changed; output digests
change when the package, frozen input, or analysis output changes.

WP-RES-004 does not own benchmark execution or run dispositions. WP-RES-003
remains Yavuz-owned. WP-SCH-007 can consume the exported metric definitions and
plan calculator while retaining its scheduler evaluation ownership.
