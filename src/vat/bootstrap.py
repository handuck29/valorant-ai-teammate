"""Tự thiết lập những thứ May cần để chạy bình thường.

- Tạo sẵn ``config.toml`` + ``persona.md`` ở lần chạy đầu.
- Kiểm tra / tự cài WebView2 Runtime (để mở cửa sổ app, không cần trình duyệt).
- Kiểm tra / tự cài VB-Audio Virtual Cable (để May nói thẳng vào voice chat).
- Tạo lối tắt Desktop + Start Menu cho bản ``.exe``.
- Báo trạng thái từng mục cho dashboard (``GET /api/setup/status``) và chạy
  cài đặt trong nền (``POST /api/setup/install``).

Mọi hàm đều chịu được môi trường không phải Windows / không có thiết bị âm
thanh để test được ngoài Windows; phần tải và chạy installer có thể inject.
"""

from __future__ import annotations

import base64
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path

from vat import paths

WEBVIEW2_CLIENT_ID = "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
WEBVIEW2_URL = "https://go.microsoft.com/fwlink/?LinkId=2124703"
WEBVIEW2_MANUAL_URL = "https://developer.microsoft.com/microsoft-edge/webview2/"
VBCABLE_URL = "https://download.vb-audio.com/Download_CABLE/VBCABLE_Driver_Pack45.zip"
VBCABLE_MANUAL_URL = "https://vb-audio.com/Cable/"
APP_USER_AGENT = "MayValorant/0.7 (+https://github.com/handuck29/valorant-ai-teammate)"
SHORTCUT_NAME = "May Valorant.lnk"

OK = "ok"
MISSING = "missing"
ERROR = "error"
SKIPPED = "skipped"

AUTO_ITEMS = ("files", "webview2", "vbcable")
ALL_ITEMS = ("files", "webview2", "vbcable", "shortcut")

STEP_LABELS = {
    "files": "Cấu hình & persona",
    "webview2": "WebView2 Runtime (cửa sổ ứng dụng)",
    "vbcable": "VB-Audio Virtual Cable (voice chat)",
    "shortcut": "Lối tắt Desktop & Start Menu",
}


@dataclass
class SetupItem:
    id: str
    label: str
    detail: str
    status: str = MISSING
    required: bool = False
    can_install: bool = False
    hint: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def is_windows(platform: str | None = None) -> bool:
    return (platform or sys.platform).startswith("win")


# ---------------------------------------------------------------------------
# Lần chạy đầu: config.toml + persona.md
# ---------------------------------------------------------------------------
def ensure_user_files(
    config_path: Path | str | None = None, *, app_dir: Path | str | None = None
) -> dict:
    """Tạo config.toml và persona.md nếu chưa có (không ghi đè bản người dùng sửa)."""
    from vat.config import AppConfig, default_config_path, save_config
    from vat.pipeline.brain import DEFAULT_PERSONA

    adir = Path(app_dir) if app_dir is not None else paths.app_dir()
    target = Path(config_path) if config_path is not None else default_config_path()
    created_config = False
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        save_config(AppConfig(), target)
        created_config = True
    persona = adir / "persona.md"
    created_persona = False
    if not persona.exists():
        persona.parent.mkdir(parents=True, exist_ok=True)
        persona.write_text(DEFAULT_PERSONA.strip() + "\n", encoding="utf-8")
        created_persona = True
    return {
        "config": str(target),
        "persona": str(persona),
        "config_created": created_config,
        "persona_created": created_persona,
        "first_run": created_config or created_persona,
    }


def files_present(
    config_path: Path | str | None = None, *, app_dir: Path | str | None = None
) -> bool:
    from vat.config import default_config_path

    adir = Path(app_dir) if app_dir is not None else paths.app_dir()
    target = Path(config_path) if config_path is not None else default_config_path()
    return target.exists() and (adir / "persona.md").exists()


# ---------------------------------------------------------------------------
# WebView2 Runtime
# ---------------------------------------------------------------------------
def _registry_value(winreg_mod, root, subkey: str, name: str = "pv") -> str:
    try:
        with winreg_mod.OpenKey(
            root, subkey, 0, getattr(winreg_mod, "KEY_READ", 0x20019)
        ) as key:
            value, _kind = winreg_mod.QueryValueEx(key, name)
            return str(value or "").strip()
    except Exception:  # noqa: BLE001 - key missing / no permission
        return ""


