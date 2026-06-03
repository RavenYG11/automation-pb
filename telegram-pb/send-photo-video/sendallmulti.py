#!/usr/bin/env python3
# sendallmulti.py
# Telegram V2:
# - buka chat via t.me/+62xxxx dulu
# - kalau muncul "There is no Telegram account with this phone number." => skip
# - kalau chat nomor valid kebuka => share semua FILES sekaligus ke nomor itu
#
# NOTE:
# Android adb "am start" untuk ACTION_SEND_MULTIPLE kadang device/app tertentu cuma nerima 1 URI.
# Script ini tetap batch-first sesuai request. Kalau Telegram cuma kirim 1 file, kirim debug foldernya.

import os
import re
import sys
import time
import json
import shlex
import mimetypes
import subprocess
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import PurePosixPath

try:
    import uiautomator2 as u2
except ImportError:
    print("[ERROR] uiautomator2 belum terinstall.")
    print("Install dulu:")
    print("  pip install -U uiautomator2")
    sys.exit(1)


# ============================================================
# CONFIG
# ============================================================

DEVICE_SERIAL = "R9RY905RR1Z"

# Telegram package di device lu
TELEGRAM_PACKAGE = "org.telegram.messenger.web"

# Nomor target.
# Format paling aman: +62xxxxxxxxxx
# Script juga bisa normalisasi:
#   0857xxxx  -> +62857xxxx
#   62857xxxx -> +62857xxxx
#   857xxxx   -> +62857xxxx
TARGET_NUMBERS = [
    "+6285922021647",
    "+6282367246688",
]

# Semua file ini akan dikirim sekaligus ke 1 nomor,
# lalu lanjut semua file yang sama ke nomor berikutnya.
FILES = [
    "/sdcard/DCIM/sendtele/test1.jpg",
    "/sdcard/DCIM/sendtele/test2.jpg",
    # "/sdcard/DCIM/sendtele/video1.mp4",
    # "/sdcard/DCIM/sendtele/file1.pdf",
]

DEBUG_ROOT = "debug_sendallmulti"

WAIT_SHORT = 0.8
WAIT_MED = 1.5
WAIT_LONG = 4.0

DELAY_BETWEEN_NUMBERS = 3.0

# Safety guard:
# True = setelah buka t.me/+62, script wajib melihat tail nomor di XML chat.
# Ini penting supaya kalau link invalid dan Telegram tetap berada di chat lama,
# script tidak salah kirim ke chat lama.
REQUIRE_NUMBER_VISIBLE_AFTER_OPEN = True

# Panjang digit terakhir yang wajib terlihat di layar chat.
# 7 biasanya cukup aman dan tidak terlalu ketat.
NUMBER_TAIL_CHECK_LEN = 7

# Kalau target tidak ketemu jelas di share picker, jangan tap first result sembarangan.
# Jangan ubah True kecuali lu memang siap risiko salah target.
ALLOW_UNSAFE_FIRST_RESULT_FALLBACK = False


DEBUG_DEEPLINK_ONLY = True

ANDROID_USER = "0"
FORCE_STOP_BEFORE_EACH_PROBE = True

DEEPLINK_TEST_WITH_PACKAGE = [True]

STOP_NUMBER_ON_NO_ACCOUNT = True

MAX_DEEPLINK_ATTEMPTS_PER_NUMBER = 2

# Check cepat per attempt. Jangan 8x lagi.
DEEPLINK_CHECK_DELAYS = [0.20, 0.45, 0.80]

# Kalau setelah max attempt masih home/list dan bukan chat target, skip nomor.
SKIP_NUMBER_WHEN_TARGET_NOT_OPENED = True

# Karena device lu ada Telegram Dual.
# Kalau resolver cuma nampilin 1 Telegram, jangan klik,
# karena dari debug terbukti itu bisa masuk user 95 / Dual.
REQUIRE_TWO_TELEGRAM_OPTIONS_FOR_ORI = True

# Validasi setelah klik resolver: wajib foreground user 0.
REQUIRE_FOREGROUND_ANDROID_USER = True

# Resolver "Open with" kalau ada Telegram Dual + Telegram Ori dengan label sama.
# Dari screenshot lu:
#   kiri  = Telegram Dual / clone, ada badge biru
#   kanan = Telegram Ori
# Pilihan: "right" untuk ori, "left" untuk dual.
TELEGRAM_RESOLVER_PICK = "right"


# ============================================================
# BASIC HELPERS
# ============================================================

def now_tag():
    return datetime.now().strftime("%Y-%m-%d_%H-%M-%S")


DEBUG_DIR = os.path.join(DEBUG_ROOT, now_tag())
os.makedirs(DEBUG_DIR, exist_ok=True)


def log(msg):
    print(msg, flush=True)


def sleep(sec):
    time.sleep(sec)


def safe_name(text):
    s = re.sub(r"[^a-zA-Z0-9_.-]+", "_", str(text))
    return s.strip("_") or "item"


def save_text(name, content):
    path = os.path.join(DEBUG_DIR, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content or "")
    return path


def save_json(name, data):
    path = os.path.join(DEBUG_DIR, name)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return path


def adb_cmd(args, timeout=20, check=False):
    cmd = ["adb", "-s", DEVICE_SERIAL] + args
    p = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
    )
    if check and p.returncode != 0:
        raise RuntimeError(
            f"ADB failed:\nCMD: {' '.join(cmd)}\nSTDOUT: {p.stdout}\nSTDERR: {p.stderr}"
        )
    return p


def adb_shell(args, timeout=20, check=False):
    return adb_cmd(["shell"] + args, timeout=timeout, check=check)


def tap(x, y):
    adb_shell(["input", "tap", str(int(x)), str(int(y))], timeout=10)


def input_text(text):
    # adb input text butuh %s untuk spasi.
    safe = str(text).replace(" ", "%s")
    adb_shell(["input", "text", safe], timeout=10)


def ensure_device():
    log(f"[DEVICE] Cek device serial: {DEVICE_SERIAL}")
    p = adb_cmd(["get-state"], timeout=10)
    state = (p.stdout or "").strip()
    if state != "device":
        log("[ERROR] Device belum online.")
        log(f"stdout={p.stdout}")
        log(f"stderr={p.stderr}")
        sys.exit(1)
    log("[DEVICE] OK device connected.")


def connect_u2():
    log("[U2] Connect uiautomator2...")
    d = u2.connect_usb(DEVICE_SERIAL)
    try:
        d.screen_on()
    except Exception:
        pass
    log("[U2] Connected.")
    return d


def get_screen_size():
    p = adb_shell(["wm", "size"], timeout=10)
    out = (p.stdout or "").strip()
    m = re.search(r"Physical size:\s*(\d+)x(\d+)", out)
    if m:
        return int(m.group(1)), int(m.group(2))
    return 720, 1600


def take_screenshot(name):
    remote = f"/sdcard/{safe_name(name)}"
    local = os.path.join(DEBUG_DIR, safe_name(name))

    adb_shell(["screencap", "-p", remote], timeout=10)
    adb_cmd(["pull", remote, local], timeout=20)
    adb_shell(["rm", "-f", remote], timeout=10)

    return local


def current_package(d):
    try:
        return d.app_current().get("package", "")
    except Exception:
        return ""


# ============================================================
# NUMBER HELPERS
# ============================================================

def only_digits(text):
    return re.sub(r"\D+", "", str(text or ""))


