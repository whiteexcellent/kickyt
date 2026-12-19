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
python endurance.py --require-1080p60 --source "D:\Arsiv\yayin.mp4" --temp-dir "D:\Test"
```

`--require-1080p60` kullanıldığında kaynak olarak seçilen MP4 ve tüm çıktılar 1920 × 1080 piksel, ortalama 59,9–60,1 FPS, H.264 görüntü ve AAC ses koşullarını sağlamalıdır. Ses ve görüntünün başlangıç ve bitiş zamanları arasındaki fark ayrı ayrı en fazla 250 ms olabilir. Çıktılardaki toplam görüntü karesi sayısı girdiyle eşleşmelidir. Bu ölçüm, yayın ortasındaki dudak senkronunu veya her karenin zamanlamasını garanti etmez.

JSON çıktısındaki `input_streams` ve `output_streams` alanları her dosyanın sürelerini, kare sayısını, ortalama kare hızını ve zaman farklarını gösterir. Kaynağın gerçekten Kick yayını olduğunu uygulama kendi başına kanıtlayamaz. `--require-1080p60` olmadan başka çözünürlüklerdeki uzun kayıtlar için de test yapılabilir. Kısa sentetik çalışma bu kabulün yerine geçmez.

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
| Testin çalışma süresi | 26,47 saniye |

Bu çalışmadaki ham kaydın ve sıralı kaynak parçalarının ortak SHA-256 özeti `f738d45f5d8bef01dc152aae8619be75869991fa7c956879559734672453c356`. Yeni üretimlerde paket sırası değişebilir. Her çalışma, kendi kaynağını kendi çıktısıyla karşılaştırır. Sentetik örnek küçük olduğu için tam çözünürlüklü 60 FPS kayıtların yükünü temsil etmez.

## Kısa 1080p60 kontrolü

`python -m unittest test_endurance -v` içinde altı saniyelik 1920 × 1080 H.264 görüntü ve AAC sesle ayrı bir FFmpeg testi bulunur. İki HLS parçasından sonra birleştirilen çıktıda 360 karenin tamamı korundu. Aynı örneğin uzun kayıt kontrolü süre yetersiz olduğu için reddedildi. Bu test sentetik sekiz saatlik denemeden bağımsızdır.
