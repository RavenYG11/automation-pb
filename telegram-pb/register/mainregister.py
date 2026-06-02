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

# Dari hasil scan device lu:
# user 0  = Telegram ori
# user 95 = Telegram dual
PACKAGE_NAME = "org.telegram.messenger.web"
TARGET_USER = 95
TARGET_NAME = "telegram_dual"

# Isi nomor di sini, atau kosongkan supaya diminta lewat terminal.
# Saran format: 628xxxxxxxxxx
PHONE_NUMBER = ""

# Untuk nomor baru, Telegram biasanya minta nama.
# Bisa kosong, nanti diminta lewat terminal kalau masuk profile setup.
PROFILE_FIRST_NAME = ""
PROFILE_LAST_NAME = ""

DEBUG_ROOT = Path("debug_mainregistertelegram")

WAIT_OPEN_SECONDS = 12
WAIT_SCREEN_STABLE = 3
WAIT_AFTER_ACTION = 2

ENABLE_CLOSE_RECENTS_AT_START = True
ENABLE_COORDINATE_FALLBACK = True

# Kalau True, script akan berhenti di layar OTP dan minta OTP dari terminal.
MANUAL_OTP = True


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


def get_window_focus():
    return adb_shell("dumpsys window | grep -E 'mCurrentFocus|mFocusedApp'", timeout=10)


def get_resumed_activity():
    return adb_shell(
        "dumpsys activity activities | grep -E 'mResumedActivity|topResumedActivity|ResumedActivity'",
        timeout=10,
    )


def get_activity_info():
    focus = get_window_focus()
    resumed = get_resumed_activity()

    return (
        "===== WINDOW FOCUS =====\n"
        f"{focus}\n\n"
        "===== RESUMED ACTIVITY =====\n"
        f"{resumed}\n"
    )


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


def get_screen_size():
    out = adb_shell("wm size", timeout=8)
    m = re.search(r"Physical size:\s*(\d+)x(\d+)", out)
    if not m:
        return 720, 1600

    return int(m.group(1)), int(m.group(2))


def tap(x, y, delay=WAIT_AFTER_ACTION):
    print(f"[TAP] {x},{y}")
    adb_shell(f"input tap {x} {y}", timeout=8)
    time.sleep(delay)


def press_home():
    print("[NAV] HOME")
    adb_shell("input keyevent KEYCODE_HOME", timeout=8)
    time.sleep(1)


def press_recent():
    print("[NAV] RECENTS")
    adb_shell("input keyevent KEYCODE_APP_SWITCH", timeout=8)
    time.sleep(2)


def press_back():
    print("[NAV] BACK")
    adb_shell("input keyevent KEYCODE_BACK", timeout=8)
    time.sleep(1)


def normalize_text(s):
    return (s or "").strip().lower()


def collect_xml_text(xml_path):
    if not xml_path or not os.path.exists(xml_path):
        return ""

    try:
        tree = ET.parse(xml_path)
        root = tree.getroot()
    except Exception:
        return ""

    chunks = []

    for node in root.iter("node"):
        text = node.attrib.get("text") or ""
        desc = node.attrib.get("content-desc") or ""
        rid = node.attrib.get("resource-id") or ""
        cls = node.attrib.get("class") or ""

        if text:
            chunks.append(text)
        if desc:
            chunks.append(desc)
        if rid:
            chunks.append(rid)
        if cls:
            chunks.append(cls)

    return "\n".join(chunks).lower()


