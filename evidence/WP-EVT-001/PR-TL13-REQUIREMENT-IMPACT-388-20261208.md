# PR #388 requirement-impact validation

Date: 2026-12-08
PR: `https://github.com/Asperant/critical-aerospace-manufacturing/pull/388`
Validated head: `da3f729c1cb903888df831dd04027a68bbe07da2`
Base: `f9ca8bb726cf70003d571e8394ae22e65619d745`

The first PR run exposed that the requirement declaration was written as a
bulleted list item, so TL-13 did not recognize it. The PR body was corrected to
the canonical field form:

`Requirements (stable IDs, or NONE — reason / control-only scope; checked by TL-13): FR-EVT-001, FR-EVT-006, FR-EVT-008, NFR-DATA-005`

The local requirement-impact gate was rerun against current main:

```text
impacted requirements: FR-EVT-001, FR-EVT-006, FR-EVT-008, NFR-DATA-005
owner Asrın (@Asperant): FR-EVT-001, FR-EVT-006, FR-EVT-008, NFR-DATA-005
requirement impact (TL-13): PASS
```

The original CI failure is retained as a failed run. The corrected declaration
must still pass on a new PR-head workflow run before merge.
