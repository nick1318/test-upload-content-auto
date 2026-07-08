"""
สคริปต์แก้ไขเนื้อหาตอน (Episode) บนเว็บไซต์ mynovel.co แบบอัตโนมัติ ตามช่วงตอนที่กำหนดใน config.json
ใช้ Playwright (Sync API) เชื่อมต่อกับ Chrome ที่เปิดไว้แล้วผ่าน CDP (Remote Debugging)
โดยไม่ต้อง Login ใหม่ (ใช้ Session/Context เดิมที่ Login ค้างอยู่)

วิธีใช้งานโดยละเอียด: อ่าน README.md
"""

import html
import json
import random
import re
from pathlib import Path

from playwright.sync_api import (
    Browser,
    BrowserContext,
    Locator,
    Page,
    expect,
    sync_playwright,
)

# ============================================================
# ตั้งค่า (Config)
# ============================================================
# ข้อมูลเรื่อง/ลิงก์/ช่วงตอนที่จะแก้ไข อยู่ในไฟล์ config.json (ดูตัวอย่างใน README.md)
# ค่าด้านล่างนี้เป็นค่าตั้งค่าระดับเทคนิคที่ไม่ผูกกับเรื่องใดเรื่องหนึ่ง จึงไม่ย้ายเข้า JSON

CONFIG_PATH = Path("config.json")  # ไฟล์ตั้งค่า: name, story_page, episode_page, episode_start, episode_end

POSTS_DIR = Path("posts")          # โฟลเดอร์เก็บไฟล์ .txt ของแต่ละตอน
CDP_URL = "http://localhost:9222"  # Endpoint ของ Chrome ที่เปิดด้วย --remote-debugging-port=9222

DEFAULT_TIMEOUT_MS = 15_000   # Timeout เริ่มต้นสำหรับรอ Element / Action ต่าง ๆ
SAVE_TIMEOUT_MS = 20_000      # Timeout สำหรับรอ Modal ปิดหลังกดบันทึก (อาจใช้เวลานานกว่าปกติ)
PAGE_TRANSITION_TIMEOUT_MS = 25_000  # Timeout สำหรับรอข้อมูลโหลดใหม่ตอนเปลี่ยนหน้า Pagination (อาจช้ากว่าปกติ)

# ---- ชื่อปุ่ม / Label ต่าง ๆ บนเว็บไซต์ ----
# หมายเหตุ: ค่าเหล่านี้อ้างอิงจากข้อความในสเปกงาน หากรันแล้วหา Element ไม่เจอ
# ให้เปิด DevTools ตรวจสอบ DOM จริงแล้วแก้ไขค่าตรงนี้ (ดูหัวข้อ Troubleshooting ใน README)
EDIT_BUTTON_NAME = "แก้ไข"
TITLE_FIELD_LABEL = "ชื่อตอน"
RADIO_OPTION_NAME = "อัปเดตข้อมูล"
SAVE_BUTTON_NAME = "บันทึกการแก้ไข"
NEXT_PAGE_NAMES = ["Next", "ถัดไป"]  # ชื่อปุ่ม/ลิงก์หน้าถัดไปที่เป็นไปได้ (ใช้เป็น Fallback)

# Pagination ของเว็บนี้เป็นปุ่มไอคอนล้วน (ไม่มีข้อความ) ยืนยันจาก DOM จริงแล้วว่า:
#   - อยู่ใน <nav aria-label="pagination">
#   - ปุ่ม "ถัดไป" คือปุ่มที่มี SVG Icon Class 'lucide-chevron-right' อยู่ข้างใน
PAGINATION_NAV_SELECTOR = "nav[aria-label*='pagination' i]"
NEXT_PAGE_ICON_CLASS = "lucide-chevron-right"

# Index ของคอลัมน์ 'เลขลำดับตอน' ในตาราง (นับจาก 0)
# ยืนยันจากการตรวจสอบ DOM จริงแล้วว่าคอลัมน์แรก (index 0) เป็นคอลัมน์ว่าง/Checkbox
# เลขลำดับตอนจริงอยู่คอลัมน์ที่ 2 (index 1)
EPISODE_NUMBER_COLUMN_INDEX = 1

