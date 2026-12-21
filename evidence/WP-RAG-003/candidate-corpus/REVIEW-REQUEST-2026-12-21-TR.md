# RAG թեկնածու կորպուսի owner review-ի հարցում

**Կարգավիճակ՝** `PENDING_OWNER_REVIEW`։ Այս նյութը review-ի փաթեթ է, ոչ թե իրավունքների հաստատում, CorpusVersion, ingestion կամ retrieval evaluation։ FINAL partition չի բացվել։

## Խնդրվող որոշումները

Պատասխանատու իրավունքի reviewer-ից խնդրվում է յուրաքանչյուր փաստաթղթի համար առանձին հաստատել կամ մերժել՝ (1) պահպանումը, տեքստի արտածումը, chunking-ը և embedding-ը DEV/CAL research retrieval-ի համար, (2) պահված հատվածների ներքին ցուցադրումը աղբյուրի հղման հետ, (3) երրորդ կողմի նյութի առկայությունը նկարներում, աղյուսակներում կամ մեջբերումներում, (4) կիրառվող NASA կամ այլ իրավունքների հղումը և (5) reviewer-ի ինքնությունը, ժամանակը և evidence reference-ը։ Հանրային հասանելիությունը ինքնին հաստատում չէ։

Տիրույթի reviewer-ից առանձին խնդրվում է հաստատել DEV և CAL query-ների նպատակը, համապատասխան փաստաթուղթը և վերջնական chunk-level relevance judgments-ը՝ միայն rights review-ից և versioned chunk build-ից հետո։ Campaign 02-ը չի հաստատել իրավունքներ կամ relevance judgments։

## Փաստաթղթեր և աղբյուրային ապացույցներ

