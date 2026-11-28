"""
parking_slots.py - Phát hiện 6 ô đỗ trống + Hiệu chỉnh 4 góc trực tiếp trên Web
  - Tự động khởi tạo nếu chưa có calib.json / reference.png
  - Giao diện Web & Click chọn 4 góc: http://<IP_Pi>:5001/
  - API JSON cho pi_gate.py:          http://<IP_Pi>:5001/slots
  - Chọn lại 6 ô bằng cách click 2 góc mỗi ô ngay trên trang web (nút "Chọn lại 6 ô đỗ")
    hoặc bằng cửa sổ OpenCV:  python parking_slots.py slots --source 0 --board 50x46
  - Tọa độ 6 ô lưu trong slots.json (xóa file này để quay về bảng mặc định)
Chạy:  python parking_slots.py monitor --source 0 --serve [--no-gui]
"""
import argparse
import json
import os
import threading
import time

import cv2
import numpy as np

# ---------- Cấu hình mặt bằng 6 ô đỗ (đơn vị cm) ----------
SCALE = 10                      # 1 cm = 10 pixel trong ảnh nhìn từ trên xuống (500x460)
BOARD_W, BOARD_H = 50, 46
SLOTS = {                       # (x1, y1, x2, y2) tính bằng cm
    "A1": (21, 2, 27, 14), "A2": (27, 2, 33, 14), "A3": (33, 2, 39, 14),
    "B1": (21, 32, 27, 44), "B2": (27, 32, 33, 44), "B3": (33, 32, 39, 44),
}
MARGIN = 0.8        # cm, thu nhỏ ROI để tránh vạch kẻ ô
DIFF_T = 35         # chênh lệch độ sáng (0-255) tối thiểu để tính là "khác nền"
OCC_ON = 0.25       # tỉ lệ điểm ảnh khác nền >= mức này -> nghi có xe
OCC_OFF = 0.10      # <= mức này -> nghi ô trống
CONFIRM = 6         # số khung liên tiếp để đổi trạng thái
ALPHA = 0.02        # tốc độ cập nhật ảnh nền khi ô trống
CALIB_FILE = "calib.json"
REF_FILE = "reference.png"
CAM_FOURCC = "MJPG"           # định dạng camera USB: MJPG (ảnh nén) đỡ tốn băng thông USB khi chạy 3 camera
CAM_SIZE = (640, 480)         # độ phân giải xin camera (rộng, cao)

SLOTS_FILE = "slots.json"
if os.path.exists(SLOTS_FILE):                    # tọa độ ô do bạn chọn (web hoặc chế độ "slots")
    try:
        with open(SLOTS_FILE) as _f:
            _cfg = json.load(_f)
        BOARD_W, BOARD_H = _cfg["board"]
        SLOTS = {k: tuple(v) for k, v in _cfg["slots"].items()}
    except (OSError, ValueError, KeyError) as _e:
        print(f"[CANH BAO] Khong doc duoc {SLOTS_FILE}: {_e} -> dung toa do mac dinh")

W, H = int(round(BOARD_W * SCALE)), int(round(BOARD_H * SCALE))
DST = np.float32([[0, 0], [W, 0], [W, H], [0, H]])
FREE_COLOR, BUSY_COLOR = (0, 200, 0), (0, 0, 255)


# ---------- Nguồn ảnh ----------
def is_camera(src):
    """Camera thật: số (0, 4...) hoặc đường dẫn thiết bị /dev/... (/dev/video4, /dev/v4l/by-path/...)."""
    return str(src).isdigit() or str(src).startswith("/dev/")


def default_source():
    """--source mặc định: CAMERA_TOP trong pi_config.py (camera từ trên xuống) nếu có và tồn tại trên máy này;
    ngược lại (chạy trên laptop, chưa cắm camera...) dùng "0" như trước."""
    try:
        import pi_config
        top = str(getattr(pi_config, "CAMERA_TOP", ""))
    except ImportError:
        return "0"
    if top.isdigit() or (top and os.path.exists(top)):
        return top
    return "0"