# ---- หน่วงเวลาแบบสุ่ม เลียนแบบจังหวะคนจริง ลดความเสี่ยงโดนระบบ Anti-bot ของเว็บบล็อก ----
# ปรับตัวเลขได้ตามความเสี่ยงที่รับได้ (ยิ่งช้ายิ่งดูเป็นคนมากขึ้น แต่รวมทุกตอนจะใช้เวลานานขึ้น)
EPISODE_DELAY_RANGE_SEC = (5.0, 12.0)   # หน่วงระหว่าง "ตอน" ต่อตอน (จุดที่สำคัญที่สุด)
ACTION_DELAY_RANGE_SEC = (0.6, 1.8)     # หน่วงสั้น ๆ ระหว่างขั้นตอนย่อยภายในตอนเดียวกัน


# ============================================================
# หน่วงเวลาแบบสุ่ม (เลียนแบบจังหวะคนจริง)
# ============================================================

def human_delay(page: Page, min_sec: float, max_sec: float) -> None:
    """
    หน่วงเวลาแบบสุ่ม (ไม่ใช่ค่าคงที่ตายตัว) เพื่อเลียนแบบจังหวะการทำงานของคนจริง
    ลดความเสี่ยงถูกระบบ Anti-bot ของเว็บตรวจจับรูปแบบการกดที่เร็ว/สม่ำเสมอผิดปกติ

    ใช้ page.wait_for_timeout() ซึ่งเป็นกลไกหน่วงเวลาของ Playwright เอง แทนการ import
    time.sleep() ของ Python ตรง ๆ แต่ข้อควรทราบคือฟังก์ชันนี้มีไว้เพื่อ "หน่วงเพื่อความปลอดภัย"
    (Throttle/Jitter) เท่านั้น ไม่ใช่การ "รอ Element ให้พร้อม" ซึ่งทุกจุดของสคริปต์ยังคงใช้
    expect()/wait_for()/locator() ตามเดิมเสมอ ไม่มีจุดไหนใช้การหน่วงเวลาแทนการรอ Element จริง
    """
    delay_ms = random.uniform(min_sec, max_sec) * 1000
    page.wait_for_timeout(delay_ms)


# ============================================================
# โหลดค่าตั้งค่าจาก config.json
# ============================================================

def load_config() -> dict:
    """
    โหลดค่าตั้งค่าจากไฟล์ config.json ซึ่งต้องมี Field ครบดังนี้:
        name           - ชื่อเรื่อง (ใช้แสดงใน Log)
        story_page     - ลิงก์หน้าเรื่อง (เก็บไว้อ้างอิง ยังไม่ได้ใช้งานจริงในสคริปต์นี้)
        episode_page   - ลิงก์หน้ารายการตอน (Episode Tab) ที่สคริปต์จะใช้เปิดจริง
        episode_start  - เลขตอนเริ่มต้นที่จะแก้ไข
        episode_end    - เลขตอนสุดท้ายที่จะแก้ไข
    คืนค่าเป็น dict ของค่าตั้งค่าทั้งหมด
    """
    if not CONFIG_PATH.exists():
        raise RuntimeError(
            f"ไม่พบไฟล์ {CONFIG_PATH} กรุณาสร้างไฟล์ config.json ตามตัวอย่างใน README.md"
        )

    try:
        with CONFIG_PATH.open(encoding="utf-8") as f:
            config = json.load(f)
    except json.JSONDecodeError as e:
        raise RuntimeError(f"config.json รูปแบบ JSON ไม่ถูกต้อง: {e}")

    required_keys = ["name", "story_page", "episode_page", "episode_start", "episode_end"]
    missing = [k for k in required_keys if k not in config]
    if missing:
        raise RuntimeError(f"config.json ขาด Field ที่จำเป็น: {', '.join(missing)}")

    return config


# ============================================================
# เชื่อมต่อ Browser
# ============================================================