def normalize_target_number(raw):
    """
    Output wajib +62xxxx.
    Accepted input:
      +62857xxxx
      62857xxxx
      0857xxxx
      857xxxx
    """
    if raw is None:
        raise ValueError("Nomor kosong")

    s = str(raw).strip()
    s = s.replace(" ", "").replace("-", "").replace("(", "").replace(")", "")

    if not s:
        raise ValueError("Nomor kosong")

    if s.startswith("+"):
        digits = only_digits(s)
        normalized = "+" + digits
    else:
        digits = only_digits(s)

        if digits.startswith("0"):
            normalized = "+62" + digits[1:]
        elif digits.startswith("62"):
            normalized = "+" + digits
        elif digits.startswith("8"):
            normalized = "+62" + digits
        else:
            # Default aman: anggap nomor lokal Indonesia tanpa 0
            normalized = "+62" + digits

    if not re.match(r"^\+62\d{8,15}$", normalized):
        raise ValueError(f"Format nomor tidak valid untuk t.me: {raw} -> {normalized}")

    return normalized


def normalize_target_numbers(numbers):
    result = []
    seen = set()

    for raw in numbers:
        number = normalize_target_number(raw)
        if number not in seen:
            seen.add(number)
            result.append(number)

    return result


def number_variants(number):
    """
    Variasi untuk dicoba di search Telegram share picker.
    """
    n = normalize_target_number(number)
    d = only_digits(n)

    variants = [
        n,                 # +62857xxxx
        d,                 # 62857xxxx
    ]

    if d.startswith("62"):
        variants.append("0" + d[2:])   # 0857xxxx
        variants.append(d[2:])         # 857xxxx

    # tail fallback
    if len(d) >= NUMBER_TAIL_CHECK_LEN:
        variants.append(d[-NUMBER_TAIL_CHECK_LEN:])

    # unique preserve order
    clean = []
    seen = set()
    for v in variants:
        if v and v not in seen:
            clean.append(v)
            seen.add(v)
    return clean


def tme_url_for_number(number):
    return f"https://t.me/{normalize_target_number(number)}"


def xml_digits(xml):
    return only_digits(xml or "")


def xml_has_number_tail(xml, number):
    d = only_digits(number)
    tail_len = min(NUMBER_TAIL_CHECK_LEN, len(d))
    tail = d[-tail_len:]
    return bool(tail and tail in xml_digits(xml))


# ============================================================
# FILE / MIME / MEDIASTORE
# ============================================================

def candidate_paths(path):
    paths = []

    def add(p):
        if p and p not in paths:
            paths.append(p)

    add(path)

    if path.startswith("/sdcard/"):
        add(path.replace("/sdcard/", "/storage/emulated/0/", 1))
        add(path.replace("/sdcard/", "/storage/self/primary/", 1))

    if path.startswith("/storage/emulated/0/"):
        add(path.replace("/storage/emulated/0/", "/sdcard/", 1))
        add(path.replace("/storage/emulated/0/", "/storage/self/primary/", 1))

    if path.startswith("/storage/self/primary/"):
        add(path.replace("/storage/self/primary/", "/sdcard/", 1))
        add(path.replace("/storage/self/primary/", "/storage/emulated/0/", 1))

    return paths


def phone_file_exists(path):
    q = shlex.quote(path)
    p = adb_cmd(["shell", f"ls -lah {q}"], timeout=10)

    out = (p.stdout or "").strip()
    err = (p.stderr or "").strip()

    log(f"[FILE-CHECK] cmd: adb -s {DEVICE_SERIAL} shell ls -lah {path}")
    log(f"[FILE-CHECK] returncode: {p.returncode}")

    if out:
        log(f"[FILE-CHECK] stdout: {out}")
    if err:
        log(f"[FILE-CHECK] stderr: {err}")

    return p.returncode == 0 and "No such file" not in out and "No such file" not in err


def resolve_phone_path(path):
    log("[FILE] Cek file di HP...")
    for p in candidate_paths(path):
        log(f"[FILE] Try: {p}")
        if phone_file_exists(p):
            log(f"[FILE] OK ditemukan: {p}")
            return p

    log("[ERROR] File tidak ditemukan di path kandidat:")
    for p in candidate_paths(path):
        log(f"  - {p}")
    sys.exit(1)


def guess_mime(path):
    mime, _ = mimetypes.guess_type(path)

    if mime:
        return mime

    ext = PurePosixPath(path).suffix.lower()

    fallback = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".mp4": "video/mp4",
        ".3gp": "video/3gpp",
        ".mov": "video/quicktime",
        ".mkv": "video/x-matroska",
        ".pdf": "application/pdf",
        ".txt": "text/plain",
        ".csv": "text/csv",
        ".doc": "application/msword",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".xls": "application/vnd.ms-excel",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".zip": "application/zip",
        ".rar": "application/vnd.rar",
        ".apk": "application/vnd.android.package-archive",
    }

    return fallback.get(ext, "application/octet-stream")


def choose_multi_mime(mimes):
    clean = [m for m in mimes if m and "/" in m]

    if not clean:
        return "*/*"

    if len(set(clean)) == 1:
        return clean[0]

    top_levels = set(m.split("/", 1)[0] for m in clean)

    if len(top_levels) == 1:
        top = list(top_levels)[0]
        if top in ("image", "video", "audio", "text"):
            return f"{top}/*"

    return "*/*"


def media_collections_for_mime(mime):
    cols = []

    if mime.startswith("image/"):
        cols.append("content://media/external/images/media")
    elif mime.startswith("video/"):
        cols.append("content://media/external/video/media")
    elif mime.startswith("audio/"):
        cols.append("content://media/external/audio/media")

    cols.append("content://media/external/file")
    return cols


def media_scan_file(path):
    log(f"[MEDIA] Scan file ke MediaStore: {path}")
    uri = "file://" + path
    cmd = f"am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d {shlex.quote(uri)}"
    p = adb_cmd(["shell", cmd], timeout=20)

    out = (p.stdout or "").strip()
    err = (p.stderr or "").strip()

    if out:
        log(f"[MEDIA] scan stdout: {out}")
    if err:
        log(f"[MEDIA] scan stderr: {err}")

    sleep(1.0)


def query_content_uri_for_file(path, mime):
    paths = candidate_paths(path)
    cols = media_collections_for_mime(mime)

    for collection_uri in cols:
        for pth in paths:
            where = f"_data='{pth}'"
            cmd = (
                f"content query "
                f"--uri {shlex.quote(collection_uri)} "
                f"--projection _id:_data:mime_type "
                f"--where {shlex.quote(where)}"
            )

            log(f"[MEDIA] Query: {collection_uri} WHERE {where}")
            p = adb_cmd(["shell", cmd], timeout=20)

            out = (p.stdout or "").strip()
            err = (p.stderr or "").strip()

            if err:
                log(f"[MEDIA] query stderr: {err}")

            if not out or "No result found" in out:
                continue

            log(f"[MEDIA] query stdout: {out}")

            m = re.search(r"_id=(\d+)", out)
            if not m:
                continue

            media_id = m.group(1)
            content_uri = f"{collection_uri}/{media_id}"
            log(f"[MEDIA] Content URI ditemukan: {content_uri}")
            return content_uri

    return None


def get_share_uri_for_file(path, mime):
    media_scan_file(path)

    content_uri = query_content_uri_for_file(path, mime)
    if content_uri:
        return content_uri

    fallback = "file://" + path
    log("[MEDIA] WARNING: Content URI tidak ketemu. Fallback ke file://")
    log(f"[MEDIA] Fallback URI: {fallback}")
    return fallback


def prepare_files(files):
    prepared = []

    for file_path in files:
        real_path = resolve_phone_path(file_path)
        mime = guess_mime(real_path)
        share_uri = get_share_uri_for_file(real_path, mime)

        prepared.append(
            {
                "input_path": file_path,
                "real_path": real_path,
                "mime": mime,
                "share_uri": share_uri,
            }
        )

    save_json("prepared_files.json", prepared)
    return prepared


# ============================================================
# UI HELPERS
# ============================================================

def dump_xml(d, name="screen.xml"):
    try:
        xml = d.dump_hierarchy(compressed=False)
    except Exception as e:
        xml = f"<!-- dump failed: {e} -->"

    save_text(name, xml)
    return xml


