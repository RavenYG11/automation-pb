import os
import re
import json
import time
import subprocess
from pathlib import Path
from datetime import datetime
import xml.etree.ElementTree as ET

try:
    import uiautomator2 as u2
except ImportError:
    u2 = None


# ============================================================
# CONFIG
# ============================================================

DEVICE_SERIAL = "R9RY905RR1Z"
PACKAGE_NAME = "org.telegram.messenger.web"

TELEGRAM_TARGETS = [
    {
        "name": "telegram_ori",
        "package": PACKAGE_NAME,
        "user": 0,
    },
    {
        "name": "telegram_dual",
        "package": PACKAGE_NAME,
        "user": 95,
    },
]

DEBUG_ROOT = Path("debug_registertelegram")

WAIT_OPEN_SECONDS = 8
WAIT_AFTER_HOME = 1
WAIT_AFTER_RECENTS = 2


# ============================================================
# BASIC ADB
# ============================================================

def run_cmd(cmd, timeout=25, check=False):
    result = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
    )

    if check and result.returncode != 0:
        raise RuntimeError(
            "Command failed:\n"
            f"CMD: {' '.join(cmd)}\n"
            f"STDOUT: {result.stdout}\n"
            f"STDERR: {result.stderr}"
        )

    return result.stdout.strip(), result.stderr.strip(), result.returncode


def adb(args, timeout=25, check=False):
    if isinstance(args, str):
        cmd = ["adb", "-s", DEVICE_SERIAL] + args.split()
    else:
        cmd = ["adb", "-s", DEVICE_SERIAL] + args

    out, err, code = run_cmd(cmd, timeout=timeout, check=check)
    return out


def adb_shell(shell_cmd, timeout=25, check=False):
    return adb(["shell", shell_cmd], timeout=timeout, check=check)


def check_device():
    print("[DEVICE] Cek device:", DEVICE_SERIAL)
    out, _, _ = run_cmd(["adb", "devices"], timeout=10)

    print(out)

    if f"{DEVICE_SERIAL}\tdevice" not in out:
        raise RuntimeError(f"Device {DEVICE_SERIAL} tidak online / tidak kebaca adb.")

    print("[DEVICE] OK device connected.")


# ============================================================
# UIAUTOMATOR2
# ============================================================

def connect_u2():
    if u2 is None:
        raise RuntimeError(
            "Module uiautomator2 belum terinstall. Jalankan:\n"
            "python3 -m pip install -U uiautomator2"
        )

    print("[U2] Connect uiautomator2:", DEVICE_SERIAL)
    d = u2.connect_usb(DEVICE_SERIAL)

    try:
        info = d.info
        print("[U2] Connected:", info.get("productName") or info.get("brand") or "device")
    except Exception:
        print("[U2] Connected.")

    return d


# ============================================================
# DEBUG
# ============================================================

def make_debug_dir():
    ts = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    debug_dir = DEBUG_ROOT / ts
    debug_dir.mkdir(parents=True, exist_ok=True)
    return debug_dir


def save_text(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content or "", encoding="utf-8")


def save_xml_u2(d, debug_dir, name):
    path = debug_dir / f"{name}.xml"

    try:
        xml = d.dump_hierarchy(compressed=False)
        save_text(path, xml)
        print(f"[DEBUG] XML saved: {path}")
        return str(path)
    except Exception as e:
        print(f"[DEBUG] Gagal dump XML via u2: {e}")
        return None


def save_screenshot_u2(d, debug_dir, name):
    path = debug_dir / f"{name}.png"

    try:
        d.screenshot(str(path))
        print(f"[DEBUG] Screenshot saved: {path}")
        return str(path)
    except Exception as e:
        print(f"[DEBUG] Gagal screenshot via u2: {e}")
        return None


def save_snapshot(d, debug_dir, name):
    xml = save_xml_u2(d, debug_dir, name)
    png = save_screenshot_u2(d, debug_dir, name)
    activity = get_activity_info()

    activity_path = debug_dir / f"{name}_activity.txt"
    save_text(activity_path, activity)

    return {
        "xml": xml,
        "screenshot": png,
        "activity": str(activity_path),
    }


# ============================================================
# UI / XML HELPERS
# ============================================================

def parse_bounds(bounds_text):
    nums = list(map(int, re.findall(r"\d+", bounds_text or "")))
    if len(nums) != 4:
        return None

    x1, y1, x2, y2 = nums
    return (x1 + x2) // 2, (y1 + y2) // 2


