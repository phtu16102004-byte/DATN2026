"""
pi_gate.py - Chương trình điều khiển bãi đỗ xe thông minh trên Raspberry Pi 4
  - Giao diện trực quan: Live stream Camera Vào / Ra, ảnh chụp biển số, bảng tính tiền,
    chế độ Tự động / Thủ công và sơ đồ 6 ô đỗ.
  - Nhận diện biển số (--alpr):
      server : gửi ảnh lên server_alpr.py trên laptop (phương án chính, không cần torch/easyocr trên Pi)
      local  : YOLOv8 best.pt + EasyOCR chạy ngay trên Pi (LocalALPR, dùng để so sánh)
      auto   : dùng server; laptop không trả lời thì chuyển sang LocalALPR trong ALPR_RETRY_SERVER giây
  - Ghi log đánh giá eval_alpr_log.csv (có cột Nguồn) + ảnh debug/ cho cả hai nguồn
  - Chạy trên Pi: GPIOZERO_PIN_FACTORY=lgpio python pi_gate.py [--alpr server|local|auto] [--server URL] [--model best.pt]
"""
import argparse
import csv
from datetime import datetime
import math
import os
import re
import sqlite3
from statistics import median
import sys
import tempfile
import threading
import time
from collections import deque
from urllib.parse import urlsplit, urlunsplit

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

ALPR_MODES = ("server", "local", "auto")


# ---------- Bộ nhận diện biển số cục bộ (Tối ưu cho CPU Raspberry Pi 4) ----------
VN_PLATE = re.compile(r"^\d{2}[A-Z][A-Z0-9]?\d{4,5}$")
VN_LETTERS = "ABCDEFGHKLMNPRSTUVXYZ"
ALLOWLIST = "0123456789ABCDEFGHKLMNPRSTUVXYZ.-"
TO_DIGIT = {"O": "0", "D": "0", "Q": "0", "I": "1", "L": "1", "B": "8", "S": "5", "Z": "2", "G": "6"}
TO_LETTER = {"0": "D", "8": "B", "5": "S", "6": "G", "2": "Z"}
SHARPEN_KERNEL = np.array([[0, -1, 0], [-1, 5, -1], [0, -1, 0]], dtype=np.float32)


class LocalALPR:
    def __init__(self, model_path="best.pt", det_conf=0.4):
        # torch / ultralytics / easyocr chỉ import ở đây: chế độ server không cần các thư viện nặng này
        import torch
        from ultralytics import YOLO
        import easyocr

        torch.set_num_threads(2)  # Giữ 2 nhân CPU cho luồng camera & parking_hybrid.py không bị giật
        self.det_conf = det_conf
        self.lock = threading.Lock()
        print(f"[ALPR LOCAL] Đang nạp YOLO: {model_path} ...")
        self.detector = YOLO(model_path)
        print("[ALPR LOCAL] Đang nạp EasyOCR (CPU)...")
        self.reader = easyocr.Reader(["en"], gpu=False)
        # Chạy thử 1 lần trên ảnh rỗng: lần suy luận đầu rất chậm, làm sẵn để xe đầu tiên không phải chờ
        self.detector(np.zeros((320, 320, 3), np.uint8), conf=self.det_conf, verbose=False)
        self.reader.readtext(np.full((48, 160), 255, np.uint8), allowlist=ALLOWLIST)
        print("[ALPR LOCAL] Sẵn sàng nhận diện trực tiếp trên Raspberry Pi 4.")

    def _detect_plate(self, img):
        res = self.detector(img, conf=self.det_conf, verbose=False)[0]
        boxes = list(res.boxes)
        if not boxes:
            return None
        best = max(boxes, key=lambda b: float(b.conf[0]))
        x1, y1, x2, y2 = map(int, best.xyxy[0].tolist())
        h, w = img.shape[:2]
        pw, ph = int((x2 - x1) * 0.12), int((y2 - y1) * 0.12)
        x1, y1 = max(0, x1 - pw), max(0, y1 - ph)
        x2, y2 = min(w, x2 + pw), min(h, y2 + ph)
        return img[y1:y2, x1:x2], [x1, y1, x2, y2], float(best.conf[0]), self.detector.names[int(best.cls[0])]

    @staticmethod
    def _make_variants(crop):
        h = crop.shape[0]
        scale = max(1.0, 140.0 / max(h, 1))
        big = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC) if scale > 1 else crop
        big = cv2.copyMakeBorder(big, 10, 10, 14, 14, cv2.BORDER_REPLICATE)
        gray = cv2.cvtColor(big, cv2.COLOR_BGR2GRAY)
        clahe_op = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        clahe = clahe_op.apply(gray)
        sharp = clahe_op.apply(cv2.filter2D(gray, -1, SHARPEN_KERNEL))
        return [("clahe", clahe), ("sharp", sharp)]

    @staticmethod
    def _group_lines(results):
        items = []
        for box, text, conf in results:
            ys = [p[1] for p in box]
            xs = [p[0] for p in box]
            items.append({"cy": sum(ys) / 4, "cx": sum(xs) / 4,
                          "h": max(ys) - min(ys), "text": text, "conf": conf})
        if not items:
            return [], 0.0
        max_h = max(i["h"] for i in items)
        items = [i for i in items if i["h"] >= 0.55 * max_h]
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

    @staticmethod
    def _normalize_plate(lines, cls_name):
        raw = "".join(re.sub(r"[^0-9A-Z]", "", l.upper()) for l in lines)
        out = []
        for pos, ch in enumerate(raw):
            if pos in (0, 1) or pos >= 4:
                out.append(ch if ch.isdigit() else TO_DIGIT.get(ch, ch))
            elif pos == 2:
                out.append(ch if ch in VN_LETTERS else TO_LETTER.get(ch, ch))
            else:
                out.append(ch)
        p = "".join(out)
        max_len = (9 if len(p) > 3 and p[3].isalpha() else 8) if "long" in cls_name else 9
        return p[:max_len]

    @staticmethod
    def _is_valid(p):
        return len(p) >= 7 and bool(VN_PLATE.match(p)) and p[2] in VN_LETTERS

    def recognize(self, frame):
        """Nhận diện trên ảnh đã cắt ROI. Trả về dict cùng dạng với server_alpr.py (kèm bbox)."""
        with self.lock:
            det = self._detect_plate(frame)
            if det is None:
                return {"success": False, "error": "Không tìm thấy biển số"}
            crop, bbox, det_conf, cls_name = det
            cands = []
            for vname, im in self._make_variants(crop):
                res = self.reader.readtext(im, allowlist=ALLOWLIST, detail=1, paragraph=False)
                lines, conf = self._group_lines(res)
                plate = self._normalize_plate(lines, cls_name)
                if plate:
                    valid = self._is_valid(plate)
                    cands.append({"plate": plate, "conf": float(conf), "variant": vname, "valid": valid})
                    # Thoát sớm nếu ảnh đầu tiên (clahe) đã đọc đúng chuẩn biển VN với độ tin cậy cao
                    if valid and conf >= 0.80:
                        break
            if not cands:
                return {"success": False, "error": "Không đọc được ký tự", "bbox": bbox,
                        "detect_confidence": round(det_conf, 3)}
            best = max(cands, key=lambda c: c["conf"] + (0.5 if c["valid"] else 0.0))
            agree = sum(1 for c in cands if c["plate"] == best["plate"])
            return {
                "success": True,
                "plate": best["plate"],
                "ocr_confidence": round(best["conf"], 3),
                "detect_confidence": round(det_conf, 3),
                "reliable": bool(best["valid"]) and (agree >= 2 or best["conf"] >= 0.70),
                "bbox": bbox,
            }


