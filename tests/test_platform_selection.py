from sentinel import platforms
from sentinel.platforms.linux import LinuxPlatform
from sentinel.platforms.macos import MacOSPlatform
from sentinel.platforms.windows import WindowsPlatform


def test_platform_class_for():
    assert platforms.platform_class_for("linux") is LinuxPlatform
    assert platforms.platform_class_for("win32") is WindowsPlatform
    assert platforms.platform_class_for("darwin") is MacOSPlatform
    # Unknown platforms fall back to the POSIX/Linux backend.
    assert platforms.platform_class_for("freebsd13") is LinuxPlatform


def test_get_platform_returns_instance():
    p = platforms.get_platform()
    assert p.name in {"linux", "darwin", "win32"}
    # Interface methods exist.
    for attr in ("lock_screen", "lock_secrets", "start_input_capture",
                 "start_unlock_watch", "capture_webcam"):
        assert callable(getattr(p, attr))