class Source:
    def __init__(self, src):
        self.static = None
        self.cap = None
        if not str(src).isdigit() and str(src).lower().endswith((".jpg", ".jpeg", ".png", ".bmp")):
            self.static = cv2.imread(src)
            if self.static is None:
                raise SystemExit(f"Khong doc duoc anh: {src}")
        else:
            if str(src).isdigit():
                self.cap = cv2.VideoCapture(int(src))
            elif str(src).startswith("/dev/"):
                # Đường dẫn thiết bị: mở bằng V4L2 (OpenCV tự chọn có thể dùng FFmpeg -> không ép được MJPG)
                self.cap = cv2.VideoCapture(str(src), cv2.CAP_V4L2)
            else:
                self.cap = cv2.VideoCapture(src)
            if is_camera(src):
                # Camera USB: ép MJPG + bộ đệm 1 khung; mặc định YUYV không nén dễ bị thiếu băng thông USB
                self.cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*CAM_FOURCC))
                self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, CAM_SIZE[0])
                self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, CAM_SIZE[1])
            if not self.cap.isOpened():
                raise SystemExit(f"Khong mo duoc camera/nguon: {src}")

    def read(self):
        if self.static is not None:
            return self.static.copy()
        ok, frame = self.cap.read()
        return frame if ok else None


# ---------- Tự động nạp hoặc tạo mặc định calib.json ----------
def ensure_calib_and_ref(src=None):
    """Đảm bảo luôn có calib.json và reference.png để không bao giờ bị lỗi FileNotFoundError."""
    if not os.path.exists(CALIB_FILE):
        default_corners = [[60, 40], [580, 40], [580, 440], [60, 440]]
        with open(CALIB_FILE, "w") as f:
            json.dump({"corners": default_corners}, f)
        print(f"[INFO] Chua co {CALIB_FILE} -> Da tao 4 goc mac dinh (co the bam chinh lai tren Web).")

    with open(CALIB_FILE) as f:
        corners = np.float32(json.load(f)["corners"])
    hm = cv2.getPerspectiveTransform(corners, DST)

    if not os.path.exists(REF_FILE):
        frame = src.read() if src is not None else None
        if frame is not None:
            ref = cv2.warpPerspective(frame, hm, (W, H))
        else:
            ref = np.zeros((H, W, 3), dtype=np.uint8)
        cv2.imwrite(REF_FILE, ref)
        print(f"[INFO] Da khoi tao anh nen {REF_FILE}.")
    return corners, hm


# ---------- Hàm xử lý ROI 6 ô ----------
def slot_rect(name):
    x1, y1, x2, y2 = SLOTS[name]
    m = MARGIN
    return (int((x1 + m) * SCALE), int((y1 + m) * SCALE),
            int((x2 - m) * SCALE), int((y2 - m) * SCALE))


def to_gray(img):
    return cv2.GaussianBlur(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (7, 7), 0)


def diff_ratio(ref, cur, rect):
    x1, y1, x2, y2 = rect
    d = cv2.absdiff(cur[y1:y2, x1:x2], np.clip(ref[y1:y2, x1:x2], 0, 255).astype(np.uint8))
    mask = (d > DIFF_T).astype(np.uint8) * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    return float(np.count_nonzero(mask)) / mask.size


class SlotMonitor:
    def __init__(self, ref_bgr):
        self.ref = to_gray(ref_bgr).astype(np.float32)
        self.state = {n: False for n in SLOTS}
        self.count = {n: 0 for n in SLOTS}
        self.ratio = {n: 0.0 for n in SLOTS}

    def update(self, top_bgr):
        cur = to_gray(top_bgr)
        for n in SLOTS:
            rect = slot_rect(n)
            r = diff_ratio(self.ref, cur, rect)
            self.ratio[n] = r

            want = self.state[n]
            if not self.state[n] and r >= OCC_ON:
                want = True
            elif self.state[n] and r <= OCC_OFF:
                want = False
            if want != self.state[n]:
                self.count[n] += 1
                if self.count[n] >= CONFIRM:
                    self.state[n] = want
                    self.count[n] = 0
            else:
                self.count[n] = 0

            if not self.state[n] and r < OCC_OFF:
                x1, y1, x2, y2 = rect
                self.ref[y1:y2, x1:x2] = ((1 - ALPHA) * self.ref[y1:y2, x1:x2]
                                          + ALPHA * cur[y1:y2, x1:x2].astype(np.float32))
        return self.snapshot()

    def snapshot(self):
        return {
            "mode": "roi-only",
            "slots": {n: {"occupied": self.state[n], "pending": False, "ratio": round(self.ratio[n], 3)}
                      for n in SLOTS},
            "free": sum(1 for n in SLOTS if not self.state[n]),
            "total": len(SLOTS),
            "ts": time.time(),
        }