def find_text_bounds_in_xml(xml_path, keywords):
    if not xml_path or not os.path.exists(xml_path):
        print(f"[XML] File XML tidak ada: {xml_path}")
        return None

    try:
        tree = ET.parse(xml_path)
        root = tree.getroot()
    except Exception as e:
        print(f"[XML] Gagal parse XML: {e}")
        return None

    keywords_lower = [k.lower() for k in keywords]

    for node in root.iter("node"):
        text = (node.attrib.get("text") or "").strip()
        desc = (node.attrib.get("content-desc") or "").strip()
        bounds = node.attrib.get("bounds") or ""

        combined = f"{text} {desc}".lower()

        if any(k in combined for k in keywords_lower):
            center = parse_bounds(bounds)
            if center:
                print(f"[XML] Match text='{text}' desc='{desc}' bounds={bounds}")
                return center

    return None


def tap(x, y):
    print(f"[TAP] {x},{y}")
    adb_shell(f"input tap {x} {y}", timeout=8)
    time.sleep(1)


def press_home():
    print("[NAV] HOME")
    adb_shell("input keyevent KEYCODE_HOME", timeout=8)
    time.sleep(WAIT_AFTER_HOME)


def press_recent():
    print("[NAV] RECENTS")
    adb_shell("input keyevent KEYCODE_APP_SWITCH", timeout=8)
    time.sleep(WAIT_AFTER_RECENTS)


# ============================================================
# ACTIVITY / FOREGROUND CHECK
# ============================================================

def get_window_focus():
    cmd = "dumpsys window | grep -E 'mCurrentFocus|mFocusedApp'"
    return adb_shell(cmd, timeout=10)


def get_resumed_activity():
    cmd = "dumpsys activity activities | grep -E 'mResumedActivity|topResumedActivity|ResumedActivity'"
    return adb_shell(cmd, timeout=10)


def get_activity_info():
    focus = get_window_focus()
    resumed = get_resumed_activity()

    return (
        "===== WINDOW FOCUS =====\n"
        f"{focus}\n\n"
        "===== RESUMED ACTIVITY =====\n"
        f"{resumed}\n"
    )


def is_package_foreground(package_name):
    info = get_activity_info()
    return package_name in info, info


def wait_until_foreground(package_name, max_wait=WAIT_OPEN_SECONDS):
    start = time.time()
    last_info = ""

    while time.time() - start < max_wait:
        ok, info = is_package_foreground(package_name)
        last_info = info

        if ok:
            return True, info

        time.sleep(1)

    return False, last_info


# ============================================================
# CLOSE ALL RECENT APPS
# ============================================================

def click_close_all_with_u2(d):
    close_texts = [
        "Close all",
        "Clear all",
        "Tutup semua",
        "Tutup Semua",
        "Hapus semua",
        "Hapus Semua",
        "Bersihkan semua",
        "Bersihkan Semua",
    ]

    for text in close_texts:
        try:
            if d(text=text).exists(timeout=0.3):
                print(f"[RESET] Klik tombol recent by exact text: {text}")
                d(text=text).click()
                time.sleep(2)
                return True
        except Exception:
            pass

    for text in close_texts:
        try:
            if d(textContains=text).exists(timeout=0.3):
                print(f"[RESET] Klik tombol recent by textContains: {text}")
                d(textContains=text).click()
                time.sleep(2)
                return True
        except Exception:
            pass

    try:
        xml = d.dump_hierarchy(compressed=False)
        tmp_xml = DEBUG_ROOT / "_tmp_recent.xml"
        tmp_xml.parent.mkdir(parents=True, exist_ok=True)
        tmp_xml.write_text(xml, encoding="utf-8")

        pos = find_text_bounds_in_xml(str(tmp_xml), close_texts)
        if pos:
            print("[RESET] Klik tombol recent dari XML bounds.")
            tap(*pos)
            time.sleep(2)
            return True
    except Exception as e:
        print(f"[RESET] Fallback XML recent gagal: {e}")

    return False


def close_all_recent_apps(d, debug_dir):
    print("[RESET] Buka Recent Apps.")
    press_recent()

    save_snapshot(d, debug_dir, "00_recent_apps")

    clicked = click_close_all_with_u2(d)

    if clicked:
        print("[RESET] Close all recent sukses / tombol sudah diklik.")
    else:
        print("[RESET] Tombol Close all tidak ketemu. Fallback HOME.")
        press_home()

    time.sleep(1)
    press_home()
    save_snapshot(d, debug_dir, "01_after_close_recent")


# ============================================================
# PACKAGE / LAUNCH HELPERS
# ============================================================

def package_exists_for_user(package_name, user_id):
    print(f"[PKG] Cek package {package_name} user {user_id}")

    out = adb_shell(
        f"cmd package list packages --user {user_id} | grep -i {package_name}",
        timeout=10,
    )

    if package_name in out:
        print(f"[PKG] OK package ada di user {user_id}: {package_name}")
        return True

    print(f"[PKG] Package tidak ditemukan user {user_id}: {package_name}")
    return False