def parse_bounds(bounds):
    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", bounds or "")
    if not m:
        return None

    x1, y1, x2, y2 = map(int, m.groups())
    return x1, y1, x2, y2


def tap_node_center(node):
    b = parse_bounds(node.attrib.get("bounds", ""))
    if not b:
        return False

    x1, y1, x2, y2 = b
    tap((x1 + x2) / 2, (y1 + y2) / 2)
    return True


def click_by_xml_text(d, pattern, name="click_by_xml.xml", exact=False):
    xml = dump_xml(d, name)

    try:
        root = ET.fromstring(xml)
    except Exception:
        return False

    regex = re.compile(pattern, re.I)
    candidates = []

    for node in root.iter("node"):
        text = node.attrib.get("text", "") or ""
        desc = node.attrib.get("content-desc", "") or ""
        clickable = node.attrib.get("clickable", "") == "true"
        enabled = node.attrib.get("enabled", "") == "true"
        hay = f"{text} {desc}".strip()

        if not hay:
            continue

        if exact:
            matched = hay.lower() == pattern.lower()
        else:
            matched = bool(regex.search(hay))

        if matched and enabled:
            candidates.append((clickable, node, hay))

    candidates.sort(key=lambda x: 0 if x[0] else 1)

    for _, node, hay in candidates:
        log(f"[UI] XML tap match: {hay}")
        if tap_node_center(node):
            return True

    return False


def click_selector(d, pattern, timeout=2):
    try:
        obj = d(textMatches=pattern)
        if obj.exists(timeout=timeout):
            log(f"[UI] Click textMatches: {pattern}")
            obj.click()
            return True
    except Exception:
        pass

    try:
        obj = d(descriptionMatches=pattern)
        if obj.exists(timeout=timeout):
            log(f"[UI] Click descMatches: {pattern}")
            obj.click()
            return True
    except Exception:
        pass

    return click_by_xml_text(d, pattern, name="fallback_click.xml")


def click_any(d, patterns, timeout_each=1):
    for p in patterns:
        if click_selector(d, p, timeout=timeout_each):
            return True
    return False


def ui_set_text_to_first_edittext(d, text):
    try:
        edit = d(className="android.widget.EditText")
        if edit.exists(timeout=1):
            edit.click()
            sleep(0.2)
            try:
                edit.set_text("")
            except Exception:
                pass
            sleep(0.2)
            edit.set_text(text)
            return True
    except Exception as e:
        log(f"[UI] set_text EditText gagal: {e}")

    return False


def clear_possible_text():
    adb_shell(["input", "keyevent", "KEYCODE_CTRL_A"], timeout=10)
    sleep(0.2)
    adb_shell(["input", "keyevent", "KEYCODE_DEL"], timeout=10)
    sleep(0.2)


def go_home():
    adb_shell(["input", "keyevent", "KEYCODE_HOME"], timeout=10)
    sleep(1.0)


def close_all_tabs(d):
    log("[RESET] Buka Recent Apps untuk close all tabs/apps.")
    adb_shell(["input", "keyevent", "KEYCODE_APP_SWITCH"], timeout=10)
    sleep(1.2)

    clicked = click_any(
        d,
        [
            r"(?i).*(close all|clear all).*",
            r"(?i).*(tutup semua|hapus semua|bersihkan semua).*",
            r"(?i).*(tutup|hapus).*",
        ],
        timeout_each=1,
    )

    if clicked:
        log("[RESET] Tombol close all ketemu dan diklik.")
        sleep(1.0)
    else:
        log("[RESET] Tombol close all tidak ketemu. Lanjut Home.")

    adb_shell(["input", "keyevent", "KEYCODE_HOME"], timeout=10)
    sleep(1.0)


# ============================================================
# DEEP LINK CHECK
# ============================================================

def choose_telegram_from_resolver_xml(d, tag="resolver"):
    """
    Khusus layar Android resolver / Open with yang menampilkan:
      Telegram Dual  |  Telegram Ori

    Karena dua-duanya sama-sama text 'Telegram', jangan click first match.
    Kita dump XML, cari semua node Telegram, group berdasarkan posisi X,
    lalu pilih kiri/kanan sesuai TELEGRAM_RESOLVER_PICK.
    """
    log("[RESOLVER] Scan semua pilihan Telegram dari XML, bukan klik first match.")

    xml = dump_xml(d, f"{tag}_telegram_resolver_scan.xml")
    take_screenshot(f"{tag}_telegram_resolver_scan.png")

    try:
        root = ET.fromstring(xml)
    except Exception as e:
        log(f"[RESOLVER] Gagal parse resolver XML: {e}")
        return False

    w, h = get_screen_size()
    raw = []

    for node in root.iter("node"):
        text = (node.attrib.get("text", "") or "").strip()
        desc = (node.attrib.get("content-desc", "") or "").strip()
        cls = (node.attrib.get("class", "") or "").strip()
        enabled = node.attrib.get("enabled", "") == "true"
        clickable = node.attrib.get("clickable", "") == "true"

        hay = f"{text} {desc}".strip()
        if not hay or not enabled:
            continue

        if "telegram" not in hay.lower():
            continue

        b = parse_bounds(node.attrib.get("bounds", ""))
        if not b:
            continue

        x1, y1, x2, y2 = b
        cx = int((x1 + x2) / 2)
        cy = int((y1 + y2) / 2)
        bw = x2 - x1
        bh = y2 - y1
        area = bw * bh

        # Resolver ada di bawah. Ini buat skip match aneh di area atas.
        if cy < int(h * 0.45):
            continue

        # Skip node terlalu kecil/noise.
        if bw < 8 or bh < 8:
            continue

        raw.append({
            "text": text,
            "desc": desc,
            "class": cls,
            "clickable": clickable,
            "bounds": b,
            "cx": cx,
            "cy": cy,
            "area": area,
        })

    if not raw:
        log("[RESOLVER] Tidak ada node Telegram di XML resolver.")
        return False

    # Group berdasarkan X supaya node icon/label yang sama tidak dihitung dobel.
    raw.sort(key=lambda item: (item["cx"], item["cy"]))

    groups = []
    for cand in raw:
        matched_group = None

        for group in groups:
            if abs(cand["cx"] - group["cx"]) <= int(w * 0.10):
                matched_group = group
                break

        score = cand["area"] + (1000000 if cand["clickable"] else 0)

        if matched_group is None:
            cand["score"] = score
            groups.append(cand)
        else:
            # Ambil node terbaik dalam 1 kolom: clickable/larger bounds lebih aman.
            if score > matched_group.get("score", 0):
                cand["score"] = score
                matched_group.update(cand)

    groups.sort(key=lambda item: item["cx"])

    log("[RESOLVER] Kandidat Telegram resolver:")
    for idx, g in enumerate(groups, start=1):
        log(
            f"  #{idx} x={g['cx']} y={g['cy']} "
            f"text='{g['text']}' desc='{g['desc']}' "
            f"class={g['class']} clickable={g['clickable']} bounds={g['bounds']}"
        )

    if (
        REQUIRE_TWO_TELEGRAM_OPTIONS_FOR_ORI
        and TELEGRAM_RESOLVER_PICK.lower() == "right"
        and len(groups) < 2
    ):
        log("[RESOLVER] Ori kanan tidak terlihat. Cuma ada 1 Telegram candidate.")
        log("[RESOLVER] Tidak klik Telegram supaya tidak masuk Dual/user95.")
        return False

    if TELEGRAM_RESOLVER_PICK.lower() == "left":
        chosen = groups[0]
    else:
        chosen = groups[-1]

    x = chosen["cx"]
    y = chosen["cy"]

    # Kalau yang kebaca cuma label kecil di bawah icon,
    # tap sedikit ke atas supaya kena area icon/card Telegram.
    x1, y1, x2, y2 = chosen["bounds"]
    if (y2 - y1) < 70:
        y = max(int(h * 0.50), y - int(h * 0.045))

    log(
        f"[RESOLVER] Pilih Telegram {TELEGRAM_RESOLVER_PICK.upper()} "
        f"tap={x},{y} bounds={chosen['bounds']}"
    )

    tap(x, y)
    sleep(1.2)
    return True


