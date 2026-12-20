# KickYT

**1.2.1** [Uzun video ve kurtarma rehberi](UZUN-VIDEO.md) · Windows paketi FFmpeg ve FFprobe içerir. [Aktarım hızını ayarlama ve duraklatma](AKTARIM.md) · [Kuyruk ve onarım](GOREVLER.md) · [Sohbet ve donanım hızlandırma](SOHBET.md) · [Güncelleme ve kurtarma](UPDATE.md)

**[Windows x64 kurulum dosyası](https://github.com/whiteexcellent/kickyt/releases/latest/download/KickYT-Setup-x64.exe)** · [Taşınabilir ZIP](https://github.com/whiteexcellent/kickyt/releases/latest/download/KickYT-windows-x64.zip) · [Sürümler](https://github.com/whiteexcellent/kickyt/releases)

Kick yayınlarını YouTube kanalınıza aktarmak için yerel bir Windows paneli. Bitmiş yayınları arşivden seçebilir, yeni yayınları otomatik izleyebilir veya canlı yayını bilgisayarınıza kaydedebilirsiniz.

**İlk denemeyi gizli görünürlükle yapın.** Yalnızca yayımlama hakkına sahip olduğunuz içerikleri aktarın. KickYT, Kick veya YouTube ile bağlantılı resmî bir uygulama değildir.

**[Adım adım kurulum ve Google OAuth rehberi](KURULUM.md)** · Windows kurulumu, test kullanıcıları, masaüstü JSON dosyası, 7 günlük oturum, ilk gizli test ve hata çözümleri.

## Windows, doğrulama ve sohbet

- [Windows paketi ve GitHub Actions](WINDOWS.md) ile derleme ve EXE kontrollerini izleyin. [Uygulama güncellemeleri](UPDATE.md) EXE paketinde varsayılan olarak açıktır ve panelden kapatılabilir. Yayımlanmış kararlı sürümler kullanılır.
- [Gizli YouTube denemesi](YOUTUBE-TEST.md) ile dört saniyelik videonun doğru kanalda işlendiğini kontrol edin. Test kendiliğinden başlamaz.
- [Sohbet katmanı](SOHBET.md) saklanan MP4 ve yerel zaman damgalı JSON ile çalışır. Ayrı bir çıktı üretir.
- [Sekiz saatlik kesinti testi](DAYANIKLILIK.md) ve [kaynak ölçümleri](PERFORMANCE.md) sentetik verilerle yapılmıştır.

## Yeni sürüme geçiş

Eski aktarıcıyı kapatın ve kayıt klasörünü yedekleyin. Yeni sürümde **YouTube ile giriş yap** düğmesini bir kez daha kullanın. İşleme sonucunu görmek için ek okuma izni gerekir. [Windows paketi ve sistem tepsisi](WINDOWS.md) · [Kuyruk ve otomasyon](OTOMASYON.md)

[Kapak kurtarma](KAPAK.md) · [Denetim sonuçları](DENETIM.md)

## Hızlı kurulum

1. [Kaynak kodu indirin](https://github.com/whiteexcellent/kickyt/archive/refs/heads/main.zip) ve ZIP dosyasını ayrı bir klasöre çıkarın.
2. Python 3.12, FFmpeg (FFprobe dahil) ve Chrome veya Chromium kurun. Terminalde `python --version`, `ffmpeg -version` ve `ffprobe -version` komutlarını kontrol edin.
3. `baslat.bat` dosyasına çift tıklayın. İlk açılışta Python paketleri proje içindeki `.venv` klasörüne kurulur. Terminali açık tutun.
4. Tarayıcıda açılan panelde Kick kanalını, başlık şablonunu ve sıradaki bölüm numarasını kaydedin. Varsayılan adres `http://127.0.0.1:8766`. Port doluysa terminalde gösterilen adresi kullanın.

## YouTube bağlantısı

- [Google Cloud Console](https://console.cloud.google.com/) üzerinden kendi projenizi oluşturun ve YouTube Data API v3 hizmetini etkinleştirin.
- Google Auth Platform’da izin ekranını yapılandırın. Test modunu kullanıyorsanız giriş yapacağınız hesabı test kullanıcılarına ekleyin.
- **Masaüstü uygulaması** türünde bir OAuth istemcisi oluşturup JSON dosyasını indirin. Panelde **YouTube bağlantısı** bölümünden bu dosyayı seçin.
- **YouTube ile giriş yap** düğmesine basın ve doğru kanalı seçin. İlk yüklemenin ardından sonucu [YouTube Studio](https://studio.youtube.com/) üzerinden kontrol edin.

Kimlik bilgileri yerel klasörde saklanır. `client_secret.json`, `token.json`, günlükler ve kişisel ayarlar Git dışında tutulur. Çalışma klasörünüzü doğrudan ZIP yapıp paylaşmayın.

## Yayın aktarma

| İşlem | Nasıl çalışır? |
| --- | --- |
| Son yayını yükle | Bekleme süresini tamamlayan en yeni kaydı bir kez işler. |
| Başlat | VOD modunda ilk taramadaki eski yayınları atlar. Sonraki yayınları otomatik işler. |
| Yayın kayıtları | Eski yayınları seçip YouTube sırasına ekler. Seçili kayıtlar eskiden yeniye işlenir. |
| Canlı kayıt | Bilgisayar açıkken yayını kaydeder. Kısa kesintilerde aynı kayda devam etmeyi dener. |
| İndirilenler | Yerel dosyaları listeler ve Windows Gezgini’nde gösterir. |

Panel, indirme yüzdesini kaydedilen video süresinden hesaplar. Dosya boyutları tahminidir. MP4 hazırlama ve YouTube yükleme ayrı aşamalardır. Yükleme bitmeden bilgisayarı kapatmayın. Kesilen yükleme, yeniden başlatıldığında kaldığı yerden devam eder. Oturumun sonucu belirsizse görev incelemeye alınır. Önce YouTube Studio’da aynı videonun varlığını kontrol edin.

## Ayarlar ve depolama

Panel ilk kayıtta `config.json` oluşturur. Elle yapılandırmak için [örnek ayarları](config.example.json) aynı adla kopyalayıp `channel` alanını doldurun. Çalışan işin ayarlarını değiştirmek için aktarımın bitmesini bekleyin, ardından izlemeyi yeniden başlatın.

- Başlık ve açıklamada `{bolum}`, `{date}`, `{title}` ve `{channel}` kullanılabilir. Bölüm sayacı `bolum.txt` dosyasındadır.
- Sabit kapak için 1280 × 720 JPEG önerilir. Panel en fazla 2 MB kabul eder.
- Varsayılan kalite `best`, görünürlük `private`, bekleme süresi 10 dakika ve bölüm süresi 11 saattir.
- Dönüştürme sırasında ham kayıt ve MP4 aynı anda diskte bulunur. Tahmini boyutun en az iki katı kadar boş alan ayırın.
- **Varsayılan olarak YouTube işlemeyi başarıyla tamamlayınca ve varsa yedek doğrulanınca yerel MP4 silinir.** Kopya saklamak için başlamadan önce ilgili kutuyu işaretleyin veya bir yedek klasörü seçin.
- Kick arşiv listesi resmî olmayan servislere bağlıdır. Yalnızca servisin döndürdüğü herkese açık, bitmiş kayıtlar listelenir.

## Komut satırı

Windows Komut İstemi’nde proje klasöründen çalıştırın.

```bat
python -m venv .venv
.venv\Scripts\activate.bat
python -m pip install -r requirements.txt
python ui.py
```

Panel kapalıyken `python kickyt.py auth` ile giriş yapabilir, `python kickyt.py son` ile son yayını aktarabilir veya `python kickyt.py` ile izlemeyi başlatabilirsiniz. Aynı kayıt klasöründe iki aktarıcıyı birlikte çalıştırmayın.

## Test

`python -m unittest discover -v` komutu geçici klasörlerde çalışır. Gerçek YouTube hesabı veya yayın gerektirmez.
