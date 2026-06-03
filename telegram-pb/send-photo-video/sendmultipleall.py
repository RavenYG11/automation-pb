#!/usr/bin/env python3
# sendmultipleall.py
# Telegram multiple files -> multiple targets via ACTION_SEND_MULTIPLE + UIAutomator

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

# Telegram yang kebaca di device lo
TELEGRAM_PACKAGE = "org.telegram.messenger.web"

# Multiple file. Bebas campur extension.
FILES = [
    "/sdcard/DCIM/sendtele/test1.jpg",
    "/sdcard/DCIM/sendtele/test2.jpg",
    # "/sdcard/DCIM/sendtele/video1.mp4",
    # "/sdcard/DCIM/sendtele/file1.pdf",
    # "/sdcard/DCIM/sendtele/data.zip",
]

# Multiple target.
# kind:
#   any     = pilih local result paling atas
#   user    = cari row yang mirip personal chat: last seen / online
#   group   = cari row yang ada members
#   channel = cari row yang ada subscribers / username channel
#   bot     = cari row bot
TARGETS = [
    {"name": "qilla", "kind": "user"},
    {"name": "testingauto", "kind": "group"},
]

# target_first:
#   qilla dikirim semua FILES dalam 1 intent, lalu testingauto dikirim semua FILES dalam 1 intent
LOOP_MODE = "target_first"

# batch_intent = eksperimen ACTION_SEND_MULTIPLE, kemungkinan muncul unsupported content
# single_loop   = stabil: kirim file satu per satu ke tiap target
SEND_MODE = "single_loop"

DEBUG_ROOT = "debug_sendmultipleall"

WAIT_SHORT = 1.0
WAIT_MED = 2.0
WAIT_LONG = 5.0

DELAY_BETWEEN_TARGETS = 3.0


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
    safe = text.replace(" ", "%s")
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
    remote = f"/sdcard/{name}"
    local = os.path.join(DEBUG_DIR, name)

    adb_shell(["screencap", "-p", remote], timeout=10)
    adb_cmd(["pull", remote, local], timeout=20)
    adb_shell(["rm", "-f", remote], timeout=10)

    return local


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


def node_center_y(node):
    b = parse_bounds(node.attrib.get("bounds", ""))
    if not b:
        return None
    return int((b[1] + b[3]) / 2)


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


def current_package(d):
    try:
        return d.app_current().get("package", "")
    except Exception:
        return ""


# ============================================================
# RESET / INTENT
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


def go_home():
    adb_shell(["input", "keyevent", "KEYCODE_HOME"], timeout=10)
    sleep(1.0)



def start_share_single_intent(prepared_file):
    """
    Mode stabil: ACTION_SEND satu file.
    Ini pakai flow yang sudah terbukti jalan di sendfile.py.
    """
    log("[INTENT] Start Android ACTION_SEND single file khusus Telegram.")
    log(f"[INTENT] File: {prepared_file['real_path']}")
    log(f"[INTENT] MIME: {prepared_file['mime']}")
    log(f"[INTENT] URI : {prepared_file['share_uri']}")
    log(f"[INTENT] Package: {TELEGRAM_PACKAGE}")

    args = [
        "am", "start",
        "-a", "android.intent.action.SEND",
        "-t", prepared_file["mime"],
        "-p", TELEGRAM_PACKAGE,
        "--grant-read-uri-permission",
        "--eu", "android.intent.extra.STREAM", prepared_file["share_uri"],
    ]

    p = adb_shell(args, timeout=30)

    log("[INTENT] stdout:")
    log((p.stdout or "").strip())

    if (p.stderr or "").strip():
        log("[INTENT] stderr:")
        log((p.stderr or "").strip())

    sleep(2.5)


def start_share_multiple_intent(prepared_files):
    """
    Eksperimen ACTION_SEND_MULTIPLE via adb am.
    Note: adb am tidak ideal untuk ArrayList<Uri>.
    Script ini repeat --eu EXTRA_STREAM beberapa kali buat test.
    """
    uris = [x["share_uri"] for x in prepared_files]
    mimes = [x["mime"] for x in prepared_files]
    multi_mime = choose_multi_mime(mimes)

    log("[INTENT] Start Android ACTION_SEND_MULTIPLE khusus Telegram.")
    log(f"[INTENT] Total files: {len(prepared_files)}")
    log(f"[INTENT] Multi MIME: {multi_mime}")
    log(f"[INTENT] Package: {TELEGRAM_PACKAGE}")

    for i, item in enumerate(prepared_files, start=1):
        log(f"[INTENT] File #{i}: {item['real_path']}")
        log(f"[INTENT] URI  #{i}: {item['share_uri']}")
        log(f"[INTENT] MIME #{i}: {item['mime']}")

    args = [
        "am", "start",
        "-a", "android.intent.action.SEND_MULTIPLE",
        "-t", multi_mime,
        "-p", TELEGRAM_PACKAGE,
        "--grant-read-uri-permission",
    ]

    # Coba repeat EXTRA_STREAM.
    # Kalau device/app cuma nerima last URI, nanti dari UI akan kelihatan.
    for uri in uris:
        args += ["--eu", "android.intent.extra.STREAM", uri]

    p = adb_shell(args, timeout=30)

    log("[INTENT] stdout:")
    log((p.stdout or "").strip())

    if (p.stderr or "").strip():
        log("[INTENT] stderr:")
        log((p.stderr or "").strip())

    sleep(2.5)


