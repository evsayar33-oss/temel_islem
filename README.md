# Temel İşlem

Kapanmış 5 dk, 15 dk, 30 dk, 1 saat ve 4 saatlik mumlarda hareketle birlikte görülen piyasa kanıtlarını kaydeder. Her varlık için spot, vadeli, teknik, haber, beklenti ve temel başlıkları ayrı görünür. Aynı mumda birden çok kanıt bulunabilir. Nedensellik alanı, nedensel bir sonuç doğrulanmadığı sürece `UNRESOLVED` kalır.

| Varlık | Referans mum | Karşılaştırma |
|---|---|---|
| SP500 | ES=F | S&P 500 nakit endeksi |
| NQ | NQ=F | Nasdaq-100 nakit endeksi |
| XAU | GC=F | GLD ETF fiyat vekili |
| XAG | SI=F | SLV ETF fiyat vekili |
| BTC | Binance BTC/USDT spot | Binance USD-M BTCUSDT perpetual, Gate fiyat ve işlem yönü yedeği |
| ETH | Binance ETH/USDT spot | Binance USD-M ETHUSDT perpetual, Gate fiyat ve işlem yönü yedeği |
| OIL | BZ=F Brent | CL=F WTI, ayrı seri |

### Rapor

- Spot ve perpetual kripto akışı, borsanın agresif alış ve toplam kotasyon hacminden yön ve dengesizlik üretir. Başlangıç eşiği %10 mutlak dengesizliktir. Bu bir araştırma parametresidir. Binance vadeli erişimi kesilirse Gate vadeli mumları ve borsanın agresif alış/satış kontrat adedi kullanılır. Gate akışı ancak mum kapanışından en az 60 saniye geçmişse ve toplamı mumun kontrat hacminden en fazla %10 sapıyorsa kullanılır. Rapor fiyatı ve işlem yönünü ayrı gösterir. Daha uzun aralıkların akışı tüm 5 dakikalık parçalar doğrulandığında hacim ağırlıklı birleştirilir. Endeks ve ETF fiyatlarının eş yönlülüğü ayrı bir gözlemdir. Vadeli mum hacmi işlem yönünü vermez.
- Teknik bölüm, mumun önceki 20 kesintisiz mumun fiyat aralığından çıkıp çıkmadığını ve önceki hareketlerin medyanını gösterir. Hacim oranı ancak 20 kesintisiz, pozitif hacimli geçmiş mum varsa hesaplanır.
- Fed para politikası duyuruları ve EIA enerji yazıları resmî RSS kaynaklarından okunur. Aynı aralıkta yayımlanıp mumdan sonra görülen kayıtlar `RETROSPECTIVE_OVERLAP` olur. Önceden görülen, yönü bilinen olaylar için aynı ve ters yönlü eşleşmeler ayrı verilir.
- Fiyat ve likidite kanıtı yalnız tam zaman eşleşmesiyle birleşir. Eksik eşleşme, kaynak hatası veya kapanmış seans raporda görünür. Yahoo vadeli serileri ön sözleşme vekilleridir. Kontrat geçişi ve işlem takvimi henüz ayrıca modellenmez.
- Beklenti, haber veya temel veri girişleri isteğe bağlı `events.json` dosyasından okunur. Bu sürümün otomatik konsensüs, gerçek zamanlı haber evreni, geleneksel piyasalarda alıcı/satıcı yönü veya Brent spot akışı sağlayıcısı yoktur. Arz, stok, bilanço veya sürpriz bilgisi ancak kaynakla sağlandığında değerlendirilir.

Bir olay kaydı `id`, `asset` (varlık kodu veya `ALL`), `category` (`news`, `expectations`, `fundamentals`), `title`, `source` (HTTPS), `published_at`, `first_seen_at` ve `direction` (-1, 0, 1) alanlarını taşır. Zamanlar UTC farkı içeren ISO 8601 biçimindedir. Yön, varlık için olaydan önce belirlenen hipotezi ifade eder. Gerçek gözlem zamanı kullanılır.

```bash
python -m unittest discover -s tests -v
python temel_islem.py
python temel_islem.py --events events.json
python temel_islem.py --interval 5 --interval 240
```

GitHub Actions her beş dakikada bir gözlem yapar ve el ile de başlatılabilir. Son mum, güncellik ve akış özeti çalışma sayfasındadır. Tam JSON ve Markdown raporu 30 gün süreyle çalışma eki olarak saklanır. Takvim GitHub tarafından gecikebilir. Kaynak tamamen kesilirse çalışma başarısız olur. Kısmi eksikler raporda görünür.

### Referans alınan depo davranışları

