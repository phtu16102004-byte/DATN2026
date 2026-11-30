"""
eval_model.py - Đánh giá riêng mô hình phát hiện xe (best_car.pt) trên tập kiểm tra độc lập data_test (chạy trên laptop)
  1) YOLO.val (split="test") với từng imgsz: Precision, Recall, mAP50, mAP50-95 + hình PR curve, confusion matrix.
  2) Tự tính P/R/F1 tại IoU >= IOU_MATCH theo nhiều ngưỡng conf (imgsz --imgsz), cách gọi predict giống parking_hybrid.
  3) Phân bố confidence của khung đúng (TP); danh sách ảnh có FN/FP ở ngưỡng hệ thống đang dùng (YOLO_CONF).
  4) So sánh với validation lúc huấn luyện.
  Không đổi ngưỡng trong code hệ thống: chỉ đọc YOLO_CONF từ parking_hybrid để đánh dấu.
Chạy: python eval_model.py [--model smart_parking/pi/best_car.pt] [--data .../data_test/data.yaml] [--out results/]
"""
import argparse
import csv
import glob
import os
from datetime import datetime

import cv2
import numpy as np

import common as C  # noqa: F401  (thêm smart_parking/pi vào sys.path)
import parking_hybrid as ph

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
IOU_MATCH = 0.5                                  # IoU tối thiểu để khung dự đoán khớp khung thật
THRESHOLDS = [0.25, 0.5, 0.6, 0.7, 0.75, 0.8, 0.85, 0.9]
PRED_CONF = 0.01                                 # dự đoán 1 lần ở conf thấp rồi lọc theo từng ngưỡng
BAND = (0.85, 0.90)                              # khoảng conf cần thống kê tỉ lệ TP
# Validation lúc huấn luyện best_car.pt (người dùng cung cấp)
TRAIN_VAL = {"Precision": 0.999, "Recall": 0.988, "mAP50": 0.995, "mAP50-95": 0.892}


def iou(a, b):
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / u if u > 0 else 0.0


def load_gt(lbl, w, h):
    out = []
    if os.path.exists(lbl):
        for line in open(lbl, encoding="utf-8"):
            p = line.split()
            if len(p) == 5:
                xc, yc, bw, bh = (float(v) for v in p[1:])
                out.append([(xc - bw / 2) * w, (yc - bh / 2) * h, (xc + bw / 2) * w, (yc + bh / 2) * h])
    return out