# ---------- Log đánh giá ALPR (cho cả nguồn server và local) ----------
EVAL_HEADER = ["Thời gian", "Ảnh toàn cảnh", "Ảnh cắt biển",
               "Biển dự đoán (Pred)", "Biển thực tế (True)",
               "OCR_Conf", "YOLO_Conf", "Đáng tin", "Thời gian (ms)", "Nguồn",
               "Thời gian nhận diện (ms)", "Ghi chú"]
# "Thời gian (ms)" = tổng (kể cả lỗi server, chờ nạp mô hình); "Thời gian nhận diện (ms)" = chỉ phần đọc biển của nguồn đã dùng


class AlprLogger:
    def __init__(self, debug_dir="debug", csv_file="eval_alpr_log.csv"):
        self.debug_dir = debug_dir
        self.csv_file = csv_file
        self.lock = threading.Lock()
        os.makedirs(self.debug_dir, exist_ok=True)
        self._check_header()

    def _check_header(self):
        """File CSV có tiêu đề khác EVAL_HEADER (bản cũ) -> đổi tên thành eval_alpr_log_cu.csv rồi tạo file mới."""
        if not os.path.exists(self.csv_file):
            return
        with open(self.csv_file, newline="", encoding="utf-8-sig") as f:
            header = next(csv.reader(f), None)
        if header == EVAL_HEADER:
            return
        base, ext = os.path.splitext(self.csv_file)
        old = f"{base}_cu{ext}"
        if os.path.exists(old):                      # không ghi đè bản cũ đã đổi tên trước đó
            old = f"{base}_cu_{datetime.now().strftime('%Y%m%d_%H%M%S')}{ext}"
        os.rename(self.csv_file, old)
        print(f"[ALPR LOG] {self.csv_file} co tieu de cu -> doi ten thanh {old}, tao file moi")

    def log(self, frame, res, source, time_ms, rec_ms=0, note=""):
        """frame: ảnh đã cắt ROI đúng như lúc nhận diện; res["bbox"] (nếu có) tính trên frame này."""
        ts = int(time.time() * 1000)
        bbox = res.get("bbox")
        full_rel = crop_rel = ""
        if bbox:
            x1, y1, x2, y2 = (int(v) for v in bbox)
            crop_rel = os.path.join(self.debug_dir, f"{ts}_crop.jpg")
            full_rel = os.path.join(self.debug_dir, f"{ts}_full.jpg")
            cv2.imwrite(crop_rel, frame[max(0, y1):y2, max(0, x1):x2])
            vis = frame.copy()
            cv2.rectangle(vis, (x1, y1), (x2, y2), (0, 255, 0), 2)
            cv2.imwrite(full_rel, vis)
        elif res.get("error") == "Không tìm thấy biển số":
            full_rel = os.path.join(self.debug_dir, f"{ts}_miss.jpg")
            cv2.imwrite(full_rel, frame)
        if res.get("success"):
            pred = res.get("plate", "")
        elif res.get("server_error"):
            pred = "SERVER_ERROR"
        elif bbox:
            pred = "UNREADABLE"
        else:
            pred = "NONE"
        full_link = f'=HYPERLINK("{full_rel}", "{os.path.basename(full_rel)}")' if full_rel else ""
        crop_link = f'=HYPERLINK("{crop_rel}", "{os.path.basename(crop_rel)}")' if crop_rel else ""
        with self.lock:
            is_new = not os.path.exists(self.csv_file)
            with open(self.csv_file, "a", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                if is_new:
                    w.writerow(EVAL_HEADER)
                w.writerow([datetime.now().strftime("%Y-%m-%d %H:%M:%S"), full_link, crop_link, pred, "",
                            res.get("ocr_confidence", 0.0) or 0.0, res.get("detect_confidence", 0.0) or 0.0,
                            bool(res.get("reliable", False)), time_ms, source, rec_ms, note])


TIMING_HEADER = ["thoi_gian", "cong", "bien_so", "ket_qua", "ly_do", "o", "nguon_alpr", "so_lan_doc",
                 "ms_on_dinh", "ms_nhan_dien", "ms_den_mo_cong", "ms_tong", "phi",
                 "server_online", "slots_online", "cho_trong"]
# ket_qua: vao | ra | tu_choi | bo_qua (kích hoạt lặp lại) | gan_o (biển được gán cho ô; ms_tong = từ lúc xe vào)
# ms_on_dinh: cảm biến báo có xe -> hết thời gian chống rung; ms_nhan_dien: chụp + nhận diện (mọi lần đọc);
# ms_den_mo_cong: cảm biến -> lệnh mở barrier; ms_tong: cảm biến -> barrier đóng lại (từ chối/bỏ qua: -> lúc quyết định)


class TimingLogger:
    """Ghi timing.csv (nối tiếp, an toàn đa luồng). Dùng chung cho luồng cổng và luồng hỏi /slots."""
    def __init__(self, csv_file):
        self.csv_file = csv_file
        self.lock = threading.Lock()

    def write(self, **row):
        row.setdefault("thoi_gian", datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3])
        with self.lock:
            is_new = not os.path.exists(self.csv_file)
            with open(self.csv_file, "a", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                if is_new:
                    w.writerow(TIMING_HEADER)
                w.writerow(["" if row.get(k) is None else row.get(k) for k in TIMING_HEADER])


TIMING = None      # TimingLogger, gán trong main()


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


def cam_label(idx):
    """Nhãn ngắn cho camera: /dev/v4l/by-path/...-usb-0:1.2:1.0-video-index0 -> "USB 1.2"; số -> chính nó."""
    m = re.search(r"usb(?:v2)?-\d+:([\d.]+):", str(idx))
    return f"USB {m.group(1)}" if m else str(idx)


def make_placeholder(text="NO CAMERA"):
    img = np.zeros((360, 640, 3), dtype=np.uint8)
    img[:] = (40, 45, 55)
    cv2.putText(img, text, (180, 190), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (180, 180, 180), 2)
    return img


# ---------- Bộ đọc Camera chạy nền (Hỗ trợ Live Stream + Chụp ảnh không xung đột) ----------
class CameraStream:
    def __init__(self, idx, backend="opencv", size=(640, 480)):
        if str(idx).isdigit():
            idx = int(idx)                      # "2" trong cấu hình -> 2
        self.idx = idx
        self.name = cam_label(idx)
        self.backend = backend
        self.size = size
        self.frame = make_placeholder(f"CAM {self.name} STARTING...")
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
            if str(idx).startswith("/dev/"):
                # Đường dẫn thiết bị (/dev/v4l/by-path/...): mở bằng V4L2 để ép được MJPG
                self.cam = cv2.VideoCapture(idx, cv2.CAP_V4L2)
            else:
                self.cam = cv2.VideoCapture(idx)
            self.cam.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))   # YUYV ở độ phân giải cao rất chậm
            self.cam.set(cv2.CAP_PROP_BUFFERSIZE, 1)                              # không giữ hàng đợi ảnh cũ
            self.cam.set(cv2.CAP_PROP_FRAME_WIDTH, size[0])
            self.cam.set(cv2.CAP_PROP_FRAME_HEIGHT, size[1])
            if not self.cam.isOpened():
                print(f"[CANH BAO] Khong mo duoc camera USB {idx}")
                self.cam = None
            else:
                fcc = int(self.cam.get(cv2.CAP_PROP_FOURCC))
                print(f"[CAMERA {self.name}] thực tế: "
                      f"{int(self.cam.get(cv2.CAP_PROP_FRAME_WIDTH))}x{int(self.cam.get(cv2.CAP_PROP_FRAME_HEIGHT))} "
                      f"@ {self.cam.get(cv2.CAP_PROP_FPS):.0f}fps, định dạng "
                      f"{''.join(chr((fcc >> (8 * i)) & 0xFF) for i in range(4))}")

        threading.Thread(target=self._update_loop, daemon=True).start()

    def _update_loop(self):
        while self.running:
            if self.cam is None:
                with self.lock:
                    self.frame = make_placeholder(f"NO CAMERA ({self.name})")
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
        # Kết nối tới dịch vụ ô đỗ (/slots của parking_hybrid.py)
        self.slots_ok_ts = 0.0       # thời điểm (đồng hồ của pi_gate) nhận /slots thành công gần nhất
        self.slots_err = ""          # lỗi gần nhất khi hỏi /slots
        self.slots_conn = None       # kết quả lần hỏi gần nhất: True / False; None = chưa hỏi lần nào
        self.slots_init = False      # bản /slots gần nhất có "initializing": true (dữ liệu chưa tin được)

        # Thông tin hiển thị trên giao diện
        self.snap_jpg = {"in": None, "out": None}      # ảnh chụp mới nhất (JPEG)
        self.snap_ver = {"in": 0, "out": 0}            # tăng mỗi khi có ảnh mới -> trang web chỉ tải khi đổi
        self.plate_text = {"in": "", "out": ""}
        self.plate_src = {"in": "", "out": ""}        # nguồn đọc biển hiển thị ở mỗi cổng: "server" / "local"
        self.reader = None                             # PlateReader, gán trong main()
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

    def set_snap(self, gate, frame, text, source=""):
        jpg = img_to_jpeg(frame)                      # mã hóa ngoài khóa cho nhẹ
        with self.lock:
            if jpg:
                self.snap_jpg[gate] = jpg
                self.snap_ver[gate] += 1
            self.plate_text[gate] = text
            self.plate_src[gate] = source

    def update_slots(self, snap):
        with self.lock:
            occ = {n: v["occupied"] for n, v in snap["slots"].items()}
            if self.prev_occ is not None:
                for n, now in occ.items():
                    was = self.prev_occ.get(n, False)
                    if now and not was and self.pending:
                        self.slot_plate[n] = self.pending.pop(0)
                        if TIMING:
                            p = self.slot_plate[n]
                            t_in = self.inside.get(p)
                            TIMING.write(cong="slot", bien_so=p, ket_qua="gan_o", o=n,
                                         ms_tong=round((time.time() - t_in) * 1000) if t_in else None)
                    elif was and not now:
                        self.slot_plate.pop(n, None)
            self.prev_occ = occ
            self.slots = snap

    def slots_received(self, snap):
        """Nhận /slots thành công. Bản "initializing": true chỉ ghi nhận kết nối, KHÔNG dùng để gán biển cho ô
        (lúc khởi tạo parking_hybrid báo cả 6 ô trống -> sẽ xóa nhầm biển số đã gán)."""
        with self.lock:
            self.slots_ok_ts = time.time()
            self.slots_init = bool(snap.get("initializing"))
            if not self.slots_init:
                self.update_slots(snap)

    def slots_fresh(self):
        """Dữ liệu ô đỗ còn dùng được: lần hỏi gần nhất thành công và chưa quá SLOTS_STALE giây."""
        with self.lock:
            return (self.slots_conn is True and self.slots_ok_ts > 0
                    and time.time() - self.slots_ok_ts < cfg.SLOTS_STALE)

    def free_slots(self):
        with self.lock:
            if self.slots is not None and self.slots_fresh() and not self.slots_init:
                return self.slots["free"] - len(self.pending)
            return cfg.TOTAL_SLOTS - len(self.inside)    # dự phòng: mất kết nối, dữ liệu cũ hoặc đang khởi tạo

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
                # Trường mới (thông tin nhận diện biển số)
                "alpr_mode": self.reader.mode if self.reader else "",
                "alpr_source": self.reader.last_source if self.reader else "",
                "server_online": self.reader.server_online if self.reader else None,
                "alpr_loading": self.reader.loading if self.reader else False,
                "plate_in_source": self.plate_src["in"],
                "plate_out_source": self.plate_src["out"],
                # Trường mới (kết nối dịch vụ ô đỗ)
                "slots_online": self.slots_fresh(),
                "slots_age": round(time.time() - self.slots_ok_ts, 1) if self.slots_ok_ts else None,
                "slots_updated": time.strftime("%H:%M:%S", time.localtime(self.slots_ok_ts)) if self.slots_ok_ts else "",
            }


