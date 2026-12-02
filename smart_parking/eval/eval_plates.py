"""
eval_plates.py - Đánh giá nhận diện biển số trên bộ ảnh plates_test/ (truth.csv do gom_anh.py tạo)
  --engine server : gửi ảnh tới server_alpr.py (giống pi_gate: thu nhỏ theo SEND_MAX_WIDTH, JPEG q92), thời gian = khứ hồi
  --engine pi     : LocalALPR của pi_gate.py chạy ngay trên máy này (chạy trên Raspberry Pi)
  --engine api    : dịch vụ nhận diện bên ngoài (--api-url, --api-token; định dạng trả lời kiểu Plate Recognizer).
                    CHỈ chạy khi người dùng đã đồng ý gửi ảnh ra ngoài.
  Chỉ tiêu trên ảnh danh_gia = 1: % phát hiện vùng biển, Accuracy toàn biển, độ chính xác ký tự (1 - khoảng cách sửa / độ dài),
  Precision / Recall theo cờ reliable (dương = reliable; đúng = đọc đúng cả biển), confidence TB, thời gian TB / P95,
  RAM (RSS lớn nhất của tiến trình nhận diện: chính script với pi/api, tiến trình server với server – nếu tìm được).
  Xuất results/plates_<engine>_<máy>_<ngày giờ>/: chi_tiet.csv, tong_hop.csv, doc_sai.csv (+ plates.xlsx nếu có openpyxl).
Chạy: python eval_plates.py --engine server [--url http://127.0.0.1:5000/recognize] [--data plates_test]
      python eval_plates.py --engine pi --model best.pt     (trên Pi, trong thư mục smart_parking)
"""
import argparse
import csv
import math
import os
import platform
import socket
import sys
import threading
import time
from datetime import datetime

import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
for p in (os.path.join(ROOT, "smart_parking", "pi"), os.path.join(HERE, "..")):   # repo: smart_parking/pi; Pi: ~/smart_parking
    if os.path.exists(os.path.join(p, "pi_gate.py")):
        sys.path.insert(0, p)
        break
import pi_config as cfg  # noqa: E402

JPEG_QUALITY = 92                     # giống pi_gate khi gửi ảnh lên server
RAM_SAMPLE_S = 0.05                   # giây, chu kỳ lấy mẫu RAM


def edit_distance(a, b):
    d = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, d[0] = d[0], i
        for j, cb in enumerate(b, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (ca != cb))
    return d[len(b)]


class RamPeak:
    """Lấy mẫu RSS lớn nhất của một tiến trình trong lúc chạy (psutil)."""
    def __init__(self, pid):
        self.peak = math.nan
        try:
            import psutil
            self.proc = psutil.Process(pid)
        except Exception:
            self.proc = None
        self.stop = threading.Event()

    def __enter__(self):
        if self.proc:
            self.peak = 0
            threading.Thread(target=self._loop, daemon=True).start()
        return self

    def _loop(self):
        while not self.stop.is_set():
            try:
                self.peak = max(self.peak, self.proc.memory_info().rss)
            except Exception:
                return
            time.sleep(RAM_SAMPLE_S)

    def __exit__(self, *exc):
        self.stop.set()


def server_pid(url):
    try:
        import psutil
        from urllib.parse import urlsplit
        port = urlsplit(url).port or 80
        for c in psutil.net_connections(kind="tcp"):
            if c.laddr and c.laddr.port == port and c.status == "LISTEN" and c.pid:
                return c.pid
    except Exception:
        pass
    return None