def maybe_choose_telegram_from_resolver(d):
    log("[SHARE] Cek apakah muncul opsi Share with / resolver.")

    pkg = current_package(d)
    log(f"[SHARE] Current package: {pkg}")

    if "telegram" in pkg.lower():
        log("[SHARE] Sudah masuk Telegram, skip pilih app.")
        return True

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



# ============================================================
# TARGET SELECTION - SENDFILE.PY STYLE, PARAMETERIZED
# ============================================================

def open_telegram_search(d, target_name):
    log("[TG] Coba buka search penerima.")

    # Mirip sendfile.py:
    # kalau target langsung kelihatan, klik dulu.
    if click_by_xml_text(d, re.escape(target_name), name=f"target_visible_before_search_{target_name}.xml"):
        log("[TG] Target langsung terlihat dan diklik.")
        sleep(1.0)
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
        log("[TG] Search diklik.")
        sleep(0.8)
        return True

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

        xml = dump_xml(d, f"after_search_fallback_{target_name}.xml")
        if re.search(r"search|cari", xml, re.I):
            return True

    log("[TG] Search tidak terdeteksi, lanjut coba input langsung.")
    return True


def clear_possible_search_text():
    adb_shell(["input", "keyevent", "KEYCODE_CTRL_A"], timeout=10)
    sleep(0.2)
    adb_shell(["input", "keyevent", "KEYCODE_DEL"], timeout=10)
    sleep(0.2)


def select_first_local_target_result(d, target_name):
    """
    Logic mirip sendfile.py:
    pilih hasil LOCAL paling atas yang match target_name,
    skip search field dan skip Global search.
    Tidak bedain qilla/testingauto.
    """
    xml = dump_xml(d, f"target_results_select_{target_name}.xml")
    take_screenshot(f"target_results_select_{target_name}.png")

    try:
        root = ET.fromstring(xml)
    except Exception as e:
        log(f"[TG] Gagal parse XML target results: {e}")
        return False

    w, h = get_screen_size()
    target_low = target_name.strip().lower()

    global_top = None
    nodes = list(root.iter("node"))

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

        if "EditText" in cls:
            log(f"[TG] Skip match di search field: {hay} class={cls}")
            continue

        b = parse_bounds(node.attrib.get("bounds", ""))
        if not b:
            continue

        x1, y1, x2, y2 = b

        if y2 < int(h * 0.08):
            log(f"[TG] Skip match terlalu atas/searchbar: {hay} bounds={b}")
            continue

        if global_top is not None and y1 >= global_top:
            log(f"[TG] Skip match di bawah Global search: {hay} bounds={b}")
            continue

        if y1 > int(h * 0.60):
            log(f"[TG] Skip match terlalu bawah: {hay} bounds={b}")
            continue

        candidates.append((y1, y2, x1, x2, hay, cls, b))

    if candidates:
        candidates.sort(key=lambda item: item[0])
        y1, y2, x1, x2, hay, cls, b = candidates[0]

        row_y = int((y1 + y2) / 2)
        row_x = int(w * 0.50)

        log(f"[TG] Tap local target row: {hay} bounds={b} tap={row_x},{row_y}")
        tap(row_x, row_y)
        sleep(1.8)
        return True

    row_x = int(w * 0.50)
    row_y = int(h * 0.13)
    log(f"[TG] XML local target tidak ketemu. Fallback tap first result row: {row_x},{row_y}")
    tap(row_x, row_y)
    sleep(1.8)
    return True


def search_and_select_target(d, target):
    target_name = target["name"] if isinstance(target, dict) else str(target)

    log(f"[TG] Cari target: {target_name}")

    open_telegram_search(d, target_name)
    sleep(0.5)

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
    input_text(target_name)
    sleep(2.0)

    dump_xml(d, f"after_type_target_{target_name}.xml")
    take_screenshot(f"after_type_target_{target_name}.png")

    if select_first_local_target_result(d, target_name):
        log("[TG] Target row berhasil diklik.")
        dump_xml(d, f"after_select_target_{target_name}.xml")
        take_screenshot(f"after_select_target_{target_name}.png")
        return True

    log("[ERROR] Target tidak ketemu setelah search.")
    take_screenshot(f"target_not_found_{target_name}.png")
    return False


