"""
parking_hybrid.py - Phát hiện ô đỗ: ROI báo thay đổi -> Custom YOLOv8 (best_car.pt) xác nhận
  - Đã tích hợp đầy đủ Live Stream MJPEG và nút Calibrate / Chọn 6 ô trực tiếp trên Web (cổng 5001)
  - Sử dụng mô hình tự huấn luyện best_car.pt với ngưỡng tin cậy >= 85% (0.85)
"""
import argparse
import json
import os
import threading
import time

import cv2
import numpy as np

import parking_slots as ps
from parking_slots import (SLOTS, SCALE, W, H, DST, OCC_ON, OCC_OFF, ALPHA, CALIB_FILE, REF_FILE,
                           SLOTS_FILE, Source, ensure_calib_and_ref, apply_slots, save_slots,
                           slot_rect, to_gray, diff_ratio, start_server)

# ---------- Cấu hình ----------
ROI_CONFIRM = 3            # số khung liên tiếp ROI báo thay đổi thì mới gọi YOLO
YOLO_CONFIRM = 2           # số lần xác nhận liên tiếp thì đổi trạng thái ô
YOLO_INTERVAL = 0.6        # giây, khoảng cách tối thiểu giữa 2 lần chạy YOLO
BLOCK_SECONDS = 2.5        # YOLO không đồng ý (tay, bóng...) -> tạm không gọi YOLO cho ô đó
AUDIT_EVERY = 30.0         # giây, YOLO kiểm tra lại toàn bộ ô (0 = tắt)
YOLO_CONF = 0.85           # chỉ xác nhận là xe khi độ tin cậy >= 85%
YOLO_IMGSZ = 416           # kích thước ảnh đưa vào YOLO
COVER_T = 0.35             # tỉ lệ diện tích khung xe nằm trong ô
IOU_T = 0.15               # IoU tối thiểu giữa khung xe và ô đỗ
INIT_FRAMES = 3            # số khung đầu chạy YOLO để xác định trạng thái ban đầu (lấy đa số)
AMBIG_SECONDS = 2.0        # ratio nằm trong (OCC_OFF, OCC_ON) liên tục chừng này giây -> ô "mập mờ"
AMBIG_INTERVAL = 3.0       # giây, khoảng cách tối thiểu giữa 2 lần dùng YOLO kiểm tra ô mập mờ
AMBIG_CONFIRM = 2          # YOLO khác trạng thái hiện tại chừng này lần liên tiếp thì đổi trạng thái ô mập mờ
# Các giá trị YOLO_CONF, YOLO_IMGSZ, COVER_T, IOU_T có thể đổi bằng tham số --conf, --imgsz, --cover, --iou

PENDING_COLOR = (0, 200, 255)
BOX_COLOR = (255, 128, 0)


# ---------- YOLO + IoU ----------
def slot_full(name):
    """Hình chữ nhật đầy đủ của ô (pixel, ảnh nhìn từ trên xuống)."""
    x1, y1, x2, y2 = SLOTS[name]
    return (x1 * SCALE, y1 * SCALE, x2 * SCALE, y2 * SCALE)


def overlap(box, rect):
    """Trả về (IoU, cover): cover = phần diện tích khung xe nằm trong ô."""
    ix1, iy1 = max(box[0], rect[0]), max(box[1], rect[1])
    ix2, iy2 = min(box[2], rect[2]), min(box[3], rect[3])
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    a_box = max(1e-9, (box[2] - box[0]) * (box[3] - box[1]))
    a_slot = (rect[2] - rect[0]) * (rect[3] - rect[1])
    return inter / (a_box + a_slot - inter + 1e-9), inter / a_box


def detect_cars(model, top_bgr, keep=None, conf=None, imgsz=None):
    """Chạy YOLO trên ảnh nhìn từ trên xuống, trả về [(x1, y1, x2, y2, conf, cls_name), ...].
    conf / imgsz bỏ trống thì dùng YOLO_CONF / YOLO_IMGSZ."""
    conf = YOLO_CONF if conf is None else conf
    imgsz = YOLO_IMGSZ if imgsz is None else imgsz
    res = model.predict(top_bgr, conf=conf, imgsz=imgsz, verbose=False)[0]
    boxes = []
    for b in res.boxes:
        cls_name = model.names[int(b.cls[0])]
        if keep and cls_name not in keep:
            continue
        x1, y1, x2, y2 = b.xyxy[0].tolist()
        boxes.append((x1, y1, x2, y2, float(b.conf[0]), cls_name))
    return boxes


