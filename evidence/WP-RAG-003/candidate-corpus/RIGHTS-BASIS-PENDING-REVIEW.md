# Candidate source rights evidence — owner review pending

Retrieved 2026-12-19 from NASA STI / NTRS. The two NTRS API snapshots are
preserved beside this note and their digests are recorded in
`CANDIDATE-CORPUS-PENDING-REVIEW.json`.

For both records, NTRS metadata reports `distribution: PUBLIC`,
`determinationType: GOV_PUBLIC_USE_PERMITTED`, and
`containsThirdPartyMaterial: false`. These source-specific fields are evidence
for review, not an approval decision by Campaign 02.

NASA's [Use of NASA STI](https://sti.nasa.gov/disclaimers/) page says document
copyright status is provided in metadata and warns that publicly accessible
documents can contain separately copyrighted contributions. It also states
that documents on the site are not protected unless noted, while requiring
users to follow any document-specific restrictions. The source files remain
outside this repository; only their SHA-256 digests and metadata snapshots are
committed.

## Document-specific assessment

### `ntrs:19740010017` — NASA TM X-64830

The NTRS record labels distribution `PUBLIC` and copyright determination
`GOV_PUBLIC_USE_PERMITTED`; its snapshot also reports
`containsThirdPartyMaterial=false` and false ownership/indication flags. The
report title page identifies Ian A. Sutherland and says he authored it while
holding an NRC Resident Research Associateship at Marshall Space Flight Center.
That note does not itself establish whether the work is a U.S. Government work
or settle rights in every included element. NASA's site terms state that
contractors/grantees are not Government employees and that private contributions
in a Government work may remain protected. The record metadata and site terms
therefore support review but do not by themselves prove the proposed extraction,
embedding, internal display or derivative-index rights.

Candidate source: [NASA NTRS record](https://ntrs.nasa.gov/citations/19740010017),
[report title page and abstract](https://ntrs.nasa.gov/api/citations/19740010017/downloads/19740010017.pdf#page=2).
The complete candidate document and metadata snapshot SHA-256 values are in the
review request and corpus JSON. No source text or PDF is copied into this
repository.

### `ntrs:19660016987` — NASA TM X-53433

The NTRS record labels distribution `PUBLIC` and copyright determination
`GOV_PUBLIC_USE_PERMITTED`; the snapshot reports
`containsThirdPartyMaterial=false` and false ownership/indication flags, but
also records `publisherPermissionOrRightsToDistribute=false` and
`thirdPartyContentCondition=NOT_SET`. The report title page names C. T. Olofson,
J. A. Gurklis and F. W. Boulger as principal investigators of Battelle Memorial
Institute under contract `DA-01-021-AMC-11651(Z)`, prepared for NASA's Marshall
Space Flight Center. A NASA public-use determination is not a transferable
license for every contractor contribution or included element. The rights basis
for local extraction, page chunking, embedding, internal citation and DEV/CAL
evaluation therefore remains unresolved pending an accountable rights review.

Candidate source: [NASA NTRS record](https://ntrs.nasa.gov/citations/19660016987),
[report title page](https://ntrs.nasa.gov/api/citations/19660016987/downloads/19660016987.pdf#page=1).
The complete candidate document and metadata snapshot SHA-256 values are in the
review request and corpus JSON. No source text or PDF is copied into this
repository.

## Proposed use and exclusions

The owner's conditional direction is favorable only after a per-document rights
basis is independently verified. The requested scope is private/local retention
for review, text extraction, page-based chunking, embedding, local Qdrant
indexing, limited in-application citation excerpts and DEV/CAL evaluation. It
does not grant public redistribution. Exclude figures, photographs, tables,
appendices, bibliographies and any third-party material unless their rights are
separately verified and authorized. No extraction, ingestion, index build or
formal CorpusVersion is authorized until the rights reviewer records a
document-specific decision, evidence reference, terms basis, reviewer identity,
review time and scope limitations.

Until both source decisions permit the intended use, neither source is ingested,
neither rights record is approved, and no CorpusVersion exists.
