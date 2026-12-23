# M2 v3 history preparation and baseline run

This preserved run used the four-run synthetic Simulator export `history-export-20261219-001`. Its manifest reports `core_binding_status: UNBOUND`, and none of its `PROCESS_COMPLETED` records has an authenticated Core binding. The M2 consumer now rejects this export before dataset construction; this run is retained as a historical exploratory result and is not eligible M2 training or acceptance evidence.

The single held-out TEST lot and absent due-date labels do not support generalization, tardiness, or model-acceptance claims. MLflow recording was not performed. FINAL and Oracle data were not accessed. The later authenticated component export is a different scenario and requires a corrected schema-valid manifest and a matching versioned nominal-work profile before M2 dataset construction.
