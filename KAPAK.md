# Kapak yükleme ve kurtarma

YouTube video kimliği alındığında KickYT, görevin `thumbnail` ayarındaki dosyayı `config.json` ile aynı klasörde arar. Varsayılan ad `kapak.jpg`. Kanal başına ayrı dosya kullanmak için `channel_settings` içinde örneğin `{"jantoo": {"thumbnail": "jantoo.jpg"}}` tanımlayın. Boş dize (`""`) o görevde kapak yüklemesini kapatır. Sonraki ayar değişiklikleri önceden kapatılmış veya tamamlanmış kapakları yeniden sıraya sokmaz.

JPEG veya PNG dosyası en çok 2 MiB ve 20 megapiksel olabilir. Dosya gerçekten açılıp okunur. Geçerli kapak, kayıt klasöründeki `covers.sqlite3` içinde YouTube video kimliğiyle saklanır. Sonraki denemeler aynı görseli kullanır. Kapak sorunu videonun yeniden yüklenmesine neden olmaz.

## Panel kapak hatası gösteriyorsa

1. İzlemeyi çalışır durumda tutun. Tek seferlik “Son yayını yükle” komutu çıkıştan önce bir kez kapak kuyruğunu kontrol eder. Daha sonraki denemeler için izlemeyi başlatın.
2. Kapak eksik veya bozuksa panelde gösterilen adı kullanarak `config.json` yanına geçerli bir görsel kaydedin. Örneğin YouTube video kimliği `aB12_Cd3456` ise dosya adı `cover_aB12_Cd3456.jpg` olur. Bu dosya önceliklidir. JPEG veya PNG içeriği kabul edilir.
3. Henüz durdurulmamış bir görevde profil dosyasını doğrudan düzeltmek de mümkündür. Bunun için kayıtlı ayarlarda ilk kanal hâlâ etkin olmalı ve dosya adını yalnızca bu kanal kullanmalıdır. Başka bir kanal veya kayıtlı profil aynı adı kullanıyorsa, kanal değiştiyse ya da ayarlar okunamıyorsa videoya özel dosya gerekir.
4. YouTube isteği başarısız olduysa hesap izinlerini ve bağlantıyı kontrol edin. Geçerli görsel daha önce saklandıysa yeni bir dosya onun yerini almaz. Farklı görsel yüklemek için YouTube Studio’yu kullanın. Bekleyen otomatik denemeler başarıyla tamamlandıktan sonra değiştirin.

## Bekleme ve duraklatma

İlk eksik dosya kontrolü bir dakika sonra yapılır. Başarısız kontroller ve yüklemeler artan aralıklarla tekrarlanır. Sunucunun saniye cinsinden bildirdiği daha uzun bekleme süresi dikkate alınır. Geçerli dosya bulunduğunda yükleme için yeni bir deneme sayacı başlar.

Aynı aşamada sekiz başarısız denemeden sonra panel işlemin durduğunu gösterir. Yeniden başlatmak için videoya özel `cover_<YouTube-ID>.jpg` dosyasını **duraklama zamanından sonra** yeniden kaydedin. Kopyalarken eski değiştirme tarihi korunduysa dosyayı yeniden kaydetmek gerekir. Kapak zaten doğrulanıp saklanmışsa bu işlem yalnızca denemeleri yeniden başlatır. Dosya yaklaşık dakikada bir kontrol edilir. Büyük kuyruklarda veya sunucu bekleme süresi varsa daha uzun sürebilir.

Bir işlem yarıda kesilirse kalan işler yeniden başlatıldığında okunur. Kesinti sırasında alınmış bir kapak görevi için bekleme süresi 15 dakikaya kadar çıkabilir. Başarıdan sonra görsel verisi kuyruktan kaldırılır. Aynı videonun yeniden işlenmesini önleyen kayıt saklanır. Eski sürümlerin görselsiz ve sonuç bilgisi olmayan kayıtları, başarılı işlemlerden ayırt edilemediği için otomatik olarak tekrarlanmaz. Bu kayıtları YouTube Studio’da kontrol edin.