def find_node_center_by_keywords(xml_path, keywords, clickable_preferred=False):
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
    candidates = []

    for node in root.iter("node"):
        text = node.attrib.get("text") or ""
        desc = node.attrib.get("content-desc") or ""
        rid = node.attrib.get("resource-id") or ""
        bounds = node.attrib.get("bounds") or ""
        clickable = node.attrib.get("clickable") == "true"

        combined = f"{text} {desc} {rid}".lower()

        if any(k in combined for k in keywords_lower):
            center = parse_bounds(bounds)
            if center:
                candidates.append(
                    {
                        "center": center,
                        "text": text,
                        "desc": desc,
                        "rid": rid,
                        "bounds": bounds,
                        "clickable": clickable,
                    }
                )

    if not candidates:
        return None

    if clickable_preferred:
        clickable_items = [c for c in candidates if c["clickable"]]
        if clickable_items:
            candidates = clickable_items

    chosen = candidates[0]
    print(
        "[XML] Match "
        f"text='{chosen['text']}' desc='{chosen['desc']}' "
        f"rid='{chosen['rid']}' bounds={chosen['bounds']} clickable={chosen['clickable']}"
    )
    return chosen["center"]


def get_edittext_centers(xml_path):
    if not xml_path or not os.path.exists(xml_path):
        return []

    try:
        tree = ET.parse(xml_path)
        root = tree.getroot()
    except Exception as e:
        print(f"[XML] Gagal parse XML edittext: {e}")
        return []

    items = []

    for node in root.iter("node"):
        cls = node.attrib.get("class") or ""
        text = node.attrib.get("text") or ""
        desc = node.attrib.get("content-desc") or ""
        rid = node.attrib.get("resource-id") or ""
        bounds = node.attrib.get("bounds") or ""
        enabled = node.attrib.get("enabled") != "false"

        if "EditText" in cls and enabled:
            center = parse_bounds(bounds)
            if center:
                items.append(
                    {
                        "center": center,
                        "text": text,
                        "desc": desc,
                        "rid": rid,
                        "bounds": bounds,
                    }
                )

    print(f"[XML] EditText count: {len(items)}")
    for i, item in enumerate(items):
        print(
            f"  [{i}] text='{item['text']}' desc='{item['desc']}' "
            f"rid='{item['rid']}' bounds={item['bounds']}"
        )

    return items


def input_text_u2(d, text, clear=True):
    print(f"[INPUT] text length={len(text)} clear={clear}")

    try:
        d.set_fastinput_ime(True)
        time.sleep(0.5)

        try:
            d.send_keys(text, clear=clear)
        except TypeError:
            if clear:
                adb_shell("input keyevent KEYCODE_CTRL_A", timeout=5)
                time.sleep(0.2)
            d.send_keys(text)

        time.sleep(0.8)
    finally:
        try:
            d.set_fastinput_ime(False)
        except Exception:
            pass


def click_by_text_u2_or_xml(d, xml_path, keywords, label="button", clickable_preferred=False):
    print(f"[CLICK] Cari {label}: {keywords}")

    # 1. exact text
    for kw in keywords:
        try:
            if d(text=kw).exists(timeout=0.5):
                print(f"[CLICK] {label} exact text: {kw}")
                d(text=kw).click()
                time.sleep(WAIT_AFTER_ACTION)
                return True
        except Exception:
            pass

    # 2. textContains
    for kw in keywords:
        try:
            if d(textContains=kw).exists(timeout=0.5):
                print(f"[CLICK] {label} textContains: {kw}")
                d(textContains=kw).click()
                time.sleep(WAIT_AFTER_ACTION)
                return True
        except Exception:
            pass

    # 3. desc exact
    for kw in keywords:
        try:
            if d(description=kw).exists(timeout=0.5):
                print(f"[CLICK] {label} desc exact: {kw}")
                d(description=kw).click()
                time.sleep(WAIT_AFTER_ACTION)
                return True
        except Exception:
            pass

    # 4. XML bounds
    pos = find_node_center_by_keywords(
        xml_path,
        keywords,
        clickable_preferred=clickable_preferred,
    )

    if pos:
        print(f"[CLICK] {label} via XML bounds")
        tap(*pos)
        return True

    print(f"[CLICK] {label} tidak ketemu.")
    return False


# ============================================================
# CLOSE RECENTS
# ============================================================