def make_engine(a):
    if a.engine == "server":
        import requests
        sess = requests.Session()

        def run(img):
            h, w = img.shape[:2]
            if w > cfg.SEND_MAX_WIDTH:
                img = cv2.resize(img, (cfg.SEND_MAX_WIDTH, int(h * cfg.SEND_MAX_WIDTH / w)), interpolation=cv2.INTER_AREA)
            ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
            r = sess.post(a.url, files={"image": ("frame.jpg", buf.tobytes(), "image/jpeg")}, timeout=a.timeout)
            return r.json()
        return run, server_pid(a.url) or os.getpid()
    if a.engine == "pi":
        import pi_gate
        alpr = pi_gate.LocalALPR(a.model, getattr(cfg, "ALPR_DET_CONF", 0.4))
        return alpr.recognize, os.getpid()
    if a.engine == "api":
        import requests
        if not a.api_url or not a.api_token:
            raise SystemExit("Can --api-url va --api-token (bien moi truong PLATE_API_TOKEN) cho --engine api")

        def run(img):
            ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
            r = requests.post(a.api_url, files={"upload": ("frame.jpg", buf.tobytes(), "image/jpeg")},
                              headers={"Authorization": f"Token {a.api_token}"}, timeout=a.timeout).json()
            res = (r.get("results") or [{}])[0]
            plate = (res.get("plate") or "").upper()
            box = res.get("box")
            return {"success": bool(plate), "plate": plate, "ocr_confidence": res.get("score", 0.0),
                    "detect_confidence": res.get("dscore", 0.0), "reliable": res.get("score", 0) >= 0.8,
                    "bbox": [box["xmin"], box["ymin"], box["xmax"], box["ymax"]] if box else None}
        return run, os.getpid()
    raise SystemExit(f"engine khong hop le: {a.engine}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", choices=["server", "pi", "api"], required=True)
    ap.add_argument("--data", default=os.path.join(ROOT, "plates_test"))
    ap.add_argument("--url", default="http://127.0.0.1:5000/recognize")
    ap.add_argument("--model", default="best.pt", help="YOLO bien so cho --engine pi")
    ap.add_argument("--api-url", default=os.getenv("PLATE_API_URL", ""))
    ap.add_argument("--api-token", default=os.getenv("PLATE_API_TOKEN", ""))
    ap.add_argument("--timeout", type=float, default=30.0)
    ap.add_argument("--out", default=os.path.join(ROOT, "results"))
    a = ap.parse_args()

    with open(os.path.join(a.data, "truth.csv"), newline="", encoding="utf-8-sig") as f:
        truth = [r for r in csv.DictReader(f) if str(r.get("danh_gia", "1")) == "1"]
    run, pid = make_engine(a)
    first = cv2.imread(os.path.join(a.data, truth[0]["file"]))
    run(first)                                            # chạy nóng 1 lần, không tính giờ

    detail = []
    with RamPeak(pid) as ram:
        for r in truth:
            img = cv2.imread(os.path.join(a.data, r["file"]))
            t0 = time.perf_counter()
            try:
                res = run(img)
                err = ""
            except Exception as e:                           # lỗi kết nối / suy luận: tính là không phát hiện
                res, err = {}, f"{type(e).__name__}: {e}"
            ms = (time.perf_counter() - t0) * 1000
            pred = res.get("plate", "") if res.get("success") else ""
            found = bool(res.get("bbox")) or bool(res.get("success"))
            gt = r["bien_that"]
            dist = edit_distance(pred, gt) if pred else len(gt)
            detail.append({"file": r["file"], "luot": r.get("luot", ""), "bien_that": gt, "doc_duoc": pred,
                           "phat_hien": found, "dung": pred == gt, "khoang_cach": dist,
                           "ky_tu_dung": max(0, len(gt) - dist), "so_ky_tu": len(gt),
                           "reliable": bool(res.get("reliable", False)),
                           "ocr_conf": res.get("ocr_confidence", math.nan) if pred else math.nan,
                           "det_conf": res.get("detect_confidence", math.nan), "ms": round(ms, 1),
                           "ms_server": res.get("time_ms", ""), "loi": err or res.get("error", "")})

    n = len(detail)
    correct = sum(d["dung"] for d in detail)
    rel = [d for d in detail if d["reliable"]]
    ms = np.array([d["ms"] for d in detail])
    conf = np.array([d["ocr_conf"] for d in detail if not (isinstance(d["ocr_conf"], float) and math.isnan(d["ocr_conf"]))],
                    float)
    host = socket.gethostname()
    summary = {
        "engine": a.engine, "may": host, "kien_truc": platform.machine(), "so_anh": n,
        "so_bien_khac_nhau": len({d["bien_that"] for d in detail}),
        "ti_le_phat_hien": sum(d["phat_hien"] for d in detail) / n,
        "accuracy_toan_bien": correct / n,
        "do_chinh_xac_ky_tu": sum(d["ky_tu_dung"] for d in detail) / sum(d["so_ky_tu"] for d in detail),
        "precision_reliable": (sum(d["dung"] for d in rel) / len(rel)) if rel else math.nan,
        "recall_reliable": (sum(d["reliable"] for d in detail if d["dung"]) / correct) if correct else math.nan,
        "conf_tb": float(conf.mean()) if conf.size else math.nan,
        "ms_tb": float(ms.mean()), "ms_p95": float(np.percentile(ms, 95)), "ms_max": float(ms.max()),
        "ram_mb": (ram.peak / 2**20) if not (isinstance(ram.peak, float) and math.isnan(ram.peak)) else math.nan,
        "ram_tien_trinh": "server" if a.engine == "server" and pid != os.getpid() else "script",
    }
    out = os.path.join(a.out, f"plates_{a.engine}_{host}_{datetime.now().strftime('%Y%m%d_%H%M%S')}")
    os.makedirs(out, exist_ok=True)
    wrong = [d for d in detail if not d["dung"]]
    for name, data in [("chi_tiet.csv", detail), ("tong_hop.csv", [summary]), ("doc_sai.csv", wrong or [{"file": ""}])]:
        with open(os.path.join(out, name), "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=list(data[0].keys()))
            w.writeheader()
            w.writerows(data)
    try:
        from openpyxl import Workbook
        wb = Workbook()
        wb.remove(wb.active)
        for title, data in [("Tong_hop", [summary]), ("Chi_tiet", detail), ("Doc_sai", wrong or [{"file": ""}])]:
            ws = wb.create_sheet(title)
            ws.append(list(data[0].keys()))
            for r in data:
                ws.append([None if isinstance(v, float) and math.isnan(v) else v for v in r.values()])
        wb.save(os.path.join(out, "plates.xlsx"))
    except ImportError:
        pass
    for k, v in summary.items():
        print(f"[PLATES] {k}: {round(v, 4) if isinstance(v, float) else v}")
    for d in wrong:
        print(f"[PLATES] SAI {d['file']}: that {d['bien_that']} | doc {d['doc_duoc'] or '-'} | {d['loi']}")
    print(f"[PLATES] Da xuat -> {out}")


if __name__ == "__main__":
    main()