def maybe_choose_telegram_from_resolver(d, tag="resolver"):
    log("[RESOLVER] Cek apakah muncul pilihan Telegram / Open with.")

    pkg = current_package(d)
    log(f"[RESOLVER] Current package: {pkg}")

    # Kalau sudah Telegram, tetap validasi user-nya dulu.
    # Karena package ori dan dual bisa sama-sama org.telegram.messenger.web,
    # yang bedain adalah foreground user: u0 / u95.
    if "telegram" in (pkg or "").lower():
        if REQUIRE_FOREGROUND_ANDROID_USER:
            fg_user = current_foreground_android_user()
            log(f"[RESOLVER] Foreground Android user saat sudah Telegram: {fg_user}")

            if fg_user is not None and str(fg_user) != str(ANDROID_USER):
                log(
                    f"[RESOLVER] SALAH USER. Expected u{ANDROID_USER}, "
                    f"tapi kebuka u{fg_user}. Stop supaya tidak pakai Telegram Dual."
                )

                try:
                    adb_shell(
                        ["am", "force-stop", "--user", str(fg_user), TELEGRAM_PACKAGE],
                        timeout=10,
                    )
                except Exception:
                    pass

                go_home()
                return False

        log("[RESOLVER] Sudah masuk Telegram user yang benar.")
        return True

    dump_xml(d, f"{tag}_after_intent.xml")
    take_screenshot(f"{tag}_after_intent.png")

    clicked = choose_telegram_from_resolver_xml(d, tag=tag)

    if clicked:
        log("[RESOLVER] Telegram pilihan resolver sudah ditap.")
        sleep(1.0)

        just_once_clicked = click_any(
            d,
            [
                r"(?i).*(just once|only once).*",
                r"(?i).*(hanya sekali|sekali saja).*",
            ],
            timeout_each=1,
        )

        if just_once_clicked:
            log("[RESOLVER] Just once diklik.")
        else:
            log("[RESOLVER] Just once tidak ketemu, cek apakah sudah masuk Telegram.")

        sleep(2.0)

        pkg = current_package(d)
        log(f"[RESOLVER] Package setelah pilih Telegram: {pkg}")

        if REQUIRE_FOREGROUND_ANDROID_USER:
            fg_user = current_foreground_android_user()
            log(f"[RESOLVER] Foreground Android user setelah pilih Telegram: {fg_user}")

            if fg_user is not None and str(fg_user) != str(ANDROID_USER):
                log(
                    f"[RESOLVER] SALAH USER. Expected u{ANDROID_USER}, "
                    f"tapi kebuka u{fg_user}. Stop supaya tidak pakai Telegram Dual."
                )

                try:
                    adb_shell(
                        ["am", "force-stop", "--user", str(fg_user), TELEGRAM_PACKAGE],
                        timeout=10,
                    )
                except Exception:
                    pass

                go_home()
                return False

        if "telegram" in (pkg or "").lower():
            log("[RESOLVER] Berhasil masuk Telegram user yang benar.")
            return True

        sleep(1.0)
        pkg = current_package(d)
        log(f"[RESOLVER] Package retry: {pkg}")

        if "telegram" in (pkg or "").lower():
            log("[RESOLVER] Berhasil masuk Telegram setelah retry.")
            return True

    pkg = current_package(d)
    if "telegram" in (pkg or "").lower():
        if REQUIRE_FOREGROUND_ANDROID_USER:
            fg_user = current_foreground_android_user()
            log(f"[RESOLVER] Foreground Android user cek akhir: {fg_user}")

            if fg_user is not None and str(fg_user) != str(ANDROID_USER):
                log(
                    f"[RESOLVER] SALAH USER di cek akhir. Expected u{ANDROID_USER}, actual u{fg_user}."
                )
                go_home()
                return False

        log("[RESOLVER] Setelah cek akhir, ternyata sudah di Telegram user yang benar.")
        return True

    log("[RESOLVER] Telegram ori tidak kepilih dari resolver.")
    take_screenshot(f"{tag}_telegram_not_selected.png")
    return False


def has_no_account_text(text):
    low = (text or "").lower()
    patterns = [
        "there is no telegram account with this phone number",
        "no telegram account with this phone number",
        "this phone number is not registered",
        "tidak ada akun telegram",
        "nomor telepon ini tidak",
        "akun telegram dengan nomor",
    ]
    return any(p in low for p in patterns)


def has_no_account_message(xml):
    return has_no_account_text(xml)


def get_toast_text(d, timeout=0.1):
    try:
        return d.toast.get_message(timeout=timeout, default="") or ""
    except TypeError:
        try:
            return d.toast.get_message(timeout=timeout) or ""
        except Exception:
            return ""
    except Exception:
        return ""


def reset_toast_watcher(d):
    try:
        d.toast.reset()
    except Exception:
        pass


def is_chat_room_xml(xml):
    """
    Chat room Telegram yang bener harus punya input message + action chat.
    Jangan cuma cari kata 'message', karena home/list juga bisa punya 'Messages notification'.
    """
    low = (xml or "").lower()

    input_markers = [
        'text="message"',
        'text="pesan"',
        'content-desc="message"',
        'content-desc="pesan"',
        "write a message",
        "type a message",
    ]

    action_markers = [
        "attach",
        "lampirkan",
        "emoji",
        "voice message",
        "send message",
    ]

    has_input = any(m in low for m in input_markers)
    has_action = any(m in low for m in action_markers)

    return has_input and has_action


def is_telegram_home_or_contact_list_xml(xml):
    low = (xml or "").lower()

    home_markers = [
        "search chats",
        "your contacts on telegram",
        "add your birthday",
        "new message",
        "post story",
        'text="chats"',
        'text="contacts"',
        'text="settings"',
    ]

    return any(m in low for m in home_markers) and not is_chat_room_xml(xml)


def adb_text(args, timeout=15):
    p = adb_cmd(args, timeout=timeout)
    return (p.stdout or "") + ("\n" + p.stderr if p.stderr else "")


def adb_shell_text(args, timeout=15):
    p = adb_shell(args, timeout=timeout)
    return (p.stdout or "") + ("\n" + p.stderr if p.stderr else "")

def current_foreground_android_user():
    """
    Ambil user aktif dari dumpsys.
    Contoh yang dicari:
      u0 org.telegram.messenger.web/...
      u95 org.telegram.messenger.web/...
    """
    data = ""
    try:
        data += adb_shell_text(["dumpsys", "window"], timeout=15)
    except Exception:
        pass

    try:
        data += "\n" + adb_shell_text(["dumpsys", "activity", "activities"], timeout=15)
    except Exception:
        pass

    candidates = []

    for line in data.splitlines():
        if TELEGRAM_PACKAGE not in line:
            continue

        m = re.search(r"\bu(\d+)\s+" + re.escape(TELEGRAM_PACKAGE), line)
        if m:
            candidates.append(m.group(1))

    if candidates:
        return candidates[0]

    return None

def force_stop_telegram_debug():
    if not FORCE_STOP_BEFORE_EACH_PROBE:
        return

    log(f"[DEBUG] force-stop Telegram user={ANDROID_USER} package={TELEGRAM_PACKAGE}")
    adb_shell(["am", "force-stop", "--user", str(ANDROID_USER), TELEGRAM_PACKAGE], timeout=10)
    sleep(0.8)