def click_close_all_with_u2(d, debug_dir):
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

    snap = save_snapshot(d, debug_dir, "00_recent_apps")
    return click_by_text_u2_or_xml(
        d,
        snap["xml"],
        close_texts,
        label="close all recent",
        clickable_preferred=True,
    )


def close_all_recent_apps(d, debug_dir):
    print("[RESET] Buka Recent Apps.")
    press_recent()

    clicked = click_close_all_with_u2(d, debug_dir)

    if clicked:
        print("[RESET] Close all recent sukses.")
        time.sleep(2)
    else:
        print("[RESET] Close all tidak ketemu. Fallback HOME.")

    press_home()
    time.sleep(1)
    save_snapshot(d, debug_dir, "01_after_close_recent")


# ============================================================
# PACKAGE / OPEN APP
# ============================================================

def package_exists_for_user(package_name, user_id):
    print(f"[PKG] Cek package {package_name} user {user_id}")

    out = adb_shell(
        f"cmd package list packages --user {user_id} | grep -i {package_name}",
        timeout=10,
    )

    if package_name in out:
        print(f"[PKG] OK package ada user {user_id}: {package_name}")
        return True

    print(f"[PKG] Package tidak ditemukan user {user_id}: {package_name}")
    return False


def force_stop_app(package_name, user_id):
    print(f"[APP] Force-stop {package_name} user {user_id}")
    adb_shell(f"am force-stop --user {user_id} {package_name}", timeout=10)
    time.sleep(1)


def resolve_launcher_activity(package_name, user_id):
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


def bring_app_to_foreground(package_name, user_id):
    methods = [
        ("am_start_package", lambda: open_app_am_start_package(package_name, user_id)),
        ("am_start_component", lambda: open_app_am_start_component(package_name, user_id)),
    ]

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
            time.sleep(WAIT_SCREEN_STABLE)
            return True, method_name, info

        print(f"[OPEN] Method {method_name} belum foreground.")

    return False, None, last_info


def open_telegram_dual(d, debug_dir):
    print("\n" + "=" * 70)
    print(f"[TARGET] {TARGET_NAME}")
    print(f"[TARGET] package={PACKAGE_NAME}")
    print(f"[TARGET] user={TARGET_USER}")
    print("=" * 70)

    if not package_exists_for_user(PACKAGE_NAME, TARGET_USER):
        raise RuntimeError("package_not_found_for_target_user")

    # Force stop hanya di awal supaya state bersih.
    # Setelah proses register dimulai, script tidak akan close app tiba-tiba.
    force_stop_app(PACKAGE_NAME, TARGET_USER)
    press_home()

    opened, method, activity_info = bring_app_to_foreground(PACKAGE_NAME, TARGET_USER)

    snap = save_snapshot(d, debug_dir, "02_after_open_telegram_dual")

    if not opened:
        raise RuntimeError("telegram_dual_opened_but_not_foreground")

    print(f"[OPEN] Telegram dual foreground OK. method={method}")
    return snap


# ============================================================
# STATE DETECTOR
# ============================================================

