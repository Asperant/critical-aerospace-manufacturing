# ADR-0014: SHA-256 over the exact bytes as artifact content identity

- **ADR-ID**: ADR-0014
- **Title**: SHA-256 over the exact bytes as artifact content identity
- **Status**: ACCEPTED
- **Date**: 2026-12-09
- **DecisionOwner**: Yavuz Gümüş
- **Reviewers**: Selman Özdemir (advisory, artifact consumer)
- **DecisionLevel**: ADR-L2
- **AffectedCapabilities**: Artifact object storage (ARCH-DATA-OBJ); data lineage (ARCH-DATA-LINEAGE); Vision artifact intake (ARCH-VIS-ARTIFACT)
- **AffectedRequirements**: NFR-DATA-001
- **AffectedRisks**: None linked yet
- **AffectedDebt**: None
- **Supersedes**: None
- **SupersededBy**: None
- **ValidationState**: PENDING

## Context

02 lists OD-DATA-01 as an open decision: critical and versioned artifacts carry a
cryptographic checksum, but no approved Item pins the algorithm. 02 names a
SHA-256-class algorithm as the natural default and asks for an ADR at
implementation time. WP-OBJ-001 implemented the ArtifactReference contract
(`cap.artifact-ref/v1`), the write-once store and the registry with SHA-256, so the
choice is already in use by producers and consumers.

## Decision Drivers

- NFR-DATA-001: every final critical immutable artifact has verified content identity.
- Collision resistance strong enough that equal digests mean equal bytes.
- Available in the Python standard library and in every consumer without new dependencies.
- Verifiable by the storage side too (orphan sweep without the reference).

## Constraints/Assumptions

- Python-first baseline; no new cryptographic dependency.
- Artifacts are at most a few GiB; hashing cost is dominated by I/O on the shared host.
- The digest is an integrity identity, not a signature: it does not prove who produced the bytes.

## Considered Options

1. SHA-256 (standard library `hashlib.sha256`).
2. SHA-512 / SHA-512/256.
3. BLAKE2b or BLAKE3.
4. Storage-provided checksums only (ETag, CRC32C).

## Decision

Artifact content identity is SHA-256 over the exact stored bytes plus the byte count.
The reference names the algorithm (`checksum.algorithm = "sha256"`, a 64-character
lower-case hex value). The digest is verified at finalization (read back before
`AVAILABLE`) and on every read; a mismatch fails closed. The object also carries the
digest as `x-amz-meta-cap-sha256` for storage-side checks.

## Rationale

SHA-256 meets the collision-resistance need, is in the standard library, and is the
default 02 names. SHA-512 or BLAKE variants give no needed security margin here.
BLAKE3 would add a dependency. ETag and CRC32C are not cryptographic, and a
multipart ETag is not a content digest.

## Positive Consequences

- No new dependency; every Python consumer can verify bytes.
- The named algorithm keeps a later change additive (new schema version), not breaking.

## Negative Consequences

- Hashing large artifacts costs a full read; finalization reads the object back once.

## Risks

- A future need for producer authenticity needs signatures; this ADR does not provide them.

## Operational Impact

Digests are recomputed whenever bytes are finalized or read through the store.
`python -m cap_artifacts consistency` does not rehash; it compares registry rows with
stored objects and reports missing bytes and orphans (exit 1 on findings).

## Security/Authority Impact

Content identity guards against silent corruption and substitution of stored bytes.
It does not change who may read or write artifacts.

## Research/Evidence Impact

Evidence, datasets and model artifacts referenced by digest can be checked for
byte identity when results are reproduced.

## Migration/Rollback

None: SHA-256 is the algorithm in use since `cap.artifact-ref/v1`. A future change
adds a new algorithm value and schema version; existing references stay valid.

## Validation Plan

TEST-DATA-CHECKSUM: the WP-OBJ-001 store and registry tests over REAL SeaweedFS and
PostgreSQL, and the 100% measurement over final critical artifacts at its
EVALUATION gate (NFR-DATA-001).

## Revisit Triggers

- A practical SHA-256 weakness relevant to integrity checking.
- A requirement for signed provenance of artifacts.

## References

- 02 System Architecture Specification, OD-DATA-01 and the Object Storage section.
- ADR-0005 (SeaweedFS as object storage).
- `packages/artifacts/README.md`, `packages/artifacts/src/cap_artifacts/integrity.py`.
