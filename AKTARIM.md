# Aktarım ve güç ayarları

## VOD indirmesini duraklatma

**VOD indirmelerini duraklat** aynı kayıt klasörünü kullanan bütün VOD kanallarını etkiler. Seçim uygulama kapansa bile korunur. **İndirmelere devam et** ile kaldırabilirsiniz. Daha önce tamamlanmış HLS parçaları yerinde kalır. Yarım kalan son parça yeniden istenebilir. Yeni iş, izleyicinin sonraki taramasında başlayabilir.

Duraklatma sırasında istek henüz veri vermediyse, okuma başlamadan veya bağlantı zaman aşımına uğramadan kontrol geri dönmeyebilir. Uzun duraklamada imzalı bağlantılar geçersizleşirse normal yeniden deneme güncel adresi alır. Dosya doğrulaması, MP4 işleme, canlı kayıt ve YouTube yüklemesi devam eder.

## Hız sınırları

| Alan | Uygulama |
| --- | --- |
| `download_mbps` | HLS listesi ve VOD parça verisi |
| `upload_mbps` | YouTube video gövdesi |
| `adaptive_network` | Bağlantıya göre HLS zaman aşımı ve YouTube istek boyutu |

Sınırlar ondalık Mbit/sn cinsinden akış başına uygulanır. **0** sınırsızdır. Diğer değerler 0,25 ile 10.000 arasında olmalıdır. Örneğin 8 Mbit/sn yaklaşık 1 MB/sn medya verisi taşır. Her iki yön ayrı ayarlanır. Kısa süreli dalgalanmalar, ağ tamponları ve protokol ek yükü nedeniyle işletim sistemindeki ölçüm farklı olabilir. Canlı Streamlink kaydı, kapak görselleri, arşiv sorguları, sohbet ve güncelleme verileri bu hesabın dışındadır. Panelde kaydedilen hız ve uyarlama ayarları izleme yeniden başlatılınca uygulanır. Kanal profilleri genel sınırların üzerine yazabilir.

Uyarlama varsayılan olarak açıktır. HLS yanıt hızının ağırlıklı ortalaması zaman aşımını ayarlar. Aynı VOD boyunca HTTP bağlantısı yeniden kullanılabilir. YouTube parça boyutu başarılı isteklerden ölçülen hıza göre 256 KiB ile 8 MiB arasında ayarlanır. Gönderim hızı sınırı ayarlıysa parça üst sınırı da düşer. Kaynak çözünürlüğü ve FPS değiştirilmez.

## Uyku koruması

Windows'ta VOD verisi alınırken, birleştirme ve ilgili doğrulamalar sırasında, canlı kayıt ve YouTube parçası aktarımı boyunca sistemin hareketsizlik nedeniyle uykuya geçmesini önlemek için geçici istek yapılır. Duraklatılmış VOD beklerken o aktarımın uyku isteği bırakılır. Başka çalışan işler kendi isteklerini tutabilir. Monitör kapanabilir. Kalıcı güç planı ayarları değişmez. Kullanıcının verdiği uyku komutu, kapak kapatma ve sistem ilkeleri öncelikli olabilir.

## Yerel doğrulama

`python -m unittest test_transfer -v` duraklatılmış indirme, yeniden başlatma, aktarım sınırları, YouTube istemcisinin parça sınırları ve hata halinde güç isteğinin geri alınmasını sınar. Windows güç API'si bu testte taklit edilir. Ayrı bir yerel HTTPS denemesinde 1 Mbit/sn sınırıyla toplam 250.000 bayt iki istekte yaklaşık 2,04 saniyede alındı. Bu deneme gerçek Kick hattındaki hızı ölçmez.
