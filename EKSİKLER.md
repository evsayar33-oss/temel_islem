# Açık veri kapsamı ve geliştirme tasarımı

İnceleme tarihi 5 Aralık 2026 UTC. Aşağıdaki iki bağlantı için uçtan uca üretim doğrulaması tamamlanmadı.

## Geleneksel piyasalarda doğrulanmış agresör tarafı

**Durum.** BTC ve ETH'de gerçek agresif işlem istatistiği kullanılabiliyor. ES, NQ, GC, SI, Brent ve WTI için mevcut fiyat kaynağı OHLCV sağlar. SP500 ve Nasdaq-100 nakit endekslerinin doğrudan işlem akışı yoktur. Temsil istenirse SPY ve QQQ işlemleri veya açıkça tanımlanmış bir endeks bileşeni sepeti kullanılır. GLD ve SLV işlemleri ETF akışıdır. Bunlar spot altın ve gümüşün tüm tezgâh üstü piyasasını kapsamaz.

**Kaynak incelemesi.** Databento Trades dokümanına erişildi. Şema B alış agresörü, A satış agresörü ve bilinmeyen taraf değerini tanımlar. Bu alanı her lisans ve enstrümanın doldurduğu varsayılmaz. CME Globex ve ICE Brent veri setinin kapsamı, erişim koşulları ve yeniden dağıtım ayrı ayrı doğrulanmalıdır. ETF işlemlerinde veri seti açık agresör alanı veremiyorsa kotasyon eşleştirmesi ancak tahmin olarak tutulabilir. Canlı sağlayıcı yetkisi ve örnek üretim akışı bu incelemede doğrulanamadı. [Databento Trades](https://databento.com/docs/schemas/trades)

**Veri sözleşmesi ve kabul ölçütü.**

1. Vadeli serilerde aktif sözleşmeyi gerçek işlem tarihine ve sözleşme kimliğine bağlayan sağlayıcı adaptörü ekle. Brent, WTI ve ETF'lerin piyasa ayrımını koru.
2. Normalleştirilmiş işlemlerde instrument_id, venue, event_at, received_at, trade_id veya sıra numarası, fiyat, miktar, miktar birimi ve sağlayıcının aggressor_side alanını koru. Düzeltme ve iptalleri aynı kimlikle işle.
3. Yalnız kapanmış UTC kovasında ve seans içinde imzalı alış/satış büyüklüklerini topla. Yönü bilinmeyen ve eksik kayıtların hacmini ayrıca tut. Tamlık doğrulaması başarısızsa sağlıklı akış üretme. Farklı sözleşmelerin veya para birimlerinin hacmini birleştirme.
4. Kaynak erişimi sağlandığında her hedef piyasa için örnek işlem yönünü sağlayıcının ham mesajıyla, toplam işlem hacmini aynı kontratın bağımsız mum hacmiyle karşılaştır. Yinelenen, ters sıralı, iptal ve bilinmeyen taraf içeren testleri ekle. Kabul ölçütü ilgili piyasada canlı GitHub çalışmasında sağlayıcı ve sözleşme kimliği görünen en az bir eksiksiz kovanın doğrulanmasıdır.

## Otomatik anket konsensüsü

**Durum.** events.json verildiğinde motor, açıklama öncesi beklenti zamanını doğrular ve sürprizi hesaplar. ZQ vadelisi ayrı piyasa beklentisi vekilidir. EIA stok karşılaştırması tarihsel baz çizgisidir. Otomatik, arşivlenmiş anket konsensüsü şu an yayınlanmıyor.

**Kaynak incelemesi.** FMP Stable Economic Calendar kimliksiz denemede HTTP 401 döndürdü. Trading Economics eski guest:guest uç noktası HTTP 410 döndürdü. Bu sonuçlar yetkili uç noktaların erişilemez olduğunu göstermez. Sağlayıcı hesabı ve yayın öncesi tahmin kaydının nasıl doğrulanacağı henüz teyit edilmedi. Quant Superlab beklenti dosyasında inceleme sırasında yalnız başlık vardı. [FMP takvim dokümanı](https://site.financialmodelingprep.com/developer/docs/stable/economic-calendar) · [Trading Economics takvim dokümanı](https://docs.tradingeconomics.com/economic_calendar/) · [Quant Superlab beklenti girdisi](https://github.com/evsayar33-oss/quant_superlab/blob/main/research/usd_macro/expectations.csv)

**Veri sözleşmesi ve kabul ölçütü.**

1. Sağlayıcı ve kullanım izni doğrulanınca kalıcı olay kimliği, ülke, gösterge, referans dönemi, veri tanımı, birim ve planlanan UTC yayın saati için eşleme oluştur. İlk kapsam ABD TÜFE, tarım dışı istihdam, işsizlik, Fed kararı ve ticari ham petrol stoku olsun.
2. Beklenti gözlemlerini yayımdan önce al. Sağlayıcı, kaynak URL, değer, birim, ilk alma zamanı ve ham yanıt özetiyle kayıt ekle. Yayın öncesi son doğrulanmış kaydı kilitle. Sonradan görülen veya güncellenen tahmin, önceki sürümü geçersiz kılmamalı.
3. İlk resmî açıklamayı aynı gösterge, dönem ve birime bağla. Örneğin yıllık TÜFE ve mevsim etkilerinden arındırılmış aylık TÜFE farklı kimliklerdir. Revizyonları ilk açıklamadan ayrı kaydet. Doğrulanmış konsensüs kaydıyla sürpriz hesapla. Başka vekil kullanılırsa türü açıkça DECLARED_BASELINE olmalı.
4. Takvimi önceden ve açıklama sonrasında otomatik al. Kayıt geçmişini iş akışı eklerinin süresinden bağımsız, eklemeli bir defterde sakla. Yayın saati değişikliği, art arda revizyon, ileri tarih, birim uyuşmazlığı ve açıklama sonrası geriye dönük tahmin için test ekle. Kabul ölçütü, gerçek bir açıklamanın önce kilitli konsensüs sonra ilk resmî gerçekleşme ile GitHub çalışmasında görülmesidir.

### Ücretsiz kaynak taraması ve mevcut ilerleme

Nasdaq kamuya açık ekonomi takvimi uç noktası kimliksiz denemede 200 döndürdü. Gelecek günlerde rakamsal konsensüs örnekleri vardı. Otomatik ön gözlem eklendi. Kayıtlar çalışma ekinde kaynak, sorgu günü, takvimde gösterilen saat, değer ve gerçek gözlem zamanıyla bulunur. Bu uç nokta resmî açıklama kimliği, dönem ve doğrulanmış UTC saati sağlamadığı için kayıtlar UNMATCHED_CONSENSUS_PREVIEW olarak tutulur. Sürpriz motoruna aktarılmaz. Benzersiz olmayan satırlar ve gerçekleşmesi dolu olanlar alınmaz. Fair Economy ve TradingView takvim uç noktaları denemede 403 döndürdü. Philadelphia Fed SPF ücretsizdir ve uzun vadeli makro anket bağlamı sunar. Tekil aylık veri açıklamasından hemen önce toplanan konsensüs yerine kullanılmaz. [Nasdaq ekonomik takvim](https://www.nasdaq.com/market-activity/economic-calendar) · [Philadelphia Fed SPF](https://www.philadelphiafed.org/surveys-and-data/real-time-data-research/survey-of-professional-forecasters)

Geleneksel agresör tarafı için sürekli ücretsiz, doğrulanmış ve hedef sözleşmeleri kapsayan akış tespit edilmedi. Ücretsiz fiyat grafiklerinin hacim alanı, alıcı ve satıcı agresörlerini ayırmaz. Deneme kredisi sürekli ücretsiz kullanım sayılmaz. Bu iki özellik için şu anda repoya eklenmesi gereken bir secret yoktur.

### İlk resmî eşleme

BLS Employment Situation tablosu artık istihdam ve işsizlik için dönem, Doğu Saati ve UTC açıklama kimliği sağlıyor. Motor açıklamadan önce Nasdaq'ın aynı saatli tekil satırını ve doğru birimi arıyor, son kabul edilen değeri kanıt dalında saklıyor. Nasdaq sorgusunun bir sonraki takvim gününde döndüğü belgelenmiş durumlar nedeniyle üç komşu sorgu kovası birlikte aranıyor. Belirsiz veya gerçekleşmesi dolmuş satır kabul edilmiyor. Resmî takvim değişirse eski kilit yeni saate taşınmıyor. İlk gerçekleşme için Quant Superlab'ın zaman damgalı BLS seri kaydı kullanılıyor ve daha sonraki revizyon alınmıyor.

Bu kapsam tarım dışı istihdam ve işsizlikle sınırlı. Nasdaq TÜFE satırlarında aylık ve yıllık değerler aynı adla gelebildiği için TÜFE otomatik bağlanmıyor. Fed kararı ve petrol stoku da bu adaptöre dahil değil. Yeni yayın öncesi kayıt oluşmadan geçmiş sürpriz üretilmez. Sürprizler araştırma dalındaki consensus/bls_consensus.jsonl dosyasına yazılır. İlk gerçek açıklama henüz gözlenmediyse tamamlanmış üretim eşleşmesi sayılmaz.

Canlı GitHub çalışmasında BLS takvim sayfası alınamadı. Yerelde resmî BLS sayfasından doğrulanan program, kaynak özeti ve inceleme zamanı ile süreli yedek olarak depoya eklendi. Yedek takvim, gelecekteki beklentiyi geçici olarak kilitleyebilir. Sonuçlandırmada resmî program yeniden canlı doğrulanana kadar bekler. Bu kural, takvim değişikliğinin eski saate sürpriz olarak yazılmasını önler.

### Geleneksel akış ve resmî makro olayların yeni kapsamı

Ücretsiz Gate perpetual akışı, SPY, QQQ, altın, gümüş ve WTI bağlantılı ayrı birer piyasada gerçek alış/satış tarafı istatistiği sağlayabilir. Ana enstrümanda yerel agresör akışı açığı devam ediyor. Brent'in kendisi için bu eşlemeye vekil eklenmedi. TÜFE, Fed ve EIA gerçekleşme kaynakları ile olay saatleri rapora eklendi. TÜFE, Fed ve EIA için doğrulanmış açıklama öncesi anket, piyasa kapsama boşlukları ve nedensel tanımlama açık kalemlerdir.

TÜFE, Fed ve ticari petrol stoku için resmî kimlik ve önceki değer denetimli otomatik beklenti yakalama eklendi. Boş, çelişkili veya açıklama sonrası beklenti sürpriz üretmez. Canlı kabul her gösterge için ayrı değerlendirilmeli. Yerel CME/COMEX ve ICE Brent akışı için hacimle uzlaştırılan imzalı işlem içe aktarıcısı var. Doğrudan ve sürekli ücretsiz exchange tape sağlayıcısı doğrulanmadığı sürece bu kaynak otomatik dolmaz.