- Tier-1 Quant Terminal, [kesin zaman eşli ve kesintisiz gözlem pencereleri](https://github.com/evsayar33-oss/tier1_quant_terminal/blob/main/evidence_windows.py)
- Global Capital Radar, [farklı kaynakların kapsamı ve veri sürekliliği](https://github.com/evsayar33-oss/global_capital_radar/blob/main/flow_continuity.py)
- Temel Eaverse, [varlık ve zaman ufku bazında kanıt matrisi](https://github.com/evsayar33-oss/temel_eaverse/blob/main/engine.py)
- Eaverse, [etkinliklerin tarihleri ve ölçülebilir gözlem aralığı](https://github.com/evsayar33-oss/eaverse/blob/main/eaverse/events.py)
- Quant Superlab, [olay verisini görünürlük zamanına göre değerlendirme](https://github.com/evsayar33-oss/quant_superlab/blob/main/lab/event_study.py)

### Hareketi taşıyan adayların doğrulanması

`candidate_drivers` aynı mumun ölçülmüş akışını, teknik kırılımını, olay çakışmasını ve geçmiş testte geçen çapraz piyasa ilişkilerini birlikte gösterir. Rapor farklı kanıt türlerini toplamaz ve nedensel pay yüzdesi üretmez.

- **Çapraz piyasa:** Dolar endeksi, ABD 10 yıllık tahvil vadelisi, VIX, Fed funds vadelisi, ES, WTI, benzin ve bakır fiyatları uygun varlıklarla eşleştirilir. Her aday için son en fazla 120 eşleşen geçmiş mum kullanılır. En az 60 eşleşme gerekir. İlk yarı başlangıç eğitimidir. Kalan üç ayrı ilerleyen blok, yalnız önceki örneklerle eğitilen modele ayrılır. Adayın en az iki blokta hem eğitim medyanından hem bir önceki gerçekleşmeden daha iyi tahmin yapması, birleşik hatada en iyi baz çizgisine göre en az %5 iyileşmesi ve katsayı işaretinin kararlı kalması gerekir. Katsayı ile aynı mum faktör hareketinin çarpımı koşullu bir ilişki ölçüsüdür. Birden fazla faktör örtüşebilir.
- **Spot/vadeli öncülüğü:** Bir önceki mumun ölçülmüş agresif işlem dengesizliği aynı doğrulamayla sınanır. Aynı mumdaki akış ile önceki mumdan gelen ilişki ayrı alanlardır. Geçmiş model başarısı tek bir hareketin sebebini ispatlamaz.
- **Beklenti:** Fed funds vadelisinden sözleşme ayının ima edilen ortalama faiz değişimi gösterilir. İsteğe bağlı olay kaydının `release` alanı `actual`, `expected`, `scale`, `unit`, `expected_at`, `expectation_source` ve `expectation_kind` (`CONSENSUS` veya `DECLARED_BASELINE`) içerir. Beklenti yayımdan önce kaydedilmiş olmalıdır. Sürpriz `(gerçekleşen - beklenen) / ölçek` olarak hesaplanır.
- **Temel:** Fed ve EIA'ya ek olarak BEA duyuruları ve BLS göstergeleri alınır. BLS bülten zamanı tek tek göstergelerin açıklanma zamanı olarak kullanılmaz. FRED serilerinden aylık TÜFE, tarım dışı istihdam değişimi ve işsizlik oranı ayrıca doğrudan hesaplanır. Doğrudan FRED ve BLS erişilemezse, 72 saatten yeni Quant Superlab USD raporundaki FRED kayıtları izlenebilir bir yedektir. Kaynaklar yayın saati taşımadığı için bu değerler mum içi olay yerine temel bağlamdır. EIA'nın stratejik rezerv hariç ABD ham petrol stoğu ve haftalık değişimi önceki haftaların medyanına karşı ölçülür. Kaynak yalnız tarih verdiği için stok satırı mum içi olay olarak işaretlenmez.
- **Eksik kanıt:** Ücretsiz fiyat akışı, geleneksel piyasalarda gerçek agresör tarafı sağlamaz. Bu alandaki fiyat eş yönlülüğü işlem yönü olarak yorumlanmaz. Aktif vadeli sözleşme geçişi, gerçek zamanlı geniş haber kapsamı ve otomatik anket konsensüsü ayrıca veri kapsamı gerektirir.

## Projeyi devralma kılavuzu

### Hedef ve karar sınırı

Bu depo, yedi varlıkta kapanan mumun arkasında spot akışı, vadeli akış, teknik yapı, haber, beklenti, temel veri ve çapraz piyasa etkilerinden hangilerinin ölçülebilir kanıt sunduğunu araştırır. Aynı mumda birden çok destekleyici veya karşıt kanıt bulunabilir. Sonuç bir araştırma kaydıdır. Emir, Telegram sinyali veya portföy yönetimi üretmez. Nedensel kanıt yoksa causal_attribution alanı UNRESOLVED kalır. Kanıtlar birbirine eklenip nedensel pay yüzdesi üretilmez.

Nakit endeks, ETF, spot fiyat ve vadeli kontrat kendi kimlikleriyle tutulur. Petrol referansı Brent'tir, WTI bağımsız karşılaştırmadır. Vekil fiyatların ve sürekli ön kontrat serilerinin kapsama sınırları yukarıdaki tabloda belirtilir.

### Dosyalar ve veri geçişi

| Dosya | Görev |
|---|---|
| temel_islem.py | Varlık ve faktör eşlemesi, HTTP adaptörleri, UTC mumları, zaman dilimi birleştirme, Gate doğrulaması, RSS olayları, CLI ve rapor |
| drivers.py | Geçmiş uyum ve ayrı sınama dilimi, yön karşılaştırması, açıklama sürprizi, aday kanıt kümesi |
| fundamental.py | EIA stokları, FRED makro metrikleri, doğrudan BLS ve Quant Superlab yedekleri |
| tests/ | Dış ağdan bağımsız zamanlama, boşluk, kaynak ve hesap kontrolleri |
| .github/workflows/observe.yml | Python 3.12, test, canlı okuma, önbellek, çalışma özeti ve ekler |

1. CLI tek bir UTC değerlendirme zamanı alır. Adaptörler kapanmış 5 dakikalık mumları getirir. Olaylar için yayımlanma zamanı ve gözlem zamanı ayrı saklanır.
2. Daha uzun UTC kovaları yalnız tüm 5 dakikalık parçalar bulunuyorsa üretilir. Pencereler 5 dk, 15 dk, 30 dk, 1 saat ve 4 saattir. Açık mum, boşluk doldurma ve ileriye taşıma kullanılmaz.
3. Referans mum kriptoda Binance spot, diğer beş varlıkta tabloda belirtilen ön kontrat vekilidir. Akış ve faktör eşleşmeleri tam kapanış zamanını gerektirir. Eski veri veya kapanmış seans STALE_OR_SESSION_CLOSED olarak görünür. İşlem seansı takvimi henüz ayrı bir doğrulama kaynağı değildir.
4. Aynı mumdaki akış, önceki mumdaki akış ilişkisi, teknik durum, olaylar ve çapraz piyasa ilişkileri hesaplanır. Referans mum bulunamazsa ilgili varlık PRICE_UNAVAILABLE olur. Bütün referans kaynakları boşsa CLI hata verir.
5. Her çalıştırmada yeni out/latest.json ve out/summary.md üretilir. Sonuçlar ana dala işlenmez. GitHub Actions ekleri 30 gün saklanır. Geciken bir cron geçmiş tetiklemeyi garanti etmez. PR yalnız test çalıştırır.

### Formüller ve veri kalitesi

| Ölçüm | Kural |
|---|---|
| Mum hareketi | 10.000 × doğal logaritma(kapanış / açılış), baz puan |
| Binance agresif akış | 2 × agresif alış kotasyon hacmi / toplam kotasyon hacmi − 1 |
| Gate agresif akış | Aynı kontrat ve UTC kovasında (alış kontrat adedi − satış kontrat adedi) / toplam adet. Kapanıştan en az 60 saniye geçmeli, istatistik toplamı mum hacminden en fazla %10 sapmalı |
| Birleştirilmiş akış | Alt kovaların imzalı hacmiyle ağırlıklı ortalama. Pozitif hacimli bir parçada agresif yön eksikse üst kovanın yönü eksik kalır |
| Aynı veya karşı yön | Dengesizlik en az %10 mutlak büyüklükteyse işaretler kıyaslanır. Destekleyen akış için ölçülen akış ve ilgili piyasa fiyatı referansla aynı yönde olmalıdır |
| Teknik kırılım | Referans kapanışı önceki 20 kesintisiz mumun tepe/dip aralığını aşarsa kırılım yönü hesaplanır. Önceki mutlak hareketlerin medyanı da gösterilir |
| Çapraz ilişki | Geçmiş y = α + βx uyumu ve kronolojik sınama. Aynı mum faktörü ve bir pencere gecikmeli akış ayrı sınanır. En az 30 ve en fazla 120 geçmiş eşleşme, son üçte birde medyan baz çizgisine göre en az %5 hata iyileşmesi aranır |
| Faiz beklentisi vekili | ZQ sözleşmesinde 100 × (açılış − kapanış) baz puan. Vade ayının ortalama faizine ilişkin fiyat değişimidir |
| Açıklama sürprizi | (gerçekleşen − beklenen) / ölçek. Beklenti zamanı yayımdan önce olmalı. Birim ve beklenti kaynağı zorunludur |
| Petrol temel bağlamı | ABD ticari ham petrol stokunun haftalık değişimi önceki haftaların medyanına kıyaslanır. Ölçek varsa 1.4826 × MAD kullanılır. EIA'nın yayın tarihi mum içi zaman damgası olarak kullanılmaz |

### Rapor şeması ve işletim

- intervals içindeki 5m, 15m, 30m, 60m ve 240m anahtarları varlık tablolarına gider. Varsayılan raporda eski okuyucular için assets ve interval_minutes alanları 30 dakikalık görünümü de verir.
- candle referans mumdur. drivers ölçümleri, cross_market_associations ve preceding_flow_associations geçmiş sınamalarını, candidate_drivers uygun kanıtların türünü ve yönünü taşır.
- source_status, factor_sources, event_sources ve fundamental_context, kaynak kimliği ile hata durumlarını gösterir. OBSERVED_PRICE_ONLY durumunda işlem yönü ölçülmemiştir. NO_MATCHING_BAR hareketin sıfır olduğu anlamına gelmez.
- RETROSPECTIVE_OVERLAP sonradan alınan yayın saatiyle eşleşmedir. RSS kaydının ilk gerçek alınma zamanı içerik sürümü başına contexts/events altında kalıcıdır. Değişen başlık, tarih veya veri ayrı sürümdür; yeniden okuma eski saati değiştirmez. Bu defterin başlangıcından önceki gözlemler geriye dönük üretilmez.
- FRED/BLS engellenirse dört saatlik BLS önbelleği çağrı sıklığını sınırlar. Uygunsa Quant Superlab'ın son 72 saatteki FRED kaydı alınır. Bu zincir mum içi açıklama zamanı veya anket beklentisi sağlamaz.
- Başarılı GitHub çalışması kısmi veri eksiği içerebilir. Hangi kanıtın üretildiğini anlamak için çalışma özetini ve JSON kaydını birlikte inceleyin.

### Değişiklik ölçütleri

Yeni kaynak eklerken enstrüman kimliği, kontrat, seans, birim, UTC damgası, kapsama ve gerçek ilk gözlem zamanı belgelenmeli. Kaynaklar arasında fiyat veya hacim farkı varsa seriler körlemesine eklenmemeli. Değişiklikler çevrimdışı testlerle, kaynak adaptörleri ayrıca gerçek GitHub Actions çalışmasıyla doğrulanmalı. Eksik veri sıfır, geriye dönük ilk gözlem veya kesin neden olarak yazılmamalı.

Geleneksel piyasalarda agresör tarafı ve otomatik anket konsensüsü için sağlayıcı incelemesi, uygulanacak veri sözleşmesi ve kabul ölçütleri [EKSİKLER.md](EKSİKLER.md) dosyasındadır.

### Kamuya açık konsensüs ön gözlemi

`python temel_islem.py --capture-consensus` Nasdaq ekonomi takviminde gelecekteki seçili ABD göstergelerinin rakamsal beklenti alanını alır. GitHub bunu günde iki kez, ayrıca ana dal güncellemesinde ve manuel çalıştırmada yapar. `consensus_preview` içindeki kayıtlar resmî olay ve yayın saati ile eşleştirilene kadar sürpriz hesabına girmez. API anahtarı gerekmez.

### Canlı ileri doğrulama defteri

Ana dalın gözlem çalışması, adayları ve yönü önceden tanımlanan devam hipotezlerini ayrı araştırma dalındaki günlük JSONL dosyalarına ekler. Çalışma özeti yeni, sonuçlanan ve bekleyen kayıt sayılarını gösterir. Gözlem anından en az 60 saniye sonra başlayacak ilk tam UTC mum hedeflenir. Yön puanı, teknik kırılım devamı, ölçülmüş agresif akışın devamı ve doğrulanmış gecikmeli akış hipotezleri için üretilir. Sonuçta aynı sağlayıcı, sembol ve hedef kapanış aranır. Sonuçlar tekrar çalıştırıldığında üzerine yazılmaz. Son on günün yön başarısı, mum yönünün devam edeceğini söyleyen karşılaştırmayla birlikte raporlanır.

Haber ve temel veri adayları gözlem olarak kaydedilir. Kontrollü karşılaştırma aşağıda açıklanır. Bu karşılaştırma nedenselliği tek başına göstermez. Ön kontrat vekilleri hâlâ sağlayıcının sembolüyle tanımlanır. Kontrat geçişi ayrı bir veri açığıdır.

### Bağımsız denetim, kurtarma ve olay kontrolleri

- Gözlem işi her çalışmasında varlık, vade, kaynak, son mum ve agresör bulunurluğunu araştırma dalındaki coverage dizinine ekler. Günlük kayıt eklemelidir. Son durum ayrıca latest.json dosyasındadır. Yön puanları hipotez adı ve kural sürümüne göre ayrılır. Yeni gözlemlerde çalıştırılan kod revizyonu kayıtlıdır.
- Ayrı kanıt denetimi günde 48 kez çalışacak şekilde planlanır. Son kapsam kaydını, sıralamayı, tekrarları, BTC/ETH beş dakikalık mum yaşını ve kapanmış kripto hedeflerinin sonuçlarını denetler. Seansı kapanabilen geleneksel piyasalarda aynı otomatik gecikme kuralı uygulanmaz. Veri veya sonuç gecikmesi varsa ve üretici çalışmıyorsa, en fazla saatte bir yeni gözlem isteyebilir. Bozuk kayıt olduğunda hatayı görünür kılar. Geçmiş gözlem veya fiyat üretmez.
- Kontrol pencereleri ölçülen ortak olay kaynakları erişilebilirken kilitlenir. Olay penceresinin sonraki tam mumundaki mutlak hareket, daha önce sonucu bilinen aynı varlık, sembol, vade, UTC saat ve hafta içi/sonu grubundaki olaysız pencerelerin medyanıyla kıyaslanır. En az beş kontrol gerekir. Bu tanım haber evreninin tamamını veya olayın anlık nedensel etkisini kapsamaz.
- Kanıt, kapsam ve sonuç geçmişi araştırma dalında kalır. Bağımsız denetimin JSON ve Markdown çıktıları ayrıca 30 günlük çalışma eki olarak yayımlanır.

BLS istihdam takvimi doğrulandığında tarım dışı istihdam ve işsizlik beklentileri ayrıca açıklama öncesi kilitlenir. İlk görülen resmî seri değeri daha sonra Quant Superlab kaydından aynı dönem, birim ve seriyle eşleştirilir. Sonuç ayrı kanıt defterine yazılır. Diğer göstergeler ön gözlem kapsamındadır.


### Genişletilmiş, ileriye dönük araştırma (v1)

Mevcut 7 varlık, 5 vade, fiyat/akış kaynak ayrımı, aday kanıtlar ve bağımsız kurtarma aynı kalır. Yeni alan **research** ayrı ve yalnız araştırma içindir; önceki hipotez puanlarının kural sürümü değişmez. Emir, PAPER onayı, portföy kararı ve nedensel iddia yoktur. Eksik ölçüm sıfır veya vekil agresör değildir.

- **52 sabit yön formülü:** önceki mum devamı/tersi; kırılım ve tersi; önceki 20 mum medyan hareketinin 2 katı; hacmin önceki 20 mum medyanının 1,5 katı; gerçek spot/vadeli agresör dengesizliği için yüzde 10/20/35 eşikleri ve tersleri; geçmişte doğrulanmış gecikmeli akış; iki akışın uyumu/çatışması; teknik-akış birleşimleri; önceden gözlenen yönü bilinen olay; sekiz doğrulanmış çapraz piyasa bileşeninin devamı/tersi ve ortak yön/teknik bileşimleri. Çapraz piyasa bileşeninin geleceğe taşınması yeni sınanan bir hipotezdir, aynı mum ilişkisi nedensellik değildir.
- **Kilit:** kaynak, sembol, varlık, vade, kapanış ve gözlem saati benzersizdir. İlk hedef mum mevcut politikadaki gibi gözlemden en az 60 saniye sonra açılır. Mevcut JSONL kaydında formül girdileri, sürüm ve iki bit maskesi saklanır. Sonuçta aynı kesin hedef mum kullanılır; yeni formüller için ayrı ham veri veya sonuç kopyası yoktur.
- **Temel bağlam:** EIA, FRED, BLS ve izlenebilir Superlab yedek verisinin gerçek gözlenen değer/sürümü bir kez saklanır; yeniden sorgu yeni ekonomik veri sayılmaz. Global Capital Radar USD v2 arşivinden dokuz eksen okunur: dış değer, iç alım gücü, resmî rezerv talebi, özel talep, stablecoin, kısa tahvil talebi, vade riski, finansman stresi, mali sürdürülebilirlik. Eşleşen Quant Superlab bağımsız denetimi, içerik özeti, olay arşivi ve UTC yaş sınırı doğrulanmadan bağlam kullanılamaz. Ana kaynak denetimden sonra ilerlemişse GitHub üzerinde denetim saatinden önceki en fazla beş kaynak revizyonu aranır; yalnız birebir aynı iki içerik özeti eşleşirse son denetimli sürüm kullanılır. Altı saatlik yenileme, 72 saatlik yaş sınırı ve kaynak boşlukları açıkça raporlanır. Bir makro değer yön sinyali değildir.
- **23 makro eşik karşılaştırması:** katsayı/eşik tanımları research_matrix.py içindedir. Kaynak olay kimliği başına aynı varlık/vade/sağlayıcıda en fazla ilk sonuçlanan hedef kullanılır; aylık veri 5 dakikalık mum adedi kadar örnek sayılmaz. Petrol stok sapması, aylık TÜFE ve istihdam değişimi için de kaynak/değer/dönem bazında karşılaştırma yapılır. Göstergeler ayrı tutulur, eşik üstü/altı grupları betimseldir; eksik veri dahil edilmez.
- **Sonuç değerlendirmesi:** ayrı varlık/vade/sağlayıcı/sembol; yön işaret doğruluğu, devam ve ters yön karşılaştırması, hedef log getirisinden varsayımsal 0/2/5/10 bps maliyet düşümü. Üç ayrı kronolojik gün bloğunun her birinde en az 20 ölçüm, her iki yön kontrolünden daha iyi isabet, yüzde 50 üstü isabet ve 5 bps sonrası pozitif ortalama varsa yalnız POSITIVE_RESEARCH_CANDIDATE. Her blokta 5 bps sonrası pozitif olmayan sonuç NEGATIVE_AT_5BPS; diğerleri MIXED veya INSUFFICIENT. Bunlar çoklu test ve bağımlılık nedeniyle kesin strateji kanıtı değildir, gerçek işlem maliyeti veya gerçekleşmiş kâr değildir.
- **Arşiv:** research_reviews/YYYY-MM-DD.json.gz günlük değişmez inceleme çıktısı, örnek sayısı, kodun formül sürümü, kronolojik bloklar ve kanıt SHA-256 taşır. Pozitif, negatif, karışık ve yetersiz sonuçların tamamı saklanır. research_reviews/positive_index altındaki değişmez küçük JSON işaretçileri her formül/varlık/vade/sağlayıcı için ilk pozitif adayın kanıt özetine ve tam arşiv yoluna gider; yapay zekâ tüm arşivi okumadan adayları bulabilir. Kaynak kanıt ledger/ ve contexts/ ile yeniden oluşturulabilir. Gözlem/sonuçlar geçmişe dönük silinmez. Gözlem/sonuç üretimi için 11 UTC günlük sıcak okuma penceresi; günlük sınıflandırma ise aynı kanıtların son 45 tamamlanmış UTC gününü yalnız günde bir kez okur. Bu sayede 4 saatlik ve seyrek hipotezlerin 3 x 20 örnek kuralını yerine getirme şansı vardır. Günlük toplamlar bellek kullanımını sınırlar, geçmiş raporlar değiştirilmez; daha eski ledger/ ve coverage/ JSONL dosyaları byte-byte doğrulanıp SHA-256 yanında Gzip biçimine geçirilir. Git geçmişi yeniden yazılmaz. Soğuk kayıtları Python gzip ile açın.
- **Kapasite:** bağımsız denetim ve üretici gerçek izlenen dosya boyutlarını ölçer; tamamlanan son 7 güne göre brüt büyüme tahmini sunar. 256 MiB veya en az 3 gün ölçüm sonrası 1 GiB iç eşiğine 45 gün kalırsa uyarı verir. Bu iç eşik GitHub kotası değildir; Git geçmişi, Actions artifaktı ve hesap kullanımını ayrı ölçmek gerekir. Otomatik veri purgesi yoktur; mevcut 30 günlük GitHub çalışma eki saklama süresi korunur.
- **Güvenlik:** repair dalında salt-okuma gerçek pazar testi ve bağımsız denetim, PR üzerinde tüm birim testleri. Main'de yalnız mevcut üretici çalışma zamanı ve araştırma dalı kullanılır. Yetersiz kaynakta rapor açıkça kısmi kalır.

### Kalıcı avantaj: otomatik 30 / 60 / 90 gün ileri sınama

Pozitif keşif, otomatik olarak yeni **araştırma kilidi** açar (research_reviews/prospective/locks). Kilit ilk olumlu raporun SHA-256 kanıtını, varlık/vade/sağlayıcı/sembolü, tam formülü, yön maskesinin uygulama özetini, kural sürümünü ve değişmez kabul politikasını taşır. Başlangıç, kilidin gerçekten yazıldığı UTC tarihten sonraki gün; geçmiş keşif örnekleri ileri teste dahil edilmez. Formül değiştirilirse eski kilide yeni tanımın sonuçları eklenmez; değişen denklemlerde sürüm artırılmalıdır.

- Önceden sabitlenen, birbirine değmeyen 30 takvim günlük bloklar. Hem gözlem hem tam hedef mum blok içinde olmalıdır. Aynı hedefin ilk uygun önceden kilitli gözlemi yalnız bir kez değerlendirilir. Sonuç kurtarması için mevcut 7 günlük veri gecikmesi dikkate alınır: 30/60/90 gün gözlemi, ilgili blok kapandıktan 8 gün sonra değişmez sonuca dönüşür (38/68/98 gün). Sonradan gelen veri kapanmış sonucu değiştirmez.
- Her blokta en az 60 tam hedef sonucu, en az 10 farklı sonuç günü ve uygun tetiklerin yüzde 90'ında gerçek, aynı hedef sonucu gerekir. Sağlayıcı/kimlik değişimi otomatik ikame edilmez. Gözlenen fırsat sayısı ve gözlemsiz takvim günleri ayrı raporlanır; bu ölçü piyasanın tüm seanslarının kapsandığı iddiası değildir. Veri yetersizliği negatif performans olarak kabul edilmez.
- Destek: yüzde 50 üstü yön isabeti, hem devam hem ters yönün isabetini ve brüt ortalama getirisini aşma, 5 bps varsayımsal maliyet sonrası pozitif ortalama, ölçülebilen günlerin en az yüzde 60'ında hem maliyet sonrası pozitif hem iki kontrolden iyi sonuç. 0/2/5/10 bps senaryoları ayrı. Gün işareti testi (7.280 olası karşılaştırmalı aile için muhafazakâr düzeltme), gün bağımsızlığı varsayımı altındaki tanısal ölçüdür; gerçek istatistiksel bağımsızlık veya garantili getiri iddiası değildir. Emir maliyeti veya gerçekleşmiş kâr değildir.
- Otuz gün: FORWARD_30_SUPPORTED; ardışık iki destek: FORWARD_60_STABLE_CANDIDATE; ardışık üç destek: REPEATED_FORWARD_EDGE_RESEARCH_ONLY. Sonraki 30 günlük bloklar otomatik ve süresiz devam eder. Avantaj kaybında EDGE_WEAKENED/NO_DEMONSTRATED_ADVANTAGE, veri yetersizliğinde INSUFFICIENT_FORWARD_DATA. Yeniden üç ardışık destekle araştırma statüsü toparlanabilir; ilk üçlü başarı kaydı ve tüm geçmiş bloklar korunur.
- Günde bir kez mevcut 45 günlük veri okumasından güncel blok için geçici EARLY_WEAKNESS_WATCH veya EARLY_SUPPORT_WATCH izlenir (en az 20 sonuç, 5 gün ve yüzde 90 sonuç kapsamı). Bu erken uyarı kapanmış blok değildir, geçmiş kararı değiştirmez; sonucun kabulüne veya işleme yetki vermez.
- research_reviews/prospective/latest.json küçük güncel durum defteri; checkpoints/YYYY-MM-DD.json.gz değişmez blok sonuçları ve seçilen gerçek kanıtların SHA-256 özeti. Yeni ham veri/kopya yoktur. Normal beş dakikalık sıcak okuma veya zamanlama genişletilmez. Her UTC gününde tek değerlendirme, atlanan kapanışta çalışma başına en fazla iki arşiv grubu kurtarma. Eldeki 45 günlük inceleme kayıtları mümkün olduğunda tekrar kullanılır. Güncel durum kaybolursa mevcut değişmez kapanışlardan yeniden kurulur.
- Bağımsız mevcut bekçi tüm güncel kilit ve kapanış işaretçilerinin kimliğini, özeti ve sırasını denetler. UTC 03 saatinde ve manuel denetimde en yeni kapanışı ve bir eski dönen örneği gerçek ledger/ arşivinden bağımsız olarak yeniden hesaplar. Bu ayrı işin kanıtıdır; Quant Superlab ACCEPT, PAPER veya LIVE izni değildir. Yeni değerlendirme katmanının bozuk kanıtı mevcut piyasa gözlemini durdurmaz, fakat kalıcı hata işaretçisi bırakır ve bekçinin bütünlük kontrolünü başarısız kılar. Geçmiş olumlu ve olumsuz kapanışlar silinmez.

Makro özellik karşılaştırmaları ve yayın olayları kendi betimsel kaynak-olayı sayımını korur; otomatik yön/kalıcı üstünlük iddiası olarak yükseltilmez. Bu mekanizmanın tüm kararları yalnız araştırma niteliğindedir.
### Makro haberlerin kripto tepkisi

İstihdam açıklaması senaryosu, tarım dışı istihdam ile işsizliği ayrı resmî seri ve dönem üzerinden okur. Önceden doğrulanmış beklenti varsa farkı kullanır. Önceki ayla fark ve anket sürprizi ayrı alanlarda gösterilir. İki gösterge aynı yoruma işaret etmiyorsa karışık sonuç verilir. Piyasa tepkisi, haber kartının sonradan yayımlanma zamanından bağımsız olarak, BLS takvimindeki açıklama saatine göre ölçülür. Canlı ve incelenmiş takvim kopyası ayrımı rapordadır.

- Faiz kanalı, açıklamadan sonraki 30 dakikada ZQ fiyatından hesaplanan ima edilen ortalama faiz değişimini gösterir. Bir sonraki Fed kararına ilişkin kesin olasılık vermez.
- BTC, ETH ve sabit, eşit ağırlıklı SOL/XRP/ADA/LINK spot sepeti için tam 30 dk, 4 saat, 1 gün ve 3 gün pencerelerindeki getiriler ölçülür. Sepet tüm üyeler varsa oluşur. BTC'ye göre fark ayrıca gösterilir.
- BTC ve ETH spot/vadeli agresif akışı, 30 dakikalık pencerenin bütün alt örnekleri imzalı hacim içerdiğinde hesaplanır. Eksik veri ve kapanmamış hedef ayrı görünür.
- İlk gözlenen sonuçlar araştırma dalındaki scenarios/crypto_employment.jsonl dosyasına eklenir. Bu bölüm konsensüs gözlemiyle aynı zamanlarda ve ana dalın normal manuel çalıştırmalarında çalışır. Mevcut kapsam BLS istihdam açıklamasıdır. Çıktı bir piyasa tepkisi kaydıdır. Başka etkenleri dışlayan bir nedensellik testi veya doğrulanmış yüksek güven sinyali üretmez.

### Arşiv geri yükleme denetimi (Quant Superlab Guardian yöntemi)

Bağımsız mevcut denetim, her ledger ve coverage kulvarında en eski ve en yeni arşivi ve UTC gününe bağlı bir ara örneği gerçek açma + SHA-256 ile kontrol eder. Eşleşmeyen arşiv/makbuz hata verir; rapor örneklenen ve henüz örneklenmeyen dosya sayısını ayırır. Yeni zamanlayıcı, veri silme, emir veya strateji değişikliği yoktur.

### TÜFE, Fed kararı, petrol stoku ve geleneksel piyasa vekilleri

- **TÜFE:** BLS ilk açıklamasında ürünün referans ayı, açıklamadaki ambargo saati ve mevsim etkilerinden arındırılmış aylık gerçekleşme okunur. İki kaynak doğrulanabildiğinde FRED/BLS sayısal bağlamı ile resmî takvim de kullanılabilir. Bu yedek değer güncel seridir ve ilk açıklama olarak etiketlenmez.
- **Fed:** Resmî FOMC kararının RSS yayın saati, federal fon hedef bandının iki ucu ve bir önceki karara göre orta nokta farkı saklanır. FOMC tutanakları faiz kararı olarak kullanılmaz. Fed funds vadeli fiyat tepkisi ayrıca ölçülür.
- **Petrol:** EIA'nın stratejik rezerv hariç ticari ham petrol stoğu ve haftalık değişimi, resmî açıklama saati ve tatil istisnalarıyla eşleştirilir. Tarihler uyuşmazsa mum içi olay oluşturulmaz. Geçmiş stok medyanı anket beklentisi değildir.
- Bu olaylar ve mevcut istihdam çalışması, uygun fiyat pencerelerinde kripto tepkisi üretir. Yeni resmî olaylarda geleneksel piyasa tepkileri de vardır. Gözlem dalı, en son resmî gerçekleşmeyi piyasa fiyatı oluşmamış veya fiyat penceresi artık kapsam dışı olsa bile saklar. TÜFE, Fed ve stok için açıklama öncesi doğrulanmış anket olmadığı sürece sürpriz veya yön beklentisi üretilmez.
- **Ücretsiz agresör kapsamı:** Gate üzerindeki SPY_USDT, QQQ_USDT, XAU_USDT, XAG_USDT ve CL_USDT perpetual piyasalarının gerçekten yayımlanan agresif alış/satış kontrat adetleri, aynı kontratın mum hacmiyle denetlenir. Rapor bu akışı ayrı bir piyasa olarak gösterir. CL_USDT WTI bağlantılıdır ve Brent akışı diye kaydedilmez. CME/ICE, nakit endeks ve gerçek spot agresör alanları bu veriyle doldurulmaz. Bu kaynaklar ana araştırma sinyallerine otomatik eklenmez.

### Tüm referans varlıklarda makro ve haber tepkisi

İstihdam, TÜFE, Fed ve EIA senaryoları artık BTC/ETH ve altcoin sepetinin yanında SP500, NQ, XAU, XAG, Brent ve ayrı WTI tepkisini de kapsar. Mevcut resmî RSS kaynaklarından ve events.json dosyasından bilinen her kesin zamanlı başlık için aynı ölçüm yapılır. Bir bültenin toplu güncelleme saati, tekil açıklama saati yerine kullanılmaz. Haber tepkisi ilk tam 5 dakikalık sınırdan başlar. Geleneksel serilerde iki uç tam eşleştiğinde aradaki seans boşlukları ayrı etiketlenir. Kripto pencereleri kesintisiz olmalıdır. Haber evreni yapılandırılmış kaynaklarla sınırlıdır.

TÜFE, Fed hedef bandı üst sınırı ve EIA ticari ham petrol stoku için kamuya açık Nasdaq beklentileri resmî program, gösterge, saat ve önceki resmî değerle karşılaştırılır. TÜFE'de aynı başlıklı aylık/yıllık satırlar önceki aylık değer tek başına eşleştirilebildiğinde ayrılır. Fed programında karar için basın toplantısından önceki 30 dakika planlanan saat olarak kullanılır ve sürpriz yalnız resmî kararın gerçek yayın zamanıyla aynıysa sonuçlanır. Kaydın açıklama öncesi alınmış olması zorunludur. TÜFE'nin güncel seri yedeği ilk açıklama sürprizine girmez. Beklenti ve sonuçlar consensus/official_macro.jsonl içinde eklemeli saklanır.

Yetkili yerel işlem verisi varsa CLI ile `--native-flow /yol/transactions.json` kullanılabilir. Giriş bir JSON listesi olup her kapalı pencere venue, root, symbol, start, end, trade_source, volume_source, exchange_volume_contracts ve executions alanlarını içerir. Her gerçekleşmede id, at, price, quantity ve side (B alış, A satış, N bilinmeyen) bulunur. Program aynı kontrat için ayrı hacim kaynağına toplamı uzlaştırır. Tarafı bilinmeyen hacim varsa yön yayımlamaz. Sözleşme kökleri CME ES/NQ, COMEX GC/SI ve ICE BRN ile sınırlıdır. Sağlanan işlem tarafı ve hacim makbuzu, sağlayıcı akışına doğrudan bağlanmış sayılmaz. Lisanslı veya özel dosyalar herkese açık depoya eklenmemelidir.

### Diğer depolar için salt okunur kanıt aktarımı

evidence_bridge.py ve ortak GitHub iş akışı, araştırma dalının tek tam commit kimliğini sabitleyip kapsam, açıklamalar, açıklama öncesi beklentiler, fiyat tepkileri ve ileri doğrulama durumunu okur. Her kaynak için tam URL ve SHA-256 özeti üretir. Eksik ve eski kaynaklar raporda görünür. İstekler ve satır sayısı sınırlıdır. Tüketici profilinin varlıklarına göre fiyat tepkileri süzülür. Çıktı bir iş akışı özeti ve 30 günlük JSON ekidir. Tüketici stratejilerine veya işlem kararlarına yön vermez.