| ID / թեկնածու տարբերակ | Աղբյուր | NTRS metadata-ի փաստեր | Պահված ապացույցի SHA-256 | Իրավունքի վիճակ |
|---|---|---|---|---|
| `ntrs:19740010017` / `ntrs:19740010017:download-2026-12-19` — *An investigation of chatter and tool wear when machining titanium* | [NTRS record](https://ntrs.nasa.gov/citations/19740010017); [PDF endpoint](https://ntrs.nasa.gov/api/citations/19740010017/downloads/19740010017.pdf) | PUBLIC; `GOV_PUBLIC_USE_PERMITTED`; `containsThirdPartyMaterial=false`; contractor/publisher/authors flags false; metadata-ն ասում է `containsIndication=false` և report-ը Technical Memorandum է։ | metadata snapshot `550716c922bdbc172bab62a9cc674c0d17cf0ba917b59b75cbc0ec422d88b7ac`; PDF-ի գրանցված digest `45802e731a08e096420e320ebee00e15c082a2960664b2f499ec1295860c9b9d`; գրանցված չափը 2,188,401 bytes։ | `PENDING_OWNER_REVIEW`; ոչ ingest արված։ |
| `ntrs:19660016987` / `ntrs:19660016987:download-2026-12-19` — *Machining and grinding of ultrahigh-strength steels and stainless steel alloys* | [NTRS record](https://ntrs.nasa.gov/citations/19660016987); [PDF endpoint](https://ntrs.nasa.gov/api/citations/19660016987/downloads/19660016987.pdf) | PUBLIC; `GOV_PUBLIC_USE_PERMITTED`; `containsThirdPartyMaterial=false`; contractor/publisher/authors flags false; metadata-ն ասում է `containsIndication=false` և report-ը Technical Memorandum է։ Funding metadata-ում նշված են Battelle-ի contract/grant համարը և NASA order-ը։ | metadata snapshot `a4517edd29d38bc7268dacfd557aaa0f6900c51db88343b46b37fa32cda1e6ac`; PDF-ի գրանցված digest `0cb2d8147813a73946630e68e04cb61d959f9a1eccc91dfc34950dee19651148`; գրանցված չափը 9,236,641 bytes։ | `PENDING_OWNER_REVIEW`; ոչ ingest արված։ |

Metadata snapshots-ը գտնվում են այս թղթապանակում՝ `ntrs-19740010017-metadata.json` և `ntrs-19660016987-metadata.json`։ PDF-ները repository-ում չեն պահվում։ Digest-ները նույնացուցիչներ են, ոչ թե իրավունքի ապացույց կամ հաստատում։ Երկրորդ գրառման funding/affiliation metadata-ն ինքնին չի ապացուցում կամ հերքում հեղինակային իրավունքը։

NASA-ի [Use of NASA STI](https://sti.nasa.gov/disclaimers/) էջը բացատրում է, որ ԱՄՆ կառավարության պաշտոնական աշխատանքի նյութերը սովորաբար պաշտպանված չեն ԱՄՆ հեղինակային իրավունքով, բայց կառավարության նյութում կարող են լինել առանձին պաշտպանված երրորդ կողմի նյութեր։ NASA-ի հրապարակման թույլտվությունը կարող է չփոխանցվել ստացողին, իսկ որոշ contractor/grantee աշխատանքներ կարող են պատկանել հեղինակին/կազմակերպությանը։ NASA-ն ասում է՝ փաստաթղթի metadata-ի copyright տվյալները պետք է հաշվի առնել։ Այդ պատճառով այս երկու metadata record-ները բավարար նախնական ապացույց են review-ի համար, բայց չեն փոխարինում accountable rights decision-ին։

## DEV/CAL relevance-ի թեկնածու հարցումներ

Ստորև բերվածը candidate judgment է՝ վերանայման համար։ Թվային score, chunk-level relevance կամ retrieval performance չկա։ Chunk ID-ներ դիտավորյալ չեն հորինվել. առանց հաստատված rights decision-ի և versioned parser/chunker run-ի canonical chunk ID գոյություն չունի։

| Query ID | Partition | Թեկնածու հարցում | Թեկնածու փաստաթուղթ | Chunk reference | Դատողության աղբյուր և բացակա հաստատում |
|---|---|---|---|---|---|
| `candidate-dev-001` | DEV | «Տիտանիում կտրելիս ինչ machining պայմաններ և դիտարկումներ են քննարկվում chatter-ի ու tool wear-ի վերաբերյալ» | `ntrs:19740010017` | `PENDING_VERSIONED_CHUNK_BUILD` | Միայն NTRS abstract/title-ից է բխում։ Տիրույթի reviewer-ը պետք է ստուգի ամբողջական տեքստի համապատասխան հատվածը և հաստատի chunk-level relevance-ը։ |
| `candidate-cal-001` | CAL | «Գերբարձր ամրության պողպատների և չժանգոտվող պողպատների վերաբերյալ machining և grinding ինչ թեմաներ են ընդգրկված» | `ntrs:19660016987` | `PENDING_VERSIONED_CHUNK_BUILD` | Միայն NTRS abstract/title-ից է բխում։ Տիրույթի reviewer-ը պետք է ստուգի ամբողջական տեքստի համապատասխան հատվածը և հաստատի chunk-level relevance-ը։ |

Առաջարկվող deterministic chunk reference-ի ձևը, որը դեռ **չի ստեղծվել**, `doc:<document_id>@<document_version>:<parser_version>:<chunk_policy_version>:<chunk_ordinal>` է։ Final ID-ները կարող են գրանցվել միայն rights review-ից հետո նույնացված immutable source bytes-ից ու ամրագրված parser/chunker տարբերակներով։ Candidate query-ները DEV/CAL են միայն. FINAL տվյալ, query կամ judgment չի օգտագործվել։

## Review-ից հետո պահանջվող քայլեր

1. Իրավունքի reviewer-ը լրացնում է յուրաքանչյուր փաստաթղթի `APPROVED` կամ `REJECTED` որոշումը՝ reviewer, ժամանակ, terms/license հղում, evidence reference և երրորդ կողմի սահմանափակումներով։ Մերժված կամ անորոշ փաստաթուղթը չի մտնում candidate corpus-ի հաջորդ քայլ։
2. Եթե թույլատրված է, versioned parser/chunker run-ը գրանցում է source digest, parser/normalizer/chunk policy տարբերակները և իրական chunk IDs-ը՝ առանց FINAL-ի հասանելիության։
3. Տիրույթի reviewer-ը ստուգում է query-ի և exact chunk-ի կապը, հաստատում DEV/CAL relevance judgment-ները կամ նշում `NOT_RELEVANT`/`INSUFFICIENT_EVIDENCE`։ Մոդելի հեղինակն ինքնուրույն չի հաստատում դրանք։
4. Միայն իրավունքների և judgment-ների review-ից հետո կարող է ստեղծվել rights-approved CorpusVersion և reproducible retrieval evaluation։ Դրանից առաջ ingestion, Qdrant write կամ retrieval-performance claim չկա։

## Արդյունք

Ներկայումս ոչ մի document իրավունքով հաստատված չէ, chunk չի ստեղծվել, ոչ մի relevance judgment չի հաստատվել, evaluation չի գործարկվել, և CorpusVersion գոյություն չունի։ Խնդրում եմ վերադարձնել վերևում թվարկված փաստաթղթային իրավունքների ու երկու candidate query-ի ճշգրիտ որոշումները՝ reviewer identity/time/evidence reference-ներով։