# ============================================================
# SEND BUTTON / PREVIEW - SENDFILE.PY STYLE + GENERIC BAR
# ============================================================

def is_telegram_media_preview(d, target_name, xml=None):
    """
    Deteksi preview atau recipient bar Telegram.
    Ini sengaja generic, tidak bedain display name.
    """
    if xml is None:
        xml = dump_xml(d, f"media_preview_check_{target_name}.xml")

    low = xml.lower()
    target_low = target_name.lower()

    markers = [
        "add a caption",
        "caption",
        f"to {target_low}",
        "photo to",
        "video to",
        "send selected",
        "send photo",
        "send video",
        "send file",
    ]

    return any(m in low for m in markers)


def click_share_in_chats_button(d, target_name):
    """
    Klik tombol Telegram dari WEditor:
    text: Share in 1 chat / Share in 2 chats / Share in N chats
    class: android.widget.Button
    Contoh clue WEditor:
      d(text="Share in 2 chats")
    """
    log("[TG] Cari tombol Share in N chats dari UIAutomator/WEditor.")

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

    # Fallback XML: cari node text "Share in N chats", lalu tap center bounds-nya.
    xml = dump_xml(d, f"share_in_chats_button_search_{target_name}.xml")
    take_screenshot(f"share_in_chats_button_search_{target_name}.png")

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


def tap_telegram_preview_send(d, target_name):
    """
    Final send Telegram.
    Prioritas utama: klik tombol WEditor 'Share in N chats'.
    Kalau tidak ada, baru fallback gaya sendfile.py.
    """
    # PRIORITAS 1: clue WEditor.
    if click_share_in_chats_button(d, target_name):
        xml_after = dump_xml(d, f"after_share_in_chats_click_{target_name}.xml")
        take_screenshot(f"after_share_in_chats_click_{target_name}.png")

        if not is_telegram_media_preview(d, target_name, xml_after):
            log("[TG] Setelah klik Share in N chats, preview/bar hilang. Kemungkinan terkirim.")
            return True

        log("[TG] Tombol Share diklik, tapi preview/bar masih terdeteksi. Lanjut fallback.")

    # PRIORITAS 2: fallback sendfile.py style.
    w, h = get_screen_size()

    def preview_gone(tag):
        xml_after = dump_xml(d, f"after_preview_send_{target_name}_{tag}.xml")
        take_screenshot(f"after_preview_send_{target_name}_{tag}.png")

        if not is_telegram_media_preview(d, target_name, xml_after):
            log("[TG] Preview/bar hilang. Kemungkinan file sudah terkirim.")
            return True

        return False

    points = [
        # Ini persis style sendfile.py: kanan bawah.
        (int(w * 0.92), int(h * 0.94)),
        (int(w * 0.92), int(h * 0.925)),
        (int(w * 0.91), int(h * 0.955)),
        (int(w * 0.88), int(h * 0.94)),

        # Tambahan untuk tombol bar bawah seperti screenshot WEditor.
        (int(w * 0.936), int(h * 0.917)),
        (int(w * 0.92), int(h * 0.917)),
        (int(w * 0.95), int(h * 0.917)),
    ]

    for idx, (x, y) in enumerate(points, start=1):
        log(f"[TG] Fallback tap tombol send kandidat #{idx}: {x},{y}")
        tap(x, y)
        sleep(1.8)

        if preview_gone(f"coord_{idx}"):
            return True

        log("[TG] Preview/bar masih ada, coba kandidat berikutnya.")

    log("[TG] Semua kandidat send sudah dicoba, tapi preview/bar masih terlihat.")
    return False


def click_send_button(d, target):
    target_name = target["name"] if isinstance(target, dict) else str(target)

    log("[TG] Coba klik tombol Send/Kirim final.")
    sleep(1.2)

    xml = dump_xml(d, f"before_send_{target_name}.xml")
    take_screenshot(f"before_send_{target_name}.png")

    # Mirip sendfile.py:
    # kalau ada preview/bar caption, langsung tap tombol biru.
    if is_telegram_media_preview(d, target_name, xml):
        log("[TG] Media preview/bar terdeteksi. Tap tombol biru send.")
        return tap_telegram_preview_send(d, target_name)

    # Kalau UI punya tombol Send/Kirim text/desc, baru coba klik.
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

        xml_after_click = dump_xml(d, f"after_ui_send_click_{target_name}.xml")
        take_screenshot(f"after_ui_send_click_{target_name}.png")

        if is_telegram_media_preview(d, target_name, xml_after_click):
            log("[TG] Setelah UI click masih di preview/bar. Paksa tap tombol biru.")
            return tap_telegram_preview_send(d, target_name)

        return True

    log("[TG] Tombol Send/Kirim tidak ketemu dari UI.")

    xml2 = dump_xml(d, f"before_send_second_check_{target_name}.xml")
    if is_telegram_media_preview(d, target_name, xml2):
        log("[TG] Preview/bar terdeteksi di second check. Tap tombol biru.")
        return tap_telegram_preview_send(d, target_name)

    log("[TG] Tidak ada preview/bar send, jadi tidak tap kanan bawah supaya tidak kepencet mic.")
    return False


