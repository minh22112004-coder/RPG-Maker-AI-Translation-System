"""
Auto-translate English -> Vietnamese in JSON files (RPG Maker style).
Usage:
    python translate_viet_json.py              # translate all Map*.json in MAP_FOLDER
    python translate_viet_json.py Map004.json  # translate specific file(s)

Config section below for easy customization.
"""

import re
import time
import sys
import json
import glob
import os

try:
    from deep_translator import GoogleTranslator
except ImportError:
    print("Installing deep-translator...")
    import subprocess
    subprocess.check_call([sys.executable, "-m", "pip", "install", "deep-translator"])
    from deep_translator import GoogleTranslator

# ============================================================
# CONFIG - chỉnh sửa theo nhu cầu
# ============================================================
MODE         = "ja"                   # Chế độ dịch: "en" (Anh->Việt) hoặc "ja" (Nhật->Việt)
TRANSLATOR   = "google"               # Engine dịch: "google" (online) hoặc "argos" (offline, miễn phí)
MAP_FOLDER   = r"D:\123\GameTranslated\Working\RJ01412576 ver.1.0.9 64bit\data"  # Thư mục chứa các file Map*.json
FILE_PATTERN = "Map*.json"            # Pattern để tìm file (vd: "*.json", "Map*.json")
TARGET_LANG  = "vi"                   # Ngôn ngữ đích
REQUEST_DELAY = 0.15                  # Thời gian chờ giữa mỗi request (giây)
ENGLISH_RATIO = 0.92                  # Ngưỡng xác định chuỗi tiếng Anh  (dùng khi MODE="en")
JAPANESE_RATIO = 0.05                 # Tỉ lệ ký tự Nhật tối thiểu       (dùng khi MODE="ja")
VERBOSE       = False                 # True: in từng dòng đang dịch | False: chỉ in tóm tắt
START_FILE    = "Map001.json"         # Bắt đầu từ file này (vd: "Map032.json"), "" = từ đầu
END_FILE      = "Map346.json"         # Kết thúc tại file này  (vd: "Map050.json"), "" = đến cuối
BATCH_SIZE    = 20                    # Số strings gộp trong 1 request Google (tăng để nhanh hơn)
MAX_BATCH_CHARS = 4000                # Giới hạn ký tự mỗi batch (Google limit ~5000)
# ============================================================

# Tự động thiết lập ngôn ngữ nguồn theo MODE
if MODE not in ("en", "ja"):
    raise ValueError(f"MODE phải là 'en' hoặc 'ja', nhận được: {MODE!r}")
SOURCE_LANG = MODE

# argostranslate chạy local, không cần delay
if TRANSLATOR == "argos":
    REQUEST_DELAY = 0

def is_japanese(text):
    """Return True if text contains Japanese characters (Hiragana, Katakana, Kanji)."""
    chars = [c for c in text if c.strip()]
    if len(chars) < 1:
        return False
    jp_count = sum(1 for c in chars if '\u3040' <= c <= '\u9fff' or '\uff00' <= c <= '\uffef')
    return jp_count / len(chars) >= JAPANESE_RATIO

def is_english(text):
    """Return True if text looks like English (mostly ASCII letters)."""
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 2:
        return False
    ascii_count = sum(1 for c in letters if ord(c) < 128)
    return ascii_count / len(letters) > ENGLISH_RATIO

def is_source_lang(text):
    """Detect source language based on MODE."""
    return is_japanese(text) if MODE == "ja" else is_english(text)

