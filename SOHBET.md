# Kick sohbetini MP4 üzerine ekleme

Panelde **Kick sohbetini videoya ekle** bölümünü açın. Kaynak, daha önce **Yüklenen videoları bilgisayarda sakla** seçeneğiyle tamamlanmış bir MP4 olmalıdır. İlgili kanaldan izinli bir sohbet dışa aktarımı kullanın. Çıktıda kullanıcı adları ve mesajlar görünür.

1. Yerel kaydı ve UTF-8 JSON sohbet dosyasını seçin. Panelin istek sınırı 4 MB. Daha büyük dosyalarda aynı klasöre örneğin `video_00.mp4` için `video_00.chat.json` koyup eş adlı dosya seçeneğini işaretleyin. Üst sınır 32 MiB ve 100.000 mesajdır.
2. Saniye veya milisaniye içeren mesajlarda zaman sıfırı yayın başlangıcı kabul edilir. Tarih içeren mesajlarda başlangıcı dosyada `started_at` olarak ya da panelde girin. Her iki tarihte de saat dilimi olmalıdır. Paneldeki değer önceliklidir.
3. Mesajları erken göstermek için negatif, geç göstermek için pozitif saniye girin. Örneğin ikinci MP4 yayının 39.603. saniyesinde başlıyorsa ve JSON tüm yayını kapsıyorsa kaydırma alanına `-39603` girin. Aynı kayıtta kesilmiş aralıklar varsa kesişen kısımları ayrı dışa aktarın.
4. Sol alt veya sağ alt köşeyi seçin. **Sohbetli MP4 oluştur** düğmesine basın. İşlem sırasında uygulamayı açık tutun. İptal düğmesi kodlayıcıyı durdurur ve geçici çıktıyı temizler.

## Otomatik kayıt

1. **Erişilebilen Kick sohbetini bilgisayara kaydet** ve **Yüklenen videoları bilgisayarda sakla** ayarlarını açın. İzlemeyi yeniden başlatın. Sohbet kaydı varsayılan olarak kapalıdır. Yalnızca açıkken oluşturulan ya da seçilen işlerde etkindir.
2. Paneldeki görev satırı tarama durumunu ve toplanan mesaj sayısını gösterir. Kayıtların yerel klasöründeki `chat.sqlite3` dosyası mesajları, kullanıcı adlarını, zamanı ve devam noktasını göreve ve kanala göre saklar. Bu dosyayı paylaşmayın. Video yüklendikten sonra da sohbet kalır. Sohbeti saklamayı bırakmak için izlemeyi durdurup seçeneği kapatın. Tüm geçmiş sohbetleri silmek isterseniz uygulama kapalıyken bu veritabanını kaldırın.
3. Sohbetli MP4 oluştururken **Otomatik toplanan sohbeti kullan** seçeneğini işaretleyin. Yanında eş adlı JSON varsa öncelik ondadır. Aksi halde yerel veritabanından ilgili kısmın mesajları okunur. Saklanan önceki MP4 kısımlarıyla hesaplanan zaman farkı otomatik uygulanır. Kendi kaydırma değerinizi yalnızca ek bir düzeltme gerekiyorsa girin.

İsteğe bağlı okuyucu, Kick’in herkese açık web oynatıcısının resmi olmayan [zaman tabanlı sohbet tekrarını](https://github.com/909808/kickdownloader/blob/claude/kick-downloader-wdr22h/kickdownloader/api.py) kullanır. Oturum açmaz ve erişim reddedildiğinde o iş için durur. Canlı kayıtta yaklaşık başlangıç, VOD'da bitiş saati ve süre kullanılır. Kesinti, gecikme veya yayın tekrarındaki eksik mesajlar nedeniyle kaydırma gerekebilir. İzleme kapalıyken toplama sürmez. Tek seferlik aktarım sonrasında en çok 30 saniye beklenir. Eksik taramayı sürdürmek için izlemeyi başlatın.

Boş zaman aralığında tarama sekiz saniye ilerler. Tekrarlayan sayfalar, erişim engeli, mesaj sınırı veya tekrarlayan hatalar kısmi kayıt bırakabilir. Mesaj sayısı iş başına 100.000 ile sınırlıdır. Taramanın sonuna ulaşılması tüm mesajların sağlandığını kanıtlamaz. Gerçek hizmet uyumu bu sürümde çevrimiçi doğrulanmadı.

## Donanım hızlandırma

**Klip ve sohbetli video kodlayıcısı** ayarı klip çıkarmayı ve sohbetli kopya üretmeyi etkiler. Windows'ta otomatik seçim sırasıyla NVIDIA NVENC, Intel Quick Sync, AMD AMF ve CPU kodlayıcısını dener. Donanım desteği ekran kartına, sürücüye ve FFmpeg derlemesine bağlıdır. Kodlayıcı başarısız olursa sadece geçici çıktı kaldırılır. Kota ve iptal hataları işlemi durdurur. Kaynak aktarımı yeniden kodlanmaz. Donanım kodlayıcıları farklı kalite ve dosya boyutu üretebilir.

## Desteklenen örnekler

Göreli zamanla sıralanmış ya da karışık mesajlar aşağıdaki gibi olabilir.

```json
[
  {"offset_seconds": 0.5, "username": "Ada", "content": "Merhaba!"},
  {"offset_ms": 1540, "username": "Can", "message": "Günaydın"}
]
```

Kick sohbet kaydındaki tarihli mesajlar için şu JSON yapısı da kabul edilir.

```json
{
  "started_at": "2026-12-19T19:00:00+03:00",
  "data": {
    "messages": [
      {"id": "abc", "created_at": "2026-12-19T16:00:04Z", "sender": {"username": "Ada"}, "content": "Oyun başlıyor"}
    ]
  }
}
```

## Sınırlar ve işleme

- Otomatik toplama desteklenmezse yerel JSON dosyası kullanılabilir. Sohbet otomatik olarak YouTube’a yüklenmez.
- Aynı kimlikli mesajlar tekilleştirilir. Silinmiş olarak işaretlenen satırlar ve video zaman aralığının dışı atlanır. Beş satır aynı anda gösterilir. Her satır en fazla yedi saniye kalır. Yoğun anlarda sonraki mesaj öncekinin yerini alır. Uzun satırlar kısalır. Kick emote etiketleri metin olarak görünür. Yazı tipi desteği bilgisayara bağlıdır.
- FFmpeg kurulumu libass ve libx264 içermelidir. Video H.264 olarak yeniden kodlanır. İlk ses akışı varsa doğrudan kopyalanır. Kaynak dosya korunur. Aynı anda yalnızca bir klip veya sohbet çıktısı hazırlanabilir. Kanalın kayıt kotası ve boş alanı işlem sırasında da denetlenir.
- Yeni dosya aynı kayıt klasöründe `sohbet_video_00_*.mp4` adıyla yer alır. YouTube sırasına girmez. Yeniden kodlama uzun sürebilir ve kaynak boyutundan daha fazla boş alan gerektirebilir.