def verify_after_send(d, target):
    target_name = target["name"] if isinstance(target, dict) else str(target)

    pkg = current_package(d)
    log(f"[VERIFY] Current package after send: {pkg}")

    dump_xml(d, f"after_send_{target_name}.xml")
    take_screenshot(f"after_send_{target_name}.png")


# ============================================================
# MAIN SEND FLOW
# ============================================================

def send_multiple_files_to_target(d, prepared_files, target):
    target_name = target["name"] if isinstance(target, dict) else str(target)
    target_kind = target.get("kind", "any") if isinstance(target, dict) else "any"

    log("")
    log("=" * 80)
    log(f"[JOB] Send {len(prepared_files)} files to target={target_name} kind={target_kind} mode={SEND_MODE}")
    log("=" * 80)

    # Mode eksperimen lama tetap disimpan.
    if SEND_MODE == "batch_intent":
        go_home()

        start_share_multiple_intent(prepared_files)

        if not maybe_choose_telegram_from_resolver(d):
            log(f"[STOP] Gagal masuk Telegram untuk target {target_name}.")
            return False

        if not search_and_select_target(d, target):
            log(f"[STOP] Gagal pilih target {target_name}.")
            return False

        ok = click_send_button(d, target)
        verify_after_send(d, target)

        sleep(DELAY_BETWEEN_TARGETS)
        return ok

    # Mode stabil:
    # multiple file dikirim satu-satu,
    # tapi logic tiap pengiriman sama seperti sendfile.py.
    ok_all = True

    for idx, prepared_file in enumerate(prepared_files, start=1):
        log("")
        log("-" * 80)
        log(f"[JOB] Target={target_name} file {idx}/{len(prepared_files)}")
        log(f"[JOB] Path={prepared_file['real_path']}")
        log("-" * 80)

        go_home()

        start_share_single_intent(prepared_file)

        if not maybe_choose_telegram_from_resolver(d):
            log(f"[WARN] Gagal masuk Telegram untuk target={target_name}, file={prepared_file['real_path']}")
            ok_all = False
            continue

        if not search_and_select_target(d, target):
            log(f"[WARN] Gagal pilih target={target_name}, file={prepared_file['real_path']}")
            ok_all = False
            continue

        ok = click_send_button(d, target)
        verify_after_send(d, target)

        if ok:
            log(f"[DONE] Sent file {idx}/{len(prepared_files)} to {target_name}")
        else:
            log(f"[WARN] File {idx}/{len(prepared_files)} belum pasti terkirim ke {target_name}")
            ok_all = False

        sleep(2.0)

    sleep(DELAY_BETWEEN_TARGETS)
    return ok_all



def main():
    log("=" * 80)
    log("sendmultipleall.py - Telegram multiple files multiple targets")
    log(f"DEVICE_SERIAL={DEVICE_SERIAL}")
    log(f"TELEGRAM_PACKAGE={TELEGRAM_PACKAGE}")
    log(f"FILES={FILES}")
    log(f"TARGETS={TARGETS}")
    log(f"DEBUG_DIR={DEBUG_DIR}")
    log("=" * 80)

    if not FILES:
        log("[ERROR] FILES kosong.")
        sys.exit(1)

    if not TARGETS:
        log("[ERROR] TARGETS kosong.")
        sys.exit(1)

    ensure_device()
    d = connect_u2()

    prepared_files = prepare_files(FILES)

    close_all_tabs(d)

    results = []

    for target in TARGETS:
        ok = send_multiple_files_to_target(d, prepared_files, target)
        results.append(
            {
                "target": target,
                "ok": ok,
                "files": prepared_files,
            }
        )

    save_json("results.json", results)

    log("")
    log("=" * 80)
    log("[SUMMARY]")
    for r in results:
        mark = "OK" if r["ok"] else "FAIL/WARN"
        log(f"{mark} -> {r['target']}")
    log(f"[DEBUG] Debug tersimpan di: {DEBUG_DIR}")
    log("=" * 80)


if __name__ == "__main__":
    main()