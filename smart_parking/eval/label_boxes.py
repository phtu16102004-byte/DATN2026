"""
label_boxes.py - Tự gán nhãn khung xe (định dạng YOLO) cho ảnh nhìn từ trên xuống trong frames_test/ (chạy trên laptop)
  KHÔNG dùng mô hình nào để gợi ý: mọi khung do người gán vẽ tay.
  Chuột: kéo chuột trái = vẽ khung (lớp duy nhất "car", id 0); chuột phải vào khung = xóa khung đó.
  Phím:  z = hoàn tác khung vừa vẽ | n hoặc -> = lưu, sang ảnh sau | p hoặc <- = ảnh trước (lưu nếu đã sửa)
         e = ảnh KHÔNG có xe (file nhãn rỗng), sang ảnh sau | q = lưu và thoát
  Lưu: data_test/test/images/<tên>.jpg (chép ảnh), data_test/test/labels/<tên>.txt (class xc yc w h, chuẩn hóa 0..1),
       data_test/data.yaml. Mở lại được để sửa tiếp: nhãn cũ hiện sẵn, mở ở ảnh đầu tiên chưa gán.
  Cửa sổ tự phóng để cao khoảng SCREEN_FILL chiều cao màn hình, đặt ở góc trên trái; --scale để ghi đè hệ số phóng.
Chạy: python label_boxes.py [--src frames_test] [--scale 1.8]
"""
import argparse
import glob
import os
import shutil

import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))      # gốc repo (smart_parking/eval -> ..)
WIN = "label_boxes"
CLASS_ID, CLASS_NAME = 0, "car"
MIN_BOX = 4                  # px (ảnh gốc): khung nhỏ hơn coi như bấm nhầm, bỏ qua
PANEL_H = 54                 # chiều cao dải chữ phía trên ảnh
BOX_COLOR, DRAW_COLOR = (0, 0, 255), (0, 200, 255)
KEY_LEFT = (2424832, 65361, 81)     # mã phím <- trên Windows / Linux (waitKeyEx)
KEY_RIGHT = (2555904, 65363, 83)    # mã phím ->
SCREEN_FILL = 0.85           # cửa sổ (dải chữ + ảnh) cao khoảng 85% chiều cao màn hình
DEFAULT_SCREEN_H = 1080      # dùng khi không đọc được kích thước màn hình


def screen_height():
    """Chiều cao màn hình (px): ctypes trên Windows, không được thì tkinter, cuối cùng DEFAULT_SCREEN_H."""
    try:
        import ctypes
        try:
            ctypes.windll.user32.SetProcessDPIAware()   # lấy kích thước thật khi Windows đang phóng to giao diện
        except Exception:
            pass
        h = ctypes.windll.user32.GetSystemMetrics(1)
        if h > 0:
            return h
    except Exception:
        pass
    try:
        import tkinter
        root = tkinter.Tk()
        root.withdraw()
        h = root.winfo_screenheight()
        root.destroy()
        return h
    except Exception:
        return DEFAULT_SCREEN_H


def label_path(lbl_dir, img_path):
    return os.path.join(lbl_dir, os.path.splitext(os.path.basename(img_path))[0] + ".txt")


def load_boxes(path, w, h):
    """Đọc nhãn YOLO -> danh sách (x1, y1, x2, y2) theo pixel ảnh gốc; None nếu chưa gán."""
    if not os.path.exists(path):
        return None
    boxes = []
    for line in open(path, encoding="utf-8"):
        p = line.split()
        if len(p) != 5:
            continue
        xc, yc, bw, bh = (float(v) for v in p[1:])
        boxes.append((int(round((xc - bw / 2) * w)), int(round((yc - bh / 2) * h)),
                      int(round((xc + bw / 2) * w)), int(round((yc + bh / 2) * h))))
    return boxes