def connect_browser(playwright) -> tuple[Browser, BrowserContext, Page]:
    """
    เชื่อมต่อกับ Chrome ที่เปิดไว้แล้วผ่าน CDP (--remote-debugging-port=9222)
    ใช้ Browser Context และ Session เดิมที่ Login ไว้แล้วเท่านั้น (ห้าม Login ใหม่)
    """
    browser = playwright.chromium.connect_over_cdp(CDP_URL)

    if not browser.contexts:
        raise RuntimeError(
            "ไม่พบ Browser Context กรุณาตรวจสอบว่าเปิด Chrome ด้วย "
            "--remote-debugging-port=9222 และ Login เว็บไซต์ไว้แล้วก่อนรันสคริปต์"
        )

    context = browser.contexts[0]

    # ให้สิทธิ์ Clipboard เพื่อใช้จำลองการ Paste เนื้อหาใน Editor (ดู _paste_html)
    # บาง Context ที่เชื่อมผ่าน CDP อาจไม่รองรับคำสั่งนี้ ถ้าล้มเหลวให้ข้ามไปเฉย ๆ
    # (มี Fallback เป็นการพิมพ์ทีละตัวอักษรแทนอยู่แล้ว)
    try:
        context.grant_permissions(["clipboard-read", "clipboard-write"])
    except Exception:
        pass

    # พยายามหา Tab ที่เปิดเว็บ mynovel.co ค้างอยู่แล้วก่อน ถ้าไม่เจอค่อยใช้ Tab แรก หรือเปิดใหม่
    page = None
    for p in context.pages:
        if "mynovel.co" in p.url:
            page = p
            break
    if page is None:
        page = context.pages[0] if context.pages else context.new_page()

    page.set_default_timeout(DEFAULT_TIMEOUT_MS)
    expect.set_options(timeout=DEFAULT_TIMEOUT_MS)

    return browser, context, page


# ============================================================
# นำทางไปหน้ารายการตอน + Pagination
# ============================================================

def goto_episode_page(page: Page, episode_page_url: str) -> None:
    """
    เปิดหน้ารายการตอน (Episode Tab) จาก episode_page_url ที่กำหนดใน config.json
    และรอให้ตารางโหลดแถวแรกเสร็จ
    การเรียกฟังก์ชันนี้จะทำให้ตารางกลับไปที่ 'หน้าแรก' ของ Pagination เสมอ
    """
    page.goto(episode_page_url)
    expect(page.locator("table tbody tr").first).to_be_visible()


def goto_next_page(page: Page) -> bool:
    """
    ไปหน้าถัดไปของตารางแบบ Dynamic (ห้าม Hardcode จำนวนหน้าเด็ดขาด)
    เว็บนี้ใช้ปุ่ม Pagination แบบไอคอนล้วน (ไม่มีข้อความ 'Next') จึงหาจาก SVG Icon Class เป็นหลัก
    ลำดับการค้นหา:
      1. ปุ่มไอคอน 'ถัดไป' (SVG class เป็น NEXT_PAGE_ICON_CLASS) ภายใน Pagination Nav - วิธีหลัก
         ยืนยันจากการตรวจสอบ DOM จริงแล้วว่าเว็บนี้ใช้แบบนี้
      2. ปุ่ม/ลิงก์ชื่อ 'Next' / 'ถัดไป' (เผื่อกรณีอื่นที่มีข้อความปกติ)
      3. อ่านเลขหน้าปัจจุบันจาก DOM (aria-current) แล้วกดเลขหน้าถัดไปตรง ๆ
    คืนค่า True ถ้าไปหน้าถัดไปสำเร็จ, False ถ้าไม่มีหน้าถัดไปแล้ว (หมดหน้า)
    """
    old_first_row_text = _get_first_row_text(page)

    pagination_nav = page.locator(PAGINATION_NAV_SELECTOR)

    # 1) ปุ่มไอคอน 'ถัดไป' ภายใน Pagination Nav (วิธีหลัก)
    if pagination_nav.count() > 0:
        icon_next = pagination_nav.first.locator(f"button:has(svg.{NEXT_PAGE_ICON_CLASS})")
        if icon_next.count() > 0:
            if icon_next.first.is_enabled():
                _click_and_wait_for_update(page, icon_next.first, old_first_row_text)
                return True
            return False  # ปุ่มถัดไปถูก Disable แล้ว = อยู่หน้าสุดท้าย

    # 2) Fallback: ปุ่ม/ลิงก์ชื่อ 'Next' / 'ถัดไป'
    for name in NEXT_PAGE_NAMES:
        for role in ("button", "link"):
            candidate = page.get_by_role(role, name=name, exact=False)
            if candidate.count() > 0 and candidate.first.is_visible():
                if candidate.first.is_enabled():
                    _click_and_wait_for_update(page, candidate.first, old_first_row_text)
                    return True
                return False  # เจอปุ่ม Next แต่กดไม่ได้ = หน้าสุดท้ายแล้ว

    # 3) Fallback: อ่านเลขหน้าปัจจุบันจาก DOM แล้วกดเลขหน้าถัดไปตรง ๆ
    if pagination_nav.count() > 0:
        current = pagination_nav.first.locator(
            "[aria-current='page'], .active, [aria-selected='true']"
        )
        if current.count() > 0:
            current_text = current.first.inner_text().strip()
            if current_text.isdigit():
                next_page_num = str(int(current_text) + 1)
                next_link = pagination_nav.first.get_by_text(next_page_num, exact=True)
                if next_link.count() > 0:
                    _click_and_wait_for_update(page, next_link.first, old_first_row_text)
                    return True

    return False  # ไม่พบวิธีไปหน้าถัดไปเลย ถือว่าหมดหน้าแล้ว


