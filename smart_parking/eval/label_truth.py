"""
label_truth.py - Ghi trạng thái thực tế (truth) của 6 ô theo thời gian bằng phím (chạy trên laptop)
  Phím: 1..6 bật/tắt "có xe" cho A1 A2 A3 B1 B2 B3 TỪ khung hiện tại (tới lần đổi kế tiếp của ô đó)
        Space dừng/chạy | a/d lùi/tiến 1 khung | z/c lùi/tiến 2 giây | s lưu | q lưu và thoát
  Trạng thái đầu video: bấm phím ở khung 0. Mở lại file truth cũ để sửa tiếp.
Chạy: python label_truth.py --video videos/S2.mp4 [--truth truth/truth_S2.csv]
"""
import argparse
import os

import cv2

import common as C
import parking_slots as ps

WIN = "label_truth"
JUMP_SECONDS = 2.0
BUSY, FREE = (0, 0, 255), (0, 200, 0)
KEYS = {ord(str(i + 1)): n for i, n in enumerate(C.SLOT_NAMES)}


def default_truth_path(video):
    root = os.path.abspath(os.path.join(C.HERE, "..", ".."))     # gốc repo (smart_parking/eval -> ..)
    return os.path.join(root, "truth", f"truth_{C.video_name(video)}.csv")


def draw(top, events, t, i, n, playing, dirty):
    view = top.copy()
    for k, name in enumerate(C.SLOT_NAMES):
        x1, y1, x2, y2 = ps.slot_rect(name)
        v = C.value_at(events[name], t)
        color = BUSY if v else FREE
        cv2.rectangle(view, (x1, y1), (x2, y2), color, 3 if v else 2)
        cv2.putText(view, f"{k + 1}:{name} {'XE' if v else 'trong'}", (x1 + 4, y1 + 20),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2)
    bar = view.copy()
    cv2.rectangle(bar, (0, 0), (view.shape[1], 46), (0, 0, 0), -1)
    view = cv2.addWeighted(bar, 0.6, view, 0.4, 0)
    status = f"t={t:6.2f}s  khung {i}/{n - 1}  {'CHAY' if playing else 'DUNG'}{'  *chua luu' if dirty else ''}"
    cv2.putText(view, status, (6, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1)
    cv2.putText(view, "1-6 doi o | Space | a/d 1 khung | z/c 2s | s luu | q luu+thoat", (6, 38),
                cv2.FONT_HERSHEY_SIMPLEX, 0.45, (200, 200, 200), 1)
    return view


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True)
    ap.add_argument("--truth", default=None, help="mac dinh truth/truth_<ten video>.csv o goc repo")
    ap.add_argument("--scale", type=float, default=1.5, help="phong to cua so hien thi")
    a = ap.parse_args()

    hm, size = C.load_scene(a.video)
    cap, fps, n = C.open_video(a.video)
    duration = n / fps
    path = a.truth or default_truth_path(a.video)
    if os.path.exists(path):
        events = C.load_truth(path)
        print(f"[TRUTH] Mo lai {path} de sua tiep")
    else:
        events = {s: [(0.0, 0)] for s in C.SLOT_NAMES}
        print(f"[TRUTH] Tao moi {path}")
    print(f"[TRUTH] Video {a.video}: {n} khung, {fps:g} fps, {duration:.1f}s")

    i, playing, dirty = 0, False, False
    cache_i, cache_top = -1, None
    cv2.namedWindow(WIN, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(WIN, int(size[0] * a.scale), int(size[1] * a.scale))
    while True:
        if i != cache_i:
            if i != cache_i + 1:                       # nhảy -> đặt lại vị trí đọc
                cap.set(cv2.CAP_PROP_POS_FRAMES, i)
            ok, frame = cap.read()
            if not ok:
                i = max(0, min(i, n - 1))
                playing = False
                cap.set(cv2.CAP_PROP_POS_FRAMES, i)
                ok, frame = cap.read()
                if not ok:
                    break
            cache_i, cache_top = i, C.warp(frame, hm, size)
        t = i / fps
        cv2.imshow(WIN, draw(cache_top, events, t, i, n, playing, dirty))
        key = cv2.waitKey(int(1000 / fps) if playing else 50) & 0xFF
        if cv2.getWindowProperty(WIN, cv2.WND_PROP_VISIBLE) < 1:   # đóng cửa sổ -> lưu
            key = ord("q")
        if key in KEYS:
            s = KEYS[key]
            C.set_from(events[s], round(t, 3), 1 - C.value_at(events[s], t))
            dirty = True
            print(f"[TRUTH] t={t:.2f}s {s} -> {'co xe' if C.value_at(events[s], t) else 'trong'}")
        elif key == ord(" "):
            playing = not playing
        elif key == ord("a"):
            i, playing = max(0, i - 1), False
        elif key == ord("d"):
            i, playing = min(n - 1, i + 1), False
        elif key == ord("z"):
            i = max(0, i - int(JUMP_SECONDS * fps))
        elif key == ord("c"):
            i = min(n - 1, i + int(JUMP_SECONDS * fps))
        elif key in (ord("s"), ord("q")):
            C.save_truth(path, events, duration)
            dirty = False
            print(f"[TRUTH] Da luu {path}")
            if key == ord("q"):
                break
        if playing:
            if i < n - 1:
                i += 1
            else:
                playing = False
    cap.release()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