def save(img_path, boxes, w, h, img_dir, lbl_dir):
    dst = os.path.join(img_dir, os.path.basename(img_path))
    if not os.path.exists(dst):
        shutil.copy2(img_path, dst)
    with open(label_path(lbl_dir, img_path), "w", encoding="utf-8") as f:
        for x1, y1, x2, y2 in boxes:
            f.write(f"{CLASS_ID} {(x1 + x2) / 2 / w:.6f} {(y1 + y2) / 2 / h:.6f} "
                    f"{(x2 - x1) / w:.6f} {(y2 - y1) / h:.6f}\n")


def write_yaml(base):
    # không ghi "path:" -> ultralytics tự dùng thư mục chứa data.yaml (chép repo sang máy khác vẫn chạy)
    # ultralytics bắt buộc có train/val -> trỏ tạm về chính tập test (tập này chỉ dùng với split="test")
    with open(os.path.join(base, "data.yaml"), "w", encoding="utf-8") as f:
        f.write("# Tập kiểm tra độc lập (chỉ dùng split=\"test\"). ultralytics bắt buộc có train/val nên trỏ tạm về chính tập test.\n")
        f.write("train: test/images\nval: test/images\ntest: test/images\n")
        f.write(f"names:\n  {CLASS_ID}: {CLASS_NAME}\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default=os.path.join(ROOT, "frames_test"))
    ap.add_argument("--out", default=os.path.join(HERE, "data_test"))
    ap.add_argument("--scale", type=float, default=0, help="he so phong anh (0 = tu tinh theo man hinh)")
    a = ap.parse_args()

    files = sorted(glob.glob(os.path.join(a.src, "*.jpg")))
    if not files:
        raise SystemExit(f"Khong co anh .jpg trong {a.src}")
    img_dir = os.path.join(a.out, "test", "images")
    lbl_dir = os.path.join(a.out, "test", "labels")
    os.makedirs(img_dir, exist_ok=True)
    os.makedirs(lbl_dir, exist_ok=True)
    write_yaml(a.out)
    print(f"[LABEL] {len(files)} anh tu {a.src} -> {a.out}")

    h0, w0 = cv2.imread(files[0]).shape[:2]
    if a.scale > 0:
        s = a.scale
    else:
        sh = screen_height()
        s = max(0.5, (SCREEN_FILL * sh - PANEL_H) / h0)
        print(f"[LABEL] Man hinh cao {sh}px -> he so phong {s:.2f}")
    st ={"boxes": [], "drag": None, "cur": None, "dirty": False}

    def to_img(x, y):
        return int(round(x / s)), int(round((y - PANEL_H) / s))

    def on_mouse(event, x, y, flags, _):
        ix, iy = to_img(x, y)
        ix, iy = min(max(ix, 0), W - 1), min(max(iy, 0), H - 1)
        if event == cv2.EVENT_LBUTTONDOWN:
            st["drag"], st["cur"] = (ix, iy), (ix, iy)
        elif event == cv2.EVENT_MOUSEMOVE and st["drag"]:
            st["cur"] = (ix, iy)
        elif event == cv2.EVENT_LBUTTONUP and st["drag"]:
            (x0, y0), st["drag"] = st["drag"], None
            x1, x2, y1, y2 = min(x0, ix), max(x0, ix), min(y0, iy), max(y0, iy)
            if x2 - x1 >= MIN_BOX and y2 - y1 >= MIN_BOX:
                st["boxes"].append((x1, y1, x2, y2))
                st["dirty"] = True
        elif event == cv2.EVENT_RBUTTONDOWN:
            inside = [b for b in st["boxes"] if b[0] <= ix <= b[2] and b[1] <= iy <= b[3]]
            if inside:   # xóa khung nhỏ nhất chứa điểm bấm
                st["boxes"].remove(min(inside, key=lambda b: (b[2] - b[0]) * (b[3] - b[1])))
                st["dirty"] = True

    def is_labeled(p):
        return os.path.exists(label_path(lbl_dir, p))

    i = next((k for k, p in enumerate(files) if not is_labeled(p)), 0)
    # WINDOW_NORMAL + giữ tỉ lệ: OpenCV tự quy đổi toạ độ chuột về toạ độ ảnh hiển thị (kể cả khi kéo giãn cửa sổ)
    cv2.namedWindow(WIN, cv2.WINDOW_NORMAL | cv2.WINDOW_KEEPRATIO)
    cv2.resizeWindow(WIN, int(round(w0 * s)), int(round(h0 * s)) + PANEL_H)
    cv2.moveWindow(WIN, 0, 0)
    cv2.setMouseCallback(WIN, on_mouse)
    W = H = 1
    loaded = -1
    img = None
    while True:
        if loaded != i:
            img = cv2.imread(files[i])
            H, W = img.shape[:2]
            old = load_boxes(label_path(lbl_dir, files[i]), W, H)
            st.update(boxes=list(old or []), drag=None, cur=None, dirty=False)
            loaded = i
        name = os.path.basename(files[i])
        done = sum(is_labeled(p) for p in files)
        view = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_LINEAR)
        for x1, y1, x2, y2 in st["boxes"]:
            cv2.rectangle(view, (int(x1 * s), int(y1 * s)), (int(x2 * s), int(y2 * s)), BOX_COLOR, 2)
        if st["drag"]:
            (x0, y0), (x1, y1) = st["drag"], st["cur"]
            cv2.rectangle(view, (int(x0 * s), int(y0 * s)), (int(x1 * s), int(y1 * s)), DRAW_COLOR, 1)
        panel = np.full((PANEL_H, view.shape[1], 3), 40, np.uint8)
        state = "DA GAN" if is_labeled(files[i]) else "CHUA GAN"
        if st["dirty"]:
            state += " (chua luu)"
        cv2.putText(panel, f"[{i + 1}/{len(files)}] {name} | khung: {len(st['boxes'])} | {state}",
                    (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1, cv2.LINE_AA)
        cv2.putText(panel, f"Da gan {done} / chua gan {len(files) - done} | n/-> sau  p/<- truoc  e khong xe  "
                    f"z hoan tac  phai: xoa  q thoat",
                    (8, 44), cv2.FONT_HERSHEY_SIMPLEX, 0.42, (180, 220, 255), 1, cv2.LINE_AA)
        cv2.imshow(WIN, np.vstack([panel, view]))

        k = cv2.waitKeyEx(30)
        if cv2.getWindowProperty(WIN, cv2.WND_PROP_VISIBLE) < 1:   # đóng cửa sổ = lưu nếu đã sửa rồi thoát
            if st["dirty"]:
                save(files[i], st["boxes"], W, H, img_dir, lbl_dir)
            break
        if k == -1:
            continue
        c = k & 0xFF if k < 256 else None
        if c == ord("z"):
            if st["boxes"]:
                st["boxes"].pop()
                st["dirty"] = True
        elif c == ord("n") or k in KEY_RIGHT:
            save(files[i], st["boxes"], W, H, img_dir, lbl_dir)
            print(f"[LABEL] {name}: {len(st['boxes'])} khung")
            st["dirty"] = False
            i = min(i + 1, len(files) - 1)
        elif c == ord("p") or k in KEY_LEFT:
            if st["dirty"]:
                save(files[i], st["boxes"], W, H, img_dir, lbl_dir)
            i = max(i - 1, 0)
        elif c == ord("e"):
            st["boxes"] = []
            save(files[i], [], W, H, img_dir, lbl_dir)
            print(f"[LABEL] {name}: khong co xe")
            st["dirty"] = False
            i = min(i + 1, len(files) - 1)
        elif c == ord("q"):
            if st["dirty"]:
                save(files[i], st["boxes"], W, H, img_dir, lbl_dir)
            break
    cv2.destroyAllWindows()
    done = sum(is_labeled(p) for p in files)
    print(f"[LABEL] Da gan {done}/{len(files)} anh -> {lbl_dir}")


if __name__ == "__main__":
    main()
