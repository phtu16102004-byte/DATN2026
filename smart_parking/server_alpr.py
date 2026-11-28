"""
server_alpr.py - Flask API nhận diện biển số xe
Luồng: Pi 4 gửi ảnh -> YOLOv8 (best.pt) tìm & crop biển số -> EasyOCR đọc ký tự -> trả JSON
Chạy: python server_alpr.py   |   Trang test: http://localhost:5000
"""
import base64
import os
import re
import time
import traceback
from statistics import median

import cv2
import numpy as np
import easyocr
import torch
from flask import Flask, request, jsonify
from ultralytics import YOLO
from werkzeug.exceptions import HTTPException

# ---------------- Cấu hình ----------------
MODEL_PATH = os.getenv("MODEL_PATH", "best.pt")
DET_CONF = float(os.getenv("DET_CONF", "0.4"))
_pc = os.getenv("PLATE_CLASS", "")
PLATE_CLASS = int(_pc) if _pc != "" else None
PAD_RATIO = 0.12
ALLOWLIST = "0123456789ABCDEFGHKLMNPRSTUVXYZ.-"
USE_GPU = torch.cuda.is_available()
DEBUG_DIR = os.getenv("DEBUG_DIR", "debug")
os.makedirs(DEBUG_DIR, exist_ok=True)
VN_PLATE = re.compile(r"^\d{2}[A-Z][A-Z0-9]?\d{4,5}$")
VN_LETTERS = "ABCDEFGHKLMNPRSTUVXYZ"             # chữ series hợp lệ (biển VN không dùng I, J, O, Q, W)
ALLOW_DIGITS = "0123456789.-"
ALLOW_LETTERS = VN_LETTERS + ".-"
EXTRA_PASSES = os.getenv("EXTRA_PASSES", "1") == "1"   # đặt 0 để OCR nhanh hơn (kém chính xác hơn)

# ---------------- Nạp mô hình ----------------
app = Flask(__name__)
print(f"[INFO] Nạp YOLO: {MODEL_PATH} | GPU: {USE_GPU}")
detector = YOLO(MODEL_PATH)
print("[INFO] Nạp EasyOCR...")
reader = easyocr.Reader(["en"], gpu=USE_GPU)
print("[INFO] Server sẵn sàng.")


# ---------------- Hàm xử lý ----------------
def decode_image(req):
    if "image" in req.files:
        data = req.files["image"].read()
    else:
        data = req.get_data()
    if not data:
        return None
    arr = np.frombuffer(data, np.uint8)
    return cv2.imdecode(arr, cv2.IMREAD_COLOR)


def detect_plate(img):
    result = detector(img, conf=DET_CONF, verbose=False)[0]
    boxes = list(result.boxes)
    if PLATE_CLASS is not None:
        boxes = [b for b in boxes if int(b.cls[0]) == PLATE_CLASS]
    if not boxes:
        return None
    best = max(boxes, key=lambda b: float(b.conf[0]))
    x1, y1, x2, y2 = map(int, best.xyxy[0].tolist())
    h, w = img.shape[:2]
    pw, ph = int((x2 - x1) * PAD_RATIO), int((y2 - y1) * PAD_RATIO)
    x1, y1 = max(0, x1 - pw), max(0, y1 - ph)
    x2, y2 = min(w, x2 + pw), min(h, y2 + ph)
    return img[y1:y2, x1:x2], [x1, y1, x2, y2], float(best.conf[0]), detector.names[int(best.cls[0])]


# Ma trận làm sắc nét 3x3: nhấn mạnh nét chữ bị mờ (M, N, ...) trước khi OCR
SHARPEN_KERNEL = np.array([[0, -1, 0],
                           [-1, 5, -1],
                           [0, -1, 0]], dtype=np.float32)


