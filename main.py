import io
import random
import zipfile
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Annotated
from urllib.parse import quote

from fastapi import Cookie, Depends, FastAPI, Form, HTTPException, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from jose import JWTError, jwt
from PIL import Image, ImageDraw, ImageFont
from zoneinfo import ZoneInfo

# ─── App setup ───────────────────────────────────────────────────────────────

app = FastAPI()
app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")

# ─── Auth config) ───────────────────────────

SECRET_KEY = "change-me-before-deploy-use-openssl-rand-hex-32"
ALGORITHM  = "HS256"
TOKEN_EXPIRE_HOURS = 8

USERS = {"admin": "1234"}  # TODO: ใช้ DB + bcrypt จริง ๆ ใน production


def create_token(username: str) -> str:
    expire = datetime.now(timezone.utc) + timedelta(hours=TOKEN_EXPIRE_HOURS)
    return jwt.encode({"sub": username, "exp": expire}, SECRET_KEY, algorithm=ALGORITHM)


def get_current_user(token: str | None = Cookie(default=None, alias="access_token")) -> str:
    if not token:
        raise HTTPException(status_code=status.HTTP_307_TEMPORARY_REDIRECT, headers={"Location": "/login"})
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        return payload["sub"]
    except JWTError:
        raise HTTPException(status_code=status.HTTP_307_TEMPORARY_REDIRECT, headers={"Location": "/login"})


CurrentUser = Annotated[str, Depends(get_current_user)]


# ─── Image/font cache (โหลดครั้งเดียวตอน startup) ───────────────────────────

@lru_cache(maxsize=1)
def _load_bg() -> Image.Image:
    """
    โหลดภาพพื้นหลังครั้งเดียว แล้ว cache ไว้ใน RAM
    เปลี่ยนมาใช้เทมเพลตใหม่ (New_BG_Baan.jpg, ขนาด 896x1195)
    อย่าลืมนำไฟล์นี้ไปวางไว้ที่ static/New_BG_Baan.jpg
    """
    return Image.open("static/Baan.jpg").convert("RGBA")


@lru_cache(maxsize=8)
def _load_font(size: int) -> ImageFont.FreeTypeFont:
    """Cache แต่ละขนาด font แยกกัน"""
    return ImageFont.truetype("static/GoogleSans_17pt-Bold.ttf", size)


# ─── Layout & style constants สำหรับเทมเพลตใหม่ (New_BG_Baan.jpg) ───────────
# พิกัดด้านล่างวัดจากภาพเทมเพลตขนาด 896x1195 — ถ้าเปลี่ยนไฟล์พื้นหลังเป็น
# ขนาดอื่น ต้องปรับพิกัดพวกนี้ใหม่ให้ตรงกับตำแหน่งจริงบนภาพ

COLOR_NAVY  = "#0a1a4d"  # ใช้กับตัวอักษรบนพื้นที่สีขาว (วันที่/หัวข้อ/เลข Main/เลขเน้นพิเศษ)
COLOR_WHITE = "#ffffff"  # ใช้กับตัวเลขในกล่องสีกรมท่า (กลุ่มเลข 2 หลัก/3 หลัก)
COLOR_GOLD  = "#d4af37"

# หัวข้อ: วันที่ + ชื่อประเภทหวย (พื้นที่ว่างสีขาวด้านบนสุด เหนือวงแหวน)
DATE_POS         = (370, 40)
DATE_FONT_SIZE   = 40
TITLE_Y          = 105
TITLE_MAX_WIDTH  = 636   # เว้นระยะไม่ให้ชนลายมุมกระดาษซ้าย-ขวา

# เลข Main ตัวเดียว (0-9) วางตรงกลางวงแหวนจาง ๆ เหนือกล่อง
MAIN_DIGIT_CENTER    = (448, 500)
MAIN_DIGIT_FONT_SIZE = 350

