"""Windows integration. Imports stay lazy for CLI and headless tests."""
from pathlib import Path
import os
import subprocess
import sys
import webbrowser

ASSETS = Path(__file__).resolve().parent
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "KickYT"


def launch_command(worker=False):
    if getattr(sys, "frozen", False):
        return [sys.executable, "--worker"] if worker else [sys.executable]
    executable = Path(sys.executable)
    if not worker and executable.with_name("pythonw.exe").exists():
        executable = executable.with_name("pythonw.exe")
    return [str(executable), str(ASSETS / ("kickyt.py" if worker else "ui.py"))]


def login_command(mode):
    if mode not in ("panel", "monitor"):
        raise ValueError("Başlangıç modu geçersiz.")
    args = launch_command() + ["--background"]
    if mode == "monitor":
        args.append("--monitor")
    return subprocess.list2cmdline(args)


def login_mode():
    if os.name != "nt":
        return "unsupported"
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, VALUE)
    except FileNotFoundError:
        return "off"
    except OSError:
        return "unsupported"
    for mode in ("panel", "monitor"):
        if value == login_command(mode):
            return mode
    return "other"


def set_login(mode):
    current = login_mode()
    if current == "unsupported":
        raise ValueError("Windows başlangıç ayarına erişilemiyor.")
    if current == "other":
        raise ValueError("Başka bir KickYT kurulumu başlangıca kayıtlı. Önce o kaydı kaldırın.")
    if current == mode:
        return
    import winreg
    command = None if mode == "off" else login_command(mode)
    if command and len(command) > 260:
        raise ValueError("Başlangıç komutu çok uzun. Uygulamayı daha kısa bir yola taşıyın.")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if command is None:
            winreg.DeleteValue(key, VALUE)
        else:
            winreg.SetValueEx(key, VALUE, 0, winreg.REG_SZ, command)


def run_tray(url, is_running, toggle, shutdown):
    import pystray
    from PIL import Image, ImageDraw
    image = Image.new("RGB", (64, 64), "#14191b")
    ImageDraw.Draw(image).polygon([(19, 11), (54, 32), (19, 53)], fill="#53fc18")

    def handle(icon, item):
        try:
            toggle()
        except Exception as exc:
            icon.notify(str(exc), "KickYT")

    def exit_app(icon, item):
        if is_running():
            import ctypes
            if ctypes.windll.user32.MessageBoxW(
                    None, "Çıkınca devam eden aktarım duracak. Çıkılsın mı?", "KickYT", 0x124) != 6:
                return
        shutdown.set()
        icon.stop()

    task = pystray.MenuItem
    menu = pystray.Menu(
        task("Paneli aç", lambda: webbrowser.open(url), default=True),
        task(lambda item: "İzlemeyi durdur" if is_running() else "İzlemeyi başlat", handle),
        task("Çıkış", exit_app))
    icon = pystray.Icon("KickYT", image, "KickYT", menu)

    def setup(icon):
        icon.visible = True
        # Reflect actions taken through the web panel in the native menu.
        previous = is_running()
        while not shutdown.wait(2) and icon.visible:
            current = is_running()
            if previous != current:
                icon.update_menu()
                previous = current

    try:
        icon.run(setup=setup)
    finally:
        shutdown.set()


def acquire_panel(base):
    """Keep the native handle alive for the lifetime of the UI process."""
    if os.name != "nt":
        return True
    import ctypes
    import hashlib
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateMutexW
    create.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    create.restype = wintypes.HANDLE
    name = hashlib.sha256(str(base.resolve()).casefold().encode()).hexdigest()
    handle = create(None, False, "Local\\KickYT-" + name)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == 183:
        kernel.CloseHandle(wintypes.HANDLE(handle))
        return False
    return True