def _get_first_row_text(page: Page) -> str:
    """(ฟังก์ชันช่วย) ดึงข้อความแถวแรกของตาราง ใช้เทียบว่าโหลดข้อมูลหน้าใหม่แล้วหรือยัง"""
    rows = page.locator("table tbody tr")
    if rows.count() > 0:
        return rows.first.inner_text().strip()
    return ""


def _wait_for_table_update(page: Page, old_text: str) -> None:
    """
    (ฟังก์ชันช่วย) รอจนกว่าแถวแรกของตารางจะเปลี่ยนไปจากเดิม (แปลว่าโหลดข้อมูลหน้าใหม่เสร็จแล้ว)
    ใช้ wait_for_function แทน time.sleep() ตามข้อกำหนดเรื่อง Coding Style
    ใช้ PAGE_TRANSITION_TIMEOUT_MS (นานกว่า Default ปกติ) เผื่อเว็บโหลดช้าตอนเปลี่ยนหน้า
    """
    page.wait_for_function(
        """(oldText) => {
            const row = document.querySelector('table tbody tr');
            return row && row.innerText.trim() !== oldText;
        }""",
        arg=old_text,
        timeout=PAGE_TRANSITION_TIMEOUT_MS,
    )


def _click_and_wait_for_update(page: Page, button: Locator, old_text: str) -> None:
    """
    (ฟังก์ชันช่วย) กดปุ่มเปลี่ยนหน้าแล้วรอให้ตารางอัปเดต มี Retry 1 ครั้งถ้าล้มเหลว
    เผื่อกรณีเว็บช้าเป็นครั้งคราว (เช่นตอน Rate Limit หรือกำลังโหลด) ไม่ให้ทั้งตอนพังเพราะ
    ความช้าชั่วคราวเพียงครั้งเดียว ถ้า Retry แล้วยังไม่สำเร็จอีก จะปล่อยให้ Error จริงออกไป
    """
    try:
        button.click()
        _wait_for_table_update(page, old_text)
    except Exception:
        # เช็คก่อนว่าจริง ๆ อาจอัปเดตไปแล้วแค่ตรวจครั้งแรกไม่ทัน (Race Condition เล็กน้อย)
        if _get_first_row_text(page) != old_text:
            return
        # ลองกดใหม่อีก 1 ครั้ง เผื่อเป็นความช้าชั่วคราว
        button.click()
        _wait_for_table_update(page, old_text)


# ============================================================
# ค้นหาตอนในตาราง
# ============================================================