def detect_state(xml_path):
    text_all = collect_xml_text(xml_path)

    if not text_all:
        return "unknown_no_xml"

    # Warning / error
    if any(k in text_all for k in [
        "too many attempts",
        "try again later",
        "terlalu banyak percobaan",
        "coba lagi nanti",
        "phone number banned",
        "nomor telepon diblokir",
        "this phone number is banned",
    ]):
        return "rate_limited_or_banned"

    # Permission Android / app permission
    if any(k in text_all for k in [
        "allow telegram",
        "izinkan telegram",
        "allow contacts",
        "akses kontak",
        "allow notifications",
        "izinkan notifikasi",
        "while using the app",
        "izinkan",
        "allow",
    ]):
        return "permission_dialog"

    # Start screen Telegram
    if any(k in text_all for k in [
        "start messaging",
        "mulai kirim pesan",
        "mulai berkirim pesan",
    ]):
        return "start_screen"

    # Confirm number modal
    # Harus dicek SEBELUM phone_input, karena saat modal muncul,
    # XML background masih bisa berisi "Your phone number".
    if any(k in text_all for k in [
        "is this the correct number",
        "is this the correct phone number",
        "correct number",
        "correct phone number",
        "apakah nomor ini benar",
        "apakah nomor telepon ini benar",
        "nomor ini benar",
        "nomor telepon ini benar",
    ]):
        return "confirm_phone"

    # Phone input
    if any(k in text_all for k in [
        "your phone",
        "phone number",
        "nomor telepon",
        "nomor ponsel",
        "country",
        "negara",
    ]):
        return "phone_input"

    # OTP
    if any(k in text_all for k in [
        "code",
        "verification code",
        "kode",
        "kode verifikasi",
        "sent you a code",
        "we have sent",
        "kami telah mengirim",
        "masukkan kode",
    ]):
        return "otp_input"

    # Two step password
    if any(k in text_all for k in [
        "two-step verification",
        "two step verification",
        "password",
        "kata sandi",
        "cloud password",
    ]):
        return "two_step_password"

    # Profile setup
    if any(k in text_all for k in [
        "your name",
        "first name",
        "last name",
        "nama depan",
        "nama belakang",
        "enter your name",
        "masukkan nama",
    ]):
        return "profile_name"

    # Main screen / already login
    # Jangan pakai keyword "telegram" doang karena bisa muncul di layar start.
    if any(k in text_all for k in [
        "new group",
        "new channel",
        "contacts",
        "calls",
        "saved messages",
        "settings",
        "archived chats",
        "pesan tersimpan",
        "kontak",
        "panggilan",
        "pengaturan",
        "buat grup",
    ]):
        return "main_screen_registered"

    return "unknown_state"


def snapshot_and_detect(d, debug_dir, name):
    snap = save_snapshot(d, debug_dir, name)
    state = detect_state(snap["xml"])
    print(f"[STATE] {name}: {state}")
    return state, snap


# ============================================================
# ACTIONS
# ============================================================

def handle_permission_dialog(d, xml_path):
    permission_buttons = [
        "Allow",
        "ALLOW",
        "Izinkan",
        "While using the app",
        "Saat aplikasi digunakan",
        "OK",
        "Ok",
        "Continue",
        "Lanjut",
    ]

    clicked = click_by_text_u2_or_xml(
        d,
        xml_path,
        permission_buttons,
        label="permission allow",
        clickable_preferred=True,
    )

    return clicked


def click_start_messaging(d, xml_path):
    keywords = [
        "Start Messaging",
        "Mulai Kirim Pesan",
        "Mulai berkirim pesan",
        "Mulai Berkirim Pesan",
    ]

    return click_by_text_u2_or_xml(
        d,
        xml_path,
        keywords,
        label="Start Messaging",
        clickable_preferred=True,
    )


def normalize_phone(raw):
    phone = re.sub(r"[^\d+]", "", raw.strip())

    if phone.startswith("+"):
        return phone

    if phone.startswith("0"):
        return "62" + phone[1:]

    return phone

def split_phone_for_telegram(raw):
    """
    Telegram field-nya kepisah:
    - Country code: 62
    - Phone number: nomor lokal tanpa 0 / tanpa 62

    Contoh:
    6285772279973 -> country=62, local=85772279973
    085772279973  -> country=62, local=85772279973
    85772279973   -> country=62, local=85772279973
    """
    digits = re.sub(r"\D", "", raw.strip())

    if digits.startswith("00"):
        digits = digits[2:]

    if digits.startswith("62"):
        country_code = "62"
        local_number = digits[2:]
    elif digits.startswith("0"):
        country_code = "62"
        local_number = digits[1:]
    else:
        country_code = "62"
        local_number = digits

    if not country_code or not local_number:
        raise RuntimeError(f"Format nomor tidak valid untuk Telegram: {raw}")

    print(f"[PHONE] Telegram split: country_code={country_code}, local_number={local_number}")
    return country_code, local_number


