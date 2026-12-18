# Windows masaüstü

## EXE paketi oluşturma

1. Windows'ta Python 3.12 ve Python Launcher kurulu olmalı. FFmpeg ve FFprobe komutları PATH üzerinden erişilebilir olmalı. Google girişi için tarayıcı gerekir.
2. Kaynak klasöründe `build-windows.bat` çalıştırın. İlk derleme paketleri internetten indirir. Betik ayrı bir sanal ortamda çalışır. Mevcut `dist\KickYT` klasörünün üzerine yazmaz.
3. Başarıyla tamamlanınca **dist\KickYT klasörünün tamamını** kullanıcı hesabınızın yazabildiği kalıcı bir konuma taşıyın. İçindeki `KickYT.exe` ve `_internal` birlikte çalışır. Hedef bilgisayarda Python gerekmez. FFmpeg ve FFprobe ayrıca kurulmalıdır.
4. `KickYT.exe` dosyasını açın. Panel sadece yerel bilgisayardan erişilebilir. Veriler ve Google yetkilendirme dosyaları EXE'nin yanına kaydedilir. Kullanılmış bir kurulum klasörünü paylaşmayın.

Derleme betiği panel kaynaklarını ve paket içindeki Streamlink sürüm komutunu denetler. Windows üzerinde ilk kullanımda görev çubuğundan paneli yeniden açmayı, izlemeyi durdurmayı ve uygulamadan çıkmayı da kontrol edin.

## Arka planda çalışma

Tarayıcı sekmesini kapatmak izlemeyi durdurmaz. Sistem tepsisindeki yeşil simgeye sağ tıklayarak paneli açabilir, izlemeyi başlatıp durdurabilir veya uygulamadan çıkabilirsiniz. Aktarım sırasında çıkmak devam eden işi keser.

Windows oturumunda otomatik başlangıç varsayılan olarak kapalıdır. Panelde **Masaüstü** bölümünde yalnızca tepsiyi açmayı veya izlemeyi de başlatmayı seçebilirsiniz. İkinci seçenek YouTube'a otomatik aktarım yapabilir. Hesabınızı ve geçerli profildeki görünürlüğü önceden kontrol edin. Ayar yalnızca mevcut kullanıcının `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` altındaki `KickYT` değerine yazılır. Uygulamayı taşımadan veya kaldırmadan önce **Başlatma** seçeneğini seçin.

## Panel

**Depolama ve arşiv** bölümünde boş bırakılacak alanı, kotayı, arşiv sayfa sınırını ve ek VOD bağlantılarını ayarlayın. **Kanal profilleri** bölümünde kanal adını ilgili ayarlarla eşleştirin. Örneğin aşağıdaki profil bir kanal için varsayılan görünürlüğü gizli olarak değiştirir.

```json
{"jantoo":{"privacy":"private","quality":"best","keep_files":true}}
```

Profildeki değerler genel ayarlardan önceliklidir. Kaydettiğiniz değişikliklerin yürürlükteki izlemeye uygulanması için uygun bir zamanda izlemeyi yeniden başlatın. Hız ve kalan süre son ölçümlerden hesaplanan tahminlerdir.