def find_episode(page: Page, episode_page_url: str, episode_number: int) -> Locator | None:
    """
    ค้นหาแถวที่ 'คอลัมน์เลขลำดับตอน' ตรงกับ episode_number ที่ต้องการเท่านั้น
    ห้ามค้นหาจากชื่อตอน (เช่น 'บทที่ 2') โดยเด็ดขาด

    หมายเหตุ: คอลัมน์แรกสุด (index 0) ของตารางจริงเป็นคอลัมน์ว่าง/Checkbox ไม่ใช่เลขลำดับตอน
    เลขลำดับตอนจริงอยู่คอลัมน์ที่ 2 (index 1) จึงใช้ EPISODE_NUMBER_COLUMN_INDEX อ้างอิงแทนเลข 0

    กลยุทธ์การค้นหา (สำคัญ - ปรับปรุงให้เร็วขึ้น):
      1. เช็คหน้าปัจจุบันก่อนเสมอ (ไม่ว่าจะเป็นหน้าไหนก็ตามจากการค้นหาตอนก่อนหน้า) เพราะตอน
         ที่ประมวลผลติดกัน (เช่น 1, 2, 3, 4, 5) มักอยู่หน้าเดียวกัน การเช็คหน้าปัจจุบันก่อน
         ช่วยลดการกด Pagination ที่ไม่จำเป็นได้มาก โดยเฉพาะเมื่อมี Rate Limit ต้องระวัง
      2. ถ้าไม่พบในหน้าปัจจุบัน ค่อยรีเซ็ตไปหน้าแรก (เพราะตารางจริงเรียงจากเลขมากไปน้อย ไม่รู้ว่า
         ตอนที่ต้องการอยู่ก่อนหรือหลังหน้าปัจจุบัน การกลับไปหน้าแรกแล้วไล่หน้าถัดไปคือวิธีที่
         รับประกันว่าหาเจอแน่นอนไม่ว่าตอนจะอยู่หน้าไหน)

    คืนค่า Locator ของแถวที่พบ หรือ None ถ้าไล่จนหมดทุกหน้าแล้วไม่พบ
    """
    target = str(episode_number)

    # 1) เช็คหน้าปัจจุบันก่อน (ถ้าเคยเปิดหน้ามาแล้วจากการค้นหาตอนก่อนหน้า)
    current_rows = page.locator("table tbody tr")
    if current_rows.count() > 0:
        for i in range(current_rows.count()):
            row = current_rows.nth(i)
            episode_number_text = row.locator("td").nth(EPISODE_NUMBER_COLUMN_INDEX).inner_text().strip()
            if episode_number_text == target:
                return row  # เจอในหน้าปัจจุบันเลย ไม่ต้องเปลี่ยนหน้าแม้แต่ครั้งเดียว

    # 2) ไม่พบในหน้าปัจจุบัน (หรือยังไม่เคยเปิดหน้าเลย) รีเซ็ตไปหน้าแรกแล้วไล่หาใหม่
    goto_episode_page(page, episode_page_url)

    while True:
        rows = page.locator("table tbody tr")
        expect(rows.first).to_be_visible()

        for i in range(rows.count()):
            row = rows.nth(i)
            episode_number_text = row.locator("td").nth(EPISODE_NUMBER_COLUMN_INDEX).inner_text().strip()
            if episode_number_text == target:
                return row

        if not goto_next_page(page):
            return None

        # หน่วงเวลาแบบสุ่มก่อนค้นหาในหน้าถัดไป ลดความเสี่ยงโดน Rate Limit ตอนไล่หลายหน้าติดกัน
        # (กรณีตอนที่หาอยู่ไกลจากหน้าแรกมาก เช่นอยู่หน้าสุดท้าย จะไล่หน้าหลายรอบติดกัน)
        human_delay(page, *ACTION_DELAY_RANGE_SEC)


# ============================================================
# เปิด Modal แก้ไข
# ============================================================

def open_editor(page: Page, row: Locator) -> Locator:
    """
    กดปุ่ม 'แก้ไข' ของแถวตอนที่พบ แล้วรอจน Modal เปิดขึ้นมา
    คืนค่า Locator ของ Modal เพื่อใช้ในขั้นตอนถัดไปทั้งหมด
    """
    edit_button = row.get_by_role("button", name=EDIT_BUTTON_NAME)
    edit_button.first.click()

    modal = page.get_by_role("dialog")
    expect(modal).to_be_visible()
    return modal


# ============================================================
# โหลดไฟล์ตอน
# ============================================================

