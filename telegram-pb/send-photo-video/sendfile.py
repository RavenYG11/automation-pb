#!/usr/bin/env python3
# sendfile.py - Share foto/video/file ke Telegram via Android Intent + UIAutomator
# Target device : R9RY905RR1Z
# Target chat   : qilla
# File HP       : /sdcard/DCIM/sendtele/test2.jpg

import os
import re
import sys
import time
import json
import shlex
import mimetypes
import subprocess
from datetime import datetime
from pathlib import PurePosixPath
import xml.etree.ElementTree as ET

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

TARGET_NAME = "testingauto"

# Kalau mau ganti file, ubah ini.
# Android internal storage biasanya bisa diakses via /sdcard atau /storage/emulated/0
FILE_PATH = "/sdcard/DCIM/sendtele/test2.jpg"

# Telegram package
TELEGRAM_PACKAGE = "org.telegram.messenger.web"

# Kalau Telegram reguler
TELEGRAM_PACKAGE_HINTS = [
    "org.telegram.messenger",
    "org.telegram.messenger.web",
    "org.telegram.plus",
    "org.thunderdog.challegram",  # Telegram X
]

DEBUG_ROOT = "debug_sendtele"

WAIT_SHORT = 1.0
WAIT_MED = 3.0
WAIT_LONG = 8.0


# ============================================================
# BASIC HELPERS
# ============================================================

def now_tag():
    return datetime.now().strftime("%Y-%m-%d_%H-%M-%S")


DEBUG_DIR = os.path.join(DEBUG_ROOT, now_tag())
os.makedirs(DEBUG_DIR, exist_ok=True)


def adb_cmd(args, timeout=20, check=False):
    """
    Run adb command against configured device.
    args: list after adb -s SERIAL
    """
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
            f"ADB command failed:\nCMD: {' '.join(cmd)}\nSTDOUT: {p.stdout}\nSTDERR: {p.stderr}"
        )
    return p


def adb_shell(args, timeout=20, check=False):
    return adb_cmd(["shell"] + args, timeout=timeout, check=check)


def adb_shell_sh(command, timeout=20, check=False):
    return adb_cmd(["shell", "sh", "-c", command], timeout=timeout, check=check)


def log(msg):
    print(msg, flush=True)


def sleep(sec):
    time.sleep(sec)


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


def take_screenshot(name):
    remote = f"/sdcard/{name}"
    local = os.path.join(DEBUG_DIR, name)
    adb_shell(["screencap", "-p", remote], timeout=10)
    adb_cmd(["pull", remote, local], timeout=20)
    adb_shell(["rm", "-f", remote], timeout=10)
    return local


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


def tap(x, y):
    adb_shell(["input", "tap", str(int(x)), str(int(y))], timeout=10)


def input_text(text):
    # Untuk qilla aman. Kalau nanti target ada spasi, spasi diganti %s.
    safe = text.replace(" ", "%s")
    adb_shell(["input", "text", safe], timeout=10)


# ============================================================
# FILE / MIME HELPERS
# ============================================================

def candidate_paths(path):
    paths = []

    if path:
        paths.append(path)

    if path.startswith("/sdcard/"):
        paths.append(path.replace("/sdcard/", "/storage/emulated/0/", 1))

    if path.startswith("/storage/emulated/0/"):
        paths.append(path.replace("/storage/emulated/0/", "/sdcard/", 1))

    # dedupe
    out = []
    for p in paths:
        if p not in out:
            out.append(p)
    return out


def phone_file_exists(path):
    q = shlex.quote(path)

    # Pakai ls karena sudah terbukti file kebaca via adb shell ls manual.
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
    # format: [x1,y1][x2,y2]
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

    flags = re.I
    regex = re.compile(pattern, flags)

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

    # Prioritas node clickable dulu
    candidates.sort(key=lambda x: 0 if x[0] else 1)

    for _, node, hay in candidates:
        log(f"[UI] XML tap match: {hay}")
        if tap_node_center(node):
            return True

    return False