def make_variants(crop):
    h = crop.shape[0]
    scale = max(1.0, 160.0 / max(h, 1))
    big = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC) if scale > 1 else crop
    big = cv2.copyMakeBorder(big, 12, 12, 16, 16, cv2.BORDER_REPLICATE)
    gray = cv2.cvtColor(big, cv2.COLOR_BGR2GRAY)
    clahe_op = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    clahe = clahe_op.apply(gray)
    # làm sắc nét ảnh xám rồi mới tăng tương phản (tránh khuếch đại nhiễu của CLAHE hai lần)
    sharp = clahe_op.apply(cv2.filter2D(gray, -1, SHARPEN_KERNEL))
    _, otsu = cv2.threshold(cv2.GaussianBlur(gray, (3, 3), 0), 0, 255,
                            cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return {"color": big, "clahe": clahe, "sharp": sharp, "otsu": otsu}


TO_DIGIT = {"O": "0", "D": "0", "Q": "0", "I": "1", "L": "1", "B": "8", "S": "5", "Z": "2", "G": "6"}
TO_LETTER = {"0": "D", "8": "B", "5": "S", "6": "G", "2": "Z"}


def trim_plate(p, cls_name):
    if "long" in cls_name:
        max_len = 9 if len(p) > 3 and p[3].isalpha() else 8
    else:
        max_len = 9
    return p[:max_len]


def is_valid_plate(p):
    return len(p) >= 7 and bool(VN_PLATE.match(p)) and p[2] in VN_LETTERS


def strip_lines(lines):
    out = [re.sub(r"[^0-9A-Z]", "", l) for l in lines]
    return [l for l in out if l]


def role_of(pos):
    """Vị trí trong biển: 2 số tỉnh, 1 chữ series, phần sau là số."""
    if pos in (0, 1) or pos >= 4:
        return "digit"
    if pos == 2:
        return "letter"
    return "keep"            # vị trí 3 có thể là chữ (29LD...) hoặc số (59X1...)


def pick(role, a, d, l):
    """Chỉ sửa ký tự khi nó SAI vai trò (số mà đọc ra chữ, hoặc chữ series mà đọc ra số)."""
    if role == "digit":
        if a.isdigit():
            return a
        return d if d.isdigit() else TO_DIGIT.get(a, a)
    if role == "letter":
        if a in VN_LETTERS:
            return a
        if l and l in VN_LETTERS:
            return l
        return TO_LETTER.get(a, a)
    return a


def fuse(a_lines, d_lines, l_lines):
    """Ghép 3 lượt OCR (chữ+số, chỉ số, chỉ chữ) theo từng dòng của biển."""
    same = len(a_lines) == len(d_lines) == len(l_lines)
    out, pos = [], 0
    for i, a in enumerate(a_lines):
        d = d_lines[i] if same and len(d_lines[i]) == len(a) else ""
        l = l_lines[i] if same and len(l_lines[i]) == len(a) else ""
        for j, ch in enumerate(a):
            out.append(pick(role_of(pos), ch, d[j] if d else "", l[j] if l else ""))
            pos += 1
    return "".join(out)


def ocr_lines(im, allow):
    res = reader.readtext(im, allowlist=allow, detail=1, paragraph=False)
    lines, conf = group_lines(res)
    lines = [re.sub(r"[^0-9A-Z.\-]", "", l.upper()) for l in lines]
    return [l for l in lines if l], float(conf)


def read_plate(crop, cls_name=""):
    cands = []
    for name, im in make_variants(crop).items():
        a_raw, conf = ocr_lines(im, ALLOWLIST)
        a = strip_lines(a_raw)
        d, l = [], []
        if EXTRA_PASSES and a:
            d = strip_lines(ocr_lines(im, ALLOW_DIGITS)[0])
            l = strip_lines(ocr_lines(im, ALLOW_LETTERS)[0])
        plate = trim_plate(fuse(a, d, l), cls_name)
        if plate:
            cands.append({"plate": plate, "display": " ".join(a_raw), "conf": conf,
                          "variant": name, "valid": is_valid_plate(plate)})
    if not cands:
        return {"plate": "", "plate_display": "", "ocr_confidence": 0.0, "variant": "none",
                "agree": 0, "reliable": False, "candidates": []}

    best = max(cands, key=lambda c: c["conf"] + (0.5 if c["valid"] else 0.0))
    agree = sum(1 for c in cands if c["plate"] == best["plate"])
    return {
        "plate": best["plate"],
        "plate_display": best["display"],
        "ocr_confidence": round(float(best["conf"]), 3),
        "variant": best["variant"],
        "agree": int(agree),
        # độ tin cậy của OCR có thể cao mà vẫn sai ký tự, nên chỉ tin khi đúng định dạng VN và >= 2 phiên bản ảnh đọc giống nhau
        "reliable": bool(best["valid"]) and bool(agree >= 2),
        "candidates": [{"variant": c["variant"], "plate": c["plate"], "conf": round(float(c["conf"]), 3)}
                       for c in cands],
    }


def group_lines(results):
    items = []
    for box, text, conf in results:
        ys = [p[1] for p in box]
        xs = [p[0] for p in box]
        items.append({"cy": sum(ys) / 4, "cx": sum(xs) / 4,
                      "h": max(ys) - min(ys), "text": text, "conf": conf})
    if not items:
        return [], 0.0
    max_h = max(i["h"] for i in items)
    items = [i for i in items if i["h"] >= 0.55 * max_h]   # bỏ chữ nhỏ như "VIE"
    med_h = median(i["h"] for i in items) or 1
    items.sort(key=lambda i: i["cy"])
    lines = []
    for it in items:
        if lines and abs(it["cy"] - lines[-1]["cy"]) < 0.6 * med_h:
            lines[-1]["items"].append(it)
            n = len(lines[-1]["items"])
            lines[-1]["cy"] = (lines[-1]["cy"] * (n - 1) + it["cy"]) / n
        else:
            lines.append({"cy": it["cy"], "items": [it]})
    texts = []
    for ln in lines:
        ln["items"].sort(key=lambda i: i["cx"])
        texts.append("".join(i["text"] for i in ln["items"]))
    avg_conf = sum(i["conf"] for i in items) / len(items)
    return texts, avg_conf


# ---------------- Trang web test ----------------
def to_b64(img):
    ok, buf = cv2.imencode(".jpg", img)
    return "data:image/jpeg;base64," + base64.b64encode(buf.tobytes()).decode()


INDEX_HTML = """<!doctype html>
<html lang="vi"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Test nhận diện biển số</title>
<style>
 body{font-family:system-ui,sans-serif;max-width:900px;margin:24px auto;padding:0 16px;background:#f5f6f8;color:#222}
 h1{font-size:22px}
 .drop{border:2px dashed #888;border-radius:10px;padding:28px;text-align:center;background:#fff;cursor:pointer}
 .card{background:#fff;border-radius:10px;padding:14px;margin-top:16px;box-shadow:0 1px 4px #0002}
 .plate{font-size:30px;font-weight:700;letter-spacing:2px;margin:6px 0}
 .ok{color:#0a7a2f}.err{color:#c0392b}
 .imgs{display:flex;gap:12px;flex-wrap:wrap;align-items:flex-start}
 .imgs img{max-width:100%;border-radius:6px;border:1px solid #ccc}
 .imgs .full{flex:2;min-width:240px}.imgs .crop{flex:1;min-width:160px}
 small{color:#666}
</style></head><body>
<h1>Test nhận diện biển số</h1>
<div class="drop" id="drop">Bấm để chọn ảnh (chọn được nhiều ảnh) hoặc kéo thả vào đây</div>
<input type="file" id="file" accept="image/*" multiple hidden>
<div id="out"></div>
<script>
const drop=document.getElementById('drop'),file=document.getElementById('file'),out=document.getElementById('out');
drop.onclick=()=>file.click();
drop.ondragover=e=>{e.preventDefault()};
drop.ondrop=e=>{e.preventDefault();run(e.dataTransfer.files)};
file.onchange=()=>run(file.files);
async function run(files){
  for(const f of files){
    const card=document.createElement('div');card.className='card';
    card.innerHTML='<b>'+f.name+'</b><br><small>Đang xử lý...</small>';
    out.prepend(card);
    const fd=new FormData();fd.append('image',f);
    try{
      const r=await fetch('/recognize?debug=1',{method:'POST',body:fd});
      const d=await r.json();
      if(d.success){
        card.innerHTML='<b>'+f.name+'</b><div class="plate ok">'+d.plate+'</div>'
         +'<small>Loại: '+d.plate_shape+' | hiển thị: '+d.plate_display+' | OCR: '+d.ocr_confidence
         +' | YOLO: '+d.detect_confidence+' | '+d.time_ms+' ms | '+d.variant+' | '+(d.reliable?'ĐÁNG TIN':'CHƯA CHẮC - nên chụp lại')+'</small>'
         +'<br><small>Ứng viên: '+d.candidates.map(c=>c.variant+'='+c.plate+' ('+c.conf+')').join(' · ')+'</small>'
         +'<div class="imgs"><img class="full" src="'+d.full_img+'"><img class="crop" src="'+d.crop_img+'"></div>';
      }else{
        card.innerHTML='<b>'+f.name+'</b><div class="err">'+d.error+'</div>';
      }
    }catch(e){card.innerHTML='<b>'+f.name+'</b><div class="err">Lỗi: '+e+'</div>'}
  }
}
</script></body></html>"""


@app.route("/", methods=["GET"])
def index():
    return INDEX_HTML


# ---------------- API ----------------
@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok", "gpu": USE_GPU})


@app.route("/recognize", methods=["POST"])
def recognize():
    t0 = time.time()
    img = decode_image(request)
    if img is None:
        return jsonify({"success": False, "error": "Không nhận được ảnh hợp lệ"}), 400

    det = detect_plate(img)
    if det is None:
        return jsonify({"success": False, "error": "Không tìm thấy biển số",
                        "time_ms": int((time.time() - t0) * 1000)}), 200

    crop, bbox, det_conf, cls_name = det
    ts = int(time.time() * 1000)
    cv2.imwrite(os.path.join(DEBUG_DIR, f"{ts}_crop.jpg"), crop)
    vis = img.copy()
    cv2.rectangle(vis, (bbox[0], bbox[1]), (bbox[2], bbox[3]), (0, 255, 0), 2)
    cv2.imwrite(os.path.join(DEBUG_DIR, f"{ts}_full.jpg"), vis)
    info = read_plate(crop, cls_name)
    candidates = info.pop("candidates")
    plate_shape = "long" if "long" in cls_name else "short"     # long = 1 dòng, short = 2 dòng
    if not info["plate"]:
        return jsonify({"success": False, "error": "Không đọc được ký tự",
                        "bbox": bbox, "time_ms": int((time.time() - t0) * 1000)}), 200

    out = {
        "success": True,
        **info,
        "plate_shape": plate_shape,
        "detect_confidence": round(det_conf, 3),
        "bbox": bbox,
        "time_ms": int((time.time() - t0) * 1000),
    }
    print(f"[KET QUA] {out['plate']} ({plate_shape}) | OCR {out['ocr_confidence']} | YOLO {out['detect_confidence']} | tin cay: {out['reliable']} | {out['time_ms']} ms")
    if request.args.get("debug") == "1":
        out["full_img"] = to_b64(vis)
        out["crop_img"] = to_b64(crop)
        out["candidates"] = candidates
    return jsonify(out)


@app.errorhandler(Exception)
def handle_error(e):
    if isinstance(e, HTTPException):
        return e
    traceback.print_exc()
    return jsonify({"success": False, "error": f"Lỗi server: {e}"}), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)