def adb_input_digits_by_keyevent(digits, delay=0.06):
    """
    Input angka pakai Android keyevent, bukan u2 fastinput.
    Ini lebih aman untuk numeric keyboard Telegram.
    """
    digits = re.sub(r"\D", "", str(digits))

    keymap = {
        "0": "KEYCODE_0",
        "1": "KEYCODE_1",
        "2": "KEYCODE_2",
        "3": "KEYCODE_3",
        "4": "KEYCODE_4",
        "5": "KEYCODE_5",
        "6": "KEYCODE_6",
        "7": "KEYCODE_7",
        "8": "KEYCODE_8",
        "9": "KEYCODE_9",
    }

    print(f"[ADB_INPUT_DIGITS] {digits}")

    for ch in digits:
        key = keymap.get(ch)
        if not key:
            continue

        adb_shell(f"input keyevent {key}", timeout=5)
        time.sleep(delay)


def count_digits(value):
    return len(re.sub(r"\D", "", value or ""))


def delete_digits_exact(count, label="field"):
    """
    Hapus angka sesuai jumlah digit yang memang ada di field.
    Jangan pakai delete 20x karena bisa nyebrang dari Phone number ke Country code.
    """
    count = int(count or 0)

    if count <= 0:
        print(f"[CLEAR] {label}: kosong, skip delete.")
        return

    print(f"[CLEAR] {label}: delete {count} digit.")

    adb_shell("input keyevent KEYCODE_MOVE_END", timeout=5)
    time.sleep(0.1)

    for _ in range(count):
        adb_shell("input keyevent KEYCODE_DEL", timeout=5)
        time.sleep(0.04)

def pick_edittext_by_desc(edits, keywords, fallback_index=None):
    """
    Pilih EditText berdasarkan desc/text/rid.
    Dari XML Telegram lu:
    [0] desc='Country code'
    [1] desc='Phone number'
    """
    keywords = [k.lower() for k in keywords]

    for item in edits:
        haystack = f"{item.get('text', '')} {item.get('desc', '')} {item.get('rid', '')}".lower()

        if any(k in haystack for k in keywords):
            return item

    if fallback_index is not None and len(edits) > fallback_index:
        return edits[fallback_index]

    if edits:
        return edits[-1]

    return None

def get_phone_number():
    phone = PHONE_NUMBER.strip()

    if not phone:
        phone = input("Masukkan nomor Telegram target, contoh 628xxxxxxxxxx: ").strip()

    phone = normalize_phone(phone)

    if not phone or len(re.sub(r"\D", "", phone)) < 8:
        raise RuntimeError(f"Nomor tidak valid: {phone}")

    print(f"[PHONE] Nomor yang akan diinput: {phone}")
    return phone


