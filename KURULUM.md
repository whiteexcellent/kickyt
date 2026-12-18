# KickYT kurulum rehberi

Bu rehber Windows’ta ilk kurulumdan ilk gizli YouTube yüklemesine kadar olan adımları anlatır. Daha önce aynı bilgisayarda kendi hesabınızla başarıyla yükleme yaptıysanız mevcut Google projenizi kullanabilirsiniz. Her video için yeniden istemci oluşturmanız gerekmez.

**GitHub’dan indiren herkes kendi Google Cloud projesini ve kendi OAuth istemcisini kullanmalı.** Kimlik dosyalarını bir başkasından istemeyin. Google şifrenizi yalnızca Google’ın giriş ekranında girin.

## 1. Bilgisayarı hazırlayın

1. [KickYT ZIP dosyasını indirin](https://github.com/whiteexcellent/kickyt/archive/refs/heads/main.zip). Tüm dosyaları örneğin `C:\KickYT` gibi yazabildiğiniz bir klasöre çıkarın. Arşivin içinden çalıştırmayın.
2. [Python 3.12](https://www.python.org/downloads/windows/), [FFmpeg ve FFprobe](https://ffmpeg.org/download.html) ile bir tarayıcı kurun. Canlı kayıt için Chrome veya Chromium önerilir. Windows Paket Yöneticisi kullanıyorsanız aşağıdaki komutları çalıştırabilirsiniz. Mevcut programları yeniden kurmanız gerekmez.

```powershell
winget install --id Python.Python.3.12 -e
winget install --id Gyan.FFmpeg -e
winget install --id Google.Chrome -e
```

3. Yeni bir terminal açın. Aşağıdaki üç komutun da sürüm bilgisi vermesi gerekir.

```powershell
python --version
ffmpeg -version
ffprobe -version
```

4. `baslat.bat` dosyasına çift tıklayın. İlk çalıştırmada Python sanal ortamı oluşturulur ve gerekli paketler internetten yüklenir. Python paketlerini ayrıca kurmanız gerekmez.
5. Tarayıcıda panel açılır. Açılmazsa terminaldeki adresi kullanın. Genellikle `http://127.0.0.1:8766` olur. Terminali açık bırakın. Paneli internete açmayın.
6. **Kick kanal adı** alanına kanal adını veya kanalın ana sayfa bağlantısını yazın. İlk denemede **Gizli** ve **Yayın bitince VOD indir** seçeneklerini kullanıp **Kaydet** düğmesine basın. Arşivi görüntülemek için Google girişini beklemeniz gerekmez.

## 2. Hedef YouTube kanalını kontrol edin

[YouTube Studio](https://studio.youtube.com/) sayfasında yükleme yapılacak kanalın adını kontrol edin. Aynı Google hesabı birden fazla kanalı yönetiyorsa OAuth girişinde de aynı kanalı seçmeniz gerekir.

**Ayarlar → Kanal → Özellik uygunluğu** bölümünde 15 dakikadan uzun videolar ve özel küçük resimler için erişimi kontrol edin. Gerekiyorsa [telefon doğrulamasını](https://www.youtube.com/verify) tamamlayın. Kısa bir test videosunun yüklenmesi, uzun video izninin açık olduğunu tek başına göstermez.

YouTube tek dosyada 12 saat veya 256 GB sınırlarından önce hangisine ulaşılırsa onu uygular. KickYT varsayılan olarak yaklaşık 11 saatlik parçalar hazırlar. Boyut sınırını ayrıca kontrol edin. [Uzun video koşulları](https://support.google.com/youtube/answer/71673?hl=tr) · [Kanal özellikleri](https://support.google.com/youtube/answer/9890437?hl=tr)

## 3. Google Cloud projesini oluşturun

OAuth, KickYT’nin şifrenizi almadan seçtiğiniz kanala video yükleme izni istemesini sağlar. Bir API anahtarı bu yükleme iznini vermez.

1. [Google Cloud Console](https://console.cloud.google.com/) sayfasına girin. Kişisel kullanımda kanalı yöneten Google hesabıyla başlamak işleri kolaylaştırır.
2. Üstteki proje seçiciyi açın. **New project / Yeni proje** seçeneğini kullanın. Örneğin `KickYT Local` adını verip **Create / Oluştur** düğmesine basın.
3. Oluşturma bitince üstte doğru projenin seçildiğini doğrulayın. Sonraki tüm adımlarda aynı projede kalın.
4. [YouTube Data API v3](https://console.cloud.google.com/apis/library/youtube.googleapis.com) sayfasını açın. **Enable / Etkinleştir** düğmesine basın. **Manage / Yönet** görünüyorsa hizmet zaten etkindir.
5. **APIs & Services → Enabled APIs & services** listesinde YouTube Data API v3 satırını doğrulayın. [Google’ın API başlangıç rehberi](https://developers.google.com/youtube/data/getting-started)

## 4. Google Auth Platform izin ekranını ayarlayın

Google Cloud menüsünde **Google Auth Platform** bölümünü açın. Bazı ekranlarda **APIs & Services → OAuth consent screen** aynı bölüme götürür.

### Uygulama bilgileri

[Branding](https://console.cloud.google.com/auth/branding) sayfasında ilk kurulum için **Get started** düğmesine basın. Zaten yapılandırılmışsa mevcut bilgileri kontrol edin.

| Alan | Kişisel kurulum için değer |
| --- | --- |
| App name | KickYT Local |
| User support email | Erişebildiğiniz destek e-posta adresi |
| Audience | Kişisel Gmail hesabı için External |
| Contact information | Google’dan bildirim alacağınız e-posta adresi |

İstenen koşulları okuyun ve kabul ediyorsanız kurulumu tamamlayın. **Internal** yalnızca uygun bir Google Workspace kuruluşundaki kullanıcılarla sınırlıdır.

### Test kullanıcısı

1. [Audience](https://console.cloud.google.com/auth/audience) sayfasını açın.
2. Uygulama **Testing** durumundaysa **Test users → Add users** seçeneğine tıklayın.
3. YouTube girişinde kullanacağınız Google hesabının e-posta adresini ekleyin. Kick kullanıcı adını veya YouTube kanal etiketini yazmayın.
4. **Save** düğmesine basın. Listede doğru e-postanın yer aldığını kontrol edin.

### İzin kapsamı

[Data Access](https://console.cloud.google.com/auth/scopes) sayfasında **Add or remove scopes** düğmesini açın. aşağıdaki iki kapsamı seçin ve kaydedin.

```text
https://www.googleapis.com/auth/youtube.upload
https://www.googleapis.com/auth/youtube.readonly
```

İlk kapsam video ve kapağı yükler. İkinci kapsam YouTube işleme sonucunu okumak için gerekir. Eski sürümden geçiyorsanız tekrar giriş yapın. Listede görünmüyorsa önce aynı projede YouTube Data API v3 hizmetinin etkin olduğuna bakın. [İzin ekranı rehberi](https://developers.google.com/workspace/guides/configure-oauth-consent) · [Kapak yükleme izinleri](https://developers.google.com/youtube/data/reference/rest/v3/thumbnails/set)

## 5. Masaüstü istemcisini oluşturup JSON dosyasını indirin

1. [Clients](https://console.cloud.google.com/auth/clients) sayfasında **Create client** seçeneğine tıklayın. Alternatif menü **Credentials → Create credentials → OAuth client ID**.
2. **Application type** alanında **Desktop app / Masaüstü uygulaması** seçin. Web uygulaması, servis hesabı veya API anahtarı seçmeyin.
3. İstemciye örneğin `KickYT Windows` adını verin ve **Create** düğmesine tıklayın.
4. **Download JSON** ile dosyayı hemen güvenli bir yere kaydedin. İndirdiğiniz dosyayı sohbetlere, GitHub’a veya hata bildirimlerine eklemeyin.
5. Masaüstü istemcisi yerel geri dönüş bağlantısını otomatik oluşturur. Panelin 8766 adresini Google’a yönlendirme adresi olarak eklemeniz gerekmez. [Google’ın masaüstü istemcisi rehberi](https://developers.google.com/workspace/guides/create-credentials#desktop-app)

## 6. KickYT ile giriş yapın

1. Panelde **YouTube bağlantısı → client_secret.json** dosya seçicisini açın. Google’dan indirdiğiniz JSON dosyasını seçin. İndirilen dosyanın adını değiştirmeniz gerekmez.
2. Panel dosyayı proje klasörüne `client_secret.json` adıyla kaydeder. **Dosya hazır** mesajını bekleyin.
3. **YouTube ile giriş yap** düğmesine basın. Tarayıcıda doğru Google hesabını ve sorulursa hedef YouTube kanalını seçin.
4. Uygulama adını, izinleri ve hesabı kontrol edin. Tanımadığınız bir uygulama veya beklemediğiniz bir izin görürseniz devam etmeyin. Yalnızca kendi oluşturduğunuz istemciye izin verin.
5. Google’ın yerel geri dönüş sayfası açılınca panele dönün. **Bağlı ✓** görünmelidir. Bu gösterge `token.json` dosyasının oluştuğunu belirtir. Gerçek yükleme iznini ilk testle doğrulayın.

| Yerel dosya | Görevi |
| --- | --- |
| `client_secret.json` | Google Cloud’da oluşturduğunuz masaüstü istemcisini tanıtır. |
| `token.json` | İzin veren hesabın oturum ve yenileme bilgilerini saklar. Başkalarıyla paylaşmayın. |
| `config.json` | Kanal, görünürlük, başlık ve yerel kayıt ayarlarını tutar. |
| `bolum.txt` | Bir sonraki videoya atanacak bölüm numarasını tutar. |
| `kayitlar/` | İndirmeleri, işlem durumlarını ve tamamlanan video kimliklerini tutar. |

Hesap değiştirirken önce aktif işlemin bitmesini bekleyin. İzlemeyi durdurun, **YouTube ile giriş yap** ile yeni hesabı seçin ve gizli bir test yapın. Eski erişimi gerekirse [Google hesap bağlantılarından](https://myaccount.google.com/connections) kaldırın.

## 7. İlk gizli test

1. **Gizli** görünürlüğünü, bölüm numarasını ve başlık önizlemesini kontrol edin. İlk testte **Yüklenen videoları bilgisayarda sakla** kutusunu işaretleyip kaydedin. Varsayılan ayarda YouTube işleme onayından sonra yerel MP4 silinir.
2. İsterseniz **Sabit kapak** bölümünden 1280 × 720 JPEG seçin. Paneldeki üst sınır 2 MB. Kapak hatası videonun tekrar yüklenmesini gerektirmez.
3. **Yayın kayıtları** listesinden kısa bir bitmiş yayın seçin. **Sıraya ekle ve izlemeyi başlat** düğmesi otomatik izlemeyi de açar. Tek işlem istiyorsanız **Son yayını yükle** en son uygun yayını bir kez işler. Bu düğme seçtiğiniz eski kaydı yüklemez.
4. Tahmini boyutun en az iki katı kadar boş disk alanı bırakın. İndirme yüzdesi video süresini gösterir. Ardından MP4 hazırlanır ve YouTube aktarımı başlar. Bu sırada bilgisayarı uykuya almayın, terminali kapatmayın ve işlemi durdurmayın.
5. **Yüklemeler** bölümünde **Yüklendi** durumunun yanındaki **izle** bağlantısını açın. Studio’da doğru kanalı, görünürlüğü, başlığı, süreyi, kapağı ve işlem sonucunu kontrol edin. Video işlendikten sonra başını ve sonunu oynatın. Test videosu da bir bölüm numarası kullanır.
6. Sonraki videoları herkese açık göndermek istiyorsanız aktif işlemler bitince izlemeyi durdurun, görünürlüğü değiştirip kaydedin ve yeniden başlatın. Önceden yüklenen videolar için Studio’daki görünürlük ayarını ayrıca değiştirin.

## 8. Sürekli kullanım ve yedi günlük oturum

**External + Testing** durumunda bu uygulamanın kullandığı yenileme anahtarı 7 gün sonra sona erer. Otomatik yükleme için yeniden giriş gerekebilir. [Google’ın yenileme anahtarı koşulları](https://developers.google.com/identity/protocols/oauth2#expiration)

Düzenli kullanımda **Google Auth Platform → Audience → Publishing status** bölümünde **Publish app** seçeneğini inceleyin. Google’ın istediği doğrulamaları tamamlayın. Üretim durumuna geçerseniz panelde yeniden giriş yaparak yeni yetki alın. Erişim daha sonra da iptal edilebilir.

OAuth uygulamasının yayın durumu Google hesabıyla kimlerin bağlanabileceğini etkiler. Video görünürlüğünü KickYT’deki **Gizli / Liste dışı / Herkese açık** ayarı belirler. Google, 2 Kasım 2026 tarihinde doğrulanmamış API projeleri için eski zorunlu gizlilik kuralını kaldırdığını duyurdu. [YouTube API değişiklik geçmişi](https://developers.google.com/youtube/data/revision_history)

## Sorun giderme

| Belirti | Ne yapmalı? |
| --- | --- |
| `python` veya `ffprobe` bulunamadı | Programı ve PATH ayarını kontrol edin. Terminali kapatıp yeniden açın. |
| JSON reddedildi | İstemci türünün Desktop app olduğunu kontrol edin. Google’dan indirilen dosyayı seçin. |
| `403 access_denied` | Test kullanıcıları listesini, seçtiğiniz hesabı ve varsa kuruluşunuzun izin politikasını kontrol edin. |
| `invalid_grant` | Sistem saatini ve uygulamanın test durumunu kontrol edip tekrar giriş yapın. |
| `redirect_uri_mismatch` | Desktop app istemcisi kullandığınızı doğrulayın. Web istemcisine rastgele port eklemeyin. |
| `accessNotConfigured` | JSON dosyasının ait olduğu Google Cloud projesinde YouTube Data API v3 hizmetini etkinleştirin. |
| `quotaExceeded` / `uploadLimitExceeded` | Cloud Console’daki API kotasını ve Studio’daki kanal yükleme sınırını kontrol edin. Art arda yeni oturum başlatmayın. |
| Arşiv boş | Kanal adını, herkese açık bitmiş yayınları ve bekleme süresini kontrol edin. Kick’in resmi olmayan servisi değişmiş olabilir. |
| Studio’da aynı başlık birkaç kez beklemede | Yükleme kesilip yeni oturum açılmış olabilir. Önce uygulamadaki tamamlanmış video bağlantısını ve Studio’daki kimliği karşılaştırın. |
| Kapak eklenmedi | Kanalın özel küçük resim iznini, dosya boyutunu ve işlem günlüğünü kontrol edin. Gerekirse Studio’dan kapak ekleyin. |

Hata bildirirken yalnızca gerekli hata metnini paylaşın. Oturum dosyalarını, yetkilendirme bağlantılarını, kişisel klasör yollarını ve imzalı medya adreslerini gizleyin.