def slots_from_boxes(boxes, cover_t=None, iou_t=None):
    """Mỗi khung xe chỉ tính cho 1 ô (ô có độ phủ lớn nhất), phải đạt cả COVER_T và IOU_T.
    cover_t / iou_t bỏ trống thì dùng COVER_T / IOU_T."""
    cover_t = COVER_T if cover_t is None else cover_t
    iou_t = IOU_T if iou_t is None else iou_t
    occ = {n: False for n in SLOTS}
    for b in boxes:
        best, best_cover, best_iou = None, 0.0, 0.0
        for n in SLOTS:
            iou, cover = overlap(b, slot_full(n))
            if cover > best_cover:
                best, best_cover, best_iou = n, cover, iou
        if best and best_cover >= cover_t and best_iou >= iou_t:
            occ[best] = True
    return occ


# ---------- Bộ theo dõi kết hợp ----------
class HybridMonitor:
    def __init__(self, ref_bgr, detector=None, keep=None, now=None, ambig=True):
        """now: thời điểm (giây) dùng cho đánh giá bằng cách phát lại video; bỏ trống = đồng hồ thật.
        ambig: bật kiểm tra ô "mập mờ" bằng YOLO (chạy thật mặc định bật; eval_slots tắt để so sánh)."""
        now = time.time() if now is None else now
        self.ref = to_gray(ref_bgr).astype(np.float32)
        self.det = detector
        self.keep = keep
        self.state = {n: False for n in SLOTS}
        self.ratio = {n: 0.0 for n in SLOTS}
        self.roi_count = {n: 0 for n in SLOTS}
        self.suspect = {n: None for n in SLOTS}
        self.ver = {n: 0 for n in SLOTS}
        self.blocked = {n: 0.0 for n in SLOTS}
        self.audit_bad = {n: 0 for n in SLOTS}
        self.last_yolo = -1e9
        self.last_audit = now
        self.last_now = now
        self.boxes = []
        self.yolo_calls = 0
        # Ô có xe ngay từ lúc chụp nền -> ảnh nền vùng ô đó đang chứa xe ("nền chưa sạch")
        self.dirty = {n: False for n in SLOTS}
        self.cur_gray = None
        # Xác định trạng thái ban đầu bằng YOLO trong INIT_FRAMES khung đầu (chỉ khi có mô hình)
        self.init_left = INIT_FRAMES if detector is not None else 0
        self.init_votes = {n: 0 for n in SLOTS}
        self.init_ratio = {n: 0.0 for n in SLOTS}
        # Ô "mập mờ": ratio kẹt giữa OCC_OFF và OCC_ON, hoặc nền chưa sạch -> hỏi YOLO định kỳ
        self.ambig_on = ambig
        self.mid_since = {n: None for n in SLOTS}   # lúc ratio bắt đầu nằm trong (OCC_OFF, OCC_ON)
        self.ambig_bad = {n: 0 for n in SLOTS}      # số lần YOLO liên tiếp khác trạng thái hiện tại
        self.last_ambig = -1e9
        self.ambig_changes = 0                      # số lần đổi trạng thái do nguồn "ambig" (để đánh giá)

    def _init_step(self, top, cur_gray, now):
        """Một khung khởi tạo: chạy YOLO, cộng phiếu cho các ô có xe."""
        self.last_yolo = now
        occ = self._yolo_occupancy(top)
        for n in SLOTS:
            if occ[n]:
                self.init_votes[n] += 1
            r = diff_ratio(self.ref, cur_gray, slot_rect(n))
            self.ratio[n] = r
            self.init_ratio[n] = max(self.init_ratio[n], r)
        self.init_left -= 1
        if self.init_left > 0:
            return
        need = INIT_FRAMES // 2 + 1
        for n in SLOTS:
            self.state[n] = self.init_votes[n] >= need
            # Có xe mà ảnh nền gần giống ảnh hiện tại -> nền đã chụp lúc xe đang đỗ
            self.dirty[n] = self.state[n] and self.init_ratio[n] < OCC_ON
        text = " ".join(f"{n}={'xe' if self.state[n] else 'trong'}" for n in SLOTS)
        dirty = ", ".join(n for n in SLOTS if self.dirty[n]) or "khong"
        print(f"[INIT] Trang thai ban dau: {text} | nen chua sach: {dirty}")

    def _roi_step(self, cur_gray, now):
        for n in SLOTS:
            r = diff_ratio(self.ref, cur_gray, slot_rect(n))
            self.ratio[n] = r
            if OCC_OFF < r < OCC_ON:                      # theo dõi thời gian ratio kẹt giữa 2 ngưỡng
                if self.mid_since[n] is None:
                    self.mid_since[n] = now
            else:
                self.mid_since[n] = None
            want = self.state[n]
            if self.dirty[n]:
                # Nền vùng ô đang chứa xe: ảnh KHÁC nền nghĩa là xe đã rời đi
                if self.state[n] and r >= OCC_ON:
                    want = False
            elif not self.state[n] and r >= OCC_ON:
                want = True
            elif self.state[n] and r <= OCC_OFF:
                want = False
            if want != self.state[n] and now >= self.blocked[n]:
                self.roi_count[n] += 1
            else:
                self.roi_count[n] = 0
            self.suspect[n] = want if (want != self.state[n] and self.roi_count[n] >= ROI_CONFIRM) else None
            if self.suspect[n] is None:
                self.ver[n] = 0
            if not self.state[n] and r < OCC_OFF and self.suspect[n] is None:
                x1, y1, x2, y2 = slot_rect(n)
                self.ref[y1:y2, x1:x2] = ((1 - ALPHA) * self.ref[y1:y2, x1:x2]
                                          + ALPHA * cur_gray[y1:y2, x1:x2].astype(np.float32))

    def _yolo_occupancy(self, top):
        self.yolo_calls += 1
        self.boxes = detect_cars(self.det, top, self.keep)
        return slots_from_boxes(self.boxes)

    def _commit(self, n, value, reason=""):
        old = self.state[n]
        if old != value:
            # Ghi log mỗi khi ô đổi trạng thái; giờ theo last_now (giờ thật, hoặc giờ của video khi phát lại)
            t = time.strftime("%H:%M:%S", time.localtime(self.last_now))
            print(f"[SLOT] {t} {n}: {'xe' if old else 'trong'} -> {'xe' if value else 'trong'} ({reason})")
        self.state[n] = value
        self.suspect[n] = None
        self.roi_count[n] = 0
        self.ver[n] = 0
        if not value and self.dirty[n]:
            # Xe đã rời ô có nền chưa sạch -> lấy ảnh hiện tại làm nền mới cho vùng ô
            if self.cur_gray is not None:
                x1, y1, x2, y2 = slot_rect(n)
                self.ref[y1:y2, x1:x2] = self.cur_gray[y1:y2, x1:x2].astype(np.float32)
            self.dirty[n] = False
            print(f"[INIT] O {n}: xe da roi, cap nhat lai anh nen vung o")
        if value and not self.dirty[n] and self.ratio[n] < OCC_ON:
            # Chốt "có xe" (mọi nguồn) mà ảnh vẫn giống nền -> nền vùng ô đang chứa xe (vd nền bị chụp lại lúc xe
            # còn đỗ khi ánh sáng đổi) -> đánh dấu nền chưa sạch để lúc xe rời đi (ảnh khác nền) được nhận ra
            self.dirty[n] = True
            print(f"[INIT] O {n}: chot xe nhung anh giong nen -> danh dau nen chua sach")

    def update(self, top, now=None):
        """now: thời điểm (giây) khi phát lại video để đánh giá; bỏ trống = đồng hồ thật."""
        now = time.time() if now is None else now
        self.last_now = now
        cur_gray = to_gray(top)
        self.cur_gray = cur_gray
        if self.init_left > 0:
            self._init_step(top, cur_gray, now)
            if self.init_left > 0:
                return self.snapshot()
            self.last_audit = now
        self._roi_step(cur_gray, now)

        pending = [n for n in SLOTS if self.suspect[n] is not None]
        audit_due = AUDIT_EVERY > 0 and self.det is not None and now - self.last_audit >= AUDIT_EVERY
        ambig = self._ambiguous(now)
        for n in SLOTS:
            if n not in ambig:
                self.ambig_bad[n] = 0                 # hết mập mờ -> đếm lại từ đầu (yêu cầu "liên tiếp")
        ambig_due = bool(ambig) and now - self.last_ambig >= AMBIG_INTERVAL
        if (pending or audit_due or ambig_due) and now - self.last_yolo >= YOLO_INTERVAL:
            self.last_yolo = now
            if self.det is not None:
                occ = self._yolo_occupancy(top)
            else:
                occ = {n: (self.suspect[n] if self.suspect[n] is not None else self.state[n])
                       for n in SLOTS}

            for n in pending:
                if occ[n] == self.suspect[n]:
                    self.ver[n] += 1
                    if self.ver[n] >= YOLO_CONFIRM:
                        self._commit(n, self.suspect[n], "roi+yolo" if self.det is not None else "roi")
                else:
                    self.ver[n] = 0
                    self.roi_count[n] = 0
                    self.blocked[n] = now + BLOCK_SECONDS

            done = set(pending)
            if audit_due:
                self.last_audit = now
                for n in SLOTS:
                    if n in pending:
                        continue
                    if occ[n] != self.state[n]:
                        self.audit_bad[n] += 1
                        if self.audit_bad[n] >= 2:
                            self._commit(n, occ[n], "audit")
                            self.audit_bad[n] = 0
                            done.add(n)
                    else:
                        self.audit_bad[n] = 0

            if ambig_due:
                # Ô mập mờ: dùng chung lượt YOLO này (gọi vì pending / audit / chính ô mập mờ)
                self.last_ambig = now
                for n in ambig:
                    if n in done:
                        continue
                    if self.dirty[n] and not occ[n] and self.ratio[n] < OCC_OFF:
                        # Nền chưa sạch: ratio thấp = ảnh vẫn giống nền CÓ XE -> ROI cho thấy xe còn đó.
                        # Không tin YOLO báo trống khi ROI không thấy thay đổi (YOLO có thể sót khi ánh sáng đổi)
                        self.ambig_bad[n] = 0
                        continue
                    if occ[n] != self.state[n]:
                        self.ambig_bad[n] += 1
                        if self.ambig_bad[n] >= AMBIG_CONFIRM:
                            self._commit(n, occ[n], "ambig")
                            self.ambig_changes += 1
                            self.ambig_bad[n] = 0
                    else:
                        self.ambig_bad[n] = 0
        return self.snapshot()

    def _ambiguous(self, now):
        """Ô mập mờ: (a) ratio kẹt trong (OCC_OFF, OCC_ON) >= AMBIG_SECONDS, hoặc (b) nền chưa sạch.
        Chỉ khi bật ambig và có YOLO; bỏ qua ô đang chờ xác nhận (pending)."""
        if not self.ambig_on or self.det is None:
            return []
        out = []
        for n in SLOTS:
            if self.suspect[n] is not None:
                continue
            stuck = self.mid_since[n] is not None and now - self.mid_since[n] >= AMBIG_SECONDS
            if stuck or self.dirty[n]:
                out.append(n)
        return out

    def snapshot(self):
        return {
            "mode": "hybrid" if self.det is not None else "roi-only",
            "slots": {n: {"occupied": self.state[n],
                          "pending": self.suspect[n] is not None,
                          "ratio": round(self.ratio[n], 3)} for n in SLOTS},
            "free": sum(1 for n in SLOTS if not self.state[n]),
            "total": len(SLOTS),
            "yolo_calls": self.yolo_calls,
            "ts": self.last_now,
            "initializing": self.init_left > 0,
            "cfg": {"imgsz": YOLO_IMGSZ, "conf": YOLO_CONF, "cover": COVER_T, "iou": IOU_T},
        }