def input_phone_number(d, xml_path, phone):
    """
    Khusus Telegram:
    - Country code diisi 62
    - Phone number diisi nomor lokal tanpa 0 / tanpa 62

    Fix penting:
    - Tidak pakai clear 20x.
    - Hapus field berdasarkan jumlah digit yang benar-benar ada.
    - Phone field dibersihkan dulu, baru country field.
    """
    country_code, local_number = split_phone_for_telegram(phone)

    edits = get_edittext_centers(xml_path)

    country_field = pick_edittext_by_desc(
        edits,
        keywords=["country code", "kode negara", "country"],
        fallback_index=0,
    )

    phone_field = pick_edittext_by_desc(
        edits,
        keywords=["phone number", "nomor telepon", "nomor ponsel", "phone"],
        fallback_index=1,
    )

    if not country_field or not phone_field:
        print("[PHONE] EditText country/phone tidak lengkap. Fallback koordinat.")
        width, height = get_screen_size()

        country_pos = (int(width * 0.20), int(height * 0.46))
        phone_pos = (int(width * 0.58), int(height * 0.46))

        existing_country_digits = 0
        existing_phone_digits = 0
    else:
        country_pos = country_field["center"]
        phone_pos = phone_field["center"]

        existing_country_digits = count_digits(country_field.get("text", ""))
        existing_phone_digits = count_digits(phone_field.get("text", ""))

    print(f"[PHONE] Existing country digits: {existing_country_digits}")
    print(f"[PHONE] Existing phone digits  : {existing_phone_digits}")

    # 1. Bersihkan phone number dulu, tapi delete sesuai jumlah digit saja.
    print(f"[PHONE] Tap phone number field for clean: {phone_pos}")
    tap(*phone_pos, delay=0.8)
    delete_digits_exact(existing_phone_digits, label="phone number")

    # 2. Bersihkan country code sesuai jumlah digit saja.
    print(f"[PHONE] Tap country code field for clean: {country_pos}")
    tap(*country_pos, delay=0.8)
    delete_digits_exact(existing_country_digits, label="country code")

    # 3. Input country code 62.
    print(f"[PHONE] Input country code: {country_code}")
    adb_input_digits_by_keyevent(country_code)
    time.sleep(0.8)

    # 4. Input nomor lokal.
    print(f"[PHONE] Tap phone number field for input: {phone_pos}")
    tap(*phone_pos, delay=0.8)

    print(f"[PHONE] Input local number: {local_number}")
    adb_input_digits_by_keyevent(local_number)
    time.sleep(1.5)

    print("[PHONE] Selesai input country code + phone number.")
    return True


def click_continue_or_next(d, xml_path):
    keywords = [
        "Continue",
        "CONTINUE",
        "Next",
        "NEXT",
        "Done",
        "DONE",
        "OK",
        "Ok",
        "Lanjut",
        "Berikutnya",
        "Selesai",
        "Ya",
        "Yes",
    ]

    clicked = click_by_text_u2_or_xml(
        d,
        xml_path,
        keywords,
        label="continue/next",
        clickable_preferred=True,
    )

    if clicked:
        return True

    if ENABLE_COORDINATE_FALLBACK:
        width, height = get_screen_size()

        # Telegram sering pakai tombol panah/FAB di kanan bawah.
        print("[CLICK] Continue fallback koordinat kanan bawah.")
        tap(int(width * 0.88), int(height * 0.68))
        return True

    return False


def handle_confirm_phone(d, xml_path):
    confirm_buttons = [
        "Yes",
        "YES",
        "OK",
        "Ok",
        "Continue",
        "Lanjut",
        "Ya",
        "Benar",
    ]

    clicked = click_by_text_u2_or_xml(
        d,
        xml_path,
        confirm_buttons,
        label="confirm phone",
        clickable_preferred=True,
    )

    if clicked:
        return True

    if ENABLE_COORDINATE_FALLBACK:
        width, height = get_screen_size()
        print("[CONFIRM] Fallback tap kanan bawah dialog.")
        tap(int(width * 0.72), int(height * 0.62))
        return True

    return False


def input_otp_manual(d, xml_path):
    otp = input("Masukkan OTP Telegram manual: ").strip()
    otp = re.sub(r"\D", "", otp)

    if not otp:
        raise RuntimeError("OTP kosong.")

    print(f"[OTP] Input OTP panjang={len(otp)}")

    edits = get_edittext_centers(xml_path)

    if edits:
        target = edits[-1]
        print(f"[OTP] Tap EditText OTP: {target['bounds']}")
        tap(*target["center"], delay=1)
    else:
        print("[OTP] EditText OTP tidak ketemu. Coba input langsung karena biasanya field sudah focus.")

    input_text_u2(d, otp, clear=False)
    time.sleep(5)
    return True


