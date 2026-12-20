# KickYT 1.3.0

246 yerel test, node test_panel.js ve node test_prefs.js geçti. Panel, Chromium üzerinden 390 ve 1280 piksel genişlikte kontrol edildi. Video testlerinde kısa sentetik klipler kullanıldı.

# KickYT 1.2.2

234 yerel test ve node test_panel.js geçti. Dört saniyelik sentetik klipte HLS kesintisi ve yerel YouTube simülasyonunda yükleme devamı doğrulandı. Gerçek klip testi ertelendi.

# KickYT 1.2.0

217 yerel test ve node test_panel.js geçti. Kısa kliplerle çalışıldı. Gerçek Kick klibi ve YouTube yüklemesi bu sürümde doğrulanmadı. Bkz. UZUN-VIDEO.md.

# KickYT 1.1.0 • 20 Aralık 2026

175 yerel test geçti. Test adları TESTLER.txt içinde. Sekiz saatlik sentetik akış ile kısa 1080p60 testi ayrı çalıştırıldı. Gerçek bir uzun yayının veya özel YouTube aktarımının kanıtı bu testlere dahil değildir. Windows derleme ve imza durumu için sürümün Actions kaydına bakın.

# KickYT denetimi • 19 Aralık 2026

Linux üzerinde 130 yerel test geçti. Paket testi sahte EXE kullanır. Gerçek Windows sonucu GitHub Actions çalışmasında kontrol edilmelidir.

- Sekiz saatlik sentetik HLS testinde 240. parçadan sonra süreç sonlandırıldı. Kalan 240 parça okunarak bitirildi. Ayrıntılar DAYANIKLILIK.md dosyasındadır.
- Yerel sohbet katmanı testinde 60 FPS, ses, yazı konumu ve görüntülenme zamanı kontrol edildi. Kaynak MP4 değişmedi.
- Güncelleme testlerinde bozuk paketler reddedildi, eski sürüme dönüş ve kullanıcı verisinin korunması denetlendi. Gerçek kararlı sürüm üzerinden güncelleme açık kaldı.
- YouTube denemesi sahte HTTP yanıtları kullandı. Gerçek hesap ve uzun yayın kabulü bekliyor.

## Önceki denetim • 18 Aralık 2026

**Sonuç** — Yerel testlerden geçen kaynak adayı. Gerçek hesapla gözetimsiz kullanım için kabul verilmedi.

| Alan | İlk incelemede bulunan sorun | Düzeltme ve kanıt |
| --- | --- | --- |
| P0 medya | İstek tamamlanmadan bellek sınırı uygulanmıyordu. İndikten sonra değişen ham parçalar birleştirilebiliyordu. | Yanıt sırasında 8 MiB liste ve 64 MiB segment sınırı, SHA-256 ile yeniden kontrol, çalışma klasörü doğrulaması. test_media.py |
| P0 kuyruk | Yedek sonradan kaybolabilir, temizlik planı yanlış dosya içerebilirdi. | Yedek ve dosya listesi silmeden önce tekrar doğrulanıyor. Çakışan hedef korunuyor. test_durable.py |
| P1 otomasyon | Hatalı arşiv cevabı ve eksik kapak kalıcı olarak atlanabiliyordu. | Arşiv biçimi kontrolü, doğrulanmış resim, sınırlı tekrar ve elle kurtarma. test_automation.py |
| P1 masaüstü | Eski izinlerle bağlantı hazır görünüyor, çalışan işin hesabı değiştirilebiliyordu. | İzin, istemci ve kanal kontrolü, oturum ve aktarıcı kilidi. test_desktop.py |
| P2 | Çelişen kanal modları ve klip üretirken disk kotasının aşılması. | Uyumsuz ayarlar kaydedilmiyor. Kota aşılırsa FFmpeg duruyor, geçici çıktı kaldırılıyor. test_extras.py |
| Entegrasyon | Hesap değişimi ve beklenmedik kapanma sonrası görevin durumu. | Görevde YouTube kimliği kontrolü, ayrı süreci aniden sonlandırma, SQLite kurtarma ve yerel HTTP testi. test_integration.py |

## Yeniden doğrulama

Kaynakların temiz kopyasında Python 3.12 ile `python -m unittest discover -v` çalıştırıldı. 87 test geçti. Derleme kontrolü, birleştirilmiş panel betiğinin Node.js sözdizimi ve Git boşluk kontrolü geçti. Hata senaryolarında beklenen günlükler test çıktısında görülebilir.

Gerçek FFmpeg ve FFprobe kullanıldı. Kısa sentetik 60 FPS medya kullanıldı. Kick, YouTube, OAuth ve Windows kayıt defteri etkileşimleri canlı olarak denenmedi. Panel HTTP üzerinden kontrol edildi. Tarayıcı bildirimleri simülasyonla sınandı. Windows EXE derlenmedi, sistem tepsisi ve oturum başlangıcı Windows üzerinde kabul bekliyor. Saatler süren gerçek yayın, kota yükü ve gerçek bağlantı kesintileri ayrıca denenmelidir. Ayrı ses listeleri, şifreli HLS ve yayın ortasında süreklilik değişiklikleri desteklenmiyor.

İlk denemede yerel kopyayı koruyun. Windows paketini WINDOWS.md ile oluşturun. Kısa, izinli bir kaydı gizli yükleyin. Studio'da kanal, görüntü, ses, süre, kapak ve işleme sonucunu kontrol edin.
