"""
common.py - Hàm dùng chung cho bộ công cụ đánh giá phát hiện ô đỗ (label_truth.py, eval_slots.py, tong_hop.py)
  - Tìm và import parking_slots / parking_hybrid (repo: ../pi ; trên Pi: thư mục cha, cấu trúc phẳng)
  - Nạp calib/slots đi kèm video vào parking_slots (KHÔNG sửa logic phát hiện, chỉ đặt hình học)
  - Đọc / ghi file truth: start,end,A1,A2,A3,B1,B2,B3 (giây; 1 = có xe)
"""
import csv
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
for _d in (os.path.join(HERE, "..", "pi"), os.path.join(HERE, "..")):
    if os.path.exists(os.path.join(_d, "parking_slots.py")):
        sys.path.insert(0, os.path.abspath(_d))
        break

import cv2  # noqa: E402
import numpy as np  # noqa: E402
import parking_slots as ps  # noqa: E402

SLOT_NAMES = ["A1", "A2", "A3", "B1", "B2", "B3"]


def video_prefix(video):
    """videos/S2.mp4 -> videos/S2 (dùng tìm S2_calib.json, S2_slots.json, S2_reference.png)."""
    return os.path.splitext(video)[0]


def video_name(video):
    return os.path.splitext(os.path.basename(video))[0]


def load_scene(video):
    """Nạp hình học đi kèm video vào parking_slots. Trả về (ma trận phối cảnh, (W, H))."""
    pre = video_prefix(video)
    calib_f, slots_f = pre + "_calib.json", pre + "_slots.json"
    if not os.path.exists(calib_f):
        raise SystemExit(f"Khong thay {calib_f} (record_video.py chep kem canh video)")
    with open(calib_f) as f:
        corners = np.float32(json.load(f)["corners"])
    if os.path.exists(slots_f):
        with open(slots_f) as f:
            cfg = json.load(f)
        bw, bh = cfg["board"]
        ps.apply_slots(cfg["slots"])            # đổi tọa độ ô tại chỗ (giữ nguyên đối tượng SLOTS)
    else:
        print(f"[CANH BAO] Khong thay {slots_f} -> dung toa do o mac dinh trong parking_slots.py")
        bw, bh = ps.BOARD_W, ps.BOARD_H
    # Kích thước ảnh nhìn từ trên xuống theo nền của video (giống cách parking_slots tính lúc import)
    ps.BOARD_W, ps.BOARD_H = bw, bh
    ps.W, ps.H = int(round(bw * ps.SCALE)), int(round(bh * ps.SCALE))
    ps.DST = np.float32([[0, 0], [ps.W, 0], [ps.W, ps.H], [0, ps.H]])
    hm = cv2.getPerspectiveTransform(corners, ps.DST)
    return hm, (ps.W, ps.H)


def warp(frame, hm, size):
    return cv2.warpPerspective(frame, hm, size)


def open_video(video):
    cap = cv2.VideoCapture(video)
    if not cap.isOpened():
        raise SystemExit(f"Khong mo duoc video: {video}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 15.0
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    return cap, fps, n


# ---------- File truth ----------
def save_truth(path, events, duration):
    """events: {ô: [(t, giá trị), ...]} (t tăng dần, có (0, v) ở đầu). Ghi thành các đoạn không đổi."""
    times = sorted({0.0} | {round(t, 3) for n in SLOT_NAMES for t, _ in events[n]})
    times = [t for t in times if t < duration] + [round(duration, 3)]
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["start", "end"] + SLOT_NAMES)
        for a, b in zip(times[:-1], times[1:]):
            w.writerow([f"{a:.3f}", f"{b:.3f}"] + [value_at(events[n], a) for n in SLOT_NAMES])


def load_truth(path):
    """Đọc file truth -> events {ô: [(t, giá trị), ...]} chỉ giữ các lần đổi."""
    events = {n: [(0.0, 0)] for n in SLOT_NAMES}
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    for i, r in enumerate(rows):
        t = float(r["start"])
        for n in SLOT_NAMES:
            v = int(r[n])
            if i == 0:
                events[n] = [(0.0, v)]
            elif v != events[n][-1][1]:
                events[n].append((t, v))
    return events


def value_at(ev, t):
    """Giá trị của một ô tại thời điểm t theo danh sách lần đổi.
    Thời điểm trong file truth làm tròn tới 1 ms -> so sánh với dung sai 0,5 ms (khung 3,6667 s ứng với mốc 3,667)."""
    v = ev[0][1]
    for te, ve in ev:
        if te <= t + 5e-4:
            v = ve
        else:
            break
    return v


def set_from(ev, t, value):
    """Gán ô = value từ thời điểm t tới lần đổi kế tiếp đã có của chính ô đó."""
    nxt = [e for e in ev if e[0] > t + 1e-9]
    prev = [e for e in ev if e[0] < t - 1e-9]
    ev[:] = prev + [(t, value)] + nxt
    # gộp các lần đổi thừa (giá trị không đổi so với trước)
    out = []
    for te, ve in ev:
        if not out or out[-1][1] != ve:
            out.append((te, ve))
    if out[0][0] > 0:
        out.insert(0, (0.0, 0))
    ev[:] = out