def click_selector(d, pattern, timeout=2):
    """
    Click by text/content-desc regex via uiautomator2 first, fallback XML.
    """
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


def wait_until_any_text(d, patterns, timeout=10):
    start = time.time()
    while time.time() - start < timeout:
        xml = dump_xml(d, "wait_screen.xml")
        low = xml.lower()
        for p in patterns:
            if re.search(p, low, re.I):
                return True
        sleep(0.5)
    return False


def current_package(d):
    try:
        return d.app_current().get("package", "")
    except Exception:
        return ""


def click_bottom_right_send_fallback():
    w, h = get_screen_size()
    x = int(w * 0.91)
    y = int(h * 0.92)
    log(f"[FALLBACK] Tap bottom-right send area: {x},{y}")
    tap(x, y)


# ============================================================
# FLOW
# ============================================================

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


def list_installed_telegram_packages():
    p = adb_shell(["pm", "list", "packages"], timeout=15)
    out = p.stdout or ""
    found = []
    for line in out.splitlines():
        pkg = line.replace("package:", "").strip()
        if "telegram" in pkg.lower() or pkg in TELEGRAM_PACKAGE_HINTS:
            found.append(pkg)
    return found



def storage_path_variants(path):
    variants = []

    def add(x):
        if x and x not in variants:
            variants.append(x)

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

    return variants


def media_collections_for_mime(mime):
    cols = []

    if mime.startswith("image/"):
        cols.append("content://media/external/images/media")
    elif mime.startswith("video/"):
        cols.append("content://media/external/video/media")
    elif mime.startswith("audio/"):
        cols.append("content://media/external/audio/media")

    # fallback semua file
    cols.append("content://media/external/file")
    return cols


def media_scan_file(path):
    log("[MEDIA] Scan file ke MediaStore.")
    uri = "file://" + path
    cmd = f"am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE -d {shlex.quote(uri)}"
    p = adb_cmd(["shell", cmd], timeout=20)

    out = (p.stdout or "").strip()
    err = (p.stderr or "").strip()

    if out:
        log(f"[MEDIA] scan stdout: {out}")
    if err:
        log(f"[MEDIA] scan stderr: {err}")

    sleep(1.5)


def query_content_uri_for_file(path, mime):
    """
    Cari content:// URI dari MediaStore berdasarkan _data/path.
    Telegram lebih aman menerima content:// dibanding file:// dari adb shell.
    """
    paths = storage_path_variants(path)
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


def start_share_intent(file_path, mime):
    log("[INTENT] Start Android ACTION_SEND intent khusus Telegram.")
    log(f"[INTENT] File: {file_path}")
    log(f"[INTENT] MIME: {mime}")
    log(f"[INTENT] Package: {TELEGRAM_PACKAGE}")

    share_uri = get_share_uri_for_file(file_path, mime)

    log(f"[INTENT] Share URI: {share_uri}")

    args = [
        "am", "start",
        "-a", "android.intent.action.SEND",
        "-t", mime,

        # Paksa intent cuma ke package Telegram, bukan semua app.
        "-p", TELEGRAM_PACKAGE,

        "--grant-read-uri-permission",
        "--eu", "android.intent.extra.STREAM", share_uri,
    ]

    p = adb_shell(args, timeout=20)

    log("[INTENT] stdout:")
    log((p.stdout or "").strip())

    if (p.stderr or "").strip():
        log("[INTENT] stderr:")
        log((p.stderr or "").strip())

    sleep(2.5)