def input_two_step_password(d, xml_path):
    password = input("Telegram minta 2FA password. Masukkan password, atau kosongkan untuk stop: ")

    if not password:
        raise RuntimeError("two_step_password_required_but_empty")

    edits = get_edittext_centers(xml_path)

    if edits:
        target = edits[-1]
        print(f"[2FA] Tap EditText password: {target['bounds']}")
        tap(*target["center"], delay=1)

    input_text_u2(d, password, clear=True)
    time.sleep(1)

    # Refresh XML setelah input password
    tmp_debug = Path("_tmp_mainregister")
    tmp_debug.mkdir(exist_ok=True)
    return True


def get_profile_name():
    first = PROFILE_FIRST_NAME.strip()
    last = PROFILE_LAST_NAME.strip()

    if not first:
        first = input("Masukkan First Name Telegram: ").strip()

    if not first:
        first = "User"

    return first, last


def input_profile_name(d, xml_path):
    first, last = get_profile_name()
    edits = get_edittext_centers(xml_path)

    if not edits:
        print("[PROFILE] EditText nama tidak ketemu. Fallback tap area nama.")
        width, height = get_screen_size()
        tap(int(width * 0.5), int(height * 0.42), delay=1)
        input_text_u2(d, first, clear=True)
        return True

    # Biasanya EditText pertama = first name, kedua = last name.
    print(f"[PROFILE] Isi first name: {first}")
    tap(*edits[0]["center"], delay=1)
    input_text_u2(d, first, clear=True)

    if last and len(edits) >= 2:
        print(f"[PROFILE] Isi last name: {last}")
        tap(*edits[1]["center"], delay=1)
        input_text_u2(d, last, clear=True)

    time.sleep(1)
    return True


# ============================================================
# MAIN REGISTER FLOW
# ============================================================