def _get_argos_translator():
    """Build an ArgosTranslate wrapper with the same .translate() interface."""
    try:
        import argostranslate.package
        import argostranslate.translate as argos_translate
    except ImportError:
        print("Installing argostranslate...")
        import subprocess
        subprocess.check_call([sys.executable, "-m", "pip", "install", "argostranslate"])
        import argostranslate.package
        import argostranslate.translate as argos_translate

    def _ensure_pack(from_code, to_code):
        installed = argos_translate.get_installed_languages()
        from_lang = next((l for l in installed if l.code == from_code), None)
        if from_lang and any(t.to_lang.code == to_code for t in from_lang.translations_from):
            return
        print(f"  Downloading argostranslate pack: {from_code} -> {to_code} ...")
        import argostranslate.package as argos_pkg
        argos_pkg.update_package_index()
        available = argos_pkg.get_available_packages()
        pkg = next((p for p in available if p.from_code == from_code and p.to_code == to_code), None)
        if pkg is None:
            raise RuntimeError(f"Không tìm thấy pack argostranslate: {from_code} -> {to_code}")
        argos_pkg.install_from_path(pkg.download())

    class _ArgosWrapper:
        def __init__(self):
            if MODE == "ja":
                # ja->vi không có pack trực tiếp, dùng 2 bước: ja->en->vi
                _ensure_pack("ja", "en")
                _ensure_pack("en", "vi")
                self._two_step = True
            else:
                _ensure_pack("en", "vi")
                self._two_step = False

        def translate(self, text):
            if self._two_step:
                mid = argos_translate.translate(text, "ja", "en")
                return argos_translate.translate(mid, "en", "vi")
            return argos_translate.translate(text, "en", "vi")

    return _ArgosWrapper()

def get_translator():
    if TRANSLATOR == "google":
        return GoogleTranslator(source=SOURCE_LANG, target=TARGET_LANG)
    elif TRANSLATOR == "argos":
        return _get_argos_translator()
    else:
        raise ValueError(f"TRANSLATOR phải là 'google' hoặc 'argos', nhận được: {TRANSLATOR!r}")

TAG_RE = re.compile(r'<[^>]+')
BATCH_SEP = "\n\n"   # Google Translate giữ nguyên paragraph break -> dùng làm separator


def preprocess_value(raw_value):
    """Chuẩn bị string để dịch: thay tags/\\n bằng placeholders.
    Trả về (work, placeholders) hoặc (None, None) nếu không cần dịch."""
    placeholders = {}
    counter = [0]

    def store(m):
        key = f'XTAG{counter[0]}X'
        placeholders[key] = m.group(0)
        counter[0] += 1
        return f' {key} '

    work = raw_value.replace('\\n', ' XNLX ')
    work = TAG_RE.sub(store, work)

    visible = re.sub(r'XTAG\d+X', '', work).replace('XNLX', '').strip()
    if not visible or not is_source_lang(visible):
        return None, None

    return work, placeholders


def postprocess_result(result, raw_value, placeholders):
    """Khôi phục tags và \\n từ kết quả dịch."""
    if not result:
        return raw_value
    for key, val in placeholders.items():
        result = re.sub(rf'\s*{re.escape(key)}\s*', val, result)
    result = re.sub(r'\s*XNLX\s*', r'\\n', result)
    return result


def translate_batch(works, translator):
    """Dịch nhiều strings trong 1 request duy nhất.
    Trả về list kết quả, hoặc None nếu thất bại / số lượng không khớp."""
    joined = BATCH_SEP.join(works)
    try:
        result = translator.translate(joined)
        if not result:
            return None
        parts = result.split(BATCH_SEP)
        if len(parts) == len(works):
            return parts
        return None
    except Exception as e:
        print(f"  [!] Batch error: {e}")
        return None


def build_batches(pending):
    """Chia pending list thành các batches theo BATCH_SIZE và MAX_BATCH_CHARS."""
    batches = []
    cur, cur_chars = [], 0
    for item in pending:
        wlen = len(item['work'])
        if cur and (len(cur) >= BATCH_SIZE or cur_chars + wlen > MAX_BATCH_CHARS):
            batches.append(cur)
            cur, cur_chars = [], 0
        cur.append(item)
        cur_chars += wlen
    if cur:
        batches.append(cur)
    return batches

