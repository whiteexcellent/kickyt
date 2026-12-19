# Gizli YouTube aktarım kontrolü

Bu deneme için FFmpeg kurulu olmalı. KickYT panelinde doğru YouTube hesabıyla giriş yapın ve izlemeyi durdurun. Deneme gerçek yayın dosyalarını okumaz. Bölüm sayacını ve normal yükleme kuyruğunu değiştirmez.

Panelde **Gizli yüklemeyi doğrula** bölümünü açın. **Gizli deneme yükle** onay ister. **Sonucu kontrol et** yalnızca mevcut denemeyi sorgular. EXE ile komut satırından çalıştırırken aşağıda `python youtube_check.py` yerine `KickYT.exe --youtube-check` kullanın.

| İşlem | Kaynak koduyla çalıştırma |
|---|---|
| Oturum dosyası ile FFmpeg kurulumunu çevrimdışı denetle | `python youtube_check.py` |
| Bir defa gerçek, gizli deneme videosu yükle | `python youtube_check.py --upload-private` |
| Önceki denemenin güncel durumunu yükleme yapmadan sorgula | `python youtube_check.py --verify` |
| Yerel sorgu geçmişini internet bağlantısı olmadan göster | `python youtube_check.py --evidence` |

Gerçek yükleme YouTube kotası kullanır. Dört saniyelik test deseni ve ses tonu içeren 640 × 360, 60 FPS bir video oluşturulur. Video **KickYT gizli aktarım denemesi** adıyla, uygulamadaki görünürlük ayarından bağımsız olarak gizli yüklenir. Uzak video otomatik silinmez. Sonuçları kontrol ettikten sonra istenirse YouTube Studio'dan kaldırılabilir.

Başarı için girişteki kanal ile API'nin gösterdiği kanal, yüklenen videonun sahibi ve kimliği uyuşmalıdır. Görünürlük `private`, yükleme durumu `processed`, işleme durumu `succeeded` olmalıdır. Hesap eşleşmezse yükleme başlamaz. Görünürlük kontrolü başarısızsa Studio'dan videoyu hemen kontrol edin.

- Çıkış kodu **0** seçilen kontrolün geçtiğini gösterir. Parametresiz deneme yalnızca yerel hazırlığı sınar.
- **2** işleme sonucunun henüz doğrulanamadığını gösterir. İlk yüklemeden sonra yaklaşık iki dakika boyunca kontrol yapılır. Sonraki sorgular için `--verify` kullanın.
- **1** doğrulamanın yapılamadığını veya bir hata yaşandığını gösterir. Bağlantı, oturum ve Studio'daki son durumu inceleyin.

Aynı kurulumda yeniden çalıştırmak kayıtlı videoyu denetler. Gönderimden önce niyet, yanıt alındıktan sonra video kimliği uygulama yanındaki `youtube-check.sqlite3` dosyasına yazılır. Yanıt alınmadan süreç kesilirse otomatik tekrar engellenir. Bu durumda önce Studio'yu inceleyin. Kurulumu taşırken bu dosyayı da koruyun. Dosya kaybı veya başka bir kurulumdan çalıştırma durumunda çift yükleme koruması geçerli olmaz.

## Yeniden başlatma sonrası kanıt

Başarılı gizli denemeden sonra ayrı bir işlemde `--verify` komutunu çalıştırın. Doğrulama yeniden yapıldığında `--evidence` çıktısında `counts.upload_intent` bir olarak kalmalı, `counts.recheck` artmalı ve `last_event` değeri `verified_private` olmalıdır. Önceki sürümlerden kalan kayıtların olay geçmişi eksik olabilir.

Özet yalnızca yerel işlem geçmişini okur. Video kimliğini, kanal kimliğini, bağlantı adreslerini veya oturum dosyasını yazdırmaz. Özetin çıkış kodu 0 ise geçmiş okunmuştur. Bunun anlamı doğrulamanın geçtiği değildir. `last_verified_unix` son başarılı kontrolün zamanıdır. `checking` veya `recheck` durumunda en son deneme henüz doğrulanmamıştır. Güncel görünürlük ve işleme durumunu doğrulamak için `--verify` sonucu esas alınır.

## Çevrimdışı sınama

`python -m unittest test_youtube_check -v` komutu gerçek FFmpeg örneği ve yerel HTTP taklidiyle üretimdeki Google yükleme kodunu sınar. İnternete video göndermez. Bu testte başarı, canlı YouTube hesabındaki aktarımın doğrulandığı anlamına gelmez.
