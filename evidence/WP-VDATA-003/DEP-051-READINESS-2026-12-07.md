# DEP-051 readiness: DN-VIS-SYNTH → DN-VIS-SPLIT

Predicate (05, unchanged): HARD / START at COMPONENT_READY, unblock evidence
"versioned synthetic DatasetVersion". Producer and consumer owner: Selman.
This change moves only the DEP-051 status from NOT_READY to READY. Kind, strength,
stage, readiness and predicate text are unchanged.

Bound to `origin/main` `42a5fcd338d10db4c03ae36bededf835ba40d567`, the merge of PR #317.

| Predicate element | Current-main fact |
|---|---|
| Synthetic Vision generator (owned data) | `vision_service.synthetic`, generator `vision-synthetic-sv/1`, merged in PR #316 (`d803ff0`) |
| Versioned synthetic DatasetVersion | `vision-synthetic-sv@1`: 400 images, SV-01..SV-10, digest-pinned in `services/vision-service/datasets/index.json`, `source_commit` `d803ff0` |
| COMPONENT_READY | CI regenerates the version and checks its content hash. Main CI at `42a5fcd` succeeded: ci 47863784395, projectctl-full-regression 47863784434, release 47863784307. WP-VDATA-003 is DONE in Plane. |

What WP-VDATA-002 consumes: the DatasetVersion key `vision-synthetic-sv@1`, its sample
names, the `label` (ScenarioFamily) per sample, and the OOD family set `{SV-10}` from
`vision_service.synthetic.OOD_FAMILIES`.