def maybe_choose_telegram_from_resolver(d):
    log("[SHARE] Cek apakah muncul opsi Share with / resolver.")

    # Kalau sudah langsung masuk Telegram, skip.
    pkg = current_package(d)
    log(f"[SHARE] Current package: {pkg}")
    if "telegram" in pkg.lower():
        log("[SHARE] Sudah masuk Telegram, skip pilih app.")
        return True

    # Beberapa Android tulisannya "Share with", "Bagikan dengan", "Complete action using"
    dump_xml(d, "after_intent.xml")
    take_screenshot("after_intent.png")

    clicked = click_any(
        d,
        [
            r"(?i)^telegram$",
            r"(?i).*telegram.*",
        ],
        timeout_each=2,
    )

    if clicked:
        log("[SHARE] Telegram dipilih dari resolver.")
        sleep(1.5)

        # Kalau muncul "Just once" / "Always"
        click_any(
            d,
            [
                r"(?i).*(just once|only once).*",
                r"(?i).*(hanya sekali|sekali saja).*",
            ],
            timeout_each=1,
        )

        sleep(2.0)
        return True

    pkg = current_package(d)
    if "telegram" in pkg.lower():
        log("[SHARE] Setelah cek, ternyata sudah di Telegram.")
        return True

    log("[ERROR] Tidak berhasil pilih Telegram dari share sheet.")
    take_screenshot("telegram_not_selected.png")
    return False


def open_telegram_search(d):
    log("[TG] Coba buka search penerima.")

    # Kalau target langsung kelihatan, tidak perlu search.
    if click_by_xml_text(d, re.escape(TARGET_NAME), name="target_visible_before_search.xml"):
        log("[TG] Target langsung terlihat dan diklik.")
        sleep(1.0)
        return True

    # Coba klik search by desc/text
    clicked = click_any(
        d,
        [
            r"(?i).*(search|cari).*",
            r"(?i).*(search contacts|search recipients|recipient).*",
        ],
        timeout_each=1,
    )

    if clicked:
        log("[TG] Search diklik.")
        sleep(0.8)
        return True

    # Fallback Telegram biasanya search icon di kanan atas / area atas
    w, h = get_screen_size()
    fallback_points = [
        (int(w * 0.90), int(h * 0.07)),
        (int(w * 0.82), int(h * 0.07)),
        (int(w * 0.50), int(h * 0.09)),
    ]

    for x, y in fallback_points:
        log(f"[TG] Fallback tap search area: {x},{y}")
        tap(x, y)
        sleep(0.8)

        xml = dump_xml(d, "after_search_fallback.xml")
        if re.search(r"search|cari", xml, re.I):
            return True

    log("[TG] Search tidak terdeteksi, lanjut coba input langsung.")
    return True


def clear_possible_search_text():
    # Bersihin field kalau ada isi sebelumnya.
    adb_shell(["input", "keyevent", "KEYCODE_CTRL_A"], timeout=10)
    sleep(0.2)
    adb_shell(["input", "keyevent", "KEYCODE_DEL"], timeout=10)
    sleep(0.2)