def load_txt(episode_number: int) -> tuple[str, str] | None:
    """
    โหลดไฟล์เนื้อหาของตอนที่กำหนด เช่น posts/บทที่ 002.txt (เลขลำดับ 3 หลัก 001-140)
    บรรทัดแรกของไฟล์ = ชื่อตอน, ข้อความที่เหลือทั้งหมด = เนื้อหา
    คืนค่า (ชื่อตอน, เนื้อหา) หรือ None ถ้าไม่พบไฟล์ (ผู้เรียกต้อง Skip ตอนนี้ไป)
    """
    filepath = POSTS_DIR / f"บทที่ {episode_number:03d}.txt"

    if not filepath.exists():
        return None

    raw_text = filepath.read_text(encoding="utf-8")
    lines = raw_text.split("\n", 1)

    title = lines[0].strip()
    content = lines[1].strip() if len(lines) > 1 else ""

    return title, content


# ============================================================
# กรอกชื่อตอน (Input แยกต่างหากจาก Editor)
# ============================================================

def update_title(modal: Locator, title: str) -> None:
    """กรอกชื่อตอนลงในช่อง Input ชื่อตอน (ภายใน Modal)"""
    title_input = modal.get_by_label(TITLE_FIELD_LABEL)

    if title_input.count() == 0:
        # เผื่อเว็บไม่ได้ผูก <label> ไว้กับ Input โดยตรง ลองหาแบบ Placeholder แทน
        title_input = modal.get_by_placeholder(TITLE_FIELD_LABEL)

    expect(title_input.first).to_be_visible()
    title_input.first.fill(title)


# ============================================================
# กรอกเนื้อหาใน Editor (Tiptap / ProseMirror)
# ============================================================

def update_content(page: Page, modal: Locator, title: str, content: str) -> None:
    """
    ใส่เนื้อหา Tiptap โดยตรงผ่าน DOM
    รูปแบบ:
    - title ตัวหนา
    - เว้น 1 บรรทัด
    - เนื้อหาปกติ
    """

    editor = modal.locator("[contenteditable='true']").first
    expect(editor).to_be_visible()

    editor.click()

    # ล้างข้อมูลเก่า
    page.keyboard.press("Control+A")
    page.keyboard.press("Backspace")


    # สร้าง HTML ตามโครงสร้าง ProseMirror
    html_content = []

    # title bold
    html_content.append(
        f"<p><strong>{html.escape(title)}</strong></p>"
    )

    # เว้นบรรทัด
    html_content.append(
        "<p></p>"
    )


    # เนื้อหา
    for line in content.split("\n"):

        if line.strip():

            html_content.append(
                f"<p>{html.escape(line)}</p>"
            )

        else:

            html_content.append(
                "<p></p>"
            )


    final_html = "".join(html_content)


    # ใส่เข้า editor ด้วย clipboard HTML
    page.evaluate(
        """
        (html) => {

            const editor =
            document.querySelector('[contenteditable="true"]');


            const data =
            new DataTransfer();


            data.setData(
                "text/html",
                html
            );


            const event =
            new ClipboardEvent(
                "paste",
                {
                    clipboardData:data,
                    bubbles:true,
                    cancelable:true
                }
            );


            editor.dispatchEvent(event);

        }
        """,
        final_html
    )


    page.wait_for_timeout(1000)


def update_content(page: Page, modal: Locator, title: str, content: str) -> None:
    """
    อัปเดตเนื้อหา Tiptap Editor

    รูปแบบ:
    - ชื่อตอน = ตัวหนา
    - เว้นบรรทัด 1 บรรทัด
    - เนื้อหา = ตัวปกติ
    """

    editor = modal.locator("[contenteditable='true']").first
    expect(editor).to_be_visible()


    # คลิก Editor
    editor.click()


    # ล้างเนื้อหาเก่า
    page.keyboard.press("Control+A")
    page.keyboard.press("Backspace")


    # สร้าง HTML สำหรับ Tiptap
    parts = []


    # ชื่อตอน ตัวหนา
    parts.append(
        f"<p><strong>{html.escape(title)}</strong></p>"
    )


    # เว้นบรรทัด
    parts.append(
        "<p><br></p>"
    )


    # เนื้อหา
    for line in content.splitlines():

        if line.strip():

            parts.append(
                f"<p>{html.escape(line)}</p>"
            )

        else:

            parts.append(
                "<p><br></p>"
            )


    final_html = "".join(parts)


    # Paste เข้า Editor
    _paste_html(page, final_html)


    # รอ Editor update
    page.wait_for_timeout(1000)

