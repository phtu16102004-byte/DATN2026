"""
extract_frames.py - Trích ảnh nhìn từ trên xuống từ các video đánh giá (chạy trên laptop)
  Mỗi --step giây lấy 1 khung, biến đổi phối cảnh bằng <video>_calib.json / <video>_slots.json đi kèm (giống parking_hybrid),
  bỏ khung gần giống các khung đã giữ của cùng video (chênh lệch trung bình < ngưỡng). Ngưỡng tự chọn để tổng số ảnh
  gần --target nhất: ảnh khác biệt nhiều (tay, bóng, ánh sáng đổi, xe vào/ra) được giữ trước.
  Lưu frames_test/<video>_<giây>.jpg ở gốc repo; đếm số ảnh có ít nhất 1 xe theo truth/truth_<video>.csv.
Chạy: python extract_frames.py [--videos S1,S2,S3,S4,S5,S6,S7,V1] [--step 3] [--target 100]
"""
import argparse
import os

import cv2
import numpy as np

import common as C

ROOT = os.path.abspath(os.path.join(C.HERE, "..", ".."))   # gốc repo (smart_parking/eval -> ..)
SIG_SIZE = (64, 60)        # kích thước ảnh thu nhỏ để so khung trùng
SIG_BLUR = 5               # làm mờ trước khi so, bớt nhiễu nén
JPEG_QUALITY = 95


def signature(top):
    """Ảnh xám thu nhỏ, làm mờ – dùng để đo độ giống nhau giữa 2 khung."""
    g = cv2.cvtColor(top, cv2.COLOR_BGR2GRAY)
    g = cv2.GaussianBlur(g, (SIG_BLUR, SIG_BLUR), 0)
    return cv2.resize(g, SIG_SIZE, interpolation=cv2.INTER_AREA).astype(np.float32)


def candidates(video, step):
    """Các khung ứng viên của 1 video: [(giây, ảnh top-down, chữ ký)]."""
    hm, size = C.load_scene(video)
    cap, fps, n = C.open_video(video)
    every = max(1, int(round(step * fps)))
    out = []
    for i in range(0, n, every):
        cap.set(cv2.CAP_PROP_POS_FRAMES, i)
        ok, f = cap.read()
        if not ok:
            break
        top = C.warp(f, hm, size)
        out.append((int(round(i / fps)), top, signature(top)))
    cap.release()
    return out


def select(cands, thresh):
    """Giữ khung nếu khác mọi khung đã giữ (cùng video) ít nhất thresh (chênh lệch tuyệt đối trung bình)."""
    kept = []
    for c in cands:
        if all(np.abs(c[2] - k[2]).mean() >= thresh for k in kept):
            kept.append(c)
    return kept


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--videos", default="S1,S2,S3,S4,S5,S6,S7,V1")
    ap.add_argument("--step", type=float, default=3.0, help="giay giua 2 khung ung vien")
    ap.add_argument("--target", type=int, default=100, help="tong so anh mong muon")
    ap.add_argument("--out", default=os.path.join(ROOT, "frames_test"))
    a = ap.parse_args()

    names = [v.strip() for v in a.videos.split(",") if v.strip()]
    all_c = {}
    for v in names:
        path = os.path.join(ROOT, "videos", f"{v}.mp4")
        all_c[v] = candidates(path, a.step)
        print(f"[FRAMES] {v}: {len(all_c[v])} khung ung vien")

    # tìm ngưỡng (chia đôi) sao cho tổng số ảnh gần --target nhất
    lo, hi = 0.0, 64.0
    for _ in range(25):
        mid = (lo + hi) / 2
        total = sum(len(select(c, mid)) for c in all_c.values())
        if total > a.target:
            lo = mid
        else:
            hi = mid
    best = min((lo, hi), key=lambda t: abs(sum(len(select(c, t)) for c in all_c.values()) - a.target))
    print(f"[FRAMES] Nguong chenh lech khung trung: {best:.2f}")

    os.makedirs(a.out, exist_ok=True)
    total = with_car = 0
    for v in names:
        kept = select(all_c[v], best)
        tpath = os.path.join(ROOT, "truth", f"truth_{v}.csv")
        ev = C.load_truth(tpath) if os.path.exists(tpath) else None
        cars = 0
        for sec, top, _ in kept:
            cv2.imwrite(os.path.join(a.out, f"{v}_{sec:03d}.jpg"), top, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
            if ev is not None and any(C.value_at(ev[s], sec) for s in C.SLOT_NAMES):
                cars += 1
        total += len(kept)
        with_car += cars
        print(f"[FRAMES] {v}: giu {len(kept)}/{len(all_c[v])} anh, co xe {cars}" + ("" if ev else " (khong co truth)"))
    print(f"[FRAMES] Tong: {total} anh, {with_car} anh co it nhat 1 xe -> {a.out}")


if __name__ == "__main__":
    main()
