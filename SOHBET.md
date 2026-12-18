# Kick sohbetini MP4 üzerine ekleme

Panelde **Kick sohbetini videoya ekle** bölümünü açın. Kaynak, daha önce **Yüklenen videoları bilgisayarda sakla** seçeneğiyle tamamlanmış bir MP4 olmalıdır. İlgili kanaldan izinli bir sohbet dışa aktarımı kullanın. Çıktıda kullanıcı adları ve mesajlar görünür.

1. Yerel kaydı ve UTF-8 JSON sohbet dosyasını seçin. Panelin istek sınırı 4 MB. Daha büyük dosyalarda aynı klasöre örneğin `video_00.mp4` için `video_00.chat.json` koyup eş adlı dosya seçeneğini işaretleyin. Üst sınır 32 MiB ve 100.000 mesajdır.
2. Saniye veya milisaniye içeren mesajlarda zaman sıfırı yayın başlangıcı kabul edilir. Tarih içeren mesajlarda başlangıcı dosyada `started_at` olarak ya da panelde girin. Her iki tarihte de saat dilimi olmalıdır. Paneldeki değer önceliklidir.
3. Mesajları erken göstermek için negatif, geç göstermek için pozitif saniye girin. Örneğin ikinci MP4 yayının 39.603. saniyesinde başlıyorsa ve JSON tüm yayını kapsıyorsa kaydırma alanına `-39603` girin. Aynı kayıtta kesilmiş aralıklar varsa kesişen kısımları ayrı dışa aktarın.
4. Sol alt veya sağ alt köşeyi seçin. **Sohbetli MP4 oluştur** düğmesine basın. İşlem sırasında uygulamayı açık tutun. İptal düğmesi kodlayıcıyı durdurur ve geçici çıktıyı temizler.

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

- Sohbet dosyası yerel olarak okunur. [Kick’in sohbet belgelerinde](https://docs.kick.com/apis/chat) geçmiş VOD mesajları için doğrulanmış bir dışa aktarma yöntemi bulunamadığından otomatik sohbet indirme eklenmedi.
- Aynı kimlikli mesajlar tekilleştirilir. Silinmiş olarak işaretlenen satırlar ve video zaman aralığının dışı atlanır. Beş satır aynı anda gösterilir. Her satır en fazla yedi saniye kalır. Yoğun anlarda sonraki mesaj öncekinin yerini alır. Uzun satırlar kısalır. Kick emote etiketleri metin olarak görünür. Yazı tipi desteği bilgisayara bağlıdır.
- FFmpeg kurulumu libass ve libx264 içermelidir. Video H.264 olarak yeniden kodlanır. İlk ses akışı varsa doğrudan kopyalanır. Kaynak dosya korunur. Aynı anda yalnızca bir klip veya sohbet çıktısı hazırlanabilir. Kanalın kayıt kotası ve boş alanı işlem sırasında da denetlenir.
- Yeni dosya aynı kayıt klasöründe `sohbet_video_00_*.mp4` adıyla yer alır. YouTube sırasına girmez. Yeniden kodlama uzun sürebilir ve kaynak boyutundan daha fazla boş alan gerektirebilir.
