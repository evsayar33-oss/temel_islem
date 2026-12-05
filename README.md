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

- **Çapraz piyasa:** Dolar endeksi, ABD 10 yıllık tahvil vadelisi, VIX, Fed funds vadelisi, ES, WTI, benzin ve bakır fiyatları uygun varlıklarla eşleştirilir. Her aday için son en fazla 120 eşleşen geçmiş mum kullanılır. İlk üçte ikiye katsayı uydurulur, son üçte birde hata geçmiş medyanla karşılaştırılır. En az 30 eşleşme ve bekletilen örnekte en az %5 hata iyileşmesi aranır. Katsayı ile aynı mum faktör hareketinin çarpımı koşullu bir ilişki ölçüsüdür. Birden fazla faktör örtüşebilir.
- **Spot/vadeli öncülüğü:** Bir önceki mumun ölçülmüş agresif işlem dengesizliği aynı doğrulamayla sınanır. Aynı mumdaki akış ile önceki mumdan gelen ilişki ayrı alanlardır. Geçmiş model başarısı tek bir hareketin sebebini ispatlamaz.
- **Beklenti:** Fed funds vadelisinden sözleşme ayının ima edilen ortalama faiz değişimi gösterilir. İsteğe bağlı olay kaydının `release` alanı `actual`, `expected`, `scale`, `unit`, `expected_at`, `expectation_source` ve `expectation_kind` (`CONSENSUS` veya `DECLARED_BASELINE`) içerir. Beklenti yayımdan önce kaydedilmiş olmalıdır. Sürpriz `(gerçekleşen - beklenen) / ölçek` olarak hesaplanır.
- **Temel:** Fed ve EIA'ya ek olarak BEA duyuruları ve BLS göstergeleri alınır. BLS bülten zamanı tek tek göstergelerin açıklanma zamanı olarak kullanılmaz. FRED serilerinden aylık TÜFE, tarım dışı istihdam değişimi ve işsizlik oranı ayrıca doğrudan hesaplanır. Doğrudan FRED ve BLS erişilemezse, 72 saatten yeni Quant Superlab USD raporundaki FRED kayıtları izlenebilir bir yedektir. Kaynaklar yayın saati taşımadığı için bu değerler mum içi olay yerine temel bağlamdır. EIA'nın stratejik rezerv hariç ABD ham petrol stoğu ve haftalık değişimi önceki haftaların medyanına karşı ölçülür. Kaynak yalnız tarih verdiği için stok satırı mum içi olay olarak işaretlenmez.
- **Eksik kanıt:** Ücretsiz fiyat akışı, geleneksel piyasalarda gerçek agresör tarafı sağlamaz. Bu alandaki fiyat eş yönlülüğü işlem yönü olarak yorumlanmaz. Aktif vadeli sözleşme geçişi, gerçek zamanlı geniş haber kapsamı ve otomatik anket konsensüsü ayrıca veri kapsamı gerektirir.