def dump_activity_debug(tag):
    """
    Simpan dan print activity/window state.
    Ini buat buktiin Telegram sedang di activity apa setelah intent.
    """
    win = adb_shell_text(["dumpsys", "window"], timeout=15)
    act = adb_shell_text(["dumpsys", "activity", "activities"], timeout=15)

    save_text(f"{tag}_dumpsys_window.txt", win)
    save_text(f"{tag}_dumpsys_activity.txt", act)

    interesting = []

    for line in win.splitlines():
        low = line.lower()
        if "mcurrentfocus" in low or "mfocusedapp" in low or "focusedwindow" in low:
            interesting.append(line.strip())

    for line in act.splitlines():
        low = line.lower()
        if "mresumedactivity" in low or "topresumedactivity" in low or "hist #0" in low:
            interesting.append(line.strip())

    log("[STATE] Activity/window:")
    if interesting:
        for line in interesting[:20]:
            log(f"  {line}")
    else:
        log("  Tidak ada line focus/resumed yang kebaca.")


def dump_visible_text_debug(d, tag, number):
    """
    Print semua text/content-desc yang kelihatan di XML.
    Ini penting buat lihat sebenarnya layar Telegram ada di mana:
    - home/list chat
    - chat room lama
    - profile/card
    - error/snackbar
    """
    xml = dump_xml(d, f"{tag}_visible.xml")
    take_screenshot(f"{tag}_visible.png")

    save_text(f"{tag}_raw.xml", xml)

    try:
        root = ET.fromstring(xml)
    except Exception as e:
        log(f"[VISIBLE] XML parse gagal: {e}")
        return xml

    items = []
    for node in root.iter("node"):
        text = (node.attrib.get("text", "") or "").strip()
        desc = (node.attrib.get("content-desc", "") or "").strip()
        cls = (node.attrib.get("class", "") or "").strip()
        bounds = node.attrib.get("bounds", "")

        if text or desc:
            items.append({
                "text": text,
                "desc": desc,
                "class": cls,
                "bounds": bounds,
            })

    save_json(f"{tag}_visible_items.json", items)

    dnum = only_digits(number)
    tail = dnum[-NUMBER_TAIL_CHECK_LEN:]

    log(f"[VISIBLE] Tail target yang dicari: {tail}")
    log(f"[VISIBLE] Total visible text/desc nodes: {len(items)}")
    log("[VISIBLE] 40 item pertama:")

    for idx, item in enumerate(items[:40], start=1):
        log(
            f"  #{idx} text='{item['text']}' "
            f"desc='{item['desc']}' "
            f"class={item['class']} bounds={item['bounds']}"
        )

    if tail and tail in only_digits(xml):
        log("[VISIBLE] RESULT: tail nomor ADA di XML.")
    else:
        log("[VISIBLE] RESULT: tail nomor TIDAK ADA di XML.")

    if has_no_account_message(xml):
        log("[VISIBLE] RESULT: no-account message ADA di XML.")
    else:
        log("[VISIBLE] RESULT: no-account message TIDAK ADA di XML.")

    return xml


def collect_logcat_debug(tag):
    """
    Ambil logcat setelah intent.
    Kalau toast/snackbar Telegram tidak masuk XML, kadang ada jejak di logcat.
    """
    out = adb_text(["logcat", "-d", "-t", "600"], timeout=15)
    save_text(f"{tag}_logcat.txt", out)

    keywords = [
        "telegram",
        "t.me",
        "resolve",
        "phone",
        "number",
        "toast",
        "url",
        "intent",
        "deep",
    ]

    lines = []
    for line in out.splitlines():
        low = line.lower()
        if any(k in low for k in keywords):
            lines.append(line)

    save_text(f"{tag}_logcat_filtered.txt", "\n".join(lines))

    log(f"[LOGCAT] Filtered lines: {len(lines)}")
    for line in lines[-40:]:
        log(f"  {line}")


def deeplink_candidates(number):
    n = normalize_target_number(number)
    d = only_digits(n)

    return [
        f"https://t.me/+{d}",
        f"https://t.me/%2B{d}",
        f"https://telegram.me/+{d}",
        f"https://telegram.me/%2B{d}",
        f"tg://resolve?phone={d}",
        f"tg://resolve?phone=+{d}",
    ]


def run_one_deeplink_probe(d, number, url, use_package):
    number = normalize_target_number(number)
    tag = f"probe_{safe_name(number)}_{safe_name(url)}_{'pkg' if use_package else 'nopkg'}"

    log("")
    log("=" * 80)
    log(f"[PROBE] number={number}")
    log(f"[PROBE] url={url}")
    log(f"[PROBE] use_package={use_package}")
    log("=" * 80)

    force_stop_telegram_debug()
    go_home()

    reset_toast_watcher(d)
    adb_text(["logcat", "-c"], timeout=10)

    args = [
        "am", "start",
        "--user", str(ANDROID_USER),
        "-a", "android.intent.action.VIEW",
        "-d", url,
    ]

    if use_package:
        args += ["-p", TELEGRAM_PACKAGE]

    log(f"[PROBE] adb shell {' '.join(args)}")

    p = adb_shell(args, timeout=30)
    log("[PROBE] stdout:")
    log((p.stdout or "").strip())

    if (p.stderr or "").strip():
        log("[PROBE] stderr:")
        log((p.stderr or "").strip())

    sleep(0.35)

    resolver_ok = maybe_choose_telegram_from_resolver(d, tag=tag)

    if not resolver_ok:
        log("[PROBE_RESULT] RESOLVER_FAILED_OR_ORI_NOT_VISIBLE")
        return "resolver_failed_or_ori_not_visible"

    fg_user = current_foreground_android_user()
    log(f"[PROBE] Foreground Android user after resolver: {fg_user}")

    if REQUIRE_FOREGROUND_ANDROID_USER and fg_user is not None and str(fg_user) != str(ANDROID_USER):
        log(f"[PROBE_RESULT] WRONG_ANDROID_USER expected=u{ANDROID_USER} actual=u{fg_user}")
        return "wrong_android_user"

    final_xml = ""

    for idx, delay in enumerate(DEEPLINK_CHECK_DELAYS, start=1):
        sleep(delay)

        pkg = current_package(d)
        log(f"[PROBE] check #{idx} delay={delay}s package={pkg}")

        toast_text = get_toast_text(d, timeout=0.15)
        if toast_text:
            log(f"[TOAST] {toast_text}")

        if has_no_account_text(toast_text):
            log("[PROBE_RESULT] NO_ACCOUNT_MESSAGE_DETECTED_FROM_TOAST")
            return "no_account_message"

        xml = dump_visible_text_debug(d, f"{tag}_check_{idx}", number)
        final_xml = xml

        if has_no_account_message(xml):
            log("[PROBE_RESULT] NO_ACCOUNT_MESSAGE_DETECTED_FROM_XML")
            return "no_account_message"

        if xml_has_number_tail(xml, number) and is_chat_room_xml(xml):
            log("[PROBE_RESULT] NUMBER_TAIL_VISIBLE_AND_CHAT_OPENED")
            return "number_tail_visible"

        if is_telegram_home_or_contact_list_xml(xml):
            log("[PROBE] Telegram masih di home/contact list, bukan chat target.")

    # Jangan anggap home Telegram sebagai chat.
    if is_telegram_home_or_contact_list_xml(final_xml):
        log("[PROBE_RESULT] TARGET_NOT_OPENED_STILL_HOME")
        return "target_not_opened"

    if is_chat_room_xml(final_xml):
        log("[PROBE_RESULT] CHAT_OPENED_BUT_NUMBER_NOT_VISIBLE")
        return "chat_opened_but_number_not_visible"

    log("[PROBE_RESULT] TELEGRAM_OPENED_BUT_NOT_TARGET_CHAT")
    return "telegram_opened_but_not_target_chat"