def webview2_version(
    *, platform: str | None = None, winreg_mod=None
) -> str:
    """Phiên bản WebView2 Runtime đã cài ("" nếu chưa có / không phải Windows)."""
    if not is_windows(platform):
        return ""
    if winreg_mod is None:
        try:
            import winreg as winreg_mod  # type: ignore[no-redef]
        except Exception:  # noqa: BLE001
            return ""
    client = WEBVIEW2_CLIENT_ID
    entries = (
        ("HKEY_CURRENT_USER", rf"Software\Microsoft\EdgeUpdate\Clients\{client}"),
        (
            "HKEY_LOCAL_MACHINE",
            rf"SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{client}",
        ),
        ("HKEY_LOCAL_MACHINE", rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{client}"),
    )
    for root_name, subkey in entries:
        root = getattr(winreg_mod, root_name, None)
        if root is None:
            continue
        value = _registry_value(winreg_mod, root, subkey)
        if value and value not in ("0.0.0.0", "unknown"):
            return value
    return ""


# ---------------------------------------------------------------------------
# Tải file / chạy installer (có UAC trên Windows)
# ---------------------------------------------------------------------------
def download_file(url: str, dest: Path | str, *, timeout: float = 90.0) -> Path:
    """Tải URL về đích, theo luồng, có User-Agent và timeout."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": APP_USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp, dest.open("wb") as out:
        status = getattr(resp, "status", 200)
        if status and int(status) >= 400:
            raise OSError(f"HTTP {status} khi tải {url}")
        shutil.copyfileobj(resp, out, length=64 * 1024)
    return dest


def _ps_quote(value: str) -> str:
    return str(value).replace("'", "''")


def elevated_ps_script(exe: Path | str, args: list[str]) -> str:
    """Script PowerShell chạy installer với quyền Admin (UAC) và chờ xong."""
    arg_list = ",".join("'" + _ps_quote(a) + "'" for a in args)
    return (
        "$ErrorActionPreference = 'Stop'\n"
        "try {\n"
        f"  $p = Start-Process -FilePath '{_ps_quote(str(exe))}' "
        f"-ArgumentList @({arg_list}) -Verb RunAs -Wait -PassThru\n"
        "  exit $p.ExitCode\n"
        "} catch {\n"
        "  Write-Error $_\n"
        "  exit 1223\n"
        "}\n"
    )


def run_powershell(script: str, *, timeout: float = 60.0) -> int:
    """Chạy PowerShell ẩn cửa sổ, tránh lỗi quote tiếng Việt bằng -EncodedCommand."""
    from vat.proc import hidden_process_kwargs

    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    proc = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-EncodedCommand",
            encoded,
        ],
        capture_output=True,
        timeout=timeout,
        **hidden_process_kwargs(),
    )
    return int(proc.returncode or 0)


def is_admin(*, platform: str | None = None) -> bool:
    if not is_windows(platform):
        return False
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def run_installer(
    exe: Path | str, args: list[str], *, timeout_s: float = 300.0
) -> int:
    """Chạy installer im lặng; trên Windows thiếu quyền Admin thì qua UAC."""
    from vat.proc import hidden_process_kwargs

    if is_windows() and not is_admin():
        return run_powershell(elevated_ps_script(exe, args), timeout=timeout_s)
    proc = subprocess.run(
        [str(exe), *args],
        capture_output=True,
        timeout=timeout_s,
        **hidden_process_kwargs(),
    )
    return int(proc.returncode or 0)


def _safe_extract(zip_path: Path, dest: Path) -> None:
    dest = dest.resolve()
    with zipfile.ZipFile(zip_path) as zf:
        for member in zf.infolist():
            target = (dest / member.filename).resolve()
            if target != dest and not str(target).startswith(str(dest) + os.sep):
                raise ValueError("File nén có đường dẫn không an toàn")
        zf.extractall(dest)


def _uac_detail(rc: int, what: str, manual_url: str) -> str:
    if rc == 1223:
        return (
            f"Bạn đã huỷ hộp thoại quyền Admin (UAC) khi cài {what}. "
            "Bấm cài lại và chọn Yes, hoặc tải tay tại " + manual_url
        )
    return (
        f"Chưa cài được {what} (mã {rc}). Có thể máy không cho quyền Admin; "
        "tải và cài tay tại " + manual_url
    )


def _retry_check(check, *, sleep=None, attempts: int = 4, delay: float = 1.0) -> bool:
    sleep = sleep or time.sleep
    for index in range(attempts):
        try:
            if check():
                return True
        except Exception:  # noqa: BLE001
            pass
        if index + 1 < attempts:
            sleep(delay)
    return False


# ---------------------------------------------------------------------------
# WebView2: kiểm tra + cài
# ---------------------------------------------------------------------------
def install_webview2(
    *,
    platform: str | None = None,
    version_fn=None,
    download=None,
    run=None,
    sleep=None,
    progress=None,
) -> tuple[bool, str]:
    """Tải Evergreen Bootstrapper và cài WebView2 Runtime im lặng."""
    if not is_windows(platform):
        return False, "WebView2 chỉ cần trên Windows."
    version_fn = version_fn or (lambda: webview2_version())
    download = download or download_file
    run = run or run_installer
    progress = progress or (lambda _text: None)

    current = version_fn()
    if current:
        return True, f"WebView2 Runtime đã có sẵn ({current})."

    tmp = Path(tempfile.mkdtemp(prefix="may-webview2-"))
    try:
        exe = tmp / "MicrosoftEdgeWebview2Setup.exe"
        progress("Đang tải WebView2 Runtime…")
        try:
            download(WEBVIEW2_URL, exe)
        except Exception as exc:  # noqa: BLE001
            return False, f"Không tải được WebView2 Runtime: {exc}"
        progress("Đang cài WebView2 Runtime (có thể hỏi quyền Admin)…")
        try:
            rc = int(run(exe, ["/silent", "/install"], timeout_s=300))
        except Exception as exc:  # noqa: BLE001
            return False, f"Không chạy được bộ cài WebView2: {exc}"
        if _retry_check(lambda: bool(version_fn()), sleep=sleep):
            return True, f"Đã cài WebView2 Runtime ({version_fn()})."
        if rc == 0:
            return False, (
                "Bộ cài WebView2 chạy xong nhưng chưa thấy runtime. "
                "Khởi động lại máy rồi thử lại, hoặc tải tay tại " + WEBVIEW2_MANUAL_URL
            )
        return False, _uac_detail(rc, "WebView2 Runtime", WEBVIEW2_MANUAL_URL)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def webview2_ready_for_window(
    *,
    prompt=None,
    version_fn=None,
    installer=None,
    platform: str | None = None,
) -> tuple[bool, str]:
    """Trước khi mở cửa sổ: có runtime chưa? Chưa thì hỏi rồi tự cài."""
    if not is_windows(platform):
        return True, ""
    version_fn = version_fn or (lambda: webview2_version())
    current = version_fn()
    if current:
        return True, f"WebView2 {current}"
    if prompt is not None and not prompt(
        "May — cài WebView2 Runtime",
        "May cần WebView2 Runtime (miễn phí, của Microsoft) để mở cửa sổ ứng dụng.\n\n"
        "Bấm OK để tự tải và cài (có thể hỏi quyền Admin).\n"
        "Bấm Cancel để mở bằng trình duyệt mặc định thay thế.",
    ):
        return False, "Người dùng bỏ qua cài WebView2 Runtime."
    installer = installer or install_webview2
    return installer()


# ---------------------------------------------------------------------------
# VB-Audio Virtual Cable: kiểm tra + cài
# ---------------------------------------------------------------------------
def check_vbcable(
    *, list_outputs=None, list_inputs=None
) -> tuple[bool, str]:
    """True khi có đủ CABLE Input (phát) và CABLE Output (thu)."""
    if list_outputs is None or list_inputs is None:
        from vat.audio.devices import list_input_devices, list_output_devices

        list_outputs = list_outputs or list_output_devices
        list_inputs = list_inputs or list_input_devices
    from vat.audio.devices import find_cable_input, find_cable_output

    try:
        outs = list(list_outputs() or [])
    except Exception as exc:  # noqa: BLE001
        return False, f"Không đọc được thiết bị phát: {exc}"
    try:
        ins = list(list_inputs() or [])
    except Exception as exc:  # noqa: BLE001
        return False, f"Không đọc được thiết bị thu: {exc}"

    playback = find_cable_input(outs)
    record = find_cable_output(ins)
    if playback and record:
        return True, f"Đã có {playback} + {record}."
    if playback or record:
        missing = "CABLE Output (thu)" if playback else "CABLE Input (phát)"
        return False, f"Thiếu {missing} — cài lại VB-Cable rồi khởi động lại máy."
    return False, "Chưa cài VB-Audio Virtual Cable."


def install_vbcable(
    *,
    platform: str | None = None,
    verify=None,
    download=None,
    run=None,
    sleep=None,
    progress=None,
) -> tuple[bool, str]:
    """Tải VB-Cable chính thức, giải nén và cài im lặng ``-i -h`` (cần Admin)."""
    if not is_windows(platform):
        return False, "VB-Cable chỉ cài tự động được trên Windows."
    verify = verify or (lambda: check_vbcable()[0])
    download = download or download_file
    run = run or run_installer
    progress = progress or (lambda _text: None)

    if verify():
        return True, "VB-Audio Virtual Cable đã có sẵn."

    tmp = Path(tempfile.mkdtemp(prefix="may-vbcable-"))
    try:
        archive = tmp / "VBCABLE_Driver_Pack45.zip"
        progress("Đang tải VB-Audio Virtual Cable…")
        try:
            download(VBCABLE_URL, archive)
        except Exception as exc:  # noqa: BLE001
            return False, f"Không tải được VB-Cable: {exc}"
        extract_dir = tmp / "pack"
        extract_dir.mkdir(parents=True, exist_ok=True)
        try:
            _safe_extract(archive, extract_dir)
        except Exception as exc:  # noqa: BLE001
            return False, f"File VB-Cable tải về bị lỗi: {exc}"
        candidates = list(extract_dir.rglob("VBCABLE_Setup_x64.exe")) + list(
            extract_dir.rglob("VBCABLE_Setup.exe")
        )
        if not candidates:
            return False, "Không thấy bộ cài VB-Cable trong file tải về."
        setup = candidates[0]
        progress("Đang cài VB-Cable (bấm Yes nếu Windows hỏi quyền Admin)…")
        try:
            rc = int(run(setup, ["-i", "-h"], timeout_s=240))
        except Exception as exc:  # noqa: BLE001
            return False, f"Không chạy được bộ cài VB-Cable: {exc}"
        if _retry_check(verify, sleep=sleep):
            return True, "Đã cài VB-Audio Virtual Cable — May có thể nói vào voice chat."
        if rc == 0:
            return False, (
                "Bộ cài VB-Cable chạy xong nhưng chưa thấy thiết bị CABLE. "
                "Khởi động lại máy rồi bấm Kiểm tra lại (một số máy cần reboot)."
            )
        return False, _uac_detail(rc, "VB-Cable", VBCABLE_MANUAL_URL)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# Lối tắt Desktop / Start Menu
# ---------------------------------------------------------------------------
def _windows_known_folder(csidl: int) -> Path | None:
    if not is_windows():
        return None
    try:
        import ctypes

        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf) == 0:
            value = buf.value
            if value:
                return Path(value)
    except Exception:  # noqa: BLE001
        return None
    return None


def shortcut_paths(
    *,
    desktop: Path | str | None = None,
    programs: Path | str | None = None,
    env: dict | None = None,
) -> tuple[Path, Path]:
    env = os.environ if env is None else env
    home = Path(env.get("USERPROFILE") or str(Path.home()))
    if desktop is None:
        desktop = _windows_known_folder(0x10) or (home / "Desktop")
    if programs is None:
        appdata = env.get("APPDATA")
        programs = _windows_known_folder(0x02) or (
            (Path(appdata) if appdata else home / "AppData" / "Roaming")
            / "Microsoft"
            / "Windows"
            / "Start Menu"
            / "Programs"
        )
    return Path(desktop) / SHORTCUT_NAME, Path(programs) / SHORTCUT_NAME


def create_shortcuts(
    *,
    platform: str | None = None,
    frozen: bool | None = None,
    exe: Path | str | None = None,
    app_dir: Path | str | None = None,
    desktop: Path | str | None = None,
    programs: Path | str | None = None,
    run_ps=None,
) -> tuple[bool, str]:
    if not is_windows(platform):
        return False, "Lối tắt chỉ tạo trên Windows."
    frozen = paths.is_frozen() if frozen is None else frozen
    if not frozen:
        return False, "Chỉ tạo lối tắt cho bản .exe (đóng gói)."
    exe_path = Path(exe) if exe is not None else Path(sys.executable)
    adir = Path(app_dir) if app_dir is not None else paths.app_dir()
    links = shortcut_paths(desktop=desktop, programs=programs)
    existing = [link for link in links if link.exists()]
    if len(existing) == len(links):
        return True, "Lối tắt Desktop và Start Menu đã có sẵn."
    run_ps = run_ps or run_powershell

    lines = ["$ErrorActionPreference = 'Stop'", "$ws = New-Object -ComObject WScript.Shell"]
    for link in links:
        if link.exists():
            continue
        lines += [
            f"$s = $ws.CreateShortcut('{_ps_quote(link)}')",
            f"$s.TargetPath = '{_ps_quote(exe_path)}'",
            f"$s.WorkingDirectory = '{_ps_quote(adir)}'",
            f"$s.IconLocation = '{_ps_quote(str(exe_path))},0'",
            "$s.Description = 'May - dong doi AI cho Valorant'",
            "$s.Save()",
            "$s = $null",
        ]
    try:
        rc = int(run_ps("\n".join(lines) + "\n", timeout=30))
    except Exception as exc:  # noqa: BLE001
        return False, f"Không tạo được lối tắt: {exc}"
    made = all(link.exists() for link in links)
    if made:
        return True, "Đã tạo lối tắt Desktop và Start Menu."
    if rc != 0:
        return False, f"Không tạo được lối tắt (mã {rc})."
    return False, "Chưa tạo được đủ lối tắt Desktop/Start Menu."


def shortcuts_present(
    *, platform: str | None = None, frozen: bool | None = None, desktop=None, programs=None
) -> bool:
    if not is_windows(platform):
        return False
    frozen = paths.is_frozen() if frozen is None else frozen
    if not frozen:
        return False
    return all(link.exists() for link in shortcut_paths(desktop=desktop, programs=programs))


# ---------------------------------------------------------------------------
# Checklist trạng thái
# ---------------------------------------------------------------------------
def check_tts_fallback(
    *, ffmpeg_lookup=None, edge_spec=None, frozen: bool | None = None
) -> tuple[bool, str]:
    if frozen is None:
        frozen = paths.is_frozen()
    ffmpeg_detail = ""
    if ffmpeg_lookup is None:
        try:
            from vat.pipeline.tts import ffmpeg_diagnostic

            exe, ffmpeg_detail = ffmpeg_diagnostic()
            ffmpeg_ok = bool(exe)
        except Exception as exc:  # noqa: BLE001
            ffmpeg_ok = False
            ffmpeg_detail = f"{type(exc).__name__}: {exc}"
    else:
        try:
            ffmpeg_ok = bool(ffmpeg_lookup())
        except Exception as exc:  # noqa: BLE001
            ffmpeg_ok = False
            ffmpeg_detail = f"{type(exc).__name__}: {exc}"
    edge_detail = ""
    if edge_spec is None:
        try:
            edge_ok = importlib.util.find_spec("edge_tts") is not None
        except Exception as exc:  # noqa: BLE001
            edge_ok = False
            edge_detail = f"{type(exc).__name__}: {exc}"
    else:
        edge_ok = bool(edge_spec)
    missing = []
    if not ffmpeg_ok:
        missing.append("ffmpeg")
    if not edge_ok:
        missing.append("edge-tts")
    if not missing:
        return True, "ffmpeg + edge-tts sẵn sàng (giọng dự phòng miễn phí)."
    details = "; ".join(d for d in (ffmpeg_detail, edge_detail) if d)
    if frozen:
        text = (
            "Bản .exe thiếu hoặc không nạp được thành phần giọng đọc dự phòng ("
            + ", ".join(missing)
            + ") — tải lại MayValorant.exe"
        )
        if details:
            text += f". Chi tiết: {details}"
        return False, text + "."
    text = (
        "Thiếu "
        + ", ".join(missing)
        + ' — bản mã nguồn cài: pip install -e ".[bundle]".'
    )
    if details:
        text += f" Chi tiết: {details}"
    return False, text


def _setup_items(
    state=None,
    *,
    config_path=None,
    app_dir=None,
    platform: str | None = None,
    version_fn=None,
    list_inputs=None,
    list_outputs=None,
    ffmpeg_lookup=None,
    edge_spec=None,
    shortcut_ok=None,
    frozen: bool | None = None,
) -> list[SetupItem]:
    plat = platform or sys.platform
    windows = is_windows(plat)
    adir = Path(app_dir) if app_dir is not None else paths.app_dir()
    cfg_path = (
        Path(config_path)
        if config_path is not None
        else (
            Path(state.config_path)
            if state is not None and getattr(state, "config_path", None)
            else None
        )
    )
    items: list[SetupItem] = []

    files_ok = files_present(cfg_path, app_dir=adir)
    items.append(
        SetupItem(
            id="files",
            label="Cấu hình & persona",
            detail=(
                "config.toml và persona.md đã sẵn sàng."
                if files_ok
                else "Chưa có config.toml hoặc persona.md — sẽ tự tạo."
            ),
            status=OK if files_ok else MISSING,
            required=True,
            can_install=True,
            hint="Tạo config.toml mặc định và persona.md cạnh app.",
        )
    )

    version_fn = version_fn or (lambda: webview2_version())
    if windows:
        try:
            ver = version_fn()
        except Exception:  # noqa: BLE001
            ver = ""
        items.append(
            SetupItem(
                id="webview2",
                label="WebView2 Runtime (cửa sổ ứng dụng)",
                detail=(
                    f"Đã cài phiên bản {ver}."
                    if ver
                    else "Chưa có — app sẽ tự tải và cài (hoặc mở bằng trình duyệt)."
                ),
                status=OK if ver else MISSING,
                required=True,
                can_install=not bool(ver),
                hint="Microsoft Edge WebView2 Runtime (miễn phí).",
            )
        )
    else:
        items.append(
            SetupItem(
                id="webview2",
                label="WebView2 Runtime (cửa sổ ứng dụng)",
                detail="Chỉ cần trên Windows.",
                status=SKIPPED,
                required=False,
                can_install=False,
            )
        )

    if windows:
        try:
            cable_ok, cable_detail = check_vbcable(
                list_outputs=list_outputs, list_inputs=list_inputs
            )
        except Exception as exc:  # noqa: BLE001
            cable_ok, cable_detail = False, f"Không kiểm tra được thiết bị: {exc}"
        if not cable_ok:
            cable_detail += " May vẫn chạy ở chế độ tai nghe (quán net) nếu chưa cài."
        items.append(
            SetupItem(
                id="vbcable",
                label="VB-Audio Virtual Cable (nói vào voice chat)",
                detail=cable_detail,
                status=OK if cable_ok else MISSING,
                required=False,
                can_install=not cable_ok,
                hint="Tải bản chính thức từ vb-audio.com rồi cài im lặng -i -h (cần quyền Admin).",
            )
        )
    else:
        items.append(
            SetupItem(
                id="vbcable",
                label="VB-Audio Virtual Cable (nói vào voice chat)",
                detail="Chỉ cần trên Windows.",
                status=SKIPPED,
                required=False,
                can_install=False,
            )
        )

    # Micro: cần có ít nhất 1 thiết bị thu để May nghe bạn/đồng đội.
    backend_error = ""
    try:
        mics = list(list_inputs() or []) if list_inputs is not None else None
        if mics is None:
            from vat.audio.devices import audio_backend_error, list_input_devices

            mics = list(list_input_devices() or [])
            backend_error = audio_backend_error()
        mic_ok = len(mics) > 0
        if mic_ok:
            mic_detail = f"Thấy {len(mics)} thiết bị thu (vd {mics[0]})."
        elif backend_error:
            mic_detail = backend_error
        else:
            mic_detail = "Chưa thấy micro — cắm micro/tai nghe rồi bấm Kiểm tra lại."
    except Exception as exc:  # noqa: BLE001
        mic_ok, mic_detail = False, f"Không đọc được thiết bị thu: {exc}"
    items.append(
        SetupItem(
            id="microphone",
            label="Micro / tai nghe",
            detail=mic_detail,
            status=OK if mic_ok else (ERROR if backend_error else MISSING),
            required=True,
            can_install=False,
            hint="Cắm micro hoặc tai nghe có mic vào máy.",
        )
    )

    frozen = paths.is_frozen() if frozen is None else bool(frozen)
    tts_ok, tts_detail = check_tts_fallback(
        ffmpeg_lookup=ffmpeg_lookup, edge_spec=edge_spec, frozen=frozen
    )
    items.append(
        SetupItem(
            id="tts",
            label="Giọng đọc dự phòng (ffmpeg + edge-tts)",
            detail=tts_detail,
            status=OK if tts_ok else (ERROR if frozen else MISSING),
            required=False,
            can_install=False,
            hint=(
                "Bản .exe đã kèm sẵn; bản mã nguồn cài pip install -e \".[bundle]\"."
                if not frozen
                else "Bản .exe đã kèm sẵn thành phần này."
            ),
        )
    )

    key_ok = bool(state is not None and state.config.api.api_key)
    items.append(
        SetupItem(
            id="api_key",
            label="API key (OpenAI-compatible)",
            detail=(
                "Đã lưu API key."
                if key_ok
                else "Chưa nhập — dán vào mục API & giọng nói để May trò chuyện."
            ),
            status=OK if key_ok else MISSING,
            required=False,
            can_install=False,
            hint="Nhập trong dashboard, không lưu vào log.",
        )
    )

    if windows and frozen:
        if shortcut_ok is None:
            shortcut_ok = shortcuts_present(platform=plat, frozen=frozen)
        items.append(
            SetupItem(
                id="shortcut",
                label="Lối tắt Desktop & Start Menu",
                detail=(
                    "Đã có lối tắt."
                    if shortcut_ok
                    else "Chưa có — có thể tạo nhanh để mở May mỗi lần chơi."
                ),
                status=OK if shortcut_ok else MISSING,
                required=False,
                can_install=not shortcut_ok,
                hint="Tạo lối tắt tới file .exe, không đổi registry.",
            )
        )
    else:
        items.append(
            SetupItem(
                id="shortcut",
                label="Lối tắt Desktop & Start Menu",
                detail="Chỉ áp dụng cho bản .exe trên Windows.",
                status=SKIPPED,
                required=False,
                can_install=False,
            )
        )
    return items


def collect_setup_status(state=None, **kwargs) -> dict:
    """Trạng thái đầy đủ cho dashboard; không bao giờ ném lỗi ra ngoài."""
    platform = kwargs.get("platform") or sys.platform
    try:
        items = _setup_items(state, **kwargs)
    except Exception as exc:  # noqa: BLE001 - status must never crash the app
        items = [
            SetupItem(
                id="status",
                label="Kiểm tra thiết lập",
                detail=f"Lỗi kiểm tra: {exc}",
                status=ERROR,
                required=False,
                can_install=False,
            )
        ]
    adir = kwargs.get("app_dir") or paths.app_dir()
    installable = [
        item.id for item in items if item.status in (MISSING, ERROR) and item.can_install
    ]
    job = getattr(state, "setup_job", None) if state is not None else None
    if isinstance(job, dict):
        job_payload = {
            key: ([dict(step) for step in value] if key == "steps" else value)
            for key, value in job.items()
            if key != "_worker"
        }
    else:
        job_payload = {}
    auto_pending = bool(
        state is not None
        and getattr(state, "setup_auto", False)
        and not job_payload
        and any(item_id in installable for item_id in AUTO_ITEMS)
    )
    return {
        "ok": True,
        "platform": platform,
        "is_windows": is_windows(platform),
        "app_dir": str(adir),
        "items": [item.to_dict() for item in items],
        "missing_required": [
            item.id for item in items if item.required and item.status in (MISSING, ERROR)
        ],
        "installable": installable,
        "auto_pending": auto_pending,
        "first_run": bool(getattr(state, "first_run", False)) if state is not None else False,
        "job": job_payload,
    }


# ---------------------------------------------------------------------------
# Chạy cài đặt trong nền
# ---------------------------------------------------------------------------
def _default_installers(state=None) -> dict:
    config_path = getattr(state, "config_path", None) if state is not None else None

    def _files(progress):
        result = ensure_user_files(config_path)
        if result["config_created"] or result["persona_created"]:
            return True, "Đã tạo config.toml và persona.md."
        return True, "config.toml và persona.md đã có sẵn."

    def _webview2(progress):
        return install_webview2(progress=progress)

    def _vbcable(progress):
        return install_vbcable(progress=progress)

    def _shortcut(progress):
        return create_shortcuts()

    return {
        "files": _files,
        "webview2": _webview2,
        "vbcable": _vbcable,
        "shortcut": _shortcut,
    }


_INSTALL_LOCK = threading.Lock()


def start_setup_install(
    state,
    item: str = "auto",
    *,
    installers: dict | None = None,
) -> tuple[bool, str]:
    """Bắt đầu job cài đặt trong thread nền. Trả (đã_bắt_đầu, thông_báo)."""
    key = (item or "auto").strip().lower()
    if key in ("", "auto"):
        targets = list(AUTO_ITEMS)
    elif key == "all":
        targets = list(ALL_ITEMS)
    elif key in STEP_LABELS:
        targets = [key]
    else:
        return False, f"Mục cài đặt không hợp lệ: {item!r}"

    table = _default_installers(state)
    if installers:
        table.update(installers)

    with _INSTALL_LOCK:
        current_job = getattr(state, "setup_job", None) or {}
        if isinstance(current_job, dict) and current_job.get("running"):
            return False, "Đang cài đặt — chờ xong đã."
        steps = [
            {"id": target, "label": STEP_LABELS[target], "status": "pending", "detail": ""}
            for target in targets
        ]
        job = {
            "running": True,
            "item": key,
            "current": targets[0] if targets else "",
            "steps": steps,
            "ok": True,
            "message": "",
            "progress": "",
            "error": "",
            "started_at": time.time(),
            "finished_at": 0.0,
        }
        state.setup_job = job

    def progress(text: str) -> None:
        job["progress"] = str(text or "")

    def worker() -> None:
        all_ok = True
        try:
            for step in steps:
                step["status"] = "running"
                job["current"] = step["id"]
                job["progress"] = ""
                installer = table.get(step["id"])
                if installer is None:
                    ok, detail = False, "Không có bộ cài cho mục này."
                else:
                    try:
                        ok, detail = installer(progress)
                    except Exception as exc:  # noqa: BLE001
                        ok, detail = False, f"Lỗi cài đặt: {exc}"
                step["status"] = OK if ok else ERROR
                step["detail"] = detail
                if not ok:
                    all_ok = False
        except Exception as exc:  # noqa: BLE001
            all_ok = False
            job["error"] = str(exc)
            for step in steps:
                if step["status"] in ("pending", "running"):
                    step["status"] = ERROR
                    step["detail"] = step["detail"] or f"Lỗi cài đặt: {exc}"
        finally:
            job["running"] = False
            job["current"] = ""
            job["progress"] = ""
            job["ok"] = all_ok
            job["finished_at"] = time.time()
            done = sum(1 for step in steps if step["status"] == OK)
            if all_ok:
                job["message"] = "Đã hoàn tất cài đặt."
            else:
                job["message"] = (
                    f"Xong {done}/{len(steps)} mục — xem chi tiết bên dưới."
                )

    thread = threading.Thread(target=worker, name="may-setup", daemon=True)
    thread.start()
    return True, "Đã bắt đầu cài đặt."