# ---------- Xử lý nhận diện & Điều khiển Cổng ----------
_http = requests.Session()


def crop_roi(frame, gate):
    """Cắt vùng quanh biển theo PLATE_ROI (tỉ lệ 0-1) của từng cổng; None = giữ cả khung."""
    roi = cfg.PLATE_ROI.get(gate)
    if not roi:
        return frame
    h0, w0 = frame.shape[:2]
    x1, y1, x2, y2 = roi
    return frame[int(y1 * h0):int(y2 * h0), int(x1 * w0):int(x2 * w0)]


def recognize_server(frame, gate):
    """Gửi ảnh (đã cắt ROI) lên server_alpr.py. Lỗi kết nối / HTTP -> thêm cờ server_error=True.
    bbox trả về được quy đổi lại theo kích thước frame (trước khi thu nhỏ để gửi)."""
    t0 = time.time()
    h, w = frame.shape[:2]
    max_w = cfg.SEND_MAX_WIDTH                             # chỉ thu nhỏ nếu ảnh quá to, không phóng to
    send = frame
    if w > max_w:
        send = cv2.resize(frame, (max_w, int(h * max_w / w)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", send, [cv2.IMWRITE_JPEG_QUALITY, 92])
    data = buf.tobytes()
    try:                                                   # ảnh ĐÚNG như server nhận -> đem thử trên server để so sánh
        with open(os.path.join(tempfile.gettempdir(), f"last_sent_{gate}.jpg"), "wb") as fh:
            fh.write(data)
    except OSError:
        pass
    t1 = time.time()
    try:
        r = _http.post(cfg.SERVER_URL, files={"image": ("frame.jpg", data, "image/jpeg")},
                       timeout=cfg.SERVER_TIMEOUT)
        try:
            res = r.json()
        except ValueError:
            res = {"success": False, "error": f"Server lỗi HTTP {r.status_code}", "server_error": True}
    except requests.RequestException as e:
        res = {"success": False, "error": f"Lỗi kết nối server: {e}", "server_error": True}
    t2 = time.time()
    if res.get("bbox") and send is not frame:              # quy đổi bbox về kích thước frame gốc
        k = w / float(send.shape[1])
        res["bbox"] = [int(v * k) for v in res["bbox"]]
    print(f"[ALPR {gate}] khung {w}x{h} -> gửi {send.shape[1]}x{send.shape[0]} ({len(data)//1024} KB) | "
          f"mã hóa {t1 - t0:.2f}s, server {t2 - t1:.2f}s | kết quả: {res.get('plate')} "
          f"(conf {res.get('ocr_confidence')}, ok={res.get('success')}, err={res.get('error')})")
    return res


def health_url(url):
    """http://host:5000/recognize -> http://host:5000/health"""
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, "/health", "", ""))


