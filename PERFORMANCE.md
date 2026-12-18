# Kaynak kullanımı

## Ölçüm

Karşılaştırma 65742f9 sürümü ile bu sürüm arasında, Linux üzerinde Python 3.12.16 ve FFmpeg 7.1.6 kullanılarak yapıldı. Veriler sentetiktir. Windows, gerçek Kick bağlantısı ve saatler süren yüksek çözünürlüklü video için ayrıca ölçüm gerekir.

| İş | Önce | Sonra |
|---|---:|---:|
| 300 klasörde toplam 3.000 dosyanın kota taraması, CPU süresi | 37,673 ms | 8,502 ms |
| 14.400 parçanın liste özetini hesaplamak için ek Python belleği, tepe değer | 4.063.394 bayt | 147.634 bayt |
| Aynı listenin özet hesabı, CPU süresi | 79,845 ms | 72,295 ms |
| FFmpeg doğrulama sürecinde gözlenen en yüksek iş parçacığı sayısı | 29 | 11 |
| FFmpeg doğrulama sürecinde gözlenen en yüksek yerleşik bellek | 44.441.600 bayt | 43.790.336 bayt |

CPU süreleri bir ısınma turundan sonra eski ve yeni kod sırasıyla değiştirilerek yapılan dokuz ölçümün ortancasıdır. Her dosya 128 bayttı. İki tarama da 384.000 bayt buldu. Liste testinde her parça iki saniye ve adresi benzersizdi. Ek bellek `tracemalloc` ile giriş listesi oluşturulduktan sonra ölçüldü. Yeni özet eski SHA-256 ile aynı çıktı. Ayrı gruplar hâlinde yapılan ilk denemede liste hesabı 106 ms ve 326 ms sürdü. Zamanlama değişkenliği nedeniyle bu hesap için kalıcı bir hız kazancı beklenmemeli.

FFmpeg ölçümü altı saniyelik 640 × 360, 60 FPS H.264 ve AAC örneğinin tamamını sese ve görüntüye çözerek yapıldı. Her sürümde beş çalıştırma sırasında süreç 5 ms arayla örneklendi. Tabloda her koşunun tepe değerlerinin ortancası bulunuyor. FFmpeg bellek ölçümleri örtüştüğü için bu küçük farkı kazanç saymıyoruz. Daha az iş parçacığı bazı makinelerde doğrulamayı uzatabilir.

## Davranış

- Kota kapalıyken yalnızca boş alan ve ayrılan pay kontrol edilir. Kota açıksa dışarıdan yazılan dosyaları görebilmek için her parçadan önce klasörler tekrar taranır. Tarama dizin girdilerinin dosya bilgisini kullanır. Okuma hataları yok sayılmaz.
- HLS parçası yazılmadan önce hem parça hem günlük satırı için alan kontrol edilir. Eşzamanlı yazmalar disk kontrolü ile yazma arasında kotayı aşabilir.
- Liste özeti 256 kayıtlık gruplarla hesaplanır. Önceden kaydedilmiş indirmeler aynı biçimi kullanır. Yeniden başlatırken doğrulama için tek bir 1 MiB tampon kullanılır.
- Görüntü çözücüsü iki, ses çözücüsü ve filtreler birer iş parçacığı kullanacak şekilde ayarlanır. FFmpeg başka iç iş parçacıkları da başlatabilir. Süre, SHA-256, tam görüntü ve ses çözme kontrolleri korunur.

Tekrar kontrol için `python -m unittest test_resources test_automation test_media test_integration -v` çalıştırın. Testler sabit hız eşikleri kullanmaz.