def match(preds, gts):
    """Ghép tham lam theo conf giảm dần; trả về (danh sách (conf, đúng?, iou tốt nhất), số GT chưa khớp, cờ GT đã khớp)."""
    used = [False] * len(gts)
    res = []
    for conf, box in sorted(preds, key=lambda x: -x[0]):
        best, bj = 0.0, -1
        for j, g in enumerate(gts):
            if not used[j]:
                v = iou(box, g)
                if v > best:
                    best, bj = v, j
        ok = best >= IOU_MATCH
        if ok:
            used[bj] = True
        res.append((conf, ok, best))
    return res, used


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default=os.path.join(ROOT, "smart_parking", "pi", "best_car.pt"))
    ap.add_argument("--data", default=os.path.join(HERE, "data_test", "data.yaml"))
    ap.add_argument("--val-imgsz", default="416,640")
    ap.add_argument("--imgsz", type=int, default=ph.YOLO_IMGSZ, help="imgsz cho phan tu tinh theo nguong")
    ap.add_argument("--out", default=os.path.join(ROOT, "results"))
    a = ap.parse_args()

    from ultralytics import YOLO
    out = os.path.join(a.out, f"model_{datetime.now().strftime('%Y%m%d_%H%M%S')}")
    os.makedirs(out, exist_ok=True)
    sys_conf = ph.YOLO_CONF

    # 1) YOLO.val
    val_rows = []
    for sz in [int(s) for s in a.val_imgsz.split(",")]:
        m = YOLO(a.model).val(data=a.data, split="test", imgsz=sz, plots=True, project=out, name=f"val_{sz}",
                              exist_ok=True, verbose=False)
        val_rows.append({"nguon": f"test doc lap (imgsz {sz})", "Precision": m.box.mp, "Recall": m.box.mr,
                         "mAP50": m.box.map50, "mAP50-95": m.box.map})
        print(f"[MODEL] val imgsz {sz}: P {m.box.mp:.3f} R {m.box.mr:.3f} mAP50 {m.box.map50:.3f} mAP50-95 {m.box.map:.3f}")
    val_rows.insert(0, {"nguon": "validation luc huan luyen", **TRAIN_VAL})

    # 2) dự đoán 1 lần ở conf thấp, imgsz giống hệ thống
    model = YOLO(a.model)
    base = os.path.dirname(os.path.abspath(a.data))
    imgs = sorted(glob.glob(os.path.join(base, "test", "images", "*.jpg")))
    per = []
    for f in imgs:
        im = cv2.imread(f)
        h, w = im.shape[:2]
        r = model.predict(im, conf=PRED_CONF, imgsz=a.imgsz, verbose=False)[0]
        preds = list(zip(r.boxes.conf.tolist(), r.boxes.xyxy.tolist()))
        lbl = os.path.join(base, "test", "labels", os.path.splitext(os.path.basename(f))[0] + ".txt")
        per.append((os.path.basename(f), preds, load_gt(lbl, w, h)))
    n_gt = sum(len(g) for _, _, g in per)

    thr_rows = []
    for t in THRESHOLDS:
        tp = fp = 0
        for _, preds, gts in per:
            res, _ = match([p for p in preds if p[0] >= t], gts)
            tp += sum(ok for _, ok, _ in res)
            fp += sum(not ok for _, ok, _ in res)
        fn = n_gt - tp
        p = tp / (tp + fp) if tp + fp else float("nan")
        rc = tp / n_gt if n_gt else float("nan")
        f1 = 2 * p * rc / (p + rc) if tp else 0.0
        thr_rows.append({"nguong": t, "TP": tp, "FP": fp, "FN": fn, "Precision": p, "Recall": rc, "F1": f1})
        print(f"[MODEL] conf {t:.2f}: TP {tp} FP {fp} FN {fn} | P {p:.3f} R {rc:.3f} F1 {f1:.3f}")

    # 3) confidence các TP (ở ngưỡng thấp nhất trong danh sách) + FN/FP ở ngưỡng hệ thống
    tp_conf = []
    errs = []
    lo = min(THRESHOLDS)
    for name, preds, gts in per:
        res, _ = match([p for p in preds if p[0] >= lo], gts)
        tp_conf += [c for c, ok, _ in res if ok]
        hi = [p for p in preds if p[0] >= sys_conf]
        res_s, used = match(hi, gts)
        for c, ok, best in res_s:
            if not ok:
                errs.append({"anh": name, "loai": "FP", "conf": c, "iou_tot_nhat_voi_GT": best, "ghi_chu": ""})
        for j, g in enumerate(gts):
            if not used[j]:
                near = [(c, iou(b, g)) for c, b in preds if iou(b, g) >= IOU_MATCH]
                cmax = max((c for c, _ in near), default=float("nan"))
                anyp = max((c for c, b in preds if iou(b, g) > 0.1), default=float("nan"))
                errs.append({"anh": name, "loai": "FN", "conf": cmax, "iou_tot_nhat_voi_GT": "",
                             "ghi_chu": f"GT {[round(v) for v in g]}; conf cao nhat khung chong lan (IoU>0.1): "
                                        f"{'khong co' if np.isnan(anyp) else round(anyp, 3)}"})
    tp_conf = np.array(tp_conf)
    in_band = float(((tp_conf >= BAND[0]) & (tp_conf < BAND[1])).mean()) if tp_conf.size else float("nan")
    below = float((tp_conf < sys_conf).mean()) if tp_conf.size else float("nan")
    print(f"[MODEL] TP (conf >= {lo}): {tp_conf.size}, trong [{BAND[0]}, {BAND[1]}): {in_band:.1%}, duoi {sys_conf}: {below:.1%}")

    # xuất csv / xlsx
    def write_csv(name, rows):
        with open(os.path.join(out, name), "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
    write_csv("so_sanh_val.csv", val_rows)
    write_csv("theo_nguong.csv", thr_rows)
    write_csv("tp_conf.csv", [{"conf": float(c)} for c in tp_conf])
    if errs:
        write_csv(f"loi_nguong_{sys_conf}.csv", errs)
    stats = [{"chi_so": "so_anh", "gia_tri": len(per)}, {"chi_so": "so_khung_that", "gia_tri": n_gt},
             {"chi_so": "imgsz_theo_nguong", "gia_tri": a.imgsz}, {"chi_so": "nguong_he_thong", "gia_tri": sys_conf},
             {"chi_so": f"so_TP_conf>={lo}", "gia_tri": int(tp_conf.size)},
             {"chi_so": f"ti_le_TP_conf_{BAND[0]}-{BAND[1]}", "gia_tri": in_band},
             {"chi_so": f"ti_le_TP_conf_duoi_{sys_conf}", "gia_tri": below},
             {"chi_so": "conf_TP_trung_vi", "gia_tri": float(np.median(tp_conf)) if tp_conf.size else ""}]
    write_csv("thong_ke.csv", stats)
    try:
        from openpyxl import Workbook
        wb = Workbook()
        wb.remove(wb.active)
        for title, rows in [("So_sanh_val", val_rows), ("Theo_nguong", thr_rows), ("Thong_ke", stats),
                            ("Loi_nguong_he_thong", errs or [{"anh": "", "loai": "", "conf": ""}])]:
            ws = wb.create_sheet(title)
            ws.append(list(rows[0].keys()))
            for r in rows:
                ws.append([(None if isinstance(v, float) and np.isnan(v) else v) for v in r.values()])
        wb.save(os.path.join(out, "model.xlsx"))
    except ImportError:
        print("[CANH BAO] Thieu openpyxl -> bo qua model.xlsx")

    # hình
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams["font.family"] = ["Segoe UI", "Arial", "DejaVu Sans"]
    ts = [r["nguong"] for r in thr_rows]
    fig, ax = plt.subplots(figsize=(7.5, 4.5))
    for k, mk in [("Precision", "o"), ("Recall", "s"), ("F1", "^")]:
        ax.plot(ts, [r[k] for r in thr_rows], marker=mk, label=k)
    ax.axvline(sys_conf, color="red", ls="--", lw=1)
    ax.text(sys_conf, ax.get_ylim()[0], f" ngưỡng đang dùng {sys_conf}", color="red", va="bottom", fontsize=9)
    ax.set_xlabel("Ngưỡng confidence"); ax.set_ylabel("Giá trị")
    ax.set_title(f"Precision / Recall / F1 theo ngưỡng (IoU ≥ {IOU_MATCH}, imgsz {a.imgsz}, {len(per)} ảnh)")
    ax.grid(alpha=0.3); ax.legend()
    fig.tight_layout(); fig.savefig(os.path.join(out, "theo_nguong.png"), dpi=200); plt.close(fig)

    fig, ax = plt.subplots(figsize=(7.5, 4.5))
    ax.hist(tp_conf, bins=np.arange(lo, 1.0001, 0.01), color="#2b8a3e", edgecolor="white")
    ax.axvline(sys_conf, color="red", ls="--", lw=1.2, label=f"ngưỡng {sys_conf}")
    ax.axvspan(BAND[0], BAND[1], color="orange", alpha=0.15, label=f"{BAND[0]}–{BAND[1]}: {in_band:.0%} số TP")
    ax.set_xlabel("Confidence"); ax.set_ylabel("Số khung đúng (TP)")
    ax.set_title(f"Phân bố confidence của khung đúng (TP, conf ≥ {lo}, imgsz {a.imgsz})")
    ax.legend(); fig.tight_layout(); fig.savefig(os.path.join(out, "hist_conf_tp.png"), dpi=200); plt.close(fig)
    print(f"[MODEL] Da xuat -> {out}: {', '.join(sorted(os.listdir(out)))}")


if __name__ == "__main__":
    main()