class PlateReader:
    """Chọn nơi nhận diện biển số theo chế độ server / local / auto và ghi log đánh giá."""

    def __init__(self, mode, model_path, det_conf, logger, preload="on_offline"):
        self.mode = mode
        self.model_path = model_path
        self.det_conf = det_conf
        self.logger = logger
        self.preload = preload           # chỉ dùng ở chế độ auto: "on_offline" / "startup" / "lazy"
        self.local = None
        self.load_lock = threading.Lock()
        self.loading = False             # đang nạp LocalALPR (hiện "Đang nạp mô hình dự phòng" trên dashboard)
        self.load_failed = False
        self.last_source = ""            # nguồn của lần đọc gần nhất: "server" / "local"
        self.server_online = None        # laptop có trả lời không (cập nhật mỗi lần gửi + luồng kiểm tra); None = chưa kiểm tra
        self.local_until = 0.0           # auto: dùng LocalALPR tới thời điểm này rồi mới thử lại server
        self.health_ts = 0.0             # lần luồng /health kiểm tra gần nhất (chỉ luồng /health cập nhật)
        if mode == "local":
            self._load_local()
        elif mode == "auto" and preload == "startup":
            self._start_preload("khoi dong")

    def _load_local(self):
        """Nạp LocalALPR (một lần, giữ lại). Đang có luồng khác nạp thì chờ luồng đó xong."""
        with self.load_lock:
            if self.local is None and not self.load_failed:
                self.loading = True
                t0 = time.time()
                try:
                    self.local = LocalALPR(model_path=self.model_path, det_conf=self.det_conf)
                    print(f"[ALPR] Da nap LocalALPR du phong sau {time.time() - t0:.1f}s")
                except Exception as e:   # thiếu torch/easyocr hoặc file mô hình -> không thử nạp lại mãi
                    self.load_failed = True
                    print(f"[ALPR] Khong nap duoc LocalALPR: {type(e).__name__}: {e}")
                finally:
                    self.loading = False
            return self.local

    def _start_preload(self, reason):
        """Nạp LocalALPR trong luồng nền để không chặn vòng lặp cổng."""
        if self.local is None and not self.loading and not self.load_failed:
            print(f"[ALPR] Bat dau nap nen LocalALPR du phong ({reason})")
            self.loading = True          # đặt ngay để dashboard hiện trạng thái đang nạp
            threading.Thread(target=self._load_local, daemon=True).start()

    def _local(self, frame, gate, notes):
        """Đọc bằng LocalALPR. Trả về (kết quả, thời gian nhận diện ms) - không tính thời gian chờ nạp mô hình."""
        tw = time.time()
        was_ready = self.local is not None
        local = self._load_local()
        if not was_ready:
            notes.append(f"Chờ nạp mô hình dự phòng {time.time() - tw:.1f}s")
        if local is None:
            return {"success": False, "error": "Không nạp được LocalALPR"}, 0
        t0 = time.time()
        res = local.recognize(frame)
        rec_ms = int((time.time() - t0) * 1000)
        print(f"[ALPR {gate}] LOCAL {rec_ms / 1000:.2f}s | kết quả: {res.get('plate')} "
              f"(conf {res.get('ocr_confidence')}, ok={res.get('success')}, err={res.get('error')})")
        return res, rec_ms

    def set_server_online(self, online):
        if online != self.server_online:
            print(f"[ALPR] Server laptop {'DA KET NOI' if online else 'MAT KET NOI'}: {cfg.SERVER_URL}")
        self.server_online = online
        if online and self.mode == "auto" and self.local_until:
            self.local_until = 0.0       # laptop trả lời lại -> quay về server ngay
        if not online and self.mode == "auto" and self.preload == "on_offline":
            self._start_preload("laptop mat ket noi")

    def health_running(self):
        """Luồng /health còn chạy: lần kiểm tra gần nhất cách đây chưa quá 3 chu kỳ."""
        return self.health_ts > 0 and time.time() - self.health_ts < 3 * cfg.SERVER_HEALTH_EVERY

    def recognize(self, frame, gate):
        t0 = time.time()
        frame = crop_roi(frame, gate)
        notes = []                       # ghi chú cho cột "Ghi chú" của eval_alpr_log.csv
        use_local = self.mode == "local"
        if self.mode == "auto":
            if self.health_running() and self.server_online is False:
                # /health đang báo laptop offline -> đi thẳng LocalALPR, không mất SERVER_TIMEOUT
                use_local = True
                notes.append("Laptop offline (/health) -> LocalALPR")
            elif time.time() < self.local_until:
                # Quy tắc cũ ALPR_RETRY_SERVER: luồng /health không chạy được, hoặc /health online
                # (khi online, local_until được xóa ngay ở set_server_online -> hành vi không đổi)
                use_local = True
        if use_local:
            res, rec_ms = self._local(frame, gate, notes)
            source = "local"
        else:
            ts = time.time()
            res, source = recognize_server(frame, gate), "server"
            rec_ms = int((time.time() - ts) * 1000)
            self.set_server_online(not res.get("server_error"))
            if res.get("server_error"):
                notes.append(f"Lỗi server sau {rec_ms} ms ({res.get('error', '').split(':')[0]})")
                if self.mode == "auto":
                    self.local_until = time.time() + cfg.ALPR_RETRY_SERVER
                    print(f"[ALPR] auto: laptop khong tra loi -> dung LocalALPR {cfg.ALPR_RETRY_SERVER}s")
                    notes.append("chuyển sang LocalALPR")
                    res, rec_ms = self._local(frame, gate, notes)
                    source = "local"
        res["source"] = source
        self.last_source = source
        self.logger.log(frame, res, source, int((time.time() - t0) * 1000), rec_ms, "; ".join(notes))
        return res