def run_deeplink_debug_only(d):
    results = []

    numbers = normalize_target_numbers(TARGET_NUMBERS)

    for number in numbers:
        number_done = False
        candidates = deeplink_candidates(number)[:MAX_DEEPLINK_ATTEMPTS_PER_NUMBER]

        for attempt_idx, url in enumerate(candidates, start=1):
            for use_package in DEEPLINK_TEST_WITH_PACKAGE:
                log(f"[PROBE] Attempt {attempt_idx}/{MAX_DEEPLINK_ATTEMPTS_PER_NUMBER} untuk {number}")

                result = run_one_deeplink_probe(d, number, url, use_package)

                results.append({
                    "number": number,
                    "url": url,
                    "use_package": use_package,
                    "attempt": attempt_idx,
                    "result": result,
                })

                save_json("deeplink_probe_partial.json", results)

                if result == "number_tail_visible":
                    log(f"[PROBE] SUCCESS untuk {number} pakai url={url}")
                    number_done = True
                    break

                if STOP_NUMBER_ON_NO_ACCOUNT and result == "no_account_message":
                    log(f"[PROBE] NO ACCOUNT untuk {number}. Stop nomor ini, lanjut nomor berikutnya.")
                    number_done = True
                    break

                if result == "wrong_android_user":
                    log(f"[PROBE] Salah Android user untuk {number}. Stop nomor ini.")
                    number_done = True
                    break

                if result == "resolver_failed_or_ori_not_visible":
                    log(f"[PROBE] Resolver gagal / ori tidak terlihat untuk {number}. Stop attempt ini.")
                    break

                if (
                    SKIP_NUMBER_WHEN_TARGET_NOT_OPENED
                    and attempt_idx >= MAX_DEEPLINK_ATTEMPTS_PER_NUMBER
                ):
                    log(f"[PROBE] Max attempt {MAX_DEEPLINK_ATTEMPTS_PER_NUMBER} tercapai untuk {number}. Skip nomor ini.")
                    number_done = True
                    break

            if number_done:
                break

    save_json("deeplink_probe_results.json", results)

    log("")
    log("=" * 80)
    log("[DEEPLINK DEBUG SUMMARY]")
    for r in results:
        log(
            f"{r['result']} | attempt={r['attempt']} | "
            f"package={r['use_package']} | {r['number']} | {r['url']}"
        )
    log(f"[DEBUG] Debug tersimpan di: {DEBUG_DIR}")
    log("=" * 80)

def open_chat_by_tme(d, number):
    """
    Return: (ok: bool, reason: str)
    """
    number = normalize_target_number(number)
    tag = safe_name(number)
    url = tme_url_for_number(number)

    log("")
    log("-" * 80)
    log(f"[LINK] Buka chat via t.me: {url}")
    log("-" * 80)

    go_home()

    p = adb_shell(
        [
            "am", "start",
            "-a", "android.intent.action.VIEW",
            "-d", url,
            "-p", TELEGRAM_PACKAGE,
        ],
        timeout=30,
    )

    out = (p.stdout or "").strip()
    err = (p.stderr or "").strip()

    if out:
        log(f"[LINK] stdout: {out}")
    if err:
        log(f"[LINK] stderr: {err}")

    sleep(1.5)

    maybe_choose_telegram_from_resolver(d, tag=f"open_link_{tag}")

    # Loop cek karena toast error bisa muncul telat dan cepat hilang.
    last_xml = ""
    for i in range(1, 9):
        sleep(0.7)

        pkg = current_package(d)
        xml = dump_xml(d, f"open_link_check_{tag}_{i}.xml")
        take_screenshot(f"open_link_check_{tag}_{i}.png")
        last_xml = xml

        log(f"[LINK] Check #{i} package={pkg}")

        if has_no_account_message(xml):
            log("[LINK] Terdeteksi toast/snackbar: There is no Telegram account with this phone number.")
            return False, "no_telegram_account"

        if "telegram" not in (pkg or "").lower():
            log("[LINK] Belum di package Telegram.")
            maybe_choose_telegram_from_resolver(d, tag=f"open_link_retry_{tag}_{i}")
            continue

        if is_chat_room_xml(xml):
            if REQUIRE_NUMBER_VISIBLE_AFTER_OPEN:
                if xml_has_number_tail(xml, number):
                    log("[LINK] Chat room kebuka dan tail nomor terlihat. Valid.")
                    return True, "chat_opened_number_visible"

                log("[LINK] Chat room terlihat, tapi tail nomor belum terlihat. Tahan dulu supaya tidak salah kirim.")
                continue

            log("[LINK] Chat room kebuka.")
            return True, "chat_opened"

    # Kalau sampai sini, jangan kirim.
    save_text(f"open_link_last_xml_{tag}.xml", last_xml)
    log("[LINK] Tidak bisa memastikan chat target kebuka. Skip nomor ini.")
    return False, "cannot_confirm_chat_opened"


# ============================================================
# SHARE INTENT
# ============================================================

def start_share_files_intent(prepared_files):
    """
    Kirim semua prepared_files dalam 1 intent.
    Untuk 1 file: ACTION_SEND.
    Untuk >1 file: ACTION_SEND_MULTIPLE batch-first.
    """
    if not prepared_files:
        raise ValueError("prepared_files kosong")

    if len(prepared_files) == 1:
        item = prepared_files[0]
        log("[INTENT] Start ACTION_SEND single file khusus Telegram.")
        log(f"[INTENT] File: {item['real_path']}")
        log(f"[INTENT] MIME: {item['mime']}")
        log(f"[INTENT] URI : {item['share_uri']}")

        args = [
            "am", "start",
            "-a", "android.intent.action.SEND",
            "-t", item["mime"],
            "-p", TELEGRAM_PACKAGE,
            "--grant-read-uri-permission",
            "--eu", "android.intent.extra.STREAM", item["share_uri"],
        ]

        p = adb_shell(args, timeout=30)
    else:
        uris = [x["share_uri"] for x in prepared_files]
        mimes = [x["mime"] for x in prepared_files]
        multi_mime = choose_multi_mime(mimes)

        log("[INTENT] Start ACTION_SEND_MULTIPLE batch khusus Telegram.")
        log(f"[INTENT] Total files: {len(prepared_files)}")
        log(f"[INTENT] Multi MIME: {multi_mime}")
        log(f"[INTENT] Package: {TELEGRAM_PACKAGE}")
        log("[INTENT] NOTE: adb am SEND_MULTIPLE repeat EXTRA_STREAM bisa tergantung device/Telegram.")

        args = [
            "am", "start",
            "-a", "android.intent.action.SEND_MULTIPLE",
            "-t", multi_mime,
            "-p", TELEGRAM_PACKAGE,
            "--grant-read-uri-permission",
        ]

        for i, item in enumerate(prepared_files, start=1):
            log(f"[INTENT] File #{i}: {item['real_path']}")
            log(f"[INTENT] URI  #{i}: {item['share_uri']}")
            log(f"[INTENT] MIME #{i}: {item['mime']}")
            args += ["--eu", "android.intent.extra.STREAM", item["share_uri"]]

        p = adb_shell(args, timeout=30)

    log("[INTENT] stdout:")
    log((p.stdout or "").strip())

    if (p.stderr or "").strip():
        log("[INTENT] stderr:")
        log((p.stderr or "").strip())

    sleep(2.5)


# ============================================================
# TARGET PICKER BY NUMBER
# ============================================================

def looks_like_share_ready(xml):
    low = (xml or "").lower()
    markers = [
        "share in ",
        "bagikan ke ",
        "add a caption",
        "caption",
        "send selected",
        "send photo",
        "send video",
        "send file",
        "photo to",
        "video to",
    ]
    return any(m in low for m in markers)