# Counter for translated strings
_stats = {'changed': 0, 'total': 0}


def collect_from_event_list(event_list, pending):
    """Thu thập strings cần dịch từ event list vào danh sách pending."""
    for cmd in event_list:
        code = cmd.get('code')
        params = cmd.get('parameters')
        if not params:
            continue

        if code in (401, 405):  # Show Text / Scrolling Text
            if isinstance(params[0], str) and is_source_lang(params[0]):
                work, placeholders = preprocess_value(params[0])
                if work:
                    pending.append({
                        'raw': params[0],
                        'work': work,
                        'placeholders': placeholders,
                        'ref': params,
                        'idx': 0,
                    })

        elif code == 102:  # Show Choices
            if isinstance(params[0], list):
                for i, choice in enumerate(params[0]):
                    if isinstance(choice, str) and is_source_lang(choice):
                        work, placeholders = preprocess_value(choice)
                        if work:
                            pending.append({
                                'raw': choice,
                                'work': work,
                                'placeholders': placeholders,
                                'ref': params[0],
                                'idx': i,
                            })


def translate_file(input_file, translator):
    print(f"\n{'='*60}")
    print(f"Processing: {os.path.basename(input_file)}")
    print(f"{'='*60}")
    with open(input_file, 'r', encoding='utf-8') as f:
        data = json.load(f)

    # --- Bước 1: thu thập tất cả strings cần dịch ---
    pending = []
    for event in data.get('events', []):
        if not event:
            continue
        for page in event.get('pages', []):
            collect_from_event_list(page.get('list', []), pending)

    batches = build_batches(pending)
    print(f"  Found {len(pending)} string(s) -> {len(batches)} batch(es).")

    # --- Bước 2: dịch theo batches ---
    for batch in batches:
        works = [item['work'] for item in batch]

        results = translate_batch(works, translator)
        if results is None:
            results = []
            for item in batch:
                try:
                    r = translator.translate(item['work']) or item['raw']
                except Exception as e:
                    print(f"  [!] Error: {e}")
                    r = item['raw']
                results.append(r)
                time.sleep(REQUEST_DELAY)
        else:
            time.sleep(REQUEST_DELAY)  # 1 delay cho cả batch

        for item, raw_result in zip(batch, results):
            translated = postprocess_result(raw_result, item['raw'], item['placeholders'])
            if translated != item['raw']:
                item['ref'][item['idx']] = translated
                _stats['changed'] += 1
                if VERBOSE:
                    print(f"    {item['raw'][:60]} -> {translated[:60]}")
            _stats['total'] += 1

    with open(input_file, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"Done: {_stats['changed']}/{_stats['total']} string(s) translated")


def main():
    print(f"[Config] MODE={MODE}  TRANSLATOR={TRANSLATOR}")
    translator = get_translator()

    # If specific file(s) passed as arguments, process only those
    if len(sys.argv) > 1:
        files = sys.argv[1:]
    else:
        # Auto-discover all Map*.json in the folder
        pattern = os.path.join(MAP_FOLDER, FILE_PATTERN)
        files = sorted(glob.glob(pattern))
        if not files:
            print(f"No {FILE_PATTERN} files found in {MAP_FOLDER}")
            sys.exit(1)

        # Apply START_FILE / END_FILE filter
        names = [os.path.basename(f) for f in files]
        start_idx = names.index(START_FILE) if START_FILE and START_FILE in names else 0
        end_idx   = names.index(END_FILE)   if END_FILE   and END_FILE   in names else len(files) - 1
        files = files[start_idx:end_idx + 1]
        if not files:
            print(f"No files in range {START_FILE or 'start'} -> {END_FILE or 'end'}")
            sys.exit(1)

    print(f"Found {len(files)} file(s) to translate.")

    for filepath in files:
        _stats['changed'] = 0
        _stats['total'] = 0
        translate_file(filepath, translator)

    print(f"\nAll done!")

if __name__ == '__main__':
    main()