# ============================================================
# เลือก Radio + บันทึก
# ============================================================

def select_update_info(modal: Locator) -> None:
    """เลือก Radio button 'อัปเดตข้อมูล' (ภายใน Modal)"""
    radio = modal.get_by_role("radio", name=RADIO_OPTION_NAME)
    expect(radio.first).to_be_visible()
    radio.first.check()


def save_episode(page: Page, modal: Locator) -> None:
    """กดปุ่ม 'บันทึกการแก้ไข' แล้วรอจน Modal ปิดสนิทก่อนไปตอนถัดไป"""
    save_button = modal.get_by_role("button", name=SAVE_BUTTON_NAME)
    expect(save_button.first).to_be_enabled()
    save_button.first.click()

    expect(modal).to_be_hidden(timeout=SAVE_TIMEOUT_MS)


# ============================================================
# Main
# ============================================================

def main() -> None:
    """
    ฟังก์ชันหลัก: โหลด config.json -> เชื่อมต่อ Browser -> วนแก้ไขตอนตามช่วงที่กำหนดทีละตอน
    ตาม Workflow: โหลดไฟล์ -> หาตอนในตาราง -> เปิด Modal -> กรอกชื่อ/เนื้อหา -> เลือก Radio -> บันทึก
    """
    config = load_config()
    episode_page_url = config["episode_page"]
    episode_start = int(config["episode_start"])
    episode_end = int(config["episode_end"])

    print(f"เรื่อง: {config['name']}")
    print(f"แก้ไขตอนที่ {episode_start} ถึง {episode_end}")

    with sync_playwright() as p:
        browser, context, page = connect_browser(p)

        for episode_number in range(episode_start, episode_end + 1):
            print(f"กำลังแก้ไขตอน {episode_number}")

            try:
                loaded = load_txt(episode_number)
                if loaded is None:
                    print("Skip")
                    continue  # ไม่มีการเรียกเว็บเลยในเคสนี้ ข้ามไปตอนถัดไปโดยไม่ต้องหน่วงเวลา
                title, content = loaded
                print("โหลดไฟล์")

                row = find_episode(page, episode_page_url, episode_number)
                if row is None:
                    print("Episode not found")
                    human_delay(page, *EPISODE_DELAY_RANGE_SEC)
                    continue
                print("พบตอน")

                modal = open_editor(page, row)
                print("เปิด Modal")
                human_delay(page, *ACTION_DELAY_RANGE_SEC)

                update_title(modal, title)
                human_delay(page, *ACTION_DELAY_RANGE_SEC)

                update_content(page, modal, title, content)
                human_delay(page, *ACTION_DELAY_RANGE_SEC)

                select_update_info(modal)
                print("อัปเดตข้อมูล")
                human_delay(page, *ACTION_DELAY_RANGE_SEC)

                save_episode(page, modal)
                print("บันทึกสำเร็จ")
                human_delay(page, *EPISODE_DELAY_RANGE_SEC)

            except Exception as e:
                # ดักข้อผิดพลาดรายตอน เพื่อให้สคริปต์ทำงานตอนถัดไปต่อได้ ไม่หยุดทั้งหมดเพราะ 1 ตอนพัง
                print(f"เกิดข้อผิดพลาดที่ตอน {episode_number}: {e}")
                human_delay(page, *EPISODE_DELAY_RANGE_SEC)
                continue

        print("ทำงานเสร็จสิ้นทุกตอนแล้ว")
        # หมายเหตุ: ไม่เรียก browser.close() เพราะเป็น Browser ที่ผู้ใช้เปิดเองผ่าน CDP
        # การเรียก close() อาจไปปิด Browser หลักของผู้ใช้โดยไม่ตั้งใจ จึงปล่อยให้ Session
        # หลุดการเชื่อมต่อไปเองเมื่อสคริปต์จบการทำงาน (Browser ยังเปิดอยู่ตามปกติ)


if __name__ == "__main__":
    main()