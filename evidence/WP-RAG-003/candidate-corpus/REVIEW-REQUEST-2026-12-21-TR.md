# RAG aday korpusu — hak ve relevance inceleme paketi

**Durum:** `PENDING_OWNER_REVIEW`. Bu paket kaynak inceleme kanıtı ve öneri içerir; hak onayı, resmi `KnowledgeChunk`/`CorpusVersion`, Qdrant ingest veya retrieval evaluation değildir. FINAL partition açılmamıştır.

## Aday belgeler ve kullanım hakları

| Aday belge | Kanonik kaynak | Kaynak metadata bulgusu | PDF SHA-256 / boyut | Ön hak değerlendirmesi |
|---|---|---|---|---|
| `ntrs:19740010017:download-2026-12-19` — *An investigation of chatter and tool wear when machining titanium* | [NTRS kaydı](https://ntrs.nasa.gov/citations/19740010017); [PDF](https://ntrs.nasa.gov/api/citations/19740010017/downloads/19740010017.pdf); [metadata snapshot](ntrs-19740010017-metadata.json) | `PUBLIC`, `GOV_PUBLIC_USE_PERMITTED`; metadata `containsThirdPartyMaterial=false`, `containsIndication=false`, contractor/publisher/author ownership flags `false`. | `45802e731a08e096420e320ebee00e15c082a2960664b2f499ec1295860c9b9d` / 2,188,401 bytes | NTRS alanları DEV/CAL iç araştırma için tutma, çıkarma ve türev indeksleme olasılığını destekliyor; NASA STI şartları üçüncü taraf içerik ve belgeye özgü sınırlamalar için ayrıca kontrol gerektiriyor. Üçüncü taraf kullanım/yeniden dağıtım hakkı henüz onaylanmadı. |
| `ntrs:19660016987:download-2026-12-19` — *Machining and grinding of ultrahigh-strength steels and stainless steel alloys* | [NTRS kaydı](https://ntrs.nasa.gov/citations/19660016987); [PDF](https://ntrs.nasa.gov/api/citations/19660016987/downloads/19660016987.pdf); [metadata snapshot](ntrs-19660016987-metadata.json) | `PUBLIC`, `GOV_PUBLIC_USE_PERMITTED`; metadata `containsThirdPartyMaterial=false`, `containsIndication=false`, contractor/publisher/author ownership flags `false`. Kayıtta Battelle funding/contract alanları da var. | `0cb2d8147813a73946630e68e04cb61d959f9a1eccc91dfc34950dee19651148` / 9,236,641 bytes | NTRS alanları ön kanıt; Battelle fonlama/ilişki bilgisi tek başına hak sahibini belirlemiyor. Belge, şekil ve tablolar için hak incelemesi ile iç kullanım ve dağıtım kapsamı onayı gerekiyor. |

İki PDF de geçici inceleme alanında NTRS’nin resmî indirme uçlarından alındı; SHA ve byte sayıları yukarıdaki immutable aday sürümle eşleşti. PDF içeriği repoya konmadı. [NASA STI kullanım koşulları](https://sti.nasa.gov/disclaimers/) kamuya açık olmanın tüm üçüncü taraf materyalleri yeniden kullanma izni olmadığını ve belge metadata’sındaki özel notların dikkate alınması gerektiğini bildiriyor. Bu nedenle “public” veya `GOV_PUBLIC_USE_PERMITTED` alanını nihai hak kararı saymıyorum.

## Sürüm ve chunk hash’leri

Önizleme için Poppler `pdftotext 26.01.0 -layout` kullanıldı. Metin NFC’ye getirildi, satır içindeki ASCII boşluk/tab tekrarları teke indirildi, satır sonları korundu, PDF form-feed ile fiziksel sayfalara ayrıldı ve her normalize edilmiş sayfanın UTF-8 SHA-256’sı alındı. Tam belge/sayfa manifesti ve tüm hash’ler [`CANDIDATE-PAGE-CHUNK-HASHES-PENDING-REVIEW.json`](CANDIDATE-PAGE-CHUNK-HASHES-PENDING-REVIEW.json) içindedir. Bu sayfa parçaları **geçici review referanslarıdır**; parser/chunk policy onaylanmadı, canonical registry chunk ID’si veya CorpusVersion oluşturulmadı, embedding/indexleme yapılmadı.

## DEV/CAL relevance önerileri

| Sorgu ID / partition | Önerilen judgment | Aday query ve exact sayfa referansı | Kanıt ve inceleme durumu |
|---|---|---|---|
| `candidate-dev-001` / DEV | `PROPOSED_RELEVANT` | “Titanium machining notes identify the cutting conditions and observations relevant to chatter and tool wear.” `ntrs:19740010017` PDF fiziksel sayfa 51; referans `candidate:ntrs:19740010017:pdf-page-51`; hash `fbed6fc611d603e84068ff15201012a89c51c396f2fcdec1c0fd059036560c88`. | Sayfa başlığı titanium machining bölümüne işaret ediyor ve metin kesme sıcaklıklarını tartışıyor. Judgment yalnızca öneridir; konu uzmanı exact passage/query uyumunu doğrulamalı. |
| `candidate-cal-001` / CAL | `PROPOSED_RELEVANT` | “What practices are described for precision grinding of stainless and nonstainless alloy steels?” `ntrs:19660016987` PDF fiziksel sayfa 113; referans `candidate:ntrs:19660016987:pdf-page-113`; hash `6f8ee599f2e3789e0d050693ddd0340f6457fd3d42b6c1f995e5e36d4b7c8496`. | Sayfa precision grinding bölümünü başlatıyor ve iki alaşım grubundaki uygulamaları tanımlıyor. Judgment konu uzmanı onayı bekliyor. |

Bu öneriler başlık/abstract ve sayfa başlığı/terim eşleşmesine dayanır; model yazarı relevance onayı vermemiştir. Kullanılacak gerçek chunk sınırı ve canonical chunk ID’ler ancak hak kararı ve kabul edilmiş parser/chunk policy sonrasında belirlenebilir. Her query için `RELEVANT`, `NOT_RELEVANT` veya `INSUFFICIENT_EVIDENCE` sonucu, reviewer kimliği, zaman ve evidence referansı bekleniyor.

## Sizden gereken açık kararlar

1. **Her belge için ayrı hak kararı:** Saklama, tam metin çıkarma, chunking ve embedding DEV/CAL iç araştırma retrieval’ında kullanılabilir mi?
2. **Görüntüleme ve dağıtım:** Kaynak linkiyle sınırlı dahili pasaj gösterimi uygun mu? PDF, extracted text, chunk içerikleri veya türetilmiş indeks dışarı dağıtılabilir mi? Varsayılan önerim dış dağıtıma izin vermemek ve üçüncü taraf şekil/tablo/alıntı haklarını ayrıca incelemektir.
3. **İnceleme kaydı:** Hak reviewer’ı, tarih/saat, lisans/terms referansı, dayanak evidence ve varsa hariç tutulacak materyalleri kaydedin. Herhangi bir hak belirsizse belgeyi reddedin veya sınırlandırın.
4. **DEV/CAL relevance:** Her iki `PROPOSED_RELEVANT` judgment’ını kabul/red edin veya `INSUFFICIENT_EVIDENCE` seçin. Bu kararı hak reviewer’ından ayrı konu uzmanı vermelidir.
5. **Chunk yöntemi:** Sayfa tabanlı aday hash yöntemini devam ettirmemi mi, yoksa canonical parser/chunk policy tanımlandıktan sonra yeni chunk hash’leri üretmemi mi istiyorsunuz?

Hiçbir belge henüz hak-onaylı değil; hiçbir relevance judgment onaylanmadı; evaluation çalıştırılmadı; FINAL’a erişilmedi.