# กล่องสีกรมท่า "วิ่งรูด": บรรทัดบน = เลข 2 หลัก 3 ตัว, บรรทัดล่าง = เลข 3 หลัก 2 ตัว
LINE1_Y_CENTER  = 710
LINE1_X_CENTERS = (282, 448, 614)
LINE1_FONT_SIZE = 75

LINE2_Y_CENTER  = 800
LINE2_X_CENTERS = (350, 546)
LINE2_FONT_SIZE = 75

# เลขเน้นพิเศษ (2 หลัก 1 ตัว) ใต้กล่อง เหนือแบนเนอร์ล่าง
SPECIAL_CENTER    = (448, 950)
SPECIAL_FONT_SIZE = 190


# ─── Drawing helpers ─────────────────────────────────────────────────────────

def _get_auto_font(draw: ImageDraw.ImageDraw, text: str, max_width: int,
                   start: int = 55, min_size: int = 20) -> ImageFont.FreeTypeFont:
    for size in range(start, min_size - 1, -1):
        font = _load_font(size)
        w = draw.textbbox((0, 0), text, font=font)[2]
        if w <= max_width:
            return font
    return _load_font(min_size)


def _bold_text(draw: ImageDraw.ImageDraw, xy: tuple[float, float], text: str,
               font: ImageFont.FreeTypeFont, fill: str, 
               stroke_width: int = 0, stroke_fill: str = "#000000",
               offset: tuple[int, int] = (0, 0), offset_fill: str = None,
               offset_stroke_width: int = 0, offset_stroke_fill: str = "#FFFFFF",
               offset_stroke2_width: int = 0, offset_stroke2_fill: str = None) -> None:
    """วาดข้อความปกติ รองรับเส้นขอบหลัก และเงาที่มีเส้นขอบซ้อนกัน 2 ชั้น"""
    x, y = xy
    
    if offset != (0, 0) and offset_fill:
        ox, oy = offset
        
        # 1. วาดเส้นขอบเงาชั้นนอกสุด (ชั้นล่างสุด)
        if offset_stroke2_width > 0 and offset_stroke2_fill:
            total_offset_stroke = offset_stroke_width + offset_stroke2_width
            draw.text((x + ox, y + oy), text, font=font, fill=offset_stroke2_fill, 
                      stroke_width=total_offset_stroke, stroke_fill=offset_stroke2_fill)
                      
        # 2. วาดเงาหลักและเส้นขอบเงาชั้นใน (ชั้นกลาง)
        draw.text((x + ox, y + oy), text, font=font, fill=offset_fill, 
                  stroke_width=offset_stroke_width, stroke_fill=offset_stroke_fill)
                  
    # 3. วาดข้อความหลักทับด้านหน้าสุด (ชั้นบนสุด)
    draw.text((x, y), text, font=font, fill=fill, 
              stroke_width=stroke_width, stroke_fill=stroke_fill)


def _draw_centered(draw: ImageDraw.ImageDraw, center: tuple[int, int], text: str,
                   font: ImageFont.FreeTypeFont, fill: str, 
                   stroke_width: int = 0, stroke_fill: str = "#000000",
                   offset: tuple[int, int] = (0, 0), offset_fill: str = None,
                   offset_stroke_width: int = 0, offset_stroke_fill: str = "#FFFFFF",
                   offset_stroke2_width: int = 0, offset_stroke2_fill: str = None) -> None:
    """วาดข้อความกึ่งกลาง รองรับเส้นขอบหลัก และเงาที่มีเส้นขอบซ้อนกัน 2 ชั้น"""
    cx, cy = center
    bbox = draw.textbbox((0, 0), text, font=font)
    w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]
    
    x = cx - w / 2 - bbox[0]
    y = cy - h / 2 - bbox[1]
    
    if offset_fill is not None:
        ox, oy = offset
        # ... (โค้ดส่วนที่เหลือในบล็อกนี้คงเดิม)
        
        # 1. วาดเส้นขอบเงาชั้นนอกสุด (ชั้นล่างสุด)
        if offset_stroke2_width > 0 and offset_stroke2_fill:
            # ความหนาชั้นนอกสุด ต้องเอาความหนาชั้นในมารวมด้วย เพื่อให้มันใหญ่ทะลุออกมา
            total_offset_stroke = offset_stroke_width + offset_stroke2_width
            draw.text((x + ox, y + oy), text, font=font, fill=offset_stroke2_fill, 
                      stroke_width=total_offset_stroke, stroke_fill=offset_stroke2_fill)
                      
        # 2. วาดเงาหลักและเส้นขอบเงาชั้นใน (ชั้นกลาง)
        draw.text((x + ox, y + oy), text, font=font, fill=offset_fill, 
                  stroke_width=offset_stroke_width, stroke_fill=offset_stroke_fill)
                  
    # 3. วาดข้อความหลักทับด้านหน้าสุด (ชั้นบนสุด)
    draw.text((x, y), text, font=font, fill=fill, 
              stroke_width=stroke_width, stroke_fill=stroke_fill)