# ---------- Chương trình ----------
def load_detector(path):
    """Nạp mô hình YOLO."""
    auto_download_models = {"yolov8n.pt", "yolov8s.pt", "yolo11n.pt"}
    if not os.path.exists(path) and path not in auto_download_models:
        print(f"[CANH BAO] Khong thay {path} -> chay che do ROI thuan (chua co YOLO xac nhan).")
        return None
    try:
        from ultralytics import YOLO
        model = YOLO(path)
        model.predict(np.zeros((H, W, 3), np.uint8), imgsz=YOLO_IMGSZ, verbose=False)
        print(f"[INFO] Da nap thanh cong YOLO: {path} (Classes: {model.names})")
        return model
    except Exception as e:
        print(f"[CANH BAO] Loi khi nap YOLO ({e}) -> chay che do ROI thuan.")
        return None


def slot_color(info):
    if info["pending"]:
        return PENDING_COLOR
    return ps.BUSY_COLOR if info["occupied"] else ps.FREE_COLOR


def monitor(args):
    src = Source(args.source)
    corners, hm = ensure_calib_and_ref(src)
    h_inv = np.linalg.inv(hm)
    ref = cv2.imread(REF_FILE)

    keep = set(x.strip() for x in args.keep.split(",") if x.strip()) if args.keep else None
    print(f"[CFG] imgsz={YOLO_IMGSZ} conf={YOLO_CONF} cover={COVER_T} iou={IOU_T} init_frames={INIT_FRAMES}")
    det = load_detector(args.model)
    mon = HybridMonitor(ref, det, keep)

    shared = {
        "data": mon.snapshot(),
        "frame_cam": None,
        "frame_top": None,
        "reset_bg": False,
        "new_corners": None,
        "new_slots": None,
        "picking": False,
    }
    lock = threading.Lock()
    if args.serve:
        start_server(shared, lock, args.port)

    while True:
        frame = src.read()
        if frame is None:
            time.sleep(0.05)
            continue

        # 1. Kiểm tra nếu người dùng bấm "Hiệu chỉnh 4 góc (Calibrate)" trên Web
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
                mon = HybridMonitor(top_new, det, keep)
                print(f"[CALIB] Da cap nhat 4 goc moi: {pts} va chup lai anh nen!")

        top = cv2.warpPerspective(frame, hm, (W, H))

        # 2. Kiểm tra nếu người dùng bấm "Chọn lại 6 ô đỗ" trên Web
        with lock:
            if shared.get("new_slots") is not None:
                apply_slots(shared["new_slots"])
                shared["new_slots"] = None
                save_slots()
                cv2.imwrite(REF_FILE, top)
                mon = HybridMonitor(top, det, keep)
                print(f"[SLOTS] Da luu 6 o moi vao {SLOTS_FILE} va chup lai anh nen!")
            picking = shared.get("picking", False)

        # 3. Kiểm tra nếu người dùng bấm "Chụp lại ảnh nền" trên Web
        with lock:
            if shared.get("reset_bg"):
                cv2.imwrite(REF_FILE, top)
                mon = HybridMonitor(top, det, keep)
                shared["reset_bg"] = False
                print("[INFO] Da chup lai anh nen (tu Web).")

        snap = mon.update(top)

        # 4. Vẽ khung hiển thị để đẩy lên luồng Stream Web (và GUI nếu bật)
        view_cam = frame.copy()
        view_top = top.copy()
        cv2.polylines(view_cam, [corners.astype(np.int32)], True, (0, 255, 255), 1)

        for n in ([] if picking else SLOTS):
            color = slot_color(snap["slots"][n])
            x1, y1, x2, y2 = slot_rect(n)
            cv2.rectangle(view_top, (x1, y1), (x2, y2), color, 2)
            cv2.putText(view_top, n, (x1 + 6, y1 + 22), cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2)

            quad = np.float32([[x1, y1], [x2, y1], [x2, y2], [x1, y2]]).reshape(1, -1, 2)
            poly = cv2.perspectiveTransform(quad, h_inv)[0].astype(np.int32)
            cv2.polylines(view_cam, [poly], True, color, 2)
            cx, cy = poly.mean(axis=0).astype(int)
            cv2.putText(view_cam, n, (cx - 12, cy), cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, 2)

        if not picking:
            for (bx1, by1, bx2, by2, cf, cls_name) in mon.boxes:
                cv2.rectangle(view_top, (int(bx1), int(by1)), (int(bx2), int(by2)), BOX_COLOR, 2)
                cv2.putText(view_top, f"{cls_name} {cf:.2f}", (int(bx1), max(15, int(by1) - 6)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.45, BOX_COLOR, 1)

        cv2.putText(view_cam, f"Free {snap['free']}/{snap['total']} | {snap['mode']} | YOLO x{snap['yolo_calls']}",
                    (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)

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
            mon = HybridMonitor(top, det, keep)
            print("Da chup lai anh nen.")
    cv2.destroyAllWindows()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["calibrate", "slots", "monitor"])
    ap.add_argument("--source", default=ps.default_source(),
                    help="camera (so hoac /dev/...), video, URL, anh; mac dinh CAMERA_TOP trong pi_config.py")
    ap.add_argument("--board", default=None, help="kich thuoc nen RONGxCAO (cm)")
    ap.add_argument("--model", default="best_car.pt", help="Mac dinh dung best_car.pt")
    ap.add_argument("--keep", default="",
                    help="Loc ten class (de trong neu best_car.pt chi chua class xe)")
    ap.add_argument("--serve", action="store_true")
    ap.add_argument("--port", type=int, default=5001)
    ap.add_argument("--no-gui", action="store_true")
    ap.add_argument("--imgsz", type=int, default=YOLO_IMGSZ, help="kich thuoc anh dua vao YOLO")
    ap.add_argument("--conf", type=float, default=YOLO_CONF, help="nguong tin cay xac nhan xe")
    ap.add_argument("--cover", type=float, default=COVER_T, help="ti le dien tich khung xe nam trong o")
    ap.add_argument("--iou", type=float, default=IOU_T, help="IoU toi thieu giua khung xe va o")
    a = ap.parse_args()
    YOLO_IMGSZ, YOLO_CONF, COVER_T, IOU_T = a.imgsz, a.conf, a.cover, a.iou
    {"calibrate": ps.calibrate, "slots": ps.pick_slots, "monitor": monitor}[a.mode](a)