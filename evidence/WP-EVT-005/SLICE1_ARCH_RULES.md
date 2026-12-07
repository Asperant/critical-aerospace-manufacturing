# WP-EVT-005 slice 1 — repository architecture boundary rules

Implemented `ci/scripts/check_architecture_boundaries.py` and connected it to
the `t1-static` CI job. The deterministic gate checks the current repository
source tree and contract ownership registry:

- every versioned contract ID maps to one canonical producer family and type;
  the declaration must name that family’s registered owner and contract type,
  and its output schema must reside under that producer’s declared source root;
- non-Core Python service source cannot import private PostgreSQL/SQLAlchemy
  drivers or `manufacturing_core` private repository modules directly;
- non-Core JavaScript/TypeScript service source cannot import private database
  drivers or ORMs;
- Python, JavaScript and TypeScript service source cannot assign literal
  passwords, client secrets, API keys, access tokens or refresh tokens.

The negative suite covers a registered but wrong contract producer, an
out-of-owner schema path, an unknown producer, duplicate contract IDs, Python
private database/Core imports, and TypeScript private database imports and
literal credentials. The current source scan covers `.py`, `.js`, `.jsx`, `.ts`
and `.tsx` files under service `src` directories.

Runtime service identity authorization and real cross-service integration remain
outside this static slice and are not claimed by it.

## Verification

- `ci/scripts/check_architecture_boundaries.py`: PASS
- `ci/tests/test_architecture_boundaries.py`: 7 passed
- `ci/scripts/check_test_strategy.py`: PASS, 0 violations
- Ruff check/format: PASS