def open_telegram_share_search(d, tag):
    log("[TG] Coba buka search recipient di Telegram share picker.")

    # Kalau sudah ada search field, langsung ok.
    xml = dump_xml(d, f"{tag}_before_open_search.xml")
    if re.search(r"search|cari|recipient|penerima", xml, re.I):
        log("[TG] Marker search/recipient sudah terlihat.")
        return True

    clicked = click_any(
        d,
        [
            r"(?i).*(search|cari).*",
            r"(?i).*(search contacts|search recipients|recipient).*",
        ],
        timeout_each=1,
    )

    if clicked:
        log("[TG] Search recipient diklik.")
        sleep(0.8)
        return True

    w, h = get_screen_size()
    fallback_points = [
        (int(w * 0.90), int(h * 0.07)),
        (int(w * 0.82), int(h * 0.07)),
        (int(w * 0.50), int(h * 0.09)),
    ]

    for idx, (x, y) in enumerate(fallback_points, start=1):
        log(f"[TG] Fallback tap search area #{idx}: {x},{y}")
        tap(x, y)
        sleep(0.8)

        xml2 = dump_xml(d, f"{tag}_after_search_fallback_{idx}.xml")
        if re.search(r"search|cari|recipient|penerima", xml2, re.I):
            return True

    log("[TG] Search tidak terdeteksi, lanjut coba input langsung.")
    return True


def type_search_text(d, text, tag):
    log(f"[TG] Input search recipient: {text}")

    # Prioritas u2.set_text, lebih aman untuk karakter '+'
    if ui_set_text_to_first_edittext(d, text):
        sleep(1.8)
        dump_xml(d, f"{tag}_after_u2_type_{safe_name(text)}.xml")
        take_screenshot(f"{tag}_after_u2_type_{safe_name(text)}.png")
        return True

    clear_possible_text()
    input_text(text)
    sleep(1.8)
    dump_xml(d, f"{tag}_after_adb_type_{safe_name(text)}.xml")
    take_screenshot(f"{tag}_after_adb_type_{safe_name(text)}.png")
    return True


def find_global_search_top(root):
    global_top = None

    for node in root.iter("node"):
        text = (node.attrib.get("text", "") or node.attrib.get("content-desc", "") or "").strip()
        if text.lower() in ("global search", "pencarian global"):
            b = parse_bounds(node.attrib.get("bounds", ""))
            if b:
                global_top = b[1] if global_top is None else min(global_top, b[1])

    return global_top


def select_number_result_from_xml(d, number, tag):
    xml = dump_xml(d, f"{tag}_select_number_result.xml")
    take_screenshot(f"{tag}_select_number_result.png")

    try:
        root = ET.fromstring(xml)
    except Exception as e:
        log(f"[TG] Gagal parse XML result: {e}")
        return False

    w, h = get_screen_size()
    global_top = find_global_search_top(root)
    target_tail = only_digits(number)[-NUMBER_TAIL_CHECK_LEN:]

    candidates = []

    for node in root.iter("node"):
        text = (node.attrib.get("text", "") or "").strip()
        desc = (node.attrib.get("content-desc", "") or "").strip()
        cls = (node.attrib.get("class", "") or "").strip()
        enabled = node.attrib.get("enabled", "") == "true"
        hay = f"{text} {desc}".strip()

        if not hay or not enabled:
            continue

        if "EditText" in cls:
            continue

        b = parse_bounds(node.attrib.get("bounds", ""))
        if not b:
            continue

        x1, y1, x2, y2 = b

        if y2 < int(h * 0.08):
            continue

        if global_top is not None and y1 >= global_top:
            # Untuk safety, skip Global Search.
            continue

        if y1 > int(h * 0.70):
            continue

        hay_digits = only_digits(hay)
        if target_tail and target_tail in hay_digits:
            candidates.append((y1, y2, x1, x2, hay, cls, b))

    if candidates:
        candidates.sort(key=lambda item: item[0])
        y1, y2, x1, x2, hay, cls, b = candidates[0]

        row_y = int((y1 + y2) / 2)
        row_x = int(w * 0.50)

        log(f"[TG] Tap result row nomor: '{hay}' class={cls} bounds={b} tap={row_x},{row_y}")
        tap(row_x, row_y)
        sleep(1.8)
        return True

    if ALLOW_UNSAFE_FIRST_RESULT_FALLBACK:
        row_x = int(w * 0.50)
        row_y = int(h * 0.16)
        log(f"[TG] WARNING fallback first result aktif. Tap: {row_x},{row_y}")
        tap(row_x, row_y)
        sleep(1.8)
        return True

    log("[TG] Tidak ada result lokal yang jelas mengandung tail nomor. Tidak tap fallback supaya tidak salah target.")
    return False


def select_target_number_in_share_picker(d, number):
    number = normalize_target_number(number)
    tag = f"share_picker_{safe_name(number)}"

    log("[TG] Select target di Telegram share picker pakai nomor.")

    xml0 = dump_xml(d, f"{tag}_initial.xml")
    take_screenshot(f"{tag}_initial.png")

    # Bisa jadi Telegram langsung masuk preview/send bar.
    if looks_like_share_ready(xml0):
        log("[TG] Share UI sudah terlihat ready / recipient kemungkinan sudah kepilih.")
        return True

    open_telegram_share_search(d, tag)

    for variant in number_variants(number):
        type_search_text(d, variant, tag)

        xml = dump_xml(d, f"{tag}_after_search_variant_{safe_name(variant)}.xml")

        if has_no_account_message(xml):
            log("[TG] Search recipient memunculkan no account. Skip.")
            return False

        if looks_like_share_ready(xml):
            log("[TG] Setelah search, share UI sudah ready.")
            return True

        if select_number_result_from_xml(d, number, tag):
            log("[TG] Result nomor berhasil diklik.")
            sleep(1.0)

            xml_after = dump_xml(d, f"{tag}_after_select.xml")
            take_screenshot(f"{tag}_after_select.png")

            if has_no_account_message(xml_after):
                log("[TG] Setelah klik result muncul no account. Skip.")
                return False

            return True

        log(f"[TG] Variant belum ketemu: {variant}")

    log("[TG] Semua variant nomor gagal ditemukan di share picker.")
    return False


# ============================================================
# FINAL SEND BUTTON
# ============================================================

def click_share_in_chats_button(d, tag):
    """
    Klik tombol Telegram dari WEditor:
      text: Share in 1 chat / Share in 2 chats / Share in N chats
    """
    log("[TG] Cari tombol Share in N chats.")

    patterns = [
        r"(?i)^share in \d+ chats?$",
        r"(?i).*share in \d+ chats?.*",
        r"(?i)^bagikan ke \d+ chat.*",
        r"(?i).*bagikan.*\d+.*chat.*",
    ]

    for pattern in patterns:
        try:
            obj = d(textMatches=pattern)
            if obj.exists(timeout=1):
                info = obj.info
                log(f"[TG] Ketemu tombol Share via textMatches: {pattern}")
                log(f"[TG] Button info: text={info.get('text')} bounds={info.get('bounds')}")
                obj.click()
                sleep(2.0)
                return True
        except Exception as e:
            log(f"[TG] textMatches gagal pattern={pattern}: {e}")

        try:
            obj = d(descriptionMatches=pattern)
            if obj.exists(timeout=1):
                info = obj.info
                log(f"[TG] Ketemu tombol Share via descMatches: {pattern}")
                log(f"[TG] Button info: desc={info.get('contentDescription')} bounds={info.get('bounds')}")
                obj.click()
                sleep(2.0)
                return True
        except Exception as e:
            log(f"[TG] descMatches gagal pattern={pattern}: {e}")

    xml = dump_xml(d, f"{tag}_share_in_chats_button_search.xml")
    take_screenshot(f"{tag}_share_in_chats_button_search.png")

    try:
        root = ET.fromstring(xml)
    except Exception as e:
        log(f"[TG] Gagal parse XML share button: {e}")
        return False

    regexes = [
        re.compile(r"^share in \d+ chats?$", re.I),
        re.compile(r".*share in \d+ chats?.*", re.I),
        re.compile(r"^bagikan ke \d+ chat.*", re.I),
        re.compile(r".*bagikan.*\d+.*chat.*", re.I),
    ]

    for node in root.iter("node"):
        text = (node.attrib.get("text", "") or "").strip()
        desc = (node.attrib.get("content-desc", "") or "").strip()
        cls = (node.attrib.get("class", "") or "").strip()
        enabled = node.attrib.get("enabled", "") == "true"
        clickable = node.attrib.get("clickable", "") == "true"

        hay = text or desc

        if not hay or not enabled:
            continue

        if not any(rx.match(hay) for rx in regexes):
            continue

        b = parse_bounds(node.attrib.get("bounds", ""))
        if not b:
            continue

        x1, y1, x2, y2 = b
        x = int((x1 + x2) / 2)
        y = int((y1 + y2) / 2)

        log(f"[TG] XML ketemu tombol Share: text='{text}' desc='{desc}' class={cls} clickable={clickable} bounds={b} tap={x},{y}")
        tap(x, y)
        sleep(2.0)
        return True

    log("[TG] Tombol Share in N chats tidak ketemu.")
    return False