def server_health(reader, stop):
    """Kiểm tra laptop định kỳ để đèn trạng thái trên dashboard đúng cả khi chưa có xe."""
    while not stop.is_set():
        try:
            ok = requests.get(health_url(cfg.SERVER_URL), timeout=cfg.SERVER_TIMEOUT).ok
        except requests.RequestException:
            ok = False
        reader.health_ts = time.time()
        reader.set_server_online(ok)
        stop.wait(cfg.SERVER_HEALTH_EVERY)


class GateController:
    def __init__(self, hw, state, db, reader):
        self.hw, self.state, self.db, self.reader = hw, state, db, reader
        self.last_pass = {"in": ("", 0.0), "out": ("", 0.0)}   # (biển, lúc barrier đóng xong) của xe vừa qua mỗi cổng
        self.prev_status = None                                  # dòng trạng thái trước lần nhận diện đang xử lý
        self.trip = {}                                           # mốc thời gian (perf_counter) của lượt đang xử lý

    def record(self, gate, ket_qua, plate="", ly_do="", res=None, phi=None):
        """Ghi 1 dòng timing.csv cho lượt đang xử lý (gọi khi vào/ra xong, từ chối hoặc bỏ qua)."""
        if not TIMING:
            return
        tr, now = self.trip, time.perf_counter()

        def ms(a, b):
            return round((tr[b] - tr[a]) * 1000) if a in tr and b in tr else None
        tr.setdefault("end", now)
        TIMING.write(cong=gate, bien_so=plate, ket_qua=ket_qua, ly_do=ly_do,
                     nguon_alpr=(res or {}).get("source", ""), so_lan_doc=tr.get("attempts"),
                     ms_on_dinh=ms("ir", "stable"), ms_nhan_dien=ms("stable", "read"),
                     ms_den_mo_cong=ms("ir", "open"), ms_tong=ms("ir", "end"), phi=phi,
                     server_online=self.reader.server_online, slots_online=self.state.slots_fresh(),
                     cho_trong=self.state.free_slots())

    def is_repeat(self, gate, plate, res):
        """Cảm biến kích hoạt lại bởi chính xe vừa qua cổng này trong REPEAT_IGNORE_SECONDS -> bỏ qua.
        Trả về biển dùng để so (hoặc None nếu không phải lặp lại)."""
        last, t = self.last_pass[gate]
        if not last or time.time() - t > cfg.REPEAT_IGNORE_SECONDS:
            return None
        cand = plate or (res.get("plate") if res.get("success") else None)
        if cand and resolve(cand, [last]):
            return cand
        return None

    def ignore_repeat(self, gate, cand):
        """Không từ chối, không đổi dashboard; chỉ ghi log rồi chờ xe rời cảm biến."""
        print(f"[GATE] Bo qua kich hoat lap lai {cand} ({'vao' if gate == 'in' else 'ra'})")
        self.record(gate, "bo_qua", cand, "repeat", self.trip.get("res"))
        prev = self.prev_status
        if prev:
            with self.state.lock:
                self.state.info["status_msg"], self.state.info["status_ok"] = prev
        self.hw.wait_clear(gate, cfg.DENY_CLEAR_TIMEOUT)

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
        self.trip["attempts"] = 0
        try:
            out = self._read_plate(gate, matcher, attempts)
            self.trip["res"] = out[2]
            return out
        finally:
            self.trip["read"] = time.perf_counter()

    def _read_plate(self, gate, matcher, attempts=None):
        status, res, last_frame = "unreadable", {}, None
        for _ in range(attempts or cfg.MAX_ATTEMPTS):
            self.trip["attempts"] = self.trip.get("attempts", 0) + 1
            frame = self.hw.capture(gate)
            if frame is None:                          # camera hỏng: không gửi ảnh lên server
                status = "nocamera"
                time.sleep(cfg.RETRY_DELAY)
                continue
            last_frame = frame
            res = self.reader.recognize(frame, gate)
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
        self.trip["open"] = time.perf_counter()
        self.hw.wait_clear(gate, cfg.BARRIER_OPEN_SECONDS)
        time.sleep(cfg.CLOSE_DELAY)
        self.hw.move_barrier(gate, False)
        self.trip["end"] = time.perf_counter()
        with self.state.lock:
            self.state.gate[gate] = "Đóng"

    def deny(self, gate, msg, reason="", plate=""):
        """Từ chối: báo lên giao diện, chờ xe rời cảm biến rồi nghỉ một chút để khỏi gọi server liên tục.
        reason: mã lý do (khóa của MESSAGES) để ghi timing.csv."""
        self.record(gate, "tu_choi", plate, reason, self.trip.get("res"))
        with self.state.lock:
            self.state.info["status_msg"] = msg
            self.state.info["status_ok"] = False
        print(f"[TU CHOI {'VAO' if gate == 'in' else 'RA'}] {msg}")
        self.hw.wait_clear(gate, cfg.DENY_CLEAR_TIMEOUT)
        time.sleep(cfg.COOLDOWN)

    def handle_entry(self):
        plate, status, res, frame = self.read_plate("in", self.match_entry)
        cand = self.is_repeat("in", plate, res)
        if cand:
            return self.ignore_repeat("in", cand)
        shown = plate or res.get("plate") or "---"
        self.state.set_snap("in", frame, shown, res.get("source", ""))

        if status != "ok":
            return self.deny("in", f"Cổng vào từ chối ({shown}): {MESSAGES.get(status, status)}", status,
                             res.get("plate", ""))

        if plate in self.state.inside:
            return self.deny("in", f"Từ chối ({plate}): {MESSAGES['inside']}", "inside", plate)
        if self.state.free_slots() <= 0:
            return self.deny("in", f"Từ chối ({plate}): {MESSAGES['full']}", "full", plate)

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
        self.last_pass["in"] = (final_plate, time.time())
        self.record("in", "vao", final_plate, "", res)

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
        return fee

    def handle_exit(self):
        plate, status, res, frame = self.read_plate("out", self.match_exit)
        cand = self.is_repeat("out", plate, res)
        if cand:
            return self.ignore_repeat("out", cand)
        shown = plate or res.get("plate") or "---"
        self.state.set_snap("out", frame, shown, res.get("source", ""))

        if status != "ok":
            return self.deny("out", f"Cổng ra từ chối ({shown}): {MESSAGES.get(status, status)}", status,
                             res.get("plate", ""))

        now = time.time()
        fee = self.checkout(plate, now)
        self.pass_barrier("out")
        self.last_pass["out"] = (plate, time.time())
        self.record("out", "ra", plate, "", res, fee)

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
            if not self.hw.ir(gate):
                continue
            t_ir = time.perf_counter()
            if self.stable(gate):
                self.trip = {"ir": t_ir, "stable": time.perf_counter()}
                with self.state.lock:
                    # giữ dòng trạng thái cũ để khôi phục nếu đây là kích hoạt lặp lại (ignore_repeat)
                    self.prev_status = (self.state.info["status_msg"], self.state.info["status_ok"])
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
    gap: 10px;
  }
  /* Nhãn nguồn đọc biển số (server = laptop, local = Pi) */
  .src-badge {
    font-size: 11px; font-weight: 700; letter-spacing: 0; padding: 2px 6px; border-radius: 4px;
    color: #fff; display: none;
  }
  .src-badge.server { background: #1864ab; display: inline-block; }
  .src-badge.local { background: #e67700; display: inline-block; }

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
  .status-col { flex: 1; display: flex; flex-direction: column; gap: 6px; }
  /* Chế độ ALPR + đèn trạng thái laptop */
  .alpr-line { font-size: 13px; font-weight: 700; color: #343a40; display: flex; align-items: center; gap: 6px; }
  .dot { width: 12px; height: 12px; border-radius: 50%; background: #adb5bd; display: inline-block; }
  .dot.on { background: #2b8a3e; }
  .dot.off { background: #c92a2a; }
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
  /* Mất kết nối dịch vụ ô đỗ: dòng cảnh báo đỏ + làm mờ 6 ô */
  .slots-warn {
    margin: 0 10px 6px; padding: 6px 12px; background: #fff5f5; border: 2px solid #c92a2a;
    color: #c92a2a; font-weight: 700; font-size: 14px; display: none;
  }
  .slots-grid.stale { opacity: 0.4; }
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
      <div class="plate-box"><span id="plate_in"></span><span class="src-badge" id="src_in"></span></div>
    </div>

    <!-- CỘT 2: CAMERA RA -->
    <div class="cam-panel">
      <div class="cam-title">CAMERA RA</div>
      <div class="live-box"><img src="/video_feed/out" alt="Camera Ra"></div>
      <div class="snap-box" id="snap_out_box"><span class="snap-empty">Ảnh chụp xe ra</span></div>
      <div class="plate-box"><span id="plate_out"></span><span class="src-badge" id="src_out"></span></div>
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
        <div class="status-col">
          <div class="status-text" id="status_msg">Hệ thống sẵn sàng</div>
          <div class="alpr-line">ALPR: <span id="alpr_mode">-</span>
            | Laptop: <span class="dot" id="server_dot"></span><span id="server_txt">-</span>
            <span id="alpr_loading" style="color:#e67700"></span></div>
        </div>
        <button class="btn-exit" onclick="exitApp()">THOÁT</button>
      </div>
    </div>
  </div>

  <!-- Sơ đồ 6 vị trí đỗ -->
  <div class="slots-warn" id="slots_warn"></div>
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

    // Nhãn nguồn đọc biển (server / local) cạnh biển số của từng cổng
    for (const g of ['in', 'out']) {
      const src = d['plate_' + g + '_source'] || '';
      const b = document.getElementById('src_' + g);
      b.textContent = src === 'server' ? 'LAPTOP' : (src === 'local' ? 'PI' : '');
      b.className = 'src-badge ' + src;
    }

    // Chế độ ALPR và đèn trạng thái laptop
    document.getElementById('alpr_mode').textContent = d.alpr_mode || '-';
    document.getElementById('server_dot').className = 'dot ' + (d.server_online ? 'on' : 'off');
    document.getElementById('server_txt').textContent = d.server_online ? 'online' : 'offline';
    document.getElementById('alpr_loading').textContent = d.alpr_loading ? '| Đang nạp mô hình dự phòng...' : '';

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
    // Cảnh báo mất kết nối dịch vụ ô đỗ (parking_hybrid.py /slots)
    const warn = document.getElementById('slots_warn');
    if (d.slots_online === false) {
      warn.textContent = 'Mất kết nối dịch vụ ô đỗ - ' +
        (d.slots_updated ? 'trạng thái lúc ' + d.slots_updated : 'chưa nhận được dữ liệu');
      warn.style.display = 'block';
    } else {
      warn.style.display = 'none';
    }
    const sg = document.getElementById('slots_grid');
    sg.className = 'slots-grid' + (d.slots_online === false ? ' stale' : '');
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
    """Hỏi /slots định kỳ; tự kết nối lại; chỉ in log khi trạng thái kết nối ĐỔI."""
    while not stop.is_set():
        try:
            r = requests.get(cfg.SLOTS_URL, timeout=cfg.SLOTS_TIMEOUT)
            r.raise_for_status()
            snap = r.json()
            if not isinstance(snap, dict) or "slots" not in snap:
                raise ValueError("JSON khong co truong slots")
            state.slots_received(snap)
            ok, err = True, ""
        except Exception as e:
            ok, err = False, f"{type(e).__name__}: {e}"
        with state.lock:
            was = state.slots_conn
            state.slots_conn = ok
            if not ok:
                state.slots_err = err
        if not ok and was is not False:
            print(f"[SLOTS] Mat ket noi {cfg.SLOTS_URL}: {err[:120]}")
        elif ok and was is False:
            print("[SLOTS] Da ket noi lai")
        stop.wait(cfg.SLOTS_POLL)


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
    ap.add_argument("--model", default="best.pt", help="file YOLO biển số cho LocalALPR (mặc định best.pt)")
    ap.add_argument("--alpr", choices=ALPR_MODES, default=cfg.ALPR_MODE,
                    help="nơi nhận diện biển số: server (laptop), local (Pi), auto (server, lỗi thì Pi)")
    args = ap.parse_args()
    if args.server:
        cfg.SERVER_URL = args.server

    reader = PlateReader(args.alpr, args.model, getattr(cfg, "ALPR_DET_CONF", 0.4), AlprLogger(),
                         preload=cfg.ALPR_PRELOAD)
    print(f"[INFO] Che do ALPR: {args.alpr} (nap du phong: {cfg.ALPR_PRELOAD}) | Server: {cfg.SERVER_URL} "
          f"| Model local: {args.model}")

    global TIMING
    TIMING = TimingLogger(getattr(cfg, "TIMING_CSV", "timing.csv"))
    state, db = State(), DB(cfg.DB_FILE)
    state.reader = reader
    for plate, t_in in db.open_sessions():
        state.inside[plate] = t_in

    hw = SimHardware() if args.sim else PiHardware()
    stop = threading.Event()
    threading.Thread(target=poll_slots, args=(state, stop), daemon=True).start()
    threading.Thread(target=server_health, args=(reader, stop), daemon=True).start()
    threading.Thread(
        target=lambda: make_app(state, hw).run(host="0.0.0.0", port=cfg.DASHBOARD_PORT, debug=False,
                                               use_reloader=False, threaded=True),
        daemon=True,
    ).start()
    if args.sim:
        threading.Thread(target=sim_console, args=(hw,), daemon=True).start()

    print(f"[INFO] Giao dien moi san sang tai: http://localhost:{cfg.DASHBOARD_PORT} | Server ALPR: {cfg.SERVER_URL}")
    try:
        GateController(hw, state, db, reader).run()
    except KeyboardInterrupt:
        stop.set()


if __name__ == "__main__":
    main()