def draw_slots_topdown(img, states=None):
    for n in SLOTS:
        x1, y1, x2, y2 = slot_rect(n)
        busy = bool(states and states[n])
        color = BUSY_COLOR if busy else FREE_COLOR
        cv2.rectangle(img, (x1, y1), (x2, y2), color, 2)
        cv2.putText(img, n, (x1 + 6, y1 + 22), cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2)


# ---------- Hiệu chỉnh bằng cửa sổ OpenCV (Nếu có màn hình) ----------
def calibrate(args):
    src = Source(args.source)
    pts = []
    names = ["tren-trai", "tren-phai", "duoi-phai", "duoi-trai"]
    win = "calibrate"
    cv2.namedWindow(win)

    def on_mouse(event, x, y, *_):
        if event == cv2.EVENT_LBUTTONDOWN and len(pts) < 4:
            pts.append([x, y])

    cv2.setMouseCallback(win, on_mouse)
    frame = src.read()
    while True:
        live = src.read()
        if live is not None:
            frame = live
        view = frame.copy()
        for p in pts:
            cv2.circle(view, tuple(p), 6, (0, 255, 255), -1)
        if len(pts) < 4:
            msg = f"Bam goc {len(pts) + 1}/4: {names[len(pts)]}"
        else:
            msg = "s = luu, r = bam lai, q = thoat"
            hm = cv2.getPerspectiveTransform(np.float32(pts), DST)
            top = cv2.warpPerspective(frame, hm, (W, H))
            draw_slots_topdown(top)
            cv2.imshow("top-down", top)
        cv2.putText(view, msg, (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 255), 2)
        cv2.imshow(win, view)

        key = cv2.waitKey(30) & 0xFF
        if key == ord("q"):
            break
        if key == ord("r"):
            pts.clear()
        if key == ord("s") and len(pts) == 4:
            hm = cv2.getPerspectiveTransform(np.float32(pts), DST)
            cv2.imwrite(REF_FILE, cv2.warpPerspective(frame, hm, (W, H)))
            with open(CALIB_FILE, "w") as f:
                json.dump({"corners": pts}, f)
            print(f"Da luu {CALIB_FILE} va {REF_FILE}")
            break
    cv2.destroyAllWindows()


# ---------- Cập nhật tọa độ ô ----------
def apply_slots(new):
    """Đổi tọa độ ô TẠI CHỖ (giữ nguyên đối tượng SLOTS để các file khác import vẫn thấy giá trị mới)."""
    new = {k: tuple(float(x) for x in v) for k, v in new.items()}
    SLOTS.clear()
    SLOTS.update(new)


def save_slots():
    with open(SLOTS_FILE, "w") as f:
        json.dump({"board": [BOARD_W, BOARD_H], "slots": {k: list(v) for k, v in SLOTS.items()}}, f, indent=1)


def valid_slots(d):
    """Kiểm tra dữ liệu 6 ô do trình duyệt gửi lên."""
    if not isinstance(d, dict) or set(d) != set(SLOTS):
        return False
    for v in d.values():
        if not (isinstance(v, (list, tuple)) and len(v) == 4 and all(isinstance(x, (int, float)) for x in v)):
            return False
        x1, y1, x2, y2 = v
        if not (0 <= x1 < x2 <= BOARD_W and 0 <= y1 < y2 <= BOARD_H and x2 - x1 >= 1 and y2 - y1 >= 1):
            return False
    return True


# ---------- Căn chỉnh ô đỗ ----------
def slots_from_clicks(pts, names, board_w, board_h, scale=SCALE):
    """Mỗi ô = 2 điểm bấm (hai góc đối diện) trên ảnh nhìn từ trên xuống -> tọa độ cm."""
    slots = {}
    for i, n in enumerate(names):
        (xa, ya), (xb, yb) = pts[2 * i], pts[2 * i + 1]
        x1, x2 = sorted((xa, xb))
        y1, y2 = sorted((ya, yb))
        slots[n] = [round(x1 / scale, 1), round(y1 / scale, 1), round(x2 / scale, 1), round(y2 / scale, 1)]
    return {"board": [board_w, board_h], "slots": slots}


