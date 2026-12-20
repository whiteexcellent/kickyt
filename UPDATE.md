# Windows uygulamasını güncelleme

Bu özellik paketlenmiş Windows sürümünde çalışır. Kaynaktan çalıştırmada GitHub sorgusu yapılmaz. **Otomatik güncelleme** 1.0.1 sürümünden itibaren varsayılan olarak açıktır. Panelden kapatırsanız bu tercih korunur. Açıldığında GitHub her açılışta ve seçeneği etkinleştirdiğiniz anda denetlenir. Paneldeki elle denetleme düğmesi de yeni sürümü indirip kurulum için hazırlar. Otomatik güncellemeyi kapatmak bekleyen kurulumu iptal eder.

1. Uygulamayı yazılabilir bir klasörde tutun. İşlem bitene kadar geçici paket, çalışma kopyası ve yedek için boş disk alanı gerekir.
2. İzleme, giriş ve dışa aktarma işlerini bitirin. Uygulama boşta iken sistem tepsisinden çıkın. Tarayıcıyı kapatmak yeterli değildir.
3. Hazır paket önce ayrı klasörde açılış kontrolünden geçer. Uygulama kapandıktan sonra yardımcı süreç aktarım kilidini yeniden alır. Paket ve sürümü GitHub'dan tekrar doğrular. Bu aşamada da internet gerekir. Uygulama meşgulse kurulum atlanır. Bir sonraki denetimde paket yeniden alınabilir.
4. Başarılı kurulumdan sonra uygulama sistem tepsisinde açılır. İzleme varsayılan olarak başlamaz. Güncelleme sonrası izlemeyi sürdürme seçeneğini panelde açtıysanız uygulama kayıtlı ayarlar ve geçerli oturumla izlemeyi başlatır. Bu seçenek otomatik indirme ve yüklemeye yol açabilir. Geri dönüşte etkin değildir. Paneldeki sürümü kontrol edin.

## Güven ve sürüm politikası

Yalnızca whiteexcellent/kickyt deposunun en son kararlı GitHub Release kaydı kullanılır. Etiket biçimi vX.Y.Z, paket adı KickYT-windows-x64.zip olmalıdır. Sürüm numarası version.py ile eşleşmelidir. Her main derlemesi otomatik güncelleme değildir. Etiketli sürüm yayımlanması gerekir.

Yalnızca HTTPS üzerinden sabit depo adresi ve GitHub sürüm varlıklarının indirme adresi kabul edilir. GitHub API tarafından bildirilen SHA-256 özeti, paket boyutu ve sürüm kontrol edilir. 1.2.0 ve sonraki güncelleyiciler ayrıca `KickYT-provenance.sigstore.json` belgesinin Sigstore imzasını paketteki güven köküyle denetler. İzin verilen imzacı bu deponun `.github/workflows/windows.yml` iş akışıdır. Kaynak dalın `main` veya ilgili sürüm etiketi olması gerekir. İmzalı ZIP özeti ve sürüm numarası eşleşmelidir. 1.1.0'dan geçişte ilk indirme eski istemcinin kontrolleriyle yapılır, 1.2.0 yardımcısı kurulumu değiştirmeden önce imzayı da denetler. Sigstore imzası Windows Authenticode imzasından bağımsızdır. Windows imzası için ilgili sürümün imzalama sonucunu kontrol edin. Özet eksikse, sürüm eskiyse veya doğrulama başarısızsa kurulum yapılmaz.

## Yedek ve geri dönüş

Kurulum yalnızca KickYT.exe ve _internal program klasörünü değiştirir. Kişisel dosyaları bu iki konumun dışında tutun. Kayıt yolu _internal altındaysa işlem reddedilir. Ayarlar, YouTube oturumu, SQLite kayıtları ve medya dosyaları taşınmaz. Önceki program .kickyt-backup- ile başlayan ayrı bir klasörde saklanır. Güncellenen program açılış kontrolünü geçemezse önceki sürüm geri yüklenir.

1.2.0 güncelleme yardımcısı programı değiştirmeden önce işçi kilidi altında var olan `config.json`, `youtube-wait.json`, bölüm sayacı, güncelleme tercih dosyaları ve SQLite görev kuyruğunun doğrulanmış kopyasını `.kickyt-data-` ile başlayan ayrı bir klasöre kaydeder. Bu klasörün `snapshot.json` dosyasında kaynak sürüm ve dosya özetleri bulunur. Yedekleme başarısızsa kurulum durur. Medya, Google yetki dosyası ve istemci anahtarı bu kopyaya dahil edilmez. Görev verileri özel bilgiler içerebilir. Yedeği paylaşmayın ve daha yeni yükleme kayıtlarını kaybetmemek için eski kuyruğu çalışan uygulamanın üzerine kopyalamayın. Eski program yedeklerini temizleme işlemi veri kopyalarını silmez.

### Yarım kalan kurulumu kurtarma

1.1.0 güncelleyicisi, kurulu dosyalara dokunmadan önce yedek klasörüne bağımsız `KickYT-Recovery.exe` koyar. Geçici olarak etkin kullanıcının Windows **RunOnce** anahtarına bu araç için bir giriş yazar. Kayıt oluşturulamazsa güncelleme durur. Kurulum başarıyla tamamlandığında giriş kaldırılır. Sürekli açılış tercihiniz değişmez.

Elektrik kesildiğinde sonraki Windows oturumunda araç, yarım kalmış işlemi kayıt dosyasından tanır. Önceki programın ve çalışma ortamının SHA-256 özetlerini kontrol eder ve eski sürümü geri yükler. Ana uygulamanın `_internal` klasörü kayıpken de çalışır. Kurtarma sırasında eski programın çalışan işlemi olmamalıdır. Araç yükleme veya izleme başlatmaz. Kurtarma tamamlanınca uygulamayı yeniden açın.

Oturum ilkesi kurtarma aracını engellerse veya bir dosya kilitliyse tüm KickYT işlemlerini kapatın. Uygulama klasöründeki `.kickyt-update.pending` dosyasının `backup` alanında adı yazan yedek klasöründeki `KickYT-Recovery.exe` dosyasını çalıştırın. Kayıt veya özetler hasarlıysa dosyaları silmeyin. Sağlam yedekten `KickYT.exe` ve `_internal` öğelerini birlikte geri yükleyin. Diskin fiziksel arızası bu yöntemle giderilemez.

### Yedek temizliği

Paneldeki temizlik düğmesi yalnızca onayınızla, program boşta ve bekleyen güncelleme yokken çalışır. En yeni doğrulanmış yedeği saklar. Önceki sürümlerde oluşturulmuş etiketsiz yedekler, kurtarma klasörleri, eksik veya değiştirilmiş yedekler ve kayıt yolu içeren klasörler korunur. Dosya özetleri tekrar okunduğundan büyük yedeklerde denetim zaman alabilir.
