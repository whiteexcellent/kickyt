# Uzun videolar ve kurtarma

Panelde **İzinleri ve uzun video hakkını kontrol et** düğmesine basın. Kanal kimliğini doğrulayın. YouTube 15 dakikadan uzun videolar için kanal izni ister. KickYT yalnızca `allowed` yanıtında uzun videoya devam eder. `eligible` için [kanalı doğrulayın](https://www.youtube.com/verify). `disallowed` için YouTube Studio özellik uygunluğunu kontrol edin. Belirsiz sonuçta kanal sahibi olarak yeniden giriş yapın.

Tek parça en fazla 12 saat ve 256 GB olabilir. Otomatik birleştirme varsayılan olarak 11 saat hedefler. Yüksek bit hızında daha kısa parçalar seçilir. Anahtar kareler nedeniyle sınır aşılırsa daha kısa aralıklarla tekrar bölme denenir. Her çıktı ayrıca ölçülür. Elle seçilen kesit sınırı aşarsa daha kısa bir aralık seçin.

**Yükleme kesilirse** aynı görevi sürdürün. YouTube oturumu belirsizse yeniden göndermeden önce Studio'yu kontrol edin. İzlemeyi durdurun ve varsa doğru video kimliğini ilgili görevle eşleştirin. Manuel eşleştirme sonrası dosyalar korunur. Kota ve istek sınırı beklemeleri yeniden başlatmadan sonra da geçerlidir.

**Silme öncesinde** kanal, görünürlük ve işleme durumu tekrar sorgulanır. Yerel SQLite yedekleri aynı disktedir. Disk arızasına karşı ayrı bir yedek konumu kullanın. Windows oturum koruması nedeniyle token dosyasını başka kullanıcıya taşımak yerine yeniden giriş yapın. Oynatma listesi için kimliği kaydedip ek Google iznini verin.

**Test kapsamı** kısa sentetik klip, yerel YouTube yanıtları ve benzetilmiş sınır değerleri. Uzun yayın indirilmedi. Gerçek kanalın yetkisi ancak kendi hesabıyla kontrol edilebilir.

[YouTube sınırları](https://support.google.com/youtube/answer/71673) · [Kanal izinleri](https://developers.google.com/youtube/v3/docs/channels#status.longUploadsStatus)

## 1.3.1 güvenlik kontrolleri

Panelde hedef kanal kimliğini ve yerel dosya tercihini kontrol edin. Herkese açık görevler varsa izlemeyi panelden onaylayın. Otomatik başlangıç bu durumda onay bekler. Kaydedilmemiş değişiklikleri önce kaydedin.

Yeni görevlerde her parçanın süresi (bir saniye tolerans) ve orijinal bayt sayısı YouTube ile karşılaştırılır. Bilgiler henüz yoksa işlem bekler. Uyuşmazlıkta otomatik silme durur. Tek seferlik işlem de doğrulamayı bekler. Oturum sona erdiyse önce YouTube Studio'da videoyu arayın. Varsa eşleştirin. Yoksa ve yükleme yapılmadığından eminseniz yeniden başlatmayı onaylayın. Yeni oturum sıfırdan başlayabilir.

Testlerde yalnızca kısa sentetik klipler ve ağ simülasyonu kullanıldı. 256 GB sınırı sanal dosyada son parça üzerinden sınandı. Çok saatli gerçek yükleme doğrulanmadı.