def force_stop_app(package_name, user_id):
    print(f"[APP] Force-stop {package_name} user {user_id}")
    adb_shell(f"am force-stop --user {user_id} {package_name}", timeout=10)
    time.sleep(1)


def resolve_launcher_activity(package_name, user_id):
    """
    Coba cari launcher activity component.
    Output yang dicari biasanya:
    org.telegram.messenger.web/org.telegram.ui.LaunchActivity
    """
    commands = [
        f"cmd package resolve-activity --brief --user {user_id} {package_name}",
        f"cmd package resolve-activity --brief --user {user_id} -a android.intent.action.MAIN -c android.intent.category.LAUNCHER -p {package_name}",
    ]

    for cmd in commands:
        out = adb_shell(cmd, timeout=10)
        lines = [x.strip() for x in out.splitlines() if x.strip()]

        for line in reversed(lines):
            if package_name in line and "/" in line:
                print(f"[RESOLVE] Launcher activity: {line}")
                return line

    print("[RESOLVE] Launcher activity tidak ketemu.")
    return None


def open_app_am_start_package(package_name, user_id):
    print(f"[OPEN] am start package user {user_id}: {package_name}")

    cmd = (
        f"am start --user {user_id} "
        f"-a android.intent.action.MAIN "
        f"-c android.intent.category.LAUNCHER "
        f"-p {package_name}"
    )

    out = adb_shell(cmd, timeout=15)
    print(out)
    return out


def open_app_am_start_component(package_name, user_id):
    component = resolve_launcher_activity(package_name, user_id)

    if not component:
        return ""

    print(f"[OPEN] am start component user {user_id}: {component}")
    out = adb_shell(f"am start --user {user_id} -n {component}", timeout=15)
    print(out)
    return out


def open_app_monkey_without_user(package_name):
    """
    Fallback khusus user 0 saja.
    Jangan pakai --user karena di log sebelumnya malah tidak foreground.
    """
    print(f"[OPEN] monkey fallback tanpa --user: {package_name}")
    out = adb_shell(
        f"monkey -p {package_name} -c android.intent.category.LAUNCHER 1",
        timeout=15,
    )
    print(out)
    return out


def bring_app_to_foreground(package_name, user_id):
    """
    Coba beberapa metode.
    Setelah tiap metode, cek activity/foreground.
    """
    methods = []

    methods.append(("am_start_package", lambda: open_app_am_start_package(package_name, user_id)))
    methods.append(("am_start_component", lambda: open_app_am_start_component(package_name, user_id)))

    if user_id == 0:
        methods.append(("monkey_without_user", lambda: open_app_monkey_without_user(package_name)))

    last_info = ""

    for method_name, fn in methods:
        print(f"[OPEN] Try method: {method_name}")

        try:
            fn()
        except Exception as e:
            print(f"[OPEN] Method {method_name} error: {e}")

        ok, info = wait_until_foreground(package_name, max_wait=WAIT_OPEN_SECONDS)
        last_info = info

        print("[FOREGROUND CHECK]")
        print(info)

        if ok:
            print(f"[OPEN] SUCCESS foreground via {method_name}")
            return True, method_name, info

        print(f"[OPEN] Method {method_name} belum foreground.")

    return False, None, last_info


# ============================================================
# TELEGRAM STATE DETECTOR BASIC
# ============================================================

def detect_telegram_state_from_xml(xml_path, package_name):
    """
    V2 basic detector.
    Belum register/register ini masih basic, nanti kita sempurnakan dari XML asli Telegram lu.
    """
    if not xml_path or not os.path.exists(xml_path):
        return "unknown_no_xml"

    text_all = ""

    try:
        tree = ET.parse(xml_path)
        root = tree.getroot()

        chunks = []

        for node in root.iter("node"):
            text = (node.attrib.get("text") or "").strip()
            desc = (node.attrib.get("content-desc") or "").strip()
            rid = (node.attrib.get("resource-id") or "").strip()

            if text:
                chunks.append(text)
            if desc:
                chunks.append(desc)
            if rid:
                chunks.append(rid)

        text_all = "\n".join(chunks).lower()

    except Exception as e:
        print(f"[STATE] Gagal parse XML state: {e}")
        return "unknown_parse_failed"

    # Belum login, start screen
    start_keywords = [
        "start messaging",
        "mulai kirim pesan",
        "mulai berkirim pesan",
        "start",
    ]

    # Phone input
    phone_keywords = [
        "phone number",
        "your phone",
        "nomor telepon",
        "nomor ponsel",
        "country",
        "negara",
    ]

    # OTP
    otp_keywords = [
        "code",
        "verification code",
        "kode",
        "kode verifikasi",
        "sent you a code",
        "mengirimkan kode",
    ]

    # Sudah login/chat list
    logged_keywords = [
        "search",
        "chats",
        "archived chats",
        "saved messages",
        "settings",
        "new message",
        "telegram",
        "cari",
        "pesan tersimpan",
        "pengaturan",
    ]

    if any(k in text_all for k in start_keywords):
        return "not_registered_start_screen"

    if any(k in text_all for k in phone_keywords):
        return "phone_input_screen"

    if any(k in text_all for k in otp_keywords):
        return "otp_screen"

    # Ini sengaja terakhir karena kata "telegram" bisa muncul di banyak layar.
    if any(k in text_all for k in logged_keywords):
        return "probably_registered_or_main_screen"

    return "unknown_state"


