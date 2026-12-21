# RAG aday korpusu — hak ve relevance inceleme paketi

**Durum:** `PENDING_OWNER_REVIEW`. Sayfa bazlı chunking yalnızca aday yöntem olarak onaylanmıştır. Belge bazlı hak temeli doğrulanmadan yeni yerel extraction, chunking, embedding veya uygulama içi excerpt gösterimi yapılmayacaktır. PDF, tam metin, chunk ve index dış dağıtımı yetkilendirilmemiştir. Bu paket hak onayı, resmi `KnowledgeChunk`/`CorpusVersion`, Qdrant ingest veya retrieval evaluation değildir. FINAL partition açılmamıştır.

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
| `candidate-dev-001` / DEV | `INSUFFICIENT_EVIDENCE` | **Soru:** “Titanyum işlemede ısıl iletkenlik ve talaş-temas alanı takım ucunda hangi sonucu doğurur; hız düşürme üretkenliği neden etkiler?” **Beklenen cevap:** Düşük ısıl iletkenlik ve küçük temas alanı yüksek takım ucu sıcaklığı ve hızlanmış takım aşınmasıyla ilişkilendirilir; sıcaklığı azaltmak için kesme hızını düşürmek üretkenliği azaltabilir. Kaynak: `ntrs:19740010017`, abstract, [PDF fiziksel sayfa 2](https://ntrs.nasa.gov/api/citations/19740010017/downloads/19740010017.pdf#page=2); aday chunk `candidate:ntrs:19740010017:pdf-page-2`; SHA-256 `054c58742c83511b443cbc40bfd394a21e2302de1c7b3f6e57d0d4e2779acb5f`. **Supporting passage konumu:** NTRS kaynak PDF sayfa 2 abstract; metin kopyalanmadı, rights review bekliyor. | Sorunun/cevabın sayfa-2 pasajına dayalı eşleşmesi konu uzmanı tarafından henüz doğrulanmadı. Bu nedenle DEV etiketi `INSUFFICIENT_EVIDENCE`; owner/domain reviewer kararı bekliyor. |
| `candidate-cal-001` / CAL | `INSUFFICIENT_EVIDENCE` | **Soru:** “Precision grinding’de yüksek alaşımlı çelikler için taş seçimi bakımından hangi davranış önerilir?” **Beklenen cevap:** Taş, grit yüzeyleri düzleştikçe kontrollü ve ilerleyici taneler arası kırılmaya izin vermelidir. Kaynak: `ntrs:19660016987`, “Precision Grinding / Introduction”, [PDF fiziksel sayfa 113](https://ntrs.nasa.gov/api/citations/19660016987/downloads/19660016987.pdf#page=113); aday chunk `candidate:ntrs:19660016987:pdf-page-113`; SHA-256 `6f8ee599f2e3789e0d050693ddd0340f6457fd3d42b6c1f995e5e36d4b7c8496`. **Supporting passage konumu:** NTRS kaynak PDF sayfa 113, “Precision Grinding / Introduction”; metin kopyalanmadı, rights review bekliyor. | Soru/cevap sayfa-113 pasajıyla konu uzmanı tarafından henüz doğrulanmadı. Bu nedenle CAL etiketi `INSUFFICIENT_EVIDENCE`; owner/domain reviewer kararı bekliyor. |

İki judgment da `INSUFFICIENT_EVIDENCE` olarak tutulur; soru, beklenen cevap ve tam passage sayfa/hash konumu review girdisidir. Hak temeli onaylanana kadar passage text kopyalanmaz veya gösterilmez. Bağımsız konu uzmanı exact eşleşmeyi onaylamadan DEV/CAL gold judgment oluşturulmayacaktır. Kullanılacak gerçek chunk sınırı ve canonical chunk ID’ler ancak belge hak temeli ve kabul edilmiş parser/chunk policy sonrasında belirlenebilir.

## Aday pasaj çevresi ve iddia kontrolü

Bu kontrol NASA NTRS’nin erişilebilir sayfa görünümü ve rapor metni üzerinden
yapıldı. Kaynak metni PR’a kopyalamadım; hash’ler yalnızca aday sayfa artefaktını
tanımlıyor. Resmî yargı hâlâ bağımsız konu uzmanı incelemesi bekliyor.

### DEV — `ntrs:19740010017`, fiziksel PDF sayfa 2, Abstract

Sayfanın çevresindeki abstract, titanyumun düşük ısıl iletkenliği, küçük
talaş-takım temas alanı ve yüksek talaş hızını yüksek takım ucu sıcaklığı ve
hızlanmış takım aşınmasıyla ilişkilendiriyor. Ardından yüksek sıcaklığı
sınırlamak için kesme hızının düşürülmesinin üretkenlik kaybına yol açtığını;
kaybedilen üretkenliği feed veya depth-of-cut artırarak geri kazanmaya
çalışmanın machine-tool instability/chatter doğurabileceğini söylüyor. Aday
beklenen cevap bu üç bağlantıyı kapsıyor ve kaynağın ötesinde nedensellik
eklemiyor. [Resmî NASA p. 2 görünümü](https://ntrs.nasa.gov/api/citations/19740010017/downloads/19740010017.pdf#page=2)

**Hak iddiası:** Bu doğrulama, pasajın soruyu cevaplayabileceğini gösterir;
formal `RELEVANT` etiketi değildir. Source rights approval ve bağımsız relevance
review gelene kadar DEV durumu `INSUFFICIENT_EVIDENCE` kalır.

### CAL — `ntrs:19660016987`, fiziksel PDF sayfa 113, “Precision Grinding / Introduction”

Sayfanın çevresi önce olağan çelik uygulamalarından çok farklı olmayan
öğütme yöntemlerini tanıtıyor; yüksek alaşımlı çelikte hatalı grinding’in
sıcaklık ve kimyasal reaksiyonlarla capping, glazing veya burnishing
oluşturabileceğini belirtiyor. Sonra üç önlem sıralıyor: düzleşen gritlerde
kontrollü ilerleyici intergranüler kırılmaya izin veren wheel/belt seçimi,
uygun hızlar ve düşük kesme kuvvetli film sağlayan kimyasal olarak etkin
grinding fluid. Aday cevap ilk önlemi doğru yansıtıyor; ancak query bu tek
önlemi sorduğu için diğer iki koşulu da değerlendirme sırasında bağlam olarak
göstermek gerekir. [Resmî NASA p. 113 görünümü](https://ntrs.nasa.gov/api/citations/19660016987/downloads/19660016987.pdf#page=113)

**Hak iddiası:** Kaynak çevresi cevabı destekliyor; bu, formal `RELEVANT`
kararı değildir. CAL durumu `INSUFFICIENT_EVIDENCE` kalır; ayrıca bu kaynakta
Battelle yüklenici katkısı ve çelişkili dağıtım metadata alanları için bağımsız
hak temeli incelemesi gerekir.

### Gözden geçirenin doğrulaması gerekenler

- Soru kapsamı için pasaj yeterli mi, yoksa DEV için sayfa 13’teki ayrıntılı
  giriş de birlikte gerekli mi?
- CAL sorusu yalnızca ilk wheel-selection önlemini mi ölçüyor, yoksa üç temel
  önlemi de mi sormalı? Query değişirse yeni sürüm ve yeni judgment kaydı gerekir.
- Her iki cevap da kaynak türünü NASA raporundaki sentetik/operasyonel olmayan
  teknik literatür olarak açıkça göstermeli; fabrika verisi veya kabul edilmiş
  üretim kuralı gibi sunulmamalı.
- Reviewer, exact sayfa ve hash’i kontrol ettikten sonra her query için ayrı
  `RELEVANT`, `NOT_RELEVANT` veya `INSUFFICIENT_EVIDENCE` kararı vermeli.

## Sizden gereken açık kararlar

1. **Her belge için ayrı hak temeli:** NTRS “Public / Work of the US Gov. Public Use Permitted” kaydı yanında NASA STI koşulları üçüncü taraf materyalin ayrıca korumalı olabileceğini söylüyor. Bu iki PDF’de iç extraction/chunk/embedding için izin dayanağı ve şekil/tablo hariç tutma koşullarını ayrı ayrı onaylayın; yoksa kapsamı reddedin veya sınırlandırın.
2. **İç excerpt gösterimi:** Yalnızca izinli belge ve kaynak referansı ile uygulama içi kısa excerpt gösterimine izin var mı? Dış PDF/tam metin/chunk/index dağıtımı şu an yetkili değildir.
3. **DEV/CAL judgment:** İki exact soru, beklenen cevap ve yukarıdaki kısa pasaj için ayrı konu uzmanı `RELEVANT`, `NOT_RELEVANT` veya `INSUFFICIENT_EVIDENCE` kararı versin. Şimdiki iki kayıt `INSUFFICIENT_EVIDENCE` olarak kalır.
4. **İnceleme kaydı:** Her belge için rights reviewer, tarih/saat, kesin terms/evidence URL veya lisans, kapsam ve hariç tutulan içerikleri kaydedin. Judgment reviewer’ı rights approver’dan ayrı olmalıdır.
5. **Chunk yöntemi:** Sayfa tabanlı hash yöntemi yalnızca adaydır; bu aşamada yeni extraction/hash, CorpusVersion, embedding veya Qdrant index üretimine onay verilmiş sayılmaz.

Hiçbir belge henüz hak-onaylı değil; iki relevance judgment `INSUFFICIENT_EVIDENCE`; evaluation çalıştırılmadı; FINAL’a erişilmedi.