def select_first_local_target_result(d):
    """
    Telegram setelah search:
    pilih hasil LOCAL paling atas, bukan text di search field dan bukan Global search/bot.
    """
    xml = dump_xml(d, "target_results_select.xml")
    take_screenshot("target_results_select.png")

    try:
        root = ET.fromstring(xml)
    except Exception as e:
        log(f"[TG] Gagal parse XML target results: {e}")
        return False

    w, h = get_screen_size()
    target_low = TARGET_NAME.strip().lower()

    global_top = None
    nodes = list(root.iter("node"))

    # Cari posisi label "Global search", supaya hasil di bawahnya tidak dipilih.
    for node in nodes:
        text = (node.attrib.get("text", "") or node.attrib.get("content-desc", "") or "").strip()
        if text.lower() == "global search":
            b = parse_bounds(node.attrib.get("bounds", ""))
            if b:
                global_top = b[1] if global_top is None else min(global_top, b[1])

    candidates = []

    for node in nodes:
        text = (node.attrib.get("text", "") or "").strip()
        desc = (node.attrib.get("content-desc", "") or "").strip()
        cls = (node.attrib.get("class", "") or "").strip()
        hay = text or desc

        if hay.strip().lower() != target_low:
            continue

        # Jangan pilih EditText/search field.
        if "EditText" in cls:
            log(f"[TG] Skip match di search field: {hay} class={cls}")
            continue

        b = parse_bounds(node.attrib.get("bounds", ""))
        if not b:
            continue

        x1, y1, x2, y2 = b

        # Skip toolbar/searchbar bagian atas.
        if y2 < int(h * 0.08):
            log(f"[TG] Skip match terlalu atas/searchbar: {hay} bounds={b}")
            continue

        # Skip hasil Global Search. Kita mau local contact yang row-nya di atas label Global search.
        if global_top is not None and y1 >= global_top:
            log(f"[TG] Skip match di bawah Global search: {hay} bounds={b}")
            continue

        # Skip keyboard/bottom area.
        if y1 > int(h * 0.55):
            log(f"[TG] Skip match terlalu bawah: {hay} bounds={b}")
            continue

        candidates.append((y1, y2, x1, x2, hay, cls, b))

    if candidates:
        candidates.sort(key=lambda item: item[0])
        y1, y2, x1, x2, hay, cls, b = candidates[0]

        # Tap area row, bukan cuma tap tulisan.
        row_y = int((y1 + y2) / 2)
        row_x = int(w * 0.50)

        log(f"[TG] Tap local target row: {hay} bounds={b} tap={row_x},{row_y}")
        tap(row_x, row_y)
        sleep(1.8)
        return True

    # Fallback sesuai layout screenshot: local result pertama ada di bawah search bar.
    row_x = int(w * 0.50)
    row_y = int(h * 0.13)
    log(f"[TG] XML local target tidak ketemu. Fallback tap first result row: {row_x},{row_y}")
    tap(row_x, row_y)
    sleep(1.8)
    return True


def search_and_select_target(d):
    log(f"[TG] Cari target: {TARGET_NAME}")

    open_telegram_search(d)
    sleep(0.5)

    # Klik EditText kalau ada, lalu kosongkan.
    try:
        edit = d(className="android.widget.EditText")
        if edit.exists(timeout=1):
            edit.click()
            sleep(0.3)
            try:
                edit.set_text("")
            except Exception:
                pass
    except Exception:
        pass

    clear_possible_search_text()
    input_text(TARGET_NAME)
    sleep(2.0)

    dump_xml(d, "after_type_target.xml")
    take_screenshot("after_type_target.png")

    # Jangan pakai click_selector("^qilla$") karena bisa match search field / hasil global.
    if select_first_local_target_result(d):
        log("[TG] Target row berhasil diklik.")
        dump_xml(d, "after_select_target.xml")
        take_screenshot("after_select_target.png")
        return True

    log("[ERROR] Target tidak ketemu setelah search.")
    take_screenshot("target_not_found.png")
    return False


def is_telegram_media_preview(d, xml=None):
    """
    Deteksi halaman preview media Telegram:
    biasanya ada teks Add a caption... atau title 'Photo to ...' / 'Video to ...'
    """
    if xml is None:
        xml = dump_xml(d, "media_preview_check.xml")

    low = xml.lower()
    target_low = TARGET_NAME.lower()

    markers = [
        "add a caption",
        "caption",
        f"to {target_low}",
        "photo to",
        "video to",
        "send selected",
    ]

    return any(m in low for m in markers)


def tap_telegram_preview_send(d):
    """
    Tap tombol biru paper-plane di kanan bawah preview Telegram.
    Pakai beberapa kandidat titik supaya aman di beda resolusi/navbar.
    """
    w, h = get_screen_size()

    points = [
        (int(w * 0.92), int(h * 0.94)),
        (int(w * 0.92), int(h * 0.925)),
        (int(w * 0.91), int(h * 0.955)),
        (int(w * 0.88), int(h * 0.94)),
    ]

    for idx, (x, y) in enumerate(points, start=1):
        log(f"[TG] Tap tombol biru send preview kandidat #{idx}: {x},{y}")
        tap(x, y)
        sleep(1.8)

        xml_after = dump_xml(d, f"after_preview_send_tap_{idx}.xml")
        take_screenshot(f"after_preview_send_tap_{idx}.png")

        if not is_telegram_media_preview(d, xml_after):
            log("[TG] Preview hilang. Kemungkinan file sudah terkirim.")
            return True

        log("[TG] Masih di preview, coba kandidat berikutnya.")

    log("[TG] Semua kandidat send sudah dicoba, tapi preview masih terlihat.")
    return False