def final_send_clicked_and_gone(d, tag):
    xml_after = dump_xml(d, f"{tag}_after_final_send.xml")
    take_screenshot(f"{tag}_after_final_send.png")

    if has_no_account_message(xml_after):
        log("[TG] Setelah final send muncul no account.")
        return False

    if not looks_like_share_ready(xml_after):
        log("[TG] Share/preview UI hilang. Kemungkinan terkirim.")
        return True

    log("[TG] Share/preview UI masih terlihat.")
    return False


def tap_final_send_button(d, number):
    number = normalize_target_number(number)
    tag = f"final_send_{safe_name(number)}"

    log("[TG] Coba klik final send/share.")

    xml = dump_xml(d, f"{tag}_before_send.xml")
    take_screenshot(f"{tag}_before_send.png")

    # Prioritas utama: tombol WEditor "Share in N chats"
    if click_share_in_chats_button(d, tag):
        if final_send_clicked_and_gone(d, tag):
            return True
        log("[TG] Tombol Share diklik tapi UI masih ada, lanjut fallback koordinat.")

    # Kalau ada tombol text Send/Kirim
    clicked = click_any(
        d,
        [
            r"(?i)^(send|kirim)$",
            r"(?i).*(send|kirim).*",
        ],
        timeout_each=1,
    )

    if clicked:
        sleep(1.5)
        if final_send_clicked_and_gone(d, tag):
            return True

    # Fallback koordinat gaya script lama.
    w, h = get_screen_size()

    points = [
        (int(w * 0.92), int(h * 0.94)),
        (int(w * 0.92), int(h * 0.925)),
        (int(w * 0.91), int(h * 0.955)),
        (int(w * 0.88), int(h * 0.94)),

        # clue WEditor screenshot lama: x 0.936, y 0.917
        (int(w * 0.936), int(h * 0.917)),
        (int(w * 0.92), int(h * 0.917)),
        (int(w * 0.95), int(h * 0.917)),
    ]

    for idx, (x, y) in enumerate(points, start=1):
        log(f"[TG] Fallback tap tombol send kandidat #{idx}: {x},{y}")
        tap(x, y)
        sleep(1.8)

        xml_after = dump_xml(d, f"{tag}_after_coord_{idx}.xml")
        take_screenshot(f"{tag}_after_coord_{idx}.png")

        if has_no_account_message(xml_after):
            log("[TG] Setelah tap muncul no account.")
            return False

        if not looks_like_share_ready(xml_after):
            log("[TG] UI share/preview hilang. Kemungkinan terkirim.")
            return True

    log("[TG] Semua kandidat send sudah dicoba, tapi UI masih terlihat.")
    return False


# ============================================================
# MAIN FLOW PER NUMBER
# ============================================================

def send_all_files_to_number(d, prepared_files, number):
    number = normalize_target_number(number)
    tag = safe_name(number)

    log("")
    log("=" * 80)
    log(f"[JOB] Target number: {number}")
    log(f"[JOB] Total files   : {len(prepared_files)}")
    log("=" * 80)

    ok_open, reason = open_chat_by_tme(d, number)

    if not ok_open:
        log(f"[SKIP] {number} -> {reason}")
        return {
            "number": number,
            "ok": False,
            "status": "skipped",
            "reason": reason,
        }

    # Chat valid sudah kebuka. Sekarang share semua file sekaligus.
    log(f"[SHARE] Chat valid. Mulai share {len(prepared_files)} file sekaligus ke {number}.")

    start_share_files_intent(prepared_files)

    if not maybe_choose_telegram_from_resolver(d, tag=f"share_intent_{tag}"):
        log(f"[FAIL] Gagal masuk Telegram share picker untuk {number}.")
        return {
            "number": number,
            "ok": False,
            "status": "failed",
            "reason": "cannot_open_telegram_share_picker",
        }

    selected = select_target_number_in_share_picker(d, number)

    if not selected:
        log(f"[FAIL] Tidak bisa pilih recipient nomor {number} di share picker.")
        return {
            "number": number,
            "ok": False,
            "status": "failed",
            "reason": "cannot_select_number_in_share_picker",
        }

    ok_send = tap_final_send_button(d, number)

    dump_xml(d, f"after_job_{tag}.xml")
    take_screenshot(f"after_job_{tag}.png")

    if ok_send:
        log(f"[DONE] Kemungkinan terkirim ke {number}.")
        return {
            "number": number,
            "ok": True,
            "status": "sent",
            "reason": "final_send_clicked",
        }

    log(f"[WARN] Belum pasti terkirim ke {number}.")
    return {
        "number": number,
        "ok": False,
        "status": "warn",
        "reason": "final_send_not_confirmed",
    }


def main():
    log("=" * 80)
    log("sendallmulti.py - Telegram V2 send multiple files to phone numbers")
    log(f"DEVICE_SERIAL={DEVICE_SERIAL}")
    log(f"TELEGRAM_PACKAGE={TELEGRAM_PACKAGE}")
    log(f"TARGET_NUMBERS={TARGET_NUMBERS}")
    log(f"FILES={FILES}")
    log(f"DEBUG_DIR={DEBUG_DIR}")
    log("=" * 80)

    if not FILES:
        log("[ERROR] FILES kosong.")
        sys.exit(1)

    if not TARGET_NUMBERS:
        log("[ERROR] TARGET_NUMBERS kosong.")
        sys.exit(1)

    try:
        target_numbers = normalize_target_numbers(TARGET_NUMBERS)
    except ValueError as e:
        log(f"[ERROR] {e}")
        sys.exit(1)

    ensure_device()
    d = connect_u2()

    if DEBUG_DEEPLINK_ONLY:
        close_all_tabs(d)

        try:
            run_deeplink_debug_only(d)
        except Exception as e:
            log(f"[ERROR] run_deeplink_debug_only failed: {e}")
        sys.exit(0)

    prepared_files = prepare_files(FILES)

    close_all_tabs(d)

    results = []

    for idx, number in enumerate(target_numbers, start=1):
        log("")
        log("#" * 80)
        log(f"[QUEUE] Nomor {idx}/{len(target_numbers)} -> {number}")
        log("#" * 80)

        result = send_all_files_to_number(d, prepared_files, number)
        results.append(result)

        save_json("results_partial.json", results)

        sleep(DELAY_BETWEEN_NUMBERS)

    save_json("results.json", results)

    log("")
    log("=" * 80)
    log("[SUMMARY]")
    for r in results:
        mark = "OK" if r["ok"] else "SKIP/FAIL/WARN"
        log(f"{mark} -> {r['number']} | {r['status']} | {r['reason']}")
    log(f"[DEBUG] Debug tersimpan di: {DEBUG_DIR}")
    log("=" * 80)


if __name__ == "__main__":
    main()
