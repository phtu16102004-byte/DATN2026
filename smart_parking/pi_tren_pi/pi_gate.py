"""
pi_gate.py - Chương trình điều khiển bãi đỗ xe thông minh trên Raspberry Pi 4
  - Giao diện trực quan: Live stream Camera Vào / Ra, ảnh chụp biển số, bảng tính tiền,
    chế độ Tự động / Thủ công và sơ đồ 6 ô đỗ.
  - Chạy trên Pi: GPIOZERO_PIN_FACTORY=lgpio python pi_gate.py
"""
import argparse
import math
import sqlite3
import sys
import threading
import time
from collections import deque

import cv2
import numpy as np
import requests
from flask import Flask, Response, jsonify

import pi_config as cfg

MESSAGES = {
    "unreadable": "Không đọc được biển số",
    "unreliable": "Biển số chưa rõ",
    "nocamera": "Lỗi camera",
    "unregistered": "Xe chưa đăng ký",
    "inside": "Xe đã trong bãi",
    "full": "Bãi đã đầy",
    "notinside": "Xe không có trong bãi",
}


# ---------- Tiện ích ----------
def edit_distance(a, b):
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def resolve(plate, candidates, max_dist=1):
    if plate in candidates:
        return plate
    near = [c for c in candidates if edit_distance(plate, c) <= max_dist]
    return near[0] if len(near) == 1 else None


def fmt_money(v):
    return f"{int(v):,}".replace(",", ".") + " VNĐ"


def fmt_time(ts):
    return time.strftime("%H:%M:%S - %d/%m/%Y", time.localtime(ts)) if ts else ""


def fmt_duration(seconds):
    seconds = max(0, int(seconds))
    m, s = divmod(seconds, 60)
    h, m = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m} phút {s} giây"


def img_to_jpeg(frame):
    """Mã hóa ảnh thành JPEG (bytes). Trang web lấy ảnh qua /snap/<cổng> thay vì nhúng base64 vào /api/state."""
    if frame is None:
        return None
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return buf.tobytes() if ok else None


def make_placeholder(text="NO CAMERA"):
    img = np.zeros((360, 640, 3), dtype=np.uint8)
    img[:] = (40, 45, 55)
    cv2.putText(img, text, (180, 190), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (180, 180, 180), 2)
    return img