# ─── Number generation ───────────────────────────────────────────────────────

def _generate_numbers(main: int) -> tuple[list[str], list[str], str]:
    """
    สุ่มเลขตามกติกาใหม่ โดยยึดเลข Main (0-9) เป็นหลักทุกกลุ่ม:
      - เลข 2 หลัก 3 ตัว: Main นำ ตามด้วยเลขอื่น (ไม่ซ้ำกันเอง)
      - เลข 3 หลัก 2 ตัว: Main + เลขอื่นอีก 2 ตัว สลับตำแหน่งกันได้ (ไม่ซ้ำกันเอง)
      - เลขเน้นพิเศษ 2 หลัก 1 ตัว: Main นำ ตามด้วยเลขอื่นอีก 1 ตัว

    เลขรอง (ตัวที่ตามหลัง Main) ที่ต้องใช้ทั้งหมดมี 3 + 4 + 1 = 8 ตัว
    สุ่มแบบไม่ใส่คืน (without replacement) จากเลข 0-9 ที่ไม่ใช่ Main
    (เหลือให้เลือก 9 ตัว ใช้จริง 8 ตัว) ทำให้เลขทุกตัวที่สร้างออกมา
    การันตีว่าไม่ซ้ำกันเองแน่นอนทั้งชุด
    """
    pool = [d for d in range(10) if d != main]
    random.shuffle(pool)

    two_digit_secondaries = pool[0:3]
    three_digit_pair_a    = pool[3:5]
    three_digit_pair_b    = pool[5:7]
    special_secondary     = pool[7]

    two_digit = [f"{main}{d}" for d in two_digit_secondaries]

    three_digit = []
    for pair in (three_digit_pair_a, three_digit_pair_b):
        digits = [main, *pair]
        random.shuffle(digits)  # สลับตำแหน่งได้
        three_digit.append("".join(map(str, digits)))

    special = f"{main}{special_secondary}"

    return two_digit, three_digit, special


# ─── Image generation (ไม่แตะ disk เลย) ─────────────────────────────────────