def pick_slots(args):
    bw, bh = (float(v) for v in (args.board or f"{BOARD_W}x{BOARD_H}").lower().split("x"))
    w, h = int(round(bw * SCALE)), int(round(bh * SCALE))
    dst = np.float32([[0, 0], [w, 0], [w, h], [0, h]])
    with open(CALIB_FILE) as f:
        corners = np.float32(json.load(f)["corners"])
    hm = cv2.getPerspectiveTransform(corners, dst)
    src = Source(args.source)
    names = ["A1", "A2", "A3", "B1", "B2", "B3"]

    def grab():
        frame = None
        for _ in range(5):                         # bỏ vài khung cũ trong bộ đệm camera
            f = src.read()
            if f is not None:
                frame = f
        if frame is None:
            raise SystemExit("Khong doc duoc anh tu camera.")
        return cv2.warpPerspective(frame, hm, (w, h))

    top = grab()
    pts = []
    win = "slots (top-down)"
    cv2.namedWindow(win)

    def on_mouse(event, x, y, *_):
        if event == cv2.EVENT_LBUTTONDOWN and len(pts) < 2 * len(names):
            pts.append((x, y))

    cv2.setMouseCallback(win, on_mouse)
    while True:
        view = top.copy()
        for i in range(len(pts) // 2):
            (xa, ya), (xb, yb) = pts[2 * i], pts[2 * i + 1]
            cv2.rectangle(view, (xa, ya), (xb, yb), FREE_COLOR, 2)
            cv2.putText(view, names[i], (min(xa, xb) + 4, min(ya, yb) + 20),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, FREE_COLOR, 2)
        if len(pts) % 2 == 1:
            cv2.circle(view, pts[-1], 5, (0, 255, 255), -1)
        if len(pts) < 2 * len(names):
            msg = f"O {names[len(pts) // 2]}: bam goc {'thu nhat' if len(pts) % 2 == 0 else 'doi dien'}"
        else:
            msg = "Du 6 o. Bam s de luu"
        cv2.putText(view, msg, (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2)
        cv2.putText(view, "u=lui r=lam lai n=khung moi s=luu q=thoat", (8, h - 10),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 255), 1)
        cv2.imshow(win, view)

        key = cv2.waitKey(30) & 0xFF
        if key == ord("q"):
            break
        if key == ord("u") and pts:
            pts.pop()
        if key == ord("r"):
            pts.clear()
        if key == ord("n"):
            top = grab()
        if key == ord("s") and len(pts) == 2 * len(names):
            with open(SLOTS_FILE, "w") as f:
                json.dump(slots_from_clicks(pts, names, bw, bh), f, indent=1)
            cv2.imwrite(REF_FILE, top)               # ảnh nền: bãi phải đang TRỐNG
            print(f"Da luu {SLOTS_FILE} va {REF_FILE} (nen {bw} x {bh} cm)")
            break
    cv2.destroyAllWindows()


# ---------- Giao diện Web (Stream + Click 4 góc vẽ 6 ô trực tiếp trên trình duyệt) ----------
SLOTS_HTML = """<!doctype html>
<html lang="vi">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Giám Sát & Hiệu Chỉnh 6 Ô Đỗ Xe</title>
<style>
  * { box-sizing: border-box; font-family: Arial, sans-serif; }
  body { margin: 0; padding: 12px; background: #161c24; color: #e8eaed; user-select: none; }
  header {
    display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px;
    background: #222a35; padding: 12px 20px; border-radius: 10px; margin-bottom: 12px;
  }
  h1 { margin: 0; font-size: 20px; color: #00a8ff; }
  .btns { display: flex; gap: 10px; align-items: center; }
  button {
    border: none; padding: 10px 14px; font-weight: 700; border-radius: 6px;
    cursor: pointer; font-size: 14px; transition: 0.15s;
  }
  .btn-calib { background: #00a8ff; color: #000; }
  .btn-calib.active { background: #e03131; color: #fff; }
  .btn-reset { background: #f59f00; color: #000; }
  .guide-bar {
    background: #2b8a3e; color: #fff; padding: 10px 16px; border-radius: 8px;
    margin-bottom: 12px; font-weight: 700; display: none;
  }
  .cams { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; }
  .cam-card { background: #222a35; padding: 12px; border-radius: 10px; text-align: center; }
  .cam-card h3 { margin: 0 0 10px; font-size: 15px; color: #9aa4b2; }
  .img-wrap { position: relative; display: inline-block; width: 100%; }
  .img-wrap img { width: 100%; display: block; border-radius: 6px; border: 2px solid #444; background: #000; }
  .img-wrap canvas {
    position: absolute; top: 0; left: 0; width: 100%; height: 100%;
    pointer-events: none;
  }
  .img-wrap.calib-mode canvas { pointer-events: auto; cursor: crosshair; border: 2px dashed #ffec99; }
  .btn-slots { background: #9c36b5; color: #fff; }
  .btn-slots.active { background: #e03131; }
  .btn-undo { background: #495057; color: #fff; display: none; }
  .img-wrap.slot-mode canvas { pointer-events: auto; cursor: crosshair; border: 2px dashed #da77f2; }
  .slots-bar {
    margin-top: 14px; background: #222a35; padding: 12px; border-radius: 10px;
    display: grid; grid-template-columns: repeat(6, 1fr); gap: 10px;
  }
  .slot-box {
    padding: 12px; border-radius: 8px; text-align: center; font-weight: 700;
    background: #1f6f43; color: #fff;
  }
  .slot-box.busy { background: #c92a2a; }
  .slot-box.pending { background: #e67700; }
</style>
</head>
<body>
  <header>
    <h1>CAMERA GIÁM SÁT 6 Ô ĐỖ - Trống: <span id="free_txt">-/-</span></h1>
    <div class="btns">
      <button class="btn-calib" id="btn_calib" onclick="toggleCalib()">Hiệu chỉnh 4 góc trên ảnh (Calibrate)</button>
      <button class="btn-reset" onclick="resetBg()">Chụp lại ảnh nền (Khi bãi trống)</button>
      <button class="btn-slots" id="btn_slots" onclick="toggleSlotPick()">Chọn lại 6 ô đỗ</button>
      <button class="btn-undo" id="btn_undo" onclick="undoSlot()">Lùi 1 bước</button>
    </div>
  </header>

  <div class="guide-bar" id="guide_bar"></div>

  <div class="cams">
    <div class="cam-card">
      <h3>GÓC NHÌN CAMERA GỐC (Click 4 góc mặt bằng tại đây khi Calibrate)</h3>
      <div class="img-wrap" id="cam_wrap">
        <img id="cam_img" src="/video_feed/camera" alt="Camera stream">
        <canvas id="calib_canvas"></canvas>
      </div>
    </div>
    <div class="cam-card">
      <h3>GÓC NHÌN CHIẾU THẲNG 6 Ô ĐỖ (XANH = TRỐNG, ĐỎ = CÓ XE)</h3>
      <div class="img-wrap" id="top_wrap">
        <img id="top_img" src="/video_feed/topdown" alt="Top-down stream">
        <canvas id="slot_canvas"></canvas>
      </div>
    </div>
  </div>

  <div class="slots-bar" id="slots_bar"></div>

<script>
const NAMES = ["1. TRÊN - TRÁI", "2. TRÊN - PHẢI", "3. DƯỚI - PHẢI", "4. DƯỚI - TRÁI"];
let calibMode = false;
let pts = [];

const wrap = document.getElementById('cam_wrap');
const img = document.getElementById('cam_img');
const cvs = document.getElementById('calib_canvas');
const ctx = cvs.getContext('2d');
const guide = document.getElementById('guide_bar');
const btnCalib = document.getElementById('btn_calib');

function toggleCalib() {
  if (!calibMode && slotMode) toggleSlotPick();
  calibMode = !calibMode;
  pts = [];
  drawPts();
  if (calibMode) {
    wrap.classList.add('calib-mode');
    btnCalib.classList.add('active');
    btnCalib.textContent = 'Hủy hiệu chỉnh';
    guide.style.display = 'block';
    updateGuide();
  } else {
    wrap.classList.remove('calib-mode');
    btnCalib.classList.remove('active');
    btnCalib.textContent = 'Hiệu chỉnh 4 góc trên ảnh (Calibrate)';
    guide.style.display = 'none';
  }
}

function updateGuide() {
  if (pts.length < 4) {
    guide.textContent = 'HƯỚNG DẪN: Hãy để bãi xe TRỐNG, sau đó click chuột vào góc ' + NAMES[pts.length] + ' của mặt bằng trên khung hình bên trái.';
  } else {
    guide.textContent = 'Đang lưu tọa độ 4 góc và chụp ảnh nền mới...';
  }
}

function drawPts() {
  cvs.width = img.clientWidth;
  cvs.height = img.clientHeight;
  ctx.clearRect(0, 0, cvs.width, cvs.height);
  if (!pts.length) return;
  ctx.strokeStyle = '#ffec99';
  ctx.lineWidth = 2;
  ctx.beginPath();
  pts.forEach((p, i) => {
    if (i === 0) ctx.moveTo(p.cx, p.cy);
    else ctx.lineTo(p.cx, p.cy);
  });
  if (pts.length === 4) ctx.closePath();
  ctx.stroke();

  pts.forEach((p, i) => {
    ctx.fillStyle = '#ff0000';
    ctx.beginPath();
    ctx.arc(p.cx, p.cy, 6, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = '#ffec99';
    ctx.font = 'bold 14px Arial';
    ctx.fillText(String(i + 1), p.cx + 8, p.cy - 8);
  });
}

cvs.addEventListener('click', async (e) => {
  if (!calibMode) return;
  const rect = cvs.getBoundingClientRect();
  const cx = e.clientX - rect.left;
  const cy = e.clientY - rect.top;
  const natW = img.naturalWidth || 640;
  const natH = img.naturalHeight || 480;
  const realX = Math.round((cx / rect.width) * natW);
  const realY = Math.round((cy / rect.height) * natH);

  pts.push({ cx, cy, real: [realX, realY] });
  drawPts();
  updateGuide();

  if (pts.length === 4) {
    const corners = pts.map(p => p.real);
    await fetch('/set_calib', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ corners })
    });
    setTimeout(() => toggleCalib(), 600);
  }
});

// ----- Chọn lại 6 ô: click 2 góc đối diện của mỗi ô trên khung nhìn chiếu thẳng -----
const SLOT_NAMES = ["A1", "A2", "A3", "B1", "B2", "B3"];
let slotMode = false, sPts = [], BOARD = [50, 46];
const topWrap = document.getElementById('top_wrap');
const topImg = document.getElementById('top_img');
const sCvs = document.getElementById('slot_canvas');
const sCtx = sCvs.getContext('2d');
const btnSlots = document.getElementById('btn_slots');
const btnUndo = document.getElementById('btn_undo');

async function toggleSlotPick() {
  if (!slotMode && calibMode) toggleCalib();
  slotMode = !slotMode;
  sPts = [];
  try {
    await fetch('/picking', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                              body: JSON.stringify({ on: slotMode }) });
  } catch (e) {}
  if (slotMode) {
    try { BOARD = (await (await fetch('/slots_geometry')).json()).board; } catch (e) {}
    topWrap.classList.add('slot-mode');
    btnSlots.classList.add('active');
    btnSlots.textContent = 'Hủy chọn ô';
    btnUndo.style.display = 'inline-block';
    guide.style.display = 'block';
    updateSlotGuide();
  } else {
    topWrap.classList.remove('slot-mode');
    btnSlots.classList.remove('active');
    btnSlots.textContent = 'Chọn lại 6 ô đỗ';
    btnUndo.style.display = 'none';
    guide.style.display = 'none';
  }
  drawSlotPts();
}

function updateSlotGuide() {
  if (sPts.length < 12) {
    const n = SLOT_NAMES[Math.floor(sPts.length / 2)];
    const k = sPts.length % 2 === 0 ? 'THỨ NHẤT (ví dụ trên-trái)' : 'ĐỐI DIỆN (ví dụ dưới-phải)';
    guide.textContent = 'CHỌN Ô (bãi phải TRỐNG): ô ' + n + ' - click góc ' + k + ' trên khung bên phải.';
  } else {
    guide.textContent = 'Đang lưu 6 ô và chụp lại ảnh nền mới...';
  }
}

function drawSlotPts() {
  sCvs.width = topImg.clientWidth;
  sCvs.height = topImg.clientHeight;
  sCtx.clearRect(0, 0, sCvs.width, sCvs.height);
  for (let i = 0; i < Math.floor(sPts.length / 2); i++) {
    const a = sPts[2 * i], b = sPts[2 * i + 1];
    const x = Math.min(a.cx, b.cx), y = Math.min(a.cy, b.cy);
    sCtx.strokeStyle = '#da77f2';
    sCtx.lineWidth = 2;
    sCtx.strokeRect(x, y, Math.abs(a.cx - b.cx), Math.abs(a.cy - b.cy));
    sCtx.fillStyle = '#da77f2';
    sCtx.font = 'bold 14px Arial';
    sCtx.fillText(SLOT_NAMES[i], x + 4, y + 16);
  }
  if (sPts.length % 2 === 1) {
    const p = sPts[sPts.length - 1];
    sCtx.fillStyle = '#ff0000';
    sCtx.beginPath();
    sCtx.arc(p.cx, p.cy, 5, 0, Math.PI * 2);
    sCtx.fill();
  }
}

sCvs.addEventListener('click', async (e) => {
  if (!slotMode || sPts.length >= 12) return;
  const r = sCvs.getBoundingClientRect();
  const cx = e.clientX - r.left, cy = e.clientY - r.top;
  sPts.push({ cx, cy, cm: [cx / r.width * BOARD[0], cy / r.height * BOARD[1]] });
  drawSlotPts();
  updateSlotGuide();
  if (sPts.length === 12) {
    const slots = {};
    SLOT_NAMES.forEach((n, i) => {
      const a = sPts[2 * i].cm, b = sPts[2 * i + 1].cm;
      slots[n] = [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[0], b[0]), Math.max(a[1], b[1])]
        .map(v => Math.round(v * 10) / 10);
    });
    await fetch('/set_slots', { method: 'POST', headers: { 'Content-Type': 'application/json' },
                                body: JSON.stringify({ slots }) });
    setTimeout(() => toggleSlotPick(), 800);
  }
});

function undoSlot() {
  if (slotMode && sPts.length) { sPts.pop(); drawSlotPts(); updateSlotGuide(); }
}

async function resetBg() {
  await fetch('/reset_bg', { method: 'POST' });
}

async function tick() {
  try {
    const d = await (await fetch('/slots')).json();
    document.getElementById('free_txt').textContent = d.free + '/' + d.total;
    const bar = document.getElementById('slots_bar');
    bar.innerHTML = '';
    for (const k of Object.keys(d.slots)) {
      const s = d.slots[k];
      const div = document.createElement('div');
      div.className = 'slot-box' + (s.pending ? ' pending' : (s.occupied ? ' busy' : ''));
      div.innerHTML = '<div style="font-size:20px">' + k + '</div><small>' +
        (s.pending ? 'Đang xác nhận' : (s.occupied ? 'Có xe' : 'Trống')) +
        ' (' + Math.round((s.ratio || 0) * 100) + '%)</small>';
      bar.appendChild(div);
    }
  } catch (e) {}
}
setInterval(tick, 800);
tick();
</script>
</body>
</html>
"""


def start_server(shared, lock, port):
    from flask import Flask, Response, jsonify, request
    app = Flask(__name__)

    @app.route("/")
    def index():
        return SLOTS_HTML

    @app.route("/slots")
    def slots():
        with lock:
            return jsonify(shared["data"])

    @app.route("/reset_bg", methods=["POST"])
    def reset_bg():
        with lock:
            shared["reset_bg"] = True
        return jsonify({"ok": True})

    @app.route("/set_calib", methods=["POST"])
    def set_calib():
        body = request.get_json(force=True) or {}
        corners = body.get("corners")
        if corners and len(corners) == 4:
            with lock:
                shared["new_corners"] = corners
            return jsonify({"ok": True})
        return jsonify({"ok": False}), 400

    @app.route("/slots_geometry")
    def slots_geometry():
        with lock:
            return jsonify({"board": [BOARD_W, BOARD_H], "slots": {k: list(v) for k, v in SLOTS.items()}})

    @app.route("/set_slots", methods=["POST"])
    def set_slots():
        body = request.get_json(force=True, silent=True) or {}
        new = body.get("slots")
        with lock:
            if not valid_slots(new):
                return jsonify({"ok": False, "error": "du lieu 6 o khong hop le"}), 400
            shared["new_slots"] = new
        return jsonify({"ok": True})

    @app.route("/picking", methods=["POST"])
    def picking():
        body = request.get_json(force=True, silent=True) or {}
        with lock:
            shared["picking"] = bool(body.get("on"))      # đang chọn ô: ẩn khung ô cũ cho đỡ rối
        return jsonify({"ok": True})

    def gen_mjpeg(key):
        while True:
            frame = None
            with lock:
                if shared.get(key) is not None:
                    frame = shared[key].copy()
            if frame is not None:
                ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 75])
                if ok:
                    yield (b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + buf.tobytes() + b"\r\n")
            time.sleep(0.08)

    @app.route("/video_feed/camera")
    def feed_cam():
        return Response(gen_mjpeg("frame_cam"), mimetype="multipart/x-mixed-replace; boundary=frame")

    @app.route("/video_feed/topdown")
    def feed_top():
        return Response(gen_mjpeg("frame_top"), mimetype="multipart/x-mixed-replace; boundary=frame")

    @app.after_request
    def cors(resp):
        resp.headers["Access-Control-Allow-Origin"] = "*"
        return resp

    threading.Thread(
        target=lambda: app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False, threaded=True),
        daemon=True).start()
    print(f"[STREAM & CALIB] Mo trinh duyet tai: http://localhost:{port}/ | API: http://localhost:{port}/slots")