def register_telegram_dual(d, debug_dir):
    result = {
        "target": TARGET_NAME,
        "package": PACKAGE_NAME,
        "user": TARGET_USER,
        "status": None,
        "steps": [],
        "error": None,
    }

    phone_submitted_by_script = False

    # Step 1: open dual
    open_telegram_dual(d, debug_dir)

    # Loop state machine
    for step in range(1, 31):
        print("\n" + "-" * 70)
        print(f"[LOOP] Step #{step}")
        print("-" * 70)

        state, snap = snapshot_and_detect(d, debug_dir, f"step_{step:02d}")

        result["steps"].append(
            {
                "step": step,
                "state": state,
                "xml": snap["xml"],
                "screenshot": snap["screenshot"],
                "activity": snap["activity"],
            }
        )

        if state == "main_screen_registered":
            print("[DONE] Telegram dual sudah masuk main screen / registered.")
            result["status"] = "registered_success_or_already_registered"
            return result

        if state == "rate_limited_or_banned":
            print("[STOP] Telegram menampilkan rate limit / banned / try again later.")
            result["status"] = "rate_limited_or_banned"
            return result

        if state == "permission_dialog":
            print("[ACTION] Handle permission dialog.")
            handle_permission_dialog(d, snap["xml"])
            time.sleep(WAIT_SCREEN_STABLE)
            continue

        if state == "start_screen":
            print("[ACTION] Klik Start Messaging.")
            ok = click_start_messaging(d, snap["xml"])

            if not ok:
                result["status"] = "failed_click_start_messaging"
                return result

            time.sleep(WAIT_SCREEN_STABLE)
            continue

        if state == "phone_input":
            if phone_submitted_by_script:
                print("[STOP] Masih di phone_input setelah nomor pernah disubmit. Stop supaya tidak input ulang dan merusak country code.")
                result["status"] = "still_phone_input_after_submit"
                return result

            print("[ACTION] Input nomor telepon.")
            phone = get_phone_number()
            input_phone_number(d, snap["xml"], phone)

            # Dump baru setelah input nomor
            state2, snap2 = snapshot_and_detect(d, debug_dir, f"step_{step:02d}_after_phone_input")

            print("[ACTION] Klik Continue/Next setelah input nomor.")
            ok = click_continue_or_next(d, snap2["xml"])

            if not ok:
                result["status"] = "failed_click_continue_after_phone"
                return result

            phone_submitted_by_script = True

            time.sleep(5)
            continue

            # Dump baru setelah input nomor
            state2, snap2 = snapshot_and_detect(d, debug_dir, f"step_{step:02d}_after_phone_input")

            print("[ACTION] Klik Continue/Next setelah input nomor.")
            ok = click_continue_or_next(d, snap2["xml"])

            if not ok:
                result["status"] = "failed_click_continue_after_phone"
                return result

            time.sleep(5)
            continue

        if state == "confirm_phone":
            print("[ACTION] Confirm phone number detected.")

            if not phone_submitted_by_script:
                print("[SAFETY] Confirm modal sudah kebuka dari state lama. Klik Edit dulu supaya input ulang dari awal, bukan asal Yes.")
                ok = click_edit_confirm_phone(d, snap["xml"])

                if not ok:
                    result["status"] = "confirm_phone_existing_but_failed_click_edit"
                    return result

                time.sleep(WAIT_SCREEN_STABLE)
                continue

            ok = handle_confirm_phone(d, snap["xml"])

            if not ok:
                result["status"] = "failed_confirm_phone"
                return result

            time.sleep(5)
            continue

        if state == "otp_input":
            print("[ACTION] OTP screen detected.")

            if not MANUAL_OTP:
                result["status"] = "otp_waiting"
                return result

            input_otp_manual(d, snap["xml"])
            time.sleep(6)
            continue

        if state == "two_step_password":
            print("[ACTION] 2FA password screen detected.")
            input_two_step_password(d, snap["xml"])

            # Refresh XML setelah isi password, lalu klik continue.
            state2, snap2 = snapshot_and_detect(d, debug_dir, f"step_{step:02d}_after_2fa_input")
            click_continue_or_next(d, snap2["xml"])
            time.sleep(6)
            continue

        if state == "profile_name":
            print("[ACTION] Profile setup detected.")
            input_profile_name(d, snap["xml"])

            state2, snap2 = snapshot_and_detect(d, debug_dir, f"step_{step:02d}_after_profile_input")
            click_continue_or_next(d, snap2["xml"])
            time.sleep(6)
            continue

        if state == "unknown_state":
            print("[UNKNOWN] State belum dikenali. Script stop supaya tidak salah klik.")
            result["status"] = "unknown_state"
            return result

        if state == "unknown_no_xml":
            print("[UNKNOWN] XML kosong/tidak kebaca.")
            result["status"] = "unknown_no_xml"
            return result

    result["status"] = "max_steps_reached"
    return result


# ============================================================
# MAIN
# ============================================================

def main():
    print("=" * 70)
    print("mainregister.py - Telegram Dual Register Main Flow")
    print("=" * 70)
    print(f"DEVICE_SERIAL = {DEVICE_SERIAL}")
    print(f"PACKAGE_NAME  = {PACKAGE_NAME}")
    print(f"TARGET_USER   = {TARGET_USER}")
    print("=" * 70)

    debug_dir = make_debug_dir()

    final_result = {
        "device": DEVICE_SERIAL,
        "package": PACKAGE_NAME,
        "target_user": TARGET_USER,
        "debug_dir": str(debug_dir),
        "result": None,
        "error": None,
    }

    try:
        check_device()
        d = connect_u2()

        if ENABLE_CLOSE_RECENTS_AT_START:
            close_all_recent_apps(d, debug_dir)

        result = register_telegram_dual(d, debug_dir)
        final_result["result"] = result

    except Exception as e:
        final_result["error"] = str(e)
        print("[FATAL]", e)

    result_path = debug_dir / "result.json"
    with open(result_path, "w", encoding="utf-8") as f:
        json.dump(final_result, f, indent=2, ensure_ascii=False)

    print("\n" + "=" * 70)
    print("[DONE] mainregister.py selesai.")
    print(f"[DONE] Debug folder: {debug_dir}")
    print(f"[DONE] Result JSON : {result_path}")
    print("=" * 70)


if __name__ == "__main__":
    main()