# ============================================================
# TARGET FLOW
# ============================================================

def open_and_check_target(d, debug_dir, target):
    name = target["name"]
    package_name = target["package"]
    user_id = target["user"]

    print("\n" + "=" * 70)
    print(f"[TARGET] {name}")
    print(f"[TARGET] package={package_name}")
    print(f"[TARGET] user={user_id}")
    print("=" * 70)

    result = {
        "name": name,
        "package": package_name,
        "user": user_id,
        "package_found": False,
        "opened_foreground": False,
        "open_method": None,
        "state": None,
        "debug": {},
        "error": None,
    }

    if not package_exists_for_user(package_name, user_id):
        result["error"] = "package_not_found_for_user"
        return result

    result["package_found"] = True

    try:
        force_stop_app(package_name, user_id)
        press_home()

        opened, method_name, activity_info = bring_app_to_foreground(package_name, user_id)

        result["opened_foreground"] = opened
        result["open_method"] = method_name
        result["activity_info"] = activity_info

        snap = save_snapshot(d, debug_dir, f"02_{name}_after_open")
        result["debug"]["after_open"] = snap

        if not opened:
            result["error"] = "opened_but_not_foreground"
            print(f"[RESULT] {name}: opened_but_not_foreground")
            return result

        state = detect_telegram_state_from_xml(snap["xml"], package_name)
        result["state"] = state

        print(f"[STATE] {name}: {state}")

        if state == "probably_registered_or_main_screen":
            print(f"[FLOW] {name} sudah terlihat registered/main screen. Stop app lalu lanjut target berikutnya.")
            force_stop_app(package_name, user_id)
            press_home()

        elif state == "not_registered_start_screen":
            print(f"[FLOW] {name} belum registered. Untuk V2 ini belum klik Start Messaging dulu.")
            # Nanti tahap berikutnya baru klik Start Messaging.

        elif state == "phone_input_screen":
            print(f"[FLOW] {name} sudah ada di phone input screen. Untuk V2 ini stop dulu.")

        elif state == "otp_screen":
            print(f"[FLOW] {name} ada di OTP screen. Untuk V2 ini stop dulu.")

        else:
            print(f"[FLOW] {name} state belum dikenali. Cek debug XML/screenshot.")

        return result

    except Exception as e:
        result["error"] = str(e)
        print(f"[ERROR] {name}: {e}")
        return result


# ============================================================
# MAIN
# ============================================================

def main():
    print("=" * 70)
    print("register.py - Telegram Register Automation V2")
    print("=" * 70)
    print(f"DEVICE_SERIAL = {DEVICE_SERIAL}")
    print(f"PACKAGE_NAME  = {PACKAGE_NAME}")
    print("=" * 70)

    debug_dir = make_debug_dir()

    final_result = {
        "device": DEVICE_SERIAL,
        "package": PACKAGE_NAME,
        "debug_dir": str(debug_dir),
        "targets": [],
        "error": None,
    }

    try:
        check_device()

        d = connect_u2()

        close_all_recent_apps(d, debug_dir)

        for target in TELEGRAM_TARGETS:
            result = open_and_check_target(d, debug_dir, target)
            final_result["targets"].append(result)

            time.sleep(1)
            press_home()
            time.sleep(1)

    except Exception as e:
        final_result["error"] = str(e)
        print("[FATAL]", e)

    result_path = debug_dir / "result.json"
    with open(result_path, "w", encoding="utf-8") as f:
        json.dump(final_result, f, indent=2, ensure_ascii=False)

    print("\n" + "=" * 70)
    print("[DONE] V2 selesai.")
    print(f"[DONE] Debug folder: {debug_dir}")
    print(f"[DONE] Result JSON : {result_path}")
    print("=" * 70)


if __name__ == "__main__":
    main()