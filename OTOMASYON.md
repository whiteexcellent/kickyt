# KickYT çalışma rehberi

İlk denemeyi kısa, paylaşım izniniz olan bir kayıtla, gizli görünürlükle ve yerel kopyayı saklayarak yapın. Ek Kick kanalları aynı YouTube hesabına gönderilir. Yeni görevler giriş sırasında belirlenen YouTube kanal kimliğine bağlanır. Hesap değişirse eski görevi işlemek için ilk hesapla yeniden giriş yapın.

## İzleme

Her Kick kanalının ilk arşiv taraması geçmişi atlar. Eski bir VOD için arşivden seçim yapın. Elle eklenen VOD kimlikleri de kanal ve erişim kontrolünden geçer. Kick sayfa bilgisi sunmazsa görünmeyen eski kayıtlar otomatik bulunamayabilir. Ek kanallar VOD modunda sırayla işlenir. Canlı kayıt tek kanaldır. Bu moda geçmeden önce ek kanalları kaldırın.

Panelden ek kanalları ve bilgisayarın yerel saatiyle günlük çalışma aralığını seçin. Örnek yapılandırma aşağıdadır. Bu anahtarları mevcut ayarlarla birleştirin.

```json
{
  "channel": "kanal1",
  "channels": ["kanal2"],
  "schedule": "22:00-07:00",
  "min_free_gb": 5,
  "max_storage_gb": 150,
  "channel_settings": {
    "kanal2": {"privacy": "private", "title": "{channel} | {title}", "thumbnail": "ikinci.jpg"}
  }
}
```

Aralık yeni otomatik indirme, yükleme ve canlı kayıt başlangıçlarını sınırlar. Devam eden işi durdurmaz. Elle son yayını yükleme, keşif, doğrulama ve kapak kurtarma işlemleri bu aralığın dışında çalışabilir. Bildirimler için panel açık olmalı ve tarayıcı izni verilmelidir. Klip kesme ve sesi kaldırma, saklanan tamamlanmış MP4 üzerinde çalışır. Ayrı çıktı oluşturur ve otomatik yüklemez.

## Kesinti ve depolama

- Kayıt klasöründeki SQLite veritabanlarını ve görev klasörlerini birlikte saklayın. İşlem sürerken taşımayın. Eski görevler içe aktarılır. Kanalı belirsiz etkin kayıtlar incelemeye alınır. Bir kayıt klasörünü tek aktarıcı kullanır.
- Tamamlanmış, şifresiz MPEG-TS HLS listelerinde parça sınırından devam edilir. İndirme ve birleştirme için ham kayıtla birlikte MP4 alanı gerekir. Yedek ve klipler için ayrıca yer ayırın. Disk kontrolleri önleyicidir. Eşzamanlı yazmalarda kesin kota garantisi yoktur.
- Şifreli, ayrı sesli, bayt aralıklı veya sürekliliği bozulan listeler desteklenmez. Eski günlüksüz kısmi dosyaları saklayın. FFmpeg doğrulaması tüm MP4 dosyasını çözdüğü için uzun videolarda zaman alabilir.
- YouTube her parçayı işleyene kadar kaynaklar korunur. Bekleyen sonuçlar yaklaşık iki dakikada bir kontrol edilir. Tek seferlik yüklemeden sonra sonuç bekliyorsa Başlat ile izlemeye devam edin. Geçerli kapak dosyası yüklenemezse bağımsız tekrar denenir. Eksik ve geçersiz kapaklar için [kapak kurtarma rehberini](KAPAK.md) uygulayın.
- İnceleme gereken görevde Studio üzerinden işlem durumuna ve video kimliğine bakın. Aynı videoyu tekrar sıraya almayın. Belirsiz sonuçların kararı insan kontrolüne bırakılır. Panel otomatik eşleştirme yapmaz.
- Kayıtlar, veritabanları, oturum dosyaları ve günlükler kişisel bilgi içerebilir. Başkalarıyla paylaşmayın.
