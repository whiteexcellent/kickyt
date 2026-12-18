# Windows uygulamasını güncelleme

Bu özellik paketlenmiş Windows sürümünde çalışır. Kaynaktan çalıştırmada GitHub sorgusu yapılmaz. **Otomatik güncelleme** 1.0.1 sürümünden itibaren varsayılan olarak açıktır. Panelden kapatırsanız bu tercih korunur. Açıldığında GitHub her açılışta ve seçeneği etkinleştirdiğiniz anda denetlenir. Paneldeki elle denetleme düğmesi de yeni sürümü indirip kurulum için hazırlar. Otomatik güncellemeyi kapatmak bekleyen kurulumu iptal eder.

1. Uygulamayı yazılabilir bir klasörde tutun. İşlem bitene kadar geçici paket, çalışma kopyası ve yedek için boş disk alanı gerekir.
2. İzleme, giriş ve dışa aktarma işlerini bitirin. Uygulama boşta iken sistem tepsisinden çıkın. Tarayıcıyı kapatmak yeterli değildir.
3. Hazır paket önce ayrı klasörde açılış kontrolünden geçer. Uygulama kapandıktan sonra yardımcı süreç aktarım kilidini yeniden alır. Paket ve sürümü GitHub'dan tekrar doğrular. Bu aşamada da internet gerekir. Uygulama meşgulse kurulum atlanır. Bir sonraki denetimde paket yeniden alınabilir.
4. Başarılı kurulumdan sonra uygulama sistem tepsisinde açılır. İzleme kendiliğinden başlamaz. Paneldeki sürümü kontrol edin.

## Güven ve sürüm politikası

Yalnızca whiteexcellent/kickyt deposunun en son kararlı GitHub Release kaydı kullanılır. Etiket biçimi vX.Y.Z, paket adı KickYT-windows-x64.zip olmalıdır. Sürüm numarası version.py ile eşleşmelidir. Her main derlemesi otomatik güncelleme değildir. Etiketli sürüm yayımlanması gerekir.

Yalnızca HTTPS üzerinden sabit depo adresi ve GitHub sürüm varlıklarının indirme adresi kabul edilir. GitHub API tarafından bildirilen SHA-256 özeti, paket boyutu ve sürüm kontrol edilir. Bu, GitHub ve depo yayınlama yetkilerine dayanan bir güven modelidir. Bağımsız kod imzası sunmaz. Özet eksikse, sürüm eskiyse veya doğrulama başarısızsa kurulum yapılmaz.

## Yedek ve geri dönüş

Kurulum yalnızca KickYT.exe ve _internal program klasörünü değiştirir. Kişisel dosyaları bu iki konumun dışında tutun. Kayıt yolu _internal altındaysa işlem reddedilir. Ayarlar, YouTube oturumu, SQLite kayıtları ve medya dosyaları taşınmaz. Önceki program .kickyt-backup- ile başlayan ayrı bir klasörde saklanır. Güncellenen program açılış kontrolünü geçemezse önceki sürüm geri yüklenir.

Elektrik kesintisi veya dosya kilitleri geri dönüşü yarıda bırakabilir. Bu durumda tüm KickYT işlemlerini kapatın. Mevcut program klasörünü koruyun. Son sağlam yedekteki KickYT.exe ve _internal öğelerini birlikte kurulum konumuna geri alın. Kişisel dosyaları değiştirmeyin. Yedekler otomatik silinmez.