def create_image_bytes(lottery_type: str) -> bytes:
    """
    สร้างรูปภาพในหน่วยความจำและคืนค่าเป็น bytes (JPEG)
    ไม่มีการเขียนไฟล์ลง disk เลย
    """
    # deepcopy เพื่อไม่ให้แก้ไข cached image โดยตรง
    image = deepcopy(_load_bg()).convert("RGB")
    draw  = ImageDraw.Draw(image)

    # ─── หัวข้อ: วันที่ + ชื่อประเภทหวย ────────────────────────────────────
    date_text = datetime.now(ZoneInfo("Asia/Bangkok")).strftime("%d.%m.%y")
    draw.text(DATE_POS, date_text, font=_load_font(DATE_FONT_SIZE), fill=COLOR_NAVY)

    font_auto = _get_auto_font(draw, lottery_type, TITLE_MAX_WIDTH, start=110)
    bbox = draw.textbbox((0, 0), lottery_type, font=font_auto)
    x_pos = (image.width - (bbox[2] - bbox[0])) // 2
    
    # 2. วาดชื่อหวย พร้อมใส่เส้นขอบสีขาว หนา 4px 
    _bold_text(draw, (x_pos, TITLE_Y), lottery_type, font_auto, fill=COLOR_NAVY, 
               stroke_width=4, stroke_fill=COLOR_WHITE,
               offset=(1,1), offset_fill=COLOR_WHITE,
               offset_stroke_width=6, offset_stroke_fill="#bf6e11")

    # ─── สุ่มเลข ────────────────────────────────────────────────────────────
    main_digit = random.randint(0, 9)
    two_digit, three_digit, special = _generate_numbers(main_digit)

    # ─── วาดเลข Main กึ่งกลางวงแหวน ────────────────────────────────────────
    # เลข Main (ตัวสีกรมท่า ขอบสีขาว หนา 6px)
    _draw_centered(draw, MAIN_DIGIT_CENTER, str(main_digit),
                   _load_font(MAIN_DIGIT_FONT_SIZE), fill=COLOR_WHITE, 
                   stroke_width=6, stroke_fill=COLOR_NAVY,     # เส้นขอบตัวหลัก
                   offset=(15, 15), offset_fill=COLOR_NAVY,      # ตั้งค่าเงาและสีเงา
                   offset_stroke_width=10, offset_stroke_fill=COLOR_WHITE, # ขอบเงาชั้นที่ 1 (ใน)
                   offset_stroke2_width=5, offset_stroke2_fill="#fffaed") # ขอบเงาชั้นที่ 2 (นอกสุด)
    
    # ─── วาดเลข 2 หลัก 3 ตัว (บรรทัดบนในกล่อง) ────────────────────────────
    font_line1 = _load_font(LINE1_FONT_SIZE)
    for cx, val in zip(LINE1_X_CENTERS, two_digit):
        # เลข 2 หลัก (ตัวสีขาว ขอบสีกรมท่า หนา 3px)
        _draw_centered(draw, (cx, LINE1_Y_CENTER), val, font_line1, fill=COLOR_WHITE, 
                       stroke_width=2, stroke_fill=COLOR_GOLD,     # เส้นขอบตัวหลัก
                       offset=(3, 3), offset_fill=COLOR_NAVY,      # ตั้งค่าเงาและสีเงา
                       offset_stroke_width=1, offset_stroke_fill="#bf6e11")

    # ─── วาดเลข 3 หลัก 2 ตัว (บรรทัดล่างในกล่อง) ──────────────────────────
    font_line2 = _load_font(LINE2_FONT_SIZE)
    for cx, val in zip(LINE2_X_CENTERS, three_digit):
        # เลข 3 หลัก (ตัวสีขาว ขอบสีกรมท่า หนา 3px)
        _draw_centered(draw, (cx, LINE2_Y_CENTER), val, font_line2, fill=COLOR_WHITE, 
                       stroke_width=2, stroke_fill=COLOR_GOLD,     # เส้นขอบตัวหลัก
                       offset=(3, 3), offset_fill=COLOR_NAVY,      # ตั้งค่าเงาและสีเงา
                       offset_stroke_width=1, offset_stroke_fill="#bf6e11")
    # ─── วาดเลขเน้นพิเศษ ───────────────────────────────────────────────────
    # เลขเน้นพิเศษ (ตัวสีกรมท่า ขอบสีขาว หนา 4px)
    _draw_centered(draw, SPECIAL_CENTER, special,
                   _load_font(SPECIAL_FONT_SIZE), fill=COLOR_WHITE, 
                   stroke_width=6, stroke_fill=COLOR_NAVY,     # เส้นขอบตัวหลัก
                   offset=(10, 10), offset_fill=COLOR_NAVY,      # ตั้งค่าเงาและสีเงา
                   offset_stroke_width=10, offset_stroke_fill=COLOR_WHITE, # ขอบเงาชั้นที่ 1 (ใน)
                   offset_stroke2_width=5, offset_stroke2_fill="#fffaed") # ขอบเงาชั้นที่ 2 (นอกสุด)

    # ─── คืนค่าเป็น bytes (ไม่เซฟไฟล์) ────────────────────────────────────
    buf = io.BytesIO()
    image.save(buf, format="JPEG", quality=85, optimize=True)
    buf.seek(0)
    return buf.read()


