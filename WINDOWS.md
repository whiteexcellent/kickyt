# Windows masaüstü

## Kurulum dosyası

[KickYT-Setup-x64.exe](https://github.com/whiteexcellent/kickyt/releases/latest/download/KickYT-Setup-x64.exe) dosyasını çalıştırın. Uygulama kullanıcı hesabınıza kurulur. Başlat menüsünden açabilirsiniz. 1.1.0 sürümünden itibaren FFmpeg ve FFprobe paketle birlikte gelir. Uygulamayı yeniden kurmadan önce sistem tepsisinden kapatın. Taşınabilir bir kurulum kullanıyorsanız yeni klasöre otomatik hesap ve kayıt aktarımı yapılmaz.

## Hazır paketi kullanma

GitHub’daki **Actions → KickYT Windows** sayfasında başarılı bir ana dal çalışmasını açın. **Artifacts** bölümünden `KickYT-windows-x64` dosyasını alın. Dış arşivi açınca içeride `KickYT-windows-x64.zip` ve SHA-256 dosyası bulunur. Yayımlanmış kararlı sürüm varsa aynı iki dosyayı **Releases** bölümünden de alabilirsiniz.

PowerShell’de iki dosyanın bulunduğu klasörde aşağıdaki kontrolü çalıştırabilirsiniz.

```powershell
$zip = 'KickYT-windows-x64.zip'
$expected = ((Get-Content "$zip.sha256" -Raw) -split '\s+')[0]
if ((Get-FileHash $zip -Algorithm SHA256).Hash -ne $expected) { throw 'Paket özeti uyuşmuyor.' }
```

1.2.0 ile birlikte sürüm sayfasında `KickYT-provenance.sigstore.json` dosyası da yer alır. Yayımlamadan önce GitHub Actions, Sigstore imzasının bu deponun Windows iş akışından geldiğini ve imzalı sürüm numarası ile iki paket özetinin uyuştuğunu doğrular. GitHub CLI kuruluysa kurulum dosyasını çalıştırmadan önce şu komutla da kaynağını denetleyebilirsiniz.

```powershell
gh attestation verify KickYT-Setup-x64.exe --repo whiteexcellent/kickyt --signer-workflow whiteexcellent/kickyt/.github/workflows/windows.yml
```

İç arşivdeki **KickYT klasörünün tamamını** yazabildiğiniz boş ve kalıcı bir konuma çıkarın. `KickYT.exe` ve `_internal` birlikte çalışır. Bilgisayarınızda Python veya ayrı bir FFmpeg kurulumu gerekmez. Sohbet yazdırmak için libass ve libx264 içeren sürüm paketlenir. Google girişi bir tarayıcı açar.

`KickYT.exe` dosyasını açın. Panel yerel bilgisayardan erişilebilir. Ayarlar, kayıtlar ve yetkilendirme dosyaları uygulama klasörüne kaydedilir. Kullanılmış bir uygulama klasörünü paylaşmayın.

## Kaynaktan derleme

1. Windows x64 ortamına Python 3.12 x64 ve Python Launcher kurun. Python ile doğrudan kaynak koddan çalıştırıyorsanız FFmpeg ve FFprobe PATH içinde olmalıdır. EXE derlemesinde bu araçlar otomatik indirilir.
2. Kaynak klasöründe `build-windows.bat` çalıştırın. Derleme betiği bağımlılıkları ayrı bir sanal ortama kurar. Mevcut `dist\KickYT` klasörü, ZIP veya özet dosyası varsa işlem durur. Önce eski çıktıları güvenli bir yere taşıyın.
3. Başarılı derleme sonunda `dist\KickYT-windows-x64.zip` ve `.sha256` dosyasını bulabilirsiniz. Betik arşivi güncelleme modülüyle geçici klasöre çıkarır. Sürümü, gerçek EXE içinde paneli, HTTP yanıtlarını, YouTube API tanımını, Streamlink sürümünü ve ayarsız aktarımın durduğunu doğrular. Bu kontroller bir Google hesabı veya canlı yayın kullanmaz.
4. Windows üzerinde ilk kullanımda sistem tepsisinden paneli açmayı, izlemeyi durdurmayı ve uygulamadan çıkmayı ayrıca sınayın. Başlangıç kaydı otomatik testlerde taklit edilir.

## GitHub Actions

`main` dalına her gönderim, `v` ile başlayan etiketler ve elle başlatılan çalışmalar Windows üzerinde derlemeyi ve birim testlerini çalıştırır. Yalnızca yayımlanan sürümü denetleyen `Verify published KickYT update` mesajlı işlem derlemeyi atlar. Başarılı paketin saklama süresi 14 gündür. Kararlı sürüm için `version.py` içindeki VERSION değeriyle eşleşen yeni bir `vX.Y.Z` etiketi GitHub’a gönderilmelidir. Etiket denetimi, derleme ve testler geçince ayrı yayınlama işi SHA-256 değerini kontrol eder ve GitHub Release oluşturur. Bu sürüme özel olarak tam mesajı `Release v1.2.0` olan ana dal gönderimi de 1.2.0 yayınını başlatır. Diğer ana dal güncellemeleri otomatik olarak yayımlanmaz. Kurum politikaları GitHub Actions kullanımına ve sürüm oluşturma yetkisine izin vermelidir.

## Paket içindeki medya araçları

[FFmpeg 8.1.1 Essentials](https://github.com/GyanD/codexffmpeg/releases/tag/8.1.1) arşivi derlemede indirilir. SHA-256 değeri [Microsoft WinGet kaydıyla](https://github.com/microsoft/winget-pkgs/blob/master/manifests/g/Gyan/FFmpeg/Essentials/8.1.1/Gyan.FFmpeg.Essentials.installer.yaml) karşılaştırılır. Aynı ZIP önceden indirildiyse `KICKYT_FFMPEG_ZIP` değişkenine dosyanın tam yolunu atayabilirsiniz. Bu durumda da doğrulama yapılır.

`_internal/tools` içindeki FFmpeg ve FFprobe ayrı çalıştırılabilir programlardır. Bu klasörde lisans metni, [FFmpeg kaynak kodu](https://ffmpeg.org/releases/ffmpeg-8.1.1.tar.xz) ve derleme bilgileri için bağlantılar ve dosya özetleri bulunur. Sistem PATH ayarları değiştirilmez. Araçların kayıp olması halinde uygulama klasörünün tamamını yeniden kurun.

## Windows kod imzası

GitHub Actions, `WINDOWS_PFX_BASE64` ve `WINDOWS_PFX_PASSWORD` adlı iki depo sırrı tanımlandığında uygulama, kurtarma yardımcısı ve kurulum dosyasını Windows SDK SignTool ile imzalar. İmzadan sonra zaman damgası ve sertifika doğrulanır. Tek eksik değer veya doğrulama hatası yayını durdurur. İki değer de yoksa imzasız paket oluşturulur ve yayın notunda belirtilir. SHA-256 kontrolü ayrıca yapılır. Sertifikayı, parolasını ve özel anahtarını kaynak koduna veya günlüklere eklemeyin.

## Arka planda çalışma

Tarayıcı sekmesini kapatmak izlemeyi durdurmaz. Sistem tepsisindeki yeşil simgeye sağ tıklayarak paneli açabilir, izlemeyi başlatıp durdurabilir veya uygulamadan çıkabilirsiniz. Aktarım sırasında çıkmak devam eden işi keser.

Windows oturumunda otomatik başlangıç varsayılan olarak kapalıdır. Panelde **Masaüstü** bölümünde yalnızca tepsiyi açmayı veya izlemeyi de başlatmayı seçebilirsiniz. İkinci seçenek YouTube'a otomatik aktarım yapabilir. Hesabınızı ve geçerli profildeki görünürlüğü önceden kontrol edin. Ayar yalnızca mevcut kullanıcının `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` altındaki `KickYT` değerine yazılır. Uygulamayı taşımadan veya kaldırmadan önce **Başlatma** seçeneğini seçin.

## Panel

**Depolama ve arşiv** bölümünde boş bırakılacak alanı, kotayı, arşiv sayfa sınırını ve ek VOD bağlantılarını ayarlayın. **Kanal profilleri** bölümünde kanal adını ilgili ayarlarla eşleştirin. Örneğin aşağıdaki profil bir kanal için varsayılan görünürlüğü gizli olarak değiştirir.

```json
{"jantoo":{"privacy":"private","quality":"best","keep_files":true}}
```

Profildeki değerler genel ayarlardan önceliklidir. Kaydettiğiniz değişikliklerin yürürlükteki izlemeye uygulanması için uygun bir zamanda izlemeyi yeniden başlatın. Hız ve kalan süre son ölçümlerden hesaplanan tahminlerdir.

1.3.1 sürümünden itibaren imzalama adımı PFX paketini geçici bellekte açar. Yalnızca geçerlilik süresi içinde olan, kod imzalama kullanım iznine sahip tek bir özel anahtarlı sertifika kabul edilir. Aynı sertifika kullanıcı deposunda zaten varsa işlem durur. İmzalama için temiz bir Windows çalıştırıcısı kullanın. Mevcut anahtarlarınızın üzerine yazmayın.

Kurulum dosyasındaki Windows yayıncı imzasını PowerShell ile kontrol edebilirsiniz.

```powershell
Get-AuthenticodeSignature -LiteralPath .\KickYT-Setup-x64.exe |
    Select-Object Status, SignerCertificate, TimeStamperCertificate
```

`NotSigned` sonucu Windows yayıncı imzasının bulunmadığını gösterir. GitHub kaynak doğrulaması ayrı çalışır. Windows SmartScreen uyarısının kalkacağı garanti edilmez.