def click_send_button(d):
    log("[TG] Coba klik tombol Send/Kirim final.")

    # Tunggu sebentar karena setelah pilih target Telegram kadang preview butuh loading.
    sleep(1.2)

    xml = dump_xml(d, "before_send.xml")
    take_screenshot("before_send.png")

    # Kalau sudah di halaman preview media, langsung tap tombol biru kanan bawah.
    if is_telegram_media_preview(d, xml):
        log("[TG] Media preview terdeteksi. Pakai raw tap tombol biru kanan bawah.")
        return tap_telegram_preview_send(d)

    # Kalau bukan preview, baru coba tombol Send/Kirim dari UI.
    clicked = click_any(
        d,
        [
            r"(?i)^(send|kirim)$",
            r"(?i).*(send|kirim).*",
        ],
        timeout_each=1,
    )

    if clicked:
        log("[TG] Tombol send/kirim dari UI diklik.")
        sleep(1.5)

        xml_after_click = dump_xml(d, "after_ui_send_click.xml")
        take_screenshot("after_ui_send_click.png")

        # Kalau setelah klik ternyata masih di preview, paksa tap tombol biru.
        if is_telegram_media_preview(d, xml_after_click):
            log("[TG] Setelah UI click masih di preview. Paksa raw tap tombol biru.")
            return tap_telegram_preview_send(d)

        return True

    log("[TG] Tombol Send/Kirim tidak ketemu dari UI.")

    # Safety: kalau ternyata preview ada tapi marker awal telat kebaca.
    xml2 = dump_xml(d, "before_send_second_check.xml")
    if is_telegram_media_preview(d, xml2):
        log("[TG] Preview terdeteksi di second check. Tap tombol biru.")
        return tap_telegram_preview_send(d)

    log("[TG] Tidak ada preview media, jadi tidak tap kanan bawah supaya tidak kepencet mic.")
    return False



def verify_after_send(d):
    pkg = current_package(d)
    log(f"[VERIFY] Current package after send: {pkg}")

    dump_xml(d, "after_send.xml")
    take_screenshot("after_send.png")

    log(f"[DEBUG] Debug tersimpan di: {DEBUG_DIR}")


def main():
    log("=" * 80)
    log("sendfile.py - Telegram file sender via Intent + UIAutomator")
    log(f"DEVICE_SERIAL={DEVICE_SERIAL}")
    log(f"TARGET_NAME={TARGET_NAME}")
    log(f"FILE_PATH={FILE_PATH}")
    log(f"DEBUG_DIR={DEBUG_DIR}")
    log("=" * 80)

    ensure_device()
    d = connect_u2()

    installed = list_installed_telegram_packages()
    log(f"[TG] Telegram packages detected: {installed}")
    if not installed:
        log("[WARN] Package Telegram tidak terdeteksi dari nama package.")
        log("[WARN] Tetap lanjut, karena resolver bisa saja menampilkan app Telegram clone/vendor.")

    real_path = resolve_phone_path(FILE_PATH)
    mime = guess_mime(real_path)

    close_all_tabs(d)

    start_share_intent(real_path, mime)

    if not maybe_choose_telegram_from_resolver(d):
        log("[STOP] Gagal masuk Telegram dari share intent.")
        log(f"[DEBUG] Cek folder: {DEBUG_DIR}")
        sys.exit(1)

    if not search_and_select_target(d):
        log("[STOP] Gagal pilih target Telegram.")
        log(f"[DEBUG] Cek folder: {DEBUG_DIR}")
        sys.exit(1)

    click_send_button(d)
    verify_after_send(d)

    log("[DONE] Flow selesai.")


if __name__ == "__main__":
    main()