# ─── Routes ──────────────────────────────────────────────────────────────────

@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    return templates.TemplateResponse("login.html", {"request": request})


@app.post("/login")
async def login(
    username: str = Form(...),
    password: str = Form(...),
):
    if USERS.get(username) != password:
        raise HTTPException(status_code=400, detail="ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง")
    response = RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)
    response.set_cookie(
        key="access_token",
        value=create_token(username),
        httponly=True,
        samesite="lax",
        max_age=TOKEN_EXPIRE_HOURS * 3600,
    )
    return response


@app.get("/logout")
async def logout():
    response = RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)
    response.delete_cookie("access_token")
    return response


@app.get("/", response_class=HTMLResponse)
async def lottery_page(request: Request, user: CurrentUser):
    return templates.TemplateResponse("index.html", {"request": request, "user": user})


@app.post("/")
async def lottery_generate(
    user: CurrentUser,
    lottery_type: list[str] = Form(...),
):
    if not lottery_type:
        raise HTTPException(status_code=400, detail="กรุณาเลือกประเภทหวยอย่างน้อย 1 รายการ")

    # --- 1. เตรียมข้อมูลและเรียงลำดับตามเวลาก่อน ---
    parsed_items = []
    for lt_data in lottery_type:
        # แยกเวลาและชื่อหวย (เช่น "08:25" กับ "ลาว EXTRA")
        time_str, name_str = lt_data.split("|", 1) if "|" in lt_data else ("", lt_data)
        parsed_items.append({
            "time": time_str, 
            "name": name_str
        })
    
    # เรียงลำดับจากเช้าไปดึก (ถ้าไม่มีเวลา กำหนดเป็น "99:99" เพื่อดันไปอยู่ท้ายสุด)
    parsed_items.sort(key=lambda x: x["time"] if x["time"] else "99:99")

    # ─── ไฟล์เดียว: ส่งตรง ─────────────────────────────────────────────────
    if len(parsed_items) == 1:
        item = parsed_items[0]
        time_str = item["time"]
        name_str = item["name"]
        
        filename = f"{time_str.replace(':', '.')}_{name_str}.jpg" if time_str else f"{name_str}.jpg"
        encoded_filename = quote(filename)
        
        # นำ main1, main2 ออกจากฟังก์ชัน
        img_bytes = create_image_bytes(name_str)
        return StreamingResponse(
            io.BytesIO(img_bytes),
            media_type="image/jpeg",
            headers={"Content-Disposition": f"attachment; filename*=utf-8''{encoded_filename}"},
        )

    # ─── หลายไฟล์: ZIP ใน RAM ──────────────────────────────────────────────
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        # ใช้ enumerate สร้างเลขลำดับ 1, 2, 3...
        for index, item in enumerate(parsed_items, start=1):
            time_str = item["time"]
            name_str = item["name"]
            
            # --- 2. สร้างเลขลำดับ (01, 02, 03...) ไว้หน้าสุด ---
            prefix = f"{index:02d}_" 
            time_part = f"{time_str.replace(':', '.')}_" if time_str else ""
            
            # ประกอบชื่อไฟล์ (เช่น "01_08.25_ลาว EXTRA.jpg" หรือ "15_หวยรัฐบาล.jpg")
            filename = f"{prefix}{time_part}{name_str}.jpg"
            
            # นำ main1, main2 ออกจากฟังก์ชัน
            zf.writestr(filename, create_image_bytes(name_str))
    zip_buf.seek(0)

    return StreamingResponse(
        zip_buf,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="lottery_results.zip"'},
    )


# ─── Entrypoint ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import os
    import uvicorn
    uvicorn.run("main:app", host="0.0.0.0", port=int(os.getenv("PORT", 8000)), reload=False)