def monitor(args):
    src = Source(args.source)
    corners, hm = ensure_calib_and_ref(src)
    h_inv = np.linalg.inv(hm)
    ref = cv2.imread(REF_FILE)

    mon = SlotMonitor(ref)
    shared = {"data": mon.snapshot(), "frame_cam": None, "frame_top": None,
              "reset_bg": False, "new_corners": None, "new_slots": None, "picking": False}
    lock = threading.Lock()
    if args.serve:
        start_server(shared, lock, args.port)

    while True:
        frame = src.read()
        if frame is None:
            time.sleep(0.05)
            continue

        with lock:
            if shared.get("new_corners") is not None:
                pts = shared["new_corners"]
                shared["new_corners"] = None
                with open(CALIB_FILE, "w") as f:
                    json.dump({"corners": pts}, f)
                corners = np.float32(pts)
                hm = cv2.getPerspectiveTransform(corners, DST)
                h_inv = np.linalg.inv(hm)
                top_new = cv2.warpPerspective(frame, hm, (W, H))
                cv2.imwrite(REF_FILE, top_new)
                mon = SlotMonitor(top_new)
                print(f"[CALIB] Da cap nhat 4 goc moi: {pts} va chup lai anh nen!")

        top = cv2.warpPerspective(frame, hm, (W, H))

        with lock:
            if shared.get("new_slots") is not None:
                apply_slots(shared["new_slots"])
                shared["new_slots"] = None
                save_slots()
                cv2.imwrite(REF_FILE, top)               # ảnh nền mới (bãi phải đang trống)
                mon = SlotMonitor(top)
                print(f"[SLOTS] Da luu 6 o moi vao {SLOTS_FILE} va chup lai anh nen: {dict(SLOTS)}")
            picking = shared.get("picking", False)

        with lock:
            if shared.get("reset_bg"):
                cv2.imwrite(REF_FILE, top)
                mon = SlotMonitor(top)
                shared["reset_bg"] = False
                print("[INFO] Da chup lai anh nen (tu Web).")

        snap = mon.update(top)

        view_cam = frame.copy()
        view_top = top.copy()
        # Vẽ viền 4 góc mặt bằng màu vàng nhạt trên camera gốc
        cv2.polylines(view_cam, [corners.astype(np.int32)], True, (0, 255, 255), 1)

        states = {n: snap["slots"][n]["occupied"] for n in SLOTS}
        for n in ([] if picking else SLOTS):
            x1, y1, x2, y2 = slot_rect(n)
            quad = np.float32([[x1, y1], [x2, y1], [x2, y2], [x1, y2]]).reshape(1, -1, 2)
            poly = cv2.perspectiveTransform(quad, h_inv)[0].astype(np.int32)
            color = BUSY_COLOR if states[n] else FREE_COLOR
            cv2.polylines(view_cam, [poly], True, color, 2)
            cx, cy = poly.mean(axis=0).astype(int)
            cv2.putText(view_cam, n, (cx - 12, cy), cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2)
        cv2.putText(view_cam, f"Free {snap['free']}/{snap['total']}", (10, 30),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
        if not picking:
            draw_slots_topdown(view_top, states)

        with lock:
            shared["data"] = snap
            shared["frame_cam"] = view_cam
            shared["frame_top"] = view_top

        if args.no_gui:
            time.sleep(0.04)
            continue

        cv2.imshow("camera", view_cam)
        cv2.imshow("top-down", view_top)
        key = cv2.waitKey(30) & 0xFF
        if key == ord("q"):
            break
        if key == ord("r"):
            cv2.imwrite(REF_FILE, top)
            mon = SlotMonitor(top)
            print("Da chup lai anh nen.")
    cv2.destroyAllWindows()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["calibrate", "slots", "monitor"])
    ap.add_argument("--source", default=default_source(),
                    help="camera (so hoac /dev/...), video, URL, anh; mac dinh CAMERA_TOP trong pi_config.py")
    ap.add_argument("--board", default=None, help="kich thuoc nen RONGxCAO (cm), dung voi che do slots")
    ap.add_argument("--serve", action="store_true")
    ap.add_argument("--port", type=int, default=5001)
    ap.add_argument("--no-gui", action="store_true")
    a = ap.parse_args()
    {"calibrate": calibrate, "slots": pick_slots, "monitor": monitor}[a.mode](a)