# Uzun yayın dayanıklılığı

**Gerçek 8–12 saatlik yayın kabulü açık.** Çalışma klasöründe uygun kayıt bulunmadı. Aşağıdaki ölçüm, sekiz saatlik sentetik bir zaman çizelgesine aittir. İnternet, Kick, YouTube, kimlik bilgileri ve yükleme kullanılmadı.

## Çevrimdışı test

Python 3.12, FFmpeg ve FFprobe ile kaynak klasöründe çalıştırın. Sentetik test için en az 1 GB boş alan gerekir.

```bat
python endurance.py
```

Araç, 32 × 32 pikselde saniyede bir mavi kare ve sessiz mono AAC ses üretir. Geçici klasördeki HLS parçalarını HTTP yerine yerel dosyalardan okur. KickYT indirme kodu, SQLite kayıtları, işletim sistemi kilidi, parça doğrulaması ve MP4 oluşturma kodu çalışır. İlk aktarım süreci parçaların yarısından sonra olağan kapanış adımlarını atlayarak sonlanır. İkinci süreç kayıtları onarır ve kalan parçaları okur. Araç, tekrar istenen parçaları, kaynakla ham dosyanın SHA-256 eşleşmesini, MP4 sürelerini ve kare sayısını kontrol eder. FFmpeg, MP4 dosyalarının görüntü ve sesini baştan sona çözer.

## Gerçek kaydı yerel olarak sınama

İşleme yetkiniz bulunan 8–12 saatlik, sesli H.264/AAC MP4 dosyasını seçin. Geçici klasör için kaynak boyutunun en az dört katı ve ilave 1 GB boş alan ayırın. Yeni test klasörü otomatik temizlenir. Girdi dosyası değiştirilmez.

```bat
python endurance.py --source "D:\Arsiv\yayin.mp4" --temp-dir "D:\Test"
```

Gerçek kayıtta HLS parçaları yeniden kodlama olmadan oluşturulur. Kaynakta uzun anahtar kare aralıkları varsa parça başına 64 MiB sınırı aşılabilir. Başarılı çalışmada JSON özetini saklayın. Bu test, gerçek sağlayıcı bağlantısını, sekiz saat aralıksız çalışma süresini, ağ kesintilerini, YouTube işlemesini veya hedef bilgisayardaki uzun süreli kaynak tüketimini ölçmez.

## Sentetik ölçüm

Linux, Python 3.12.16 ve FFmpeg 7.1.6 kullanıldı.

| Ölçüm | Sonuç |
|---|---|
| Toplam süre | 28.800,128 saniye |
| HLS parçaları | 480 |
| Kesinti öncesinde tamamlanan | 240 |
| Yeniden başladıktan sonra okunan | 240 |
| Tekrar indirilen | 0 |
| Ham kayıt | 19.822.720 bayt |
| MP4 süreleri | 14.400,128 ve 14.400,000 saniye |
| Toplam görüntü karesi | 28.800 |
| Testin çalışma süresi | 44,23 saniye |

Bu çalışmadaki ham kaydın ve sıralı kaynak parçalarının ortak SHA-256 özeti `64d68d6e1450342ef7c2b8892b64f034ebb0ef9647da2e529e047f47742fdf37`. Yeni üretimlerde paket sırası değişebilir. Her çalışma, kendi kaynağını kendi çıktısıyla karşılaştırır. Sentetik örnek küçük olduğu için tam çözünürlüklü 60 FPS kayıtların yükünü temsil etmez.