# ---------- Bộ đọc Camera chạy nền (Hỗ trợ Live Stream + Chụp ảnh không xung đột) ----------
class CameraStream:
    def __init__(self, idx, backend="opencv", size=(640, 480)):
        self.idx = idx
        self.backend = backend
        self.size = size
        self.frame = make_placeholder(f"CAM {idx} STARTING...")
        self.last_ok = 0.0                      # thời điểm nhận khung hình THẬT gần nhất
        self.lock = threading.Lock()
        self.running = True
        self.cam = None

        if backend == "picamera2":
            try:
                from picamera2 import Picamera2
                self.cam = Picamera2(camera_num=idx)
                self.cam.configure(self.cam.create_still_configuration(main={"size": size, "format": "RGB888"}))
                self.cam.start()
            except Exception as e:
                print(f"[CANH BAO] Loi Picamera2 {idx}: {e}")
                self.cam = None
        else:
            self.cam = cv2.VideoCapture(idx)
            self.cam.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))   # YUYV ở độ phân giải cao rất chậm
            self.cam.set(cv2.CAP_PROP_BUFFERSIZE, 1)                              # không giữ hàng đợi ảnh cũ
            self.cam.set(cv2.CAP_PROP_FRAME_WIDTH, size[0])
            self.cam.set(cv2.CAP_PROP_FRAME_HEIGHT, size[1])
            if not self.cam.isOpened():
                print(f"[CANH BAO] Khong mo duoc camera USB chi so {idx}")
                self.cam = None
            else:
                fcc = int(self.cam.get(cv2.CAP_PROP_FOURCC))
                print(f"[CAMERA {idx}] thực tế: "
                      f"{int(self.cam.get(cv2.CAP_PROP_FRAME_WIDTH))}x{int(self.cam.get(cv2.CAP_PROP_FRAME_HEIGHT))} "
                      f"@ {self.cam.get(cv2.CAP_PROP_FPS):.0f}fps, định dạng "
                      f"{''.join(chr((fcc >> (8 * i)) & 0xFF) for i in range(4))}")

        threading.Thread(target=self._update_loop, daemon=True).start()

    def _update_loop(self):
        while self.running:
            if self.cam is None:
                with self.lock:
                    self.frame = make_placeholder(f"NO CAMERA ({self.idx})")
                time.sleep(1.0)
                continue

            if self.backend == "picamera2":
                try:
                    f = self.cam.capture_array()
                    with self.lock:
                        self.frame = f
                        self.last_ok = time.time()
                except Exception:
                    pass
                time.sleep(0.04)
            else:
                ok, f = self.cam.read()
                if ok and f is not None:
                    with self.lock:
                        self.frame = f
                        self.last_ok = time.time()
                else:
                    time.sleep(0.1)
            time.sleep(0.01)

    def read(self):
        """Khung hình để xem trực tiếp (có thể là ảnh 'NO CAMERA' nếu camera hỏng)."""
        with self.lock:
            return self.frame.copy() if self.frame is not None else None

    def read_sharp(self, n=4, gap=0.07):
        """Lấy n khung hình thật liên tiếp, trả về khung nét nhất (đo bằng phương sai Laplacian)."""
        best, best_score = None, -1.0
        for i in range(n):
            f = self.read_real()
            if f is None:
                return None
            score = cv2.Laplacian(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var()
            if score > best_score:
                best, best_score = f, score
            if i < n - 1:
                time.sleep(gap)
        return best

    def read_real(self, max_age=3.0):
        """Khung hình THẬT để nhận diện biển số. Trả về None nếu camera hỏng hoặc ảnh quá cũ,
        để không gửi ảnh 'NO CAMERA' lên server."""
        with self.lock:
            if self.frame is None or time.time() - self.last_ok > max_age:
                return None
            return self.frame.copy()


# ---------- Phần cứng ----------
class SimHardware:
    def __init__(self):
        self.q = deque()
        self.placeholder = make_placeholder("SIMULATION MODE")

    def push(self, gate, image_path):
        img = cv2.imread(image_path)
        if img is None:
            print(f"Khong doc duoc anh: {image_path}")
            return
        self.q.append((gate, img))

    def ir(self, gate):
        return bool(self.q) and self.q[0][0] == gate

    def capture(self, gate):
        if self.ir(gate):
            return self.q[0][1].copy()
        return self.placeholder.copy()

    def get_live_frame(self, gate):
        return self.placeholder

    def move_barrier(self, gate, is_open):
        print(f"[BARRIER {gate.upper()}] {'MỞ (90°)' if is_open else 'ĐÓNG (0°)'}")

    def wait_clear(self, gate, timeout):
        if self.ir(gate):
            self.q.popleft()
        return True


class PiHardware:
    def __init__(self):
        from gpiozero import AngularServo, Button
        self.ir_dev = {
            "in": Button(cfg.PIN_IR_IN, pull_up=cfg.IR_ACTIVE_LOW),
            "out": Button(cfg.PIN_IR_OUT, pull_up=cfg.IR_ACTIVE_LOW),
        }
        lo, hi = sorted((cfg.SERVO_CLOSED_ANGLE, cfg.SERVO_OPEN_ANGLE))
        self.servo = {}
        self.servo_lock = threading.Lock()
        for gate, pin in (("in", cfg.PIN_SERVO_IN), ("out", cfg.PIN_SERVO_OUT)):
            self.servo[gate] = AngularServo(
                pin,
                initial_angle=cfg.SERVO_CLOSED_ANGLE,
                min_angle=lo,
                max_angle=hi,
                min_pulse_width=0.0005,
                max_pulse_width=0.0024,
            )
        time.sleep(0.6)
        for s in self.servo.values():
            s.detach()

        self.streams = {}
        in_idx = cfg.CAMERA_INDEX.get("in", 0)
        out_idx = cfg.CAMERA_INDEX.get("out", 0)
        if in_idx == out_idx:
            shared_stream = CameraStream(in_idx, cfg.CAMERA_BACKEND, cfg.CAMERA_SIZE)
            self.streams["in"] = shared_stream
            self.streams["out"] = shared_stream
        else:
            self.streams["in"] = CameraStream(in_idx, cfg.CAMERA_BACKEND, cfg.CAMERA_SIZE)
            self.streams["out"] = CameraStream(out_idx, cfg.CAMERA_BACKEND, cfg.CAMERA_SIZE)

    def ir(self, gate):
        return self.ir_dev[gate].is_pressed

    def capture(self, gate):
        return self.streams[gate].read_sharp()

    def get_live_frame(self, gate):
        return self.streams[gate].read()

    def move_barrier(self, gate, is_open):
        with self.servo_lock:
            s = self.servo[gate]
            s.angle = cfg.SERVO_OPEN_ANGLE if is_open else cfg.SERVO_CLOSED_ANGLE
            time.sleep(0.7)
            s.detach()

    def wait_clear(self, gate, timeout):
        end, clear_since = time.time() + timeout, None
        while time.time() < end:
            if self.ir(gate):
                clear_since = None
            else:
                clear_since = clear_since or time.time()
                if time.time() - clear_since >= cfg.CLEAR_STABLE:
                    return True
            time.sleep(0.05)
        return False


# ---------- Cơ sở dữ liệu ----------
class DB:
    def __init__(self, path):
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.lock = threading.Lock()
        with self.lock:
            self.conn.execute("""CREATE TABLE IF NOT EXISTS sessions(
                id INTEGER PRIMARY KEY AUTOINCREMENT, plate TEXT, t_in REAL, t_out REAL, fee INTEGER)""")
            self.conn.commit()

    def open_sessions(self):
        with self.lock:
            return self.conn.execute(
                "SELECT plate, t_in FROM sessions WHERE t_out IS NULL ORDER BY id").fetchall()

    def enter(self, plate, t):
        with self.lock:
            self.conn.execute("INSERT INTO sessions(plate, t_in) VALUES(?, ?)", (plate, t))
            self.conn.commit()

    def exit(self, plate, t, fee):
        with self.lock:
            self.conn.execute("""UPDATE sessions SET t_out=?, fee=? WHERE id =
                (SELECT id FROM sessions WHERE plate=? AND t_out IS NULL ORDER BY id DESC LIMIT 1)""",
                              (t, fee, plate))
            self.conn.commit()


# ---------- Trạng thái hệ thống ----------
class State:
    def __init__(self):
        self.lock = threading.RLock()
        self.mode = "auto"        # "auto" hoặc "manual"
        self.inside = {}          # plate -> t_in (giữ thứ tự xe vào)
        self.pending = []
        self.slot_plate = {}
        self.slots = None
        self.prev_occ = None

        # Thông tin hiển thị trên giao diện
        self.snap_jpg = {"in": None, "out": None}      # ảnh chụp mới nhất (JPEG)
        self.snap_ver = {"in": 0, "out": 0}            # tăng mỗi khi có ảnh mới -> trang web chỉ tải khi đổi
        self.plate_text = {"in": "", "out": ""}
        self.info = {
            "time_in": "",
            "time_out": "",
            "duration": "",
            "fee": "",
            "status_msg": "Hệ thống sẵn sàng",
            "status_ok": True,
        }
        self.gate = {"in": "Đóng", "out": "Đóng"}
        self.manual_trigger = None  # "in" hoặc "out" khi bấm nút trên web

    def set_snap(self, gate, frame, text):
        jpg = img_to_jpeg(frame)                      # mã hóa ngoài khóa cho nhẹ
        with self.lock:
            if jpg:
                self.snap_jpg[gate] = jpg
                self.snap_ver[gate] += 1
            self.plate_text[gate] = text

    def update_slots(self, snap):
        with self.lock:
            occ = {n: v["occupied"] for n, v in snap["slots"].items()}
            if self.prev_occ is not None:
                for n, now in occ.items():
                    was = self.prev_occ.get(n, False)
                    if now and not was and self.pending:
                        self.slot_plate[n] = self.pending.pop(0)
                    elif was and not now:
                        self.slot_plate.pop(n, None)
            self.prev_occ = occ
            self.slots = snap

    def free_slots(self):
        with self.lock:
            if self.slots is not None and time.time() - self.slots.get("ts", 0) < 10:
                return self.slots["free"] - len(self.pending)
            return cfg.TOTAL_SLOTS - len(self.inside)

    def release(self, plate):
        with self.lock:
            self.inside.pop(plate, None)
            if plate in self.pending:
                self.pending.remove(plate)
            for n in [n for n, p in self.slot_plate.items() if p == plate]:
                self.slot_plate.pop(n)

    def snapshot(self):
        with self.lock:
            names = list(self.slots["slots"].keys()) if self.slots else ["A1", "A2", "A3", "B1", "B2", "B3"]
            slots = {}
            for n in names:
                occ = bool(self.slots["slots"][n]["occupied"]) if self.slots else (n in self.slot_plate)
                slots[n] = {"occupied": occ, "plate": self.slot_plate.get(n, "")}
            return {
                "mode": self.mode,
                "count_inside": len(self.inside),
                "total": cfg.TOTAL_SLOTS,
                "free": max(0, self.free_slots()),
                "snap_in_v": self.snap_ver["in"],
                "snap_out_v": self.snap_ver["out"],
                "plate_in": self.plate_text["in"],
                "plate_out": self.plate_text["out"],
                "info": dict(self.info),
                "gate": dict(self.gate),
                "slots": slots,
            }


# ---------- Xử lý nhận diện & Điều khiển Cổng ----------
_http = requests.Session()


def recognize(frame, gate):
    t0 = time.time()
    h0, w0 = frame.shape[:2]
    roi = cfg.PLATE_ROI.get(gate)
    if roi:
        x1, y1, x2, y2 = roi
        frame = frame[int(y1 * h0):int(y2 * h0), int(x1 * w0):int(x2 * w0)]
    h, w = frame.shape[:2]
    max_w = getattr(cfg, "SEND_MAX_WIDTH", 1280)          # chỉ thu nhỏ nếu ảnh quá to, không phóng to
    if w > max_w:
        frame = cv2.resize(frame, (max_w, int(h * max_w / w)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
    data = buf.tobytes()
    try:                                                   # ảnh ĐÚNG như server nhận -> đem thử trên server để so sánh
        with open(f"/tmp/last_sent_{gate}.jpg", "wb") as fh:
            fh.write(data)
    except OSError:
        pass
    t1 = time.time()
    try:
        r = _http.post(cfg.SERVER_URL, files={"image": ("frame.jpg", data, "image/jpeg")},
                       timeout=getattr(cfg, "SERVER_TIMEOUT", 8))
        try:
            res = r.json()
        except ValueError:
            res = {"success": False, "error": f"Server lỗi HTTP {r.status_code}"}
    except requests.RequestException as e:
        res = {"success": False, "error": f"Lỗi kết nối server: {e}"}
    t2 = time.time()
    print(f"[ALPR {gate}] khung {w0}x{h0} -> gửi {frame.shape[1]}x{frame.shape[0]} ({len(data)//1024} KB) | "
          f"mã hóa {t1 - t0:.2f}s, server {t2 - t1:.2f}s | kết quả: {res.get('plate')} "
          f"(conf {res.get('ocr_confidence')}, ok={res.get('success')}, err={res.get('error')})")
    return res


class GateController:
    def __init__(self, hw, state, db):
        self.hw, self.state, self.db = hw, state, db

    @staticmethod
    def is_reliable(res):
        r = res.get("reliable")
        if r is None:
            r = res.get("ocr_confidence", 0) >= 0.6
        return bool(r)

    def match_entry(self, res):
        if not res.get("success"):
            return None, "unreadable"
        plate, reliable = res["plate"], self.is_reliable(res)
        if cfg.REGISTERED:
            m = resolve(plate, cfg.REGISTERED)
            if m:
                return m, "ok"
            return None, ("unregistered" if reliable else "unreliable")
        return (plate, "ok") if reliable else (None, "unreliable")

    def match_exit(self, res):
        if not res.get("success"):
            return None, "unreadable"
        m = resolve(res["plate"], list(self.state.inside))
        if m:
            return m, "ok"
        return None, ("notinside" if self.is_reliable(res) else "unreliable")

    def read_plate(self, gate, matcher, attempts=None):
        """Chụp và nhận diện tối đa `attempts` lần (mặc định MAX_ATTEMPTS)."""
        status, res, last_frame = "unreadable", {}, None
        for _ in range(attempts or cfg.MAX_ATTEMPTS):
            frame = self.hw.capture(gate)
            if frame is None:                          # camera hỏng: không gửi ảnh lên server
                status = "nocamera"
                time.sleep(cfg.RETRY_DELAY)
                continue
            last_frame = frame
            res = recognize(frame, gate)
            plate, status = matcher(res)
            if plate or status in ("unregistered", "notinside"):
                return plate, status, res, last_frame
            time.sleep(cfg.RETRY_DELAY)
        return None, status, res, last_frame

    def stable(self, gate):
        end = time.time() + cfg.DEBOUNCE_SECONDS
        while time.time() < end:
            if not self.hw.ir(gate):
                return False
            time.sleep(0.02)
        return True

    def pass_barrier(self, gate):
        with self.state.lock:
            self.state.gate[gate] = "Đang mở"
        self.hw.move_barrier(gate, True)
        self.hw.wait_clear(gate, cfg.BARRIER_OPEN_SECONDS)
        time.sleep(cfg.CLOSE_DELAY)
        self.hw.move_barrier(gate, False)
        with self.state.lock:
            self.state.gate[gate] = "Đóng"

    def deny(self, gate, msg):
        """Từ chối: báo lên giao diện, chờ xe rời cảm biến rồi nghỉ một chút để khỏi gọi server liên tục."""
        with self.state.lock:
            self.state.info["status_msg"] = msg
            self.state.info["status_ok"] = False
        print(f"[TU CHOI {'VAO' if gate == 'in' else 'RA'}] {msg}")
        self.hw.wait_clear(gate, cfg.DENY_CLEAR_TIMEOUT)
        time.sleep(cfg.COOLDOWN)

    def handle_entry(self):
        plate, status, res, frame = self.read_plate("in", self.match_entry)
        shown = plate or res.get("plate") or "---"
        self.state.set_snap("in", frame, shown)

        if status != "ok":
            return self.deny("in", f"Cổng vào từ chối ({shown}): {MESSAGES.get(status, status)}")

        if plate in self.state.inside:
            return self.deny("in", f"Từ chối ({plate}): {MESSAGES['inside']}")
        if self.state.free_slots() <= 0:
            return self.deny("in", f"Từ chối ({plate}): {MESSAGES['full']}")

        now = time.time()
        final_plate = plate
        self.db.enter(final_plate, now)
        with self.state.lock:
            self.state.inside[final_plate] = now
            self.state.pending.append(final_plate)
            self.state.plate_text["in"] = final_plate
            self.state.info["time_in"] = fmt_time(now)
            self.state.info["time_out"] = ""
            self.state.info["duration"] = ""
            self.state.info["fee"] = "0 VNĐ"
            self.state.info["status_msg"] = f"Mời xe {final_plate} vào bãi"
            self.state.info["status_ok"] = True
        print(f"[XE VAO] {final_plate} lúc {fmt_time(now)}")
        self.pass_barrier("in")

    def checkout(self, plate, now):
        t_in = self.state.inside[plate]
        dur_sec = now - t_in
        billable = max(0.0, dur_sec / 60.0 - cfg.FREE_MINUTES)
        fee = int(math.ceil(billable)) * cfg.FEE_PER_MINUTE
        self.db.exit(plate, now, fee)
        self.state.release(plate)
        with self.state.lock:
            self.state.plate_text["out"] = plate
            self.state.info["time_in"] = fmt_time(t_in)
            self.state.info["time_out"] = fmt_time(now)
            self.state.info["duration"] = fmt_duration(dur_sec)
            self.state.info["fee"] = fmt_money(fee)
            self.state.info["status_msg"] = f"Xe {plate} ra bãi - Phí: {fmt_money(fee)}"
            self.state.info["status_ok"] = True
        print(f"[XE RA] {plate} | Phí: {fmt_money(fee)}")

    def handle_exit(self):
        plate, status, res, frame = self.read_plate("out", self.match_exit)
        shown = plate or res.get("plate") or "---"
        self.state.set_snap("out", frame, shown)

        if status != "ok":
            return self.deny("out", f"Cổng ra từ chối ({shown}): {MESSAGES.get(status, status)}")

        now = time.time()
        self.checkout(plate, now)
        self.pass_barrier("out")

    def toggle_gate(self, gate):
        """THỦ CÔNG: chỉ điều khiển servo (bấm 1 lần mở, bấm lần nữa đóng).
        Không chụp ảnh, không nhận diện biển số, không ghi database."""
        name = "VÀO" if gate == "in" else "RA"
        with self.state.lock:
            opening = self.state.gate[gate] != "Mở"
        self.hw.move_barrier(gate, opening)
        with self.state.lock:
            self.state.gate[gate] = "Mở" if opening else "Đóng"
            self.state.info["status_msg"] = f"[Thủ công] Đã {'MỞ' if opening else 'ĐÓNG'} cổng {name}"
            self.state.info["status_ok"] = True
        print(f"[THU CONG] Cổng {name}: {'MỞ' if opening else 'ĐÓNG'}")

    def close_open_gates(self):
        """Khi chuyển sang TỰ ĐỘNG: đóng các cổng còn đang mở thủ công."""
        for gate in ("in", "out"):
            with self.state.lock:
                is_open = self.state.gate[gate] == "Mở"
            if is_open:
                self.toggle_gate(gate)

    def step(self):
        with self.state.lock:
            trig = self.state.manual_trigger
            self.state.manual_trigger = None
            manual = self.state.mode == "manual"

        # ---- THỦ CÔNG: nút trên web điều khiển servo, bỏ qua cảm biến IR + nhận diện ----
        if manual:
            if trig:
                self.toggle_gate(trig)
                return True
            return False

        # ---- TỰ ĐỘNG: cảm biến IR -> nhận diện biển số -> mở cổng ----
        if trig:
            with self.state.lock:
                self.state.info["status_msg"] = "Đang ở chế độ TỰ ĐỘNG - chuyển sang THỦ CÔNG để bấm mở cổng"
                self.state.info["status_ok"] = False
        self.close_open_gates()
        for gate, fn in (("out", self.handle_exit), ("in", self.handle_entry)):
            if self.hw.ir(gate) and self.stable(gate):
                with self.state.lock:
                    self.state.info["status_msg"] = f"Cổng {'VÀO' if gate == 'in' else 'RA'}: Đang nhận diện biển số..."
                    self.state.info["status_ok"] = True
                fn()
                return True
        return False

    def run(self):
        while True:
            try:
                if not self.step():
                    time.sleep(0.05)
            except Exception as e:
                print(f"[LOI] {type(e).__name__}: {e}")
                time.sleep(1)


# ---------- Giao diện Web ----------
INDEX_HTML = """<!doctype html>
<html lang="vi">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Bãi Đỗ Xe Thông Minh</title>
<style>
  * { box-sizing: border-box; font-family: Arial, Helvetica, sans-serif; }
  body { margin: 0; padding: 10px; background: #e9ecef; color: #111; user-select: none; }
  .app-window {
    max-width: 1280px; margin: 0 auto; background: #f8f9fa;
    border: 2px solid #adb5bd; border-radius: 10px; overflow: hidden;
    box-shadow: 0 4px 12px rgba(0,0,0,0.15);
  }
  .header-bar {
    background: #00a8ff; color: #000; text-align: center;
    padding: 12px; font-size: 28px; font-weight: 800; letter-spacing: 1px;
    border-bottom: 2px solid #adb5bd;
  }
  .main-grid {
    display: grid; grid-template-columns: 1fr 1fr 340px; gap: 10px; padding: 10px;
  }
  .cam-panel {
    background: #fff; border: 2px solid #ced4da; padding: 10px;
    display: flex; flex-direction: column; align-items: center;
  }
  .cam-title { font-size: 18px; font-weight: 700; margin-bottom: 8px; }
  .live-box {
    width: 100%; aspect-ratio: 4/3; background: #222; border: 1px solid #999;
    overflow: hidden; display: flex; align-items: center; justify-content: center;
  }
  .live-box img { width: 100%; height: 100%; object-fit: cover; }
  .snap-box {
    width: 75%; aspect-ratio: 4/3; background: #fff; border: 2px solid #adb5bd;
    margin-top: 12px; display: flex; align-items: center; justify-content: center;
    overflow: hidden;
  }
  .snap-box img { width: 100%; height: 100%; object-fit: contain; }
  .snap-empty { color: #888; font-size: 14px; }
  .plate-box {
    width: 90%; height: 42px; border: 2px solid #495057; margin-top: 12px;
    display: flex; align-items: center; justify-content: center;
    font-size: 24px; font-weight: 800; letter-spacing: 2px; background: #fff; color: #000;
  }

  /* Cột phải */
  .right-panel { display: flex; flex-direction: column; gap: 10px; }
  .clock-box {
    background: #fff; border: 2px solid #adb5bd; padding: 10px;
    text-align: center; font-size: 19px; font-weight: 700;
  }
  .info-panel {
    background: #fff; border: 2px solid #adb5bd; padding: 12px;
    display: flex; flex-direction: column; gap: 10px;
  }
  .info-row { display: grid; grid-template-columns: 75px 1fr; align-items: center; gap: 8px; }
  .info-label { font-weight: 700; font-size: 15px; }
  .info-val {
    height: 38px; border: 2px solid #6c757d; background: #fff;
    display: flex; align-items: center; justify-content: center;
    font-size: 16px; font-weight: 700; padding: 0 8px;
  }
  .info-val.count { background: #32ff00; font-size: 20px; border-color: #2b8a3e; }

  .ctrl-panel {
    background: #fff; border: 2px solid #adb5bd; padding: 10px;
    display: flex; flex-direction: column; gap: 10px;
  }
  .mode-bar {
    background: #0951d6; padding: 8px; display: grid; grid-template-columns: 1fr 1fr; gap: 10px;
  }
  .btn {
    height: 44px; border: 1px solid #333; font-size: 15px; font-weight: 700;
    cursor: pointer; transition: 0.15s; color: #000;
  }
  .btn:active { transform: scale(0.97); }
  .btn-manual { background: #e9ecef; }
  .btn-manual.active { background: #f59f00; color: #000; border: 2px solid #fff; }
  .btn-auto { background: #e9ecef; }
  .btn-auto.active { background: #1864ab; color: #fff; border: 2px solid #fff; }

  .gate-btns { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
  .btn-gate { background: #ff0000; color: #000; font-size: 16px; }
  .btn-gate:hover { background: #e03131; color: #fff; }

  .status-footer {
    background: #fff; border: 2px solid #adb5bd; padding: 10px;
    display: flex; justify-content: space-between; align-items: center; gap: 10px;
  }
  .status-text { font-size: 14px; font-weight: 700; color: #2b8a3e; flex: 1; }
  .status-text.err { color: #c92a2a; }
  .btn-exit { background: #ff0000; width: 130px; height: 42px; font-weight: 700; cursor: pointer; border: 1px solid #333; }

  /* Thanh 6 ô đỗ bên dưới */
  .slots-bar {
    margin: 0 10px 10px; background: #fff; border: 2px solid #ced4da; padding: 8px 12px;
    display: flex; align-items: center; justify-content: space-between; gap: 10px;
  }
  .slots-grid { display: grid; grid-template-columns: repeat(6, 1fr); gap: 8px; flex: 1; }
  .slot-item {
    padding: 6px; text-align: center; border-radius: 6px; font-weight: 700;
    background: #2b8a3e; color: #fff; font-size: 14px;
  }
  .slot-item.busy { background: #c92a2a; }
</style>
</head>
<body>
<div class="app-window">
  <div class="header-bar">BÃI ĐỖ XE THÔNG MINH</div>

  <div class="main-grid">
    <!-- CỘT 1: CAMERA VÀO -->
    <div class="cam-panel">
      <div class="cam-title">CAMERA VÀO</div>
      <div class="live-box"><img src="/video_feed/in" alt="Camera Vào"></div>
      <div class="snap-box" id="snap_in_box"><span class="snap-empty">Ảnh chụp xe vào</span></div>
      <div class="plate-box" id="plate_in"></div>
    </div>

    <!-- CỘT 2: CAMERA RA -->
    <div class="cam-panel">
      <div class="cam-title">CAMERA RA</div>
      <div class="live-box"><img src="/video_feed/out" alt="Camera Ra"></div>
      <div class="snap-box" id="snap_out_box"><span class="snap-empty">Ảnh chụp xe ra</span></div>
      <div class="plate-box" id="plate_out"></div>
    </div>

    <!-- CỘT 3: THÔNG TIN & ĐIỀU KHIỂN -->
    <div class="right-panel">
      <div class="clock-box" id="clock">--:--:-- - --/--/----</div>

      <div class="info-panel">
        <div class="info-row">
          <div class="info-label">SỐ XE</div>
          <div class="info-val count" id="count_inside">0</div>
        </div>
        <div class="info-row">
          <div class="info-label">VÀO</div>
          <div class="info-val" id="time_in"></div>
        </div>
        <div class="info-row">
          <div class="info-label">RA</div>
          <div class="info-val" id="time_out"></div>
        </div>
        <div class="info-row">
          <div class="info-label">TỔNG</div>
          <div class="info-val" id="duration"></div>
        </div>
        <div class="info-row">
          <div class="info-label">TIỀN</div>
          <div class="info-val" id="fee"></div>
        </div>
      </div>

      <div class="ctrl-panel">
        <div class="mode-bar">
          <button class="btn btn-manual" id="btn_manual" onclick="setMode('manual')">THỦ CÔNG</button>
          <button class="btn btn-auto active" id="btn_auto" onclick="setMode('auto')">TỰ ĐỘNG</button>
        </div>
        <div class="gate-btns">
          <button class="btn btn-gate" id="btn_gate_in" onclick="triggerGate('in')">MỞ CỔNG VÀO</button>
          <button class="btn btn-gate" id="btn_gate_out" onclick="triggerGate('out')">MỞ CỔNG RA</button>
        </div>
      </div>

      <div class="status-footer">
        <div class="status-text" id="status_msg">Hệ thống sẵn sàng</div>
        <button class="btn-exit" onclick="exitApp()">THOÁT</button>
      </div>
    </div>
  </div>

  <!-- Sơ đồ 6 vị trí đỗ -->
  <div class="slots-bar">
    <b>Vị trí đỗ (<span id="free_slots">6/6</span> trống):</b>
    <div class="slots-grid" id="slots_grid"></div>
  </div>
</div>

<script>
function updateClock() {
  const d = new Date();
  const pad = n => String(n).padStart(2, '0');
  document.getElementById('clock').textContent =
    pad(d.getHours()) + ':' + pad(d.getMinutes()) + ':' + pad(d.getSeconds()) +
    ' - ' + pad(d.getDate()) + '/' + pad(d.getMonth() + 1) + '/' + d.getFullYear();
}
setInterval(updateClock, 1000);
updateClock();

async function setMode(m) {
  await fetch('/api/mode/' + m, { method: 'POST' });
  tick();
}

async function triggerGate(g) {
  await fetch('/api/trigger/' + g, { method: 'POST' });
  tick();
}

function exitApp() {
  window.close();   // trình duyệt thường chặn lệnh này; chế độ kiosk thì thoát bằng Alt+F4
  document.getElementById('status_msg').textContent = 'Nhấn Alt+F4 để thoát chế độ toàn màn hình';
}

const snapV = { 'in': 0, 'out': 0 };

async function tick() {
  try {
    const res = await fetch('/api/state');
    const d = await res.json();

    document.getElementById('count_inside').textContent = d.count_inside;
    document.getElementById('plate_in').textContent = d.plate_in || '';
    document.getElementById('plate_out').textContent = d.plate_out || '';

    // Chỉ tải lại ảnh chụp khi có ảnh mới (tránh nhấp nháy và đỡ tốn băng thông)
    for (const g of ['in', 'out']) {
      const v = d['snap_' + g + '_v'];
      if (v > 0 && v !== snapV[g]) {
        snapV[g] = v;
        document.getElementById('snap_' + g + '_box').innerHTML = '<img src="/snap/' + g + '?v=' + v + '">';
      }
    }

    document.getElementById('time_in').textContent = d.info.time_in || '';
    document.getElementById('time_out').textContent = d.info.time_out || '';
    document.getElementById('duration').textContent = d.info.duration || '';
    document.getElementById('fee').textContent = d.info.fee || '';

    const st = document.getElementById('status_msg');
    st.textContent = d.info.status_msg || '';
    st.className = 'status-text' + (d.info.status_ok ? '' : ' err');

    document.getElementById('btn_manual').className = 'btn btn-manual' + (d.mode === 'manual' ? ' active' : '');
    document.getElementById('btn_auto').className = 'btn btn-auto' + (d.mode === 'auto' ? ' active' : '');

    const manual = d.mode === 'manual';
    for (const g of ['in', 'out']) {
      const b = document.getElementById('btn_gate_' + g);
      const open = d.gate[g] === 'Mở';
      b.textContent = (open ? 'ĐÓNG' : 'MỞ') + ' CỔNG ' + (g === 'in' ? 'VÀO' : 'RA');
      b.disabled = !manual;
      b.style.opacity = manual ? 1 : 0.4;
    }

    document.getElementById('free_slots').textContent = d.free + '/' + d.total;
    const sg = document.getElementById('slots_grid');
    sg.innerHTML = '';
    for (const k of Object.keys(d.slots)) {
      const s = d.slots[k];
      const div = document.createElement('div');
      div.className = 'slot-item' + (s.occupied ? ' busy' : '');
      div.textContent = k + (s.occupied ? ' (' + (s.plate || 'Bận') + ')' : ' (Trống)');
      sg.appendChild(div);
    }
  } catch (e) {}
}
setInterval(tick, 800);
tick();
</script>
</body>
</html>
"""


def make_app(state, hw):
    app = Flask(__name__)

    @app.route("/")
    def index():
        return INDEX_HTML

    @app.route("/api/state")
    def api_state():
        return jsonify(state.snapshot())

    @app.route("/snap/<gate>")
    def snap(gate):
        with state.lock:
            data = state.snap_jpg.get(gate)
        if not data:
            return "", 404
        return Response(data, mimetype="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.route("/api/mode/<mode>", methods=["POST"])
    def api_mode(mode):
        if mode in ("auto", "manual"):
            with state.lock:
                state.mode = mode
                state.info["status_msg"] = f"Đã chuyển sang chế độ {'TỰ ĐỘNG' if mode == 'auto' else 'THỦ CÔNG'}"
                state.info["status_ok"] = True
        return jsonify({"ok": True, "mode": state.mode})

    @app.route("/api/trigger/<gate>", methods=["POST"])
    def api_trigger(gate):
        if gate in ("in", "out"):
            with state.lock:
                state.manual_trigger = gate
                state.info["status_msg"] = f"Đang xử lý lệnh cổng {'VÀO' if gate == 'in' else 'RA'}..."
        return jsonify({"ok": True})

    def gen_mjpeg(gate):
        while True:
            frame = hw.get_live_frame(gate)
            if frame is not None:
                h, w = frame.shape[:2]
                if w > 640:
                    frame = cv2.resize(frame, (640, int(h * 640 / w)), interpolation=cv2.INTER_AREA)
                ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 70])
                if ok:
                    yield (b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + buf.tobytes() + b"\r\n")
            time.sleep(0.1)

    @app.route("/video_feed/<gate>")
    def video_feed(gate):
        if gate not in ("in", "out"):
            return "Invalid gate", 404
        return Response(gen_mjpeg(gate), mimetype="multipart/x-mixed-replace; boundary=frame")

    return app


def poll_slots(state, stop):
    while not stop.is_set():
        try:
            state.update_slots(requests.get(cfg.SLOTS_URL, timeout=2).json())
        except Exception:
            pass
        stop.wait(1.0)


def sim_console(hw):
    print("Gõ: in <anh.jpg> | out <anh.jpg> (Ctrl+C để thoát)")
    for line in sys.stdin:
        parts = line.split()
        if len(parts) == 2 and parts[0] in ("in", "out"):
            hw.push(parts[0], parts[1])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sim", action="store_true", help="chạy giả lập")
    ap.add_argument("--server", help="ghi đè SERVER_URL")
    args = ap.parse_args()
    if args.server:
        cfg.SERVER_URL = args.server

    state, db = State(), DB(cfg.DB_FILE)
    for plate, t_in in db.open_sessions():
        state.inside[plate] = t_in

    hw = SimHardware() if args.sim else PiHardware()
    stop = threading.Event()
    threading.Thread(target=poll_slots, args=(state, stop), daemon=True).start()
    threading.Thread(
        target=lambda: make_app(state, hw).run(host="0.0.0.0", port=cfg.DASHBOARD_PORT, debug=False,
                                               use_reloader=False, threaded=True),
        daemon=True,
    ).start()
    if args.sim:
        threading.Thread(target=sim_console, args=(hw,), daemon=True).start()

    print(f"[INFO] Giao dien moi san sang tai: http://localhost:{cfg.DASHBOARD_PORT} | Server ALPR: {cfg.SERVER_URL}")
    try:
        GateController(hw, state, db).run()
    except KeyboardInterrupt:
        stop.set()


if __name__ == "__main__":
    main()