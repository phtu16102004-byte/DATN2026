"""
record_video.py - Quay video camera nhìn từ trên xuống để đánh giá phát hiện ô đỗ (chạy trên Pi, không màn hình)
  - Mở camera giống parking_slots.Source (ép MJPG, CAM_SIZE); ghi ảnh GỐC (chưa biến đổi phối cảnh)
  - Ghi đúng --fps theo đồng hồ thật (bỏ bớt khung thừa của camera) để thời gian video = thời gian thật
  - Dừng theo --seconds hoặc Ctrl+C (file vẫn hợp lệ); chép kèm calib.json, slots.json, reference.png
Chạy: python -u record_video.py --source <CAMERA_TOP> --out ~/videos/S2.mp4 --fps 15 --seconds 120
"""
import argparse
import os
import shutil
import signal
import subprocess
import time

import cv2

import parking_slots as ps

REPORT_EVERY = 5.0          # giây, in tiến độ quay
FIRST_FRAME_TIMEOUT = 3.0   # giây, không đọc được khung đầu thì báo lỗi camera
WARMUP_SECONDS = 1.0        # giây, bỏ các khung đầu sau khi mở camera (khung đầu có thể đen / chưa ổn định)
CORRUPT_STD = 3.0           # độ lệch chuẩn mức xám của 40% dưới khung nhỏ hơn mức này -> nghi khung MJPG bị cắt cụt
KEEP_FILES = ("calib.json", "slots.json", "reference.png")


def camera_holders():
    """Các tiến trình parking_hybrid.py / parking_slots.py đang chạy (đang giữ camera)."""
    try:
        out = subprocess.run(["pgrep", "-af", r"parking_(hybrid|slots)\.py"],
                             capture_output=True, text=True).stdout
    except FileNotFoundError:
        return []
    return [l for l in out.splitlines() if l.strip() and str(os.getpid()) != l.split()[0]]


def is_corrupt(frame):
    """Khung MJPG bị cắt cụt: phần dưới thành một mảng xám phẳng."""
    h = frame.shape[0]
    return cv2.cvtColor(frame[int(h * 0.6):], cv2.COLOR_BGR2GRAY).std() < CORRUPT_STD


def open_writer(out, fps, size):
    """Ưu tiên mp4 (mp4v); không mở được thì chuyển sang .avi MJPG."""
    w = cv2.VideoWriter(out, cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
    if w.isOpened():
        return w, out
    alt = os.path.splitext(out)[0] + ".avi"
    w = cv2.VideoWriter(alt, cv2.VideoWriter_fourcc(*"MJPG"), fps, size)
    if not w.isOpened():
        raise SystemExit(f"Khong tao duoc file video: {out} / {alt}")
    print(f"[CANH BAO] Khong ghi duoc mp4 -> ghi {alt} (MJPG)")
    return w, alt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default=ps.default_source(), help="mac dinh CAMERA_TOP trong pi_config.py")
    ap.add_argument("--out", required=True, help="vd ~/videos/S2.mp4")
    ap.add_argument("--fps", type=float, default=15.0)
    ap.add_argument("--seconds", type=float, default=120.0)
    ap.add_argument("--config-dir", default=os.getcwd(),
                    help="thu muc chua calib.json, slots.json, reference.png (mac dinh thu muc dang chay)")
    a = ap.parse_args()

    holders = camera_holders()
    if holders:
        for h in holders:
            print(f"[LOI] Camera dang bi giu boi: {h}")
        raise SystemExit("Dung parking_hybrid.py / parking_slots.py truoc khi quay (vd: kill $(cat monitor.pid))")

    out = os.path.expanduser(a.out)
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    try:
        src = ps.Source(a.source)
    except SystemExit as e:
        raise SystemExit(f"[LOI] Khong mo duoc camera {a.source}: {e}")

    t0 = time.time()
    frame = None
    while frame is None and time.time() - t0 < FIRST_FRAME_TIMEOUT:
        frame = src.read()
    if frame is None:
        raise SystemExit(f"[LOI] Camera {a.source} khong tra ve khung hinh nao trong {FIRST_FRAME_TIMEOUT:.0f}s "
                         "(dang bi chuong trinh khac giu hoac bi treo - thu rut ra cam lai)")
    t_warm = time.time()
    while time.time() - t_warm < WARMUP_SECONDS:        # bỏ khung khởi động của camera
        f = src.read()
        if f is not None:
            frame = f
    h, w = frame.shape[:2]
    writer, out = open_writer(out, a.fps, (w, h))

    # SIGTERM (kill) cũng dừng gọn như Ctrl+C
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))

    interval = 1.0 / a.fps
    n = n_bad = 0
    start = time.time()
    next_t = start
    next_report = start + REPORT_EVERY
    print(f"[REC] Bat dau quay {w}x{h} @ {a.fps:g} fps -> {out} (toi da {a.seconds:g}s, Ctrl+C de dung)")
    try:
        while True:
            now = time.time()
            if now - start >= a.seconds:
                break
            if frame is not None and now >= next_t:
                writer.write(frame)
                n += 1
                if is_corrupt(frame):
                    n_bad += 1
                    if n_bad == 1:
                        print(f"[CANH BAO] Khung {n} bi hong (MJPG cat cut) - kiem tra day / camera")
                next_t += interval
                if now - next_t > interval:     # bị chậm hơn 1 khung -> bắt kịp đồng hồ thật, không ghi dồn
                    next_t = now + interval
            if now >= next_report:
                el = now - start
                print(f"[REC] {int(el // 60):02d}:{int(el % 60):02d} / "
                      f"{int(a.seconds // 60):02d}:{int(a.seconds % 60):02d} | {n} khung | hong {n_bad}")
                next_report += REPORT_EVERY
            frame = src.read()
    except KeyboardInterrupt:
        print("[REC] Da dung theo yeu cau")
    finally:
        writer.release()
        if src.cap is not None:
            src.cap.release()

    dur = n / a.fps
    print(f"[REC] Xong: {n} khung = {dur:.1f}s video ({time.time() - start:.1f}s thuc te) -> {out}")
    print(f"[REC] Khung hong: {n_bad}/{n}" + ("  -> VIDEO KHONG DUNG DUOC, quay lai" if n_bad > 0.05 * max(n, 1)
                                              else ("  (it, xem lai neu can)" if n_bad else "  (sach)")))
    pre = os.path.splitext(out)[0]
    for f in KEEP_FILES:
        p = os.path.join(a.config_dir, f)
        if os.path.exists(p):
            dst = f"{pre}_{f}"
            shutil.copy2(p, dst)
            print(f"[REC] Chep kem {p} -> {dst}")
        else:
            print(f"[CANH BAO] Khong thay {p} de chep kem")


if __name__ == "__main__":
    main()
