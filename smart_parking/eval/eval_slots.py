"""
eval_slots.py - Đánh giá phát hiện ô đỗ bằng cách phát lại video qua nhiều cấu hình (KHÔNG sửa logic phát hiện)
  Cấu hình: roi        = HybridMonitor không detector (chế độ roi-only của hệ thống)
            hybrid2@N  = như hybrid@N nhưng BẬT kiểm tra ô mập mờ (ambig=True, mặc định khi chạy thật)
            yolo@N     = YOLO trên MỌI khung, trạng thái = slots_from_boxes (conf YOLO_CONF)
            hybrid@N   = HybridMonitor có detector, YOLO_IMGSZ = N (hệ thống thật)
  Thời gian mô phỏng now = chỉ số khung / fps. Lớp dương = ô CÓ XE.
  Chỉ tiêu: (a) mọi khung; (b) bỏ các khung trong ±grace giây quanh lúc truth của chính ô đó đổi (kết quả chính).
Chạy: python eval_slots.py --video videos/S2.mp4 --truth truth/truth_S2.csv --model smart_parking/pi/best_car.pt \
        --configs roi,yolo@416,yolo@640,hybrid@416,hybrid@640 --out results/ [--no-plots]
"""
import argparse
import contextlib
import csv
import io
import math
import os
import platform
import time
from datetime import datetime

import numpy as np

import common as C
import parking_slots as ps
import parking_hybrid as ph

S = C.SLOT_NAMES


# ---------- Mô hình có đo thời gian (chỉ chuyển tiếp lời gọi, không đổi kết quả) ----------
class TimedModel:
    def __init__(self, model):
        self.model = model
        self.names = model.names
        self.times = []

    def predict(self, *a, **k):
        t0 = time.perf_counter()
        r = self.model.predict(*a, **k)
        self.times.append((time.perf_counter() - t0) * 1000)
        return r


def slot_conf(boxes):
    """Độ tin cậy cao nhất của khung xe gán vào mỗi ô (cùng quy tắc gán của slots_from_boxes)."""
    conf = {n: np.nan for n in S}
    for b in boxes:
        best, best_cover, best_iou = None, 0.0, 0.0
        for n in S:
            iou, cover = ph.overlap(b, ph.slot_full(n))
            if cover > best_cover:
                best, best_cover, best_iou = n, cover, iou
        if best and best_cover >= ph.COVER_T and best_iou >= ph.IOU_T:
            conf[best] = np.nanmax([conf[best], b[4]])
    return conf


# ---------- Chạy một cấu hình ----------
def run_config(kind, imgsz, video, hm, size, ref, model, n_frames, fps):
    cap, _, _ = C.open_video(video)
    pred = {n: np.zeros(n_frames, np.int8) for n in S}
    pend = {n: np.zeros(n_frames, np.int8) for n in S}
    conf = {n: np.full(n_frames, np.nan) for n in S}
    ms = np.zeros(n_frames)
    det = None
    if kind in ("yolo", "hybrid", "hybrid2"):
        det = TimedModel(model)
        ph.YOLO_IMGSZ = imgsz
        model.predict(np.zeros((size[1], size[0], 3), np.uint8), imgsz=imgsz, verbose=False)  # chạy khởi động
    # hybrid: tắt kiểm tra ô mập mờ (đúng hệ thống trước cải tiến); hybrid2: bật
    mon = (ph.HybridMonitor(ref, det if kind in ("hybrid", "hybrid2") else None, None, now=0.0,
                            ambig=(kind == "hybrid2")) if kind != "yolo" else None)
    sink = io.StringIO()
    for i in range(n_frames):
        ok, frame = cap.read()
        if not ok:
            n_frames = i
            break
        t = i / fps
        t0 = time.perf_counter()
        top = C.warp(frame, hm, size)
        if kind == "yolo":
            boxes = ph.detect_cars(det, top, None, conf=ph.YOLO_CONF, imgsz=imgsz)
            occ = ph.slots_from_boxes(boxes)
            ms[i] = (time.perf_counter() - t0) * 1000
            c = slot_conf(boxes)
            for n in S:
                pred[n][i] = occ[n]
                conf[n][i] = c[n]
        else:
            with contextlib.redirect_stdout(sink):          # bỏ các dòng [SLOT]/[INIT] khi phát lại
                snap = mon.update(top, now=t)
            ms[i] = (time.perf_counter() - t0) * 1000
            c = slot_conf(mon.boxes) if kind in ("hybrid", "hybrid2") else None
            for n in S:
                pred[n][i] = snap["slots"][n]["occupied"]
                pend[n][i] = snap["slots"][n]["pending"]
                if c is not None:
                    conf[n][i] = c[n]
    cap.release()
    yolo_ms = np.array(det.times) if det else np.array([])
    return {"pred": pred, "pend": pend, "conf": conf, "ms": ms[:n_frames], "n": n_frames,
            "doi_do_ambig": getattr(mon, "ambig_changes", 0) if mon is not None else 0,
            "yolo_calls": len(yolo_ms), "yolo_ms": yolo_ms}


# ---------- Chỉ tiêu ----------
def prf(tp, fp, fn, tn):
    tot = tp + fp + fn + tn
    acc = (tp + tn) / tot if tot else np.nan
    pre = tp / (tp + fp) if tp + fp else np.nan
    rec = tp / (tp + fn) if tp + fn else np.nan
    f1 = 2 * pre * rec / (pre + rec) if pre == pre and rec == rec and pre + rec else np.nan
    return acc, pre, rec, f1


def changes(arr, times):
    """Các lần đổi của dãy 0/1: [(thời điểm, giá trị mới), ...]."""
    idx = np.nonzero(np.diff(arr))[0] + 1
    return [(float(times[j]), int(arr[j])) for j in idx]


def events_and_delay(truth_ch, pred, times, grace, max_delay, t_end):
    """Độ trễ bắt kịp mỗi lần truth đổi + các lần dự đoán đổi KHÔNG ứng với lần đổi truth nào (báo nhầm)."""
    pred_ch = changes(pred, times)
    matched = [False] * len(pred_ch)
    delays, missed = [], 0
    for k, (tc, new) in enumerate(truth_ch):
        limit = min(tc + max_delay, truth_ch[k + 1][0] if k + 1 < len(truth_ch) else t_end)
        j0 = int(np.searchsorted(times, tc - 1e-9))
        if j0 < len(pred) and pred[j0] == new:
            # dự đoán đã đúng giá trị mới ngay lúc truth đổi (đổi sớm trong ±grace) -> độ trễ 0
            delays.append(0.0)
            for m, (tp_, v) in enumerate(pred_ch):
                if v == new and tc - grace <= tp_ <= tc and not matched[m]:
                    matched[m] = True
            continue
        hit = None
        for m, (tp_, v) in enumerate(pred_ch):
            if v == new and tc <= tp_ <= limit and not matched[m]:
                hit = m
                break
        if hit is None:
            missed += 1
        else:
            matched[hit] = True
            delays.append(pred_ch[hit][0] - tc)
    # mọi lần đổi trong ±grace quanh một lần đổi truth của ô (bất kể chiều) đều coi là ứng với truth -> không báo nhầm
    for m, (tp_, v) in enumerate(pred_ch):
        if not matched[m] and any(abs(tp_ - tc) <= grace for tc, _ in truth_ch):
            matched[m] = True
    fa_up = sum(1 for m, (_, v) in enumerate(pred_ch) if not matched[m] and v == 1)
    fa_down = sum(1 for m, (_, v) in enumerate(pred_ch) if not matched[m] and v == 0)
    return delays, missed, fa_up, fa_down


def wrong_runs(tr, pr, valid, dt):
    """Đoạn sai: mỗi đoạn liên tục dự đoán khác truth (trong các khung được tính) = 1 đoạn.
    Trả về (số đoạn FP, số đoạn FN, thời lượng FP giây, thời lượng FN giây)."""
    out = {"fp": [0, 0], "fn": [0, 0]}
    cur, length = None, 0
    for k in range(len(tr) + 1):
        kind = None
        if k < len(tr) and valid[k] and pr[k] != tr[k]:
            kind = "fp" if pr[k] == 1 else "fn"
        if kind != cur:
            if cur:
                out[cur][0] += 1
                out[cur][1] += length
            cur, length = kind, 0
        if kind:
            length += 1
    return out["fp"][0], out["fn"][0], out["fp"][1] * dt, out["fn"][1] * dt


def analyse(name, r, truth, times, grace, max_delay, conf_thr):
    """Trả về danh sách dòng summary cho một cấu hình (2 bản a/b × tổng + 6 ô)."""
    n = r["n"]
    t = times[:n]
    t_end = n / (1.0 / (t[1] - t[0])) if n > 1 else 0.0
    rows, per = [], {}
    for s in S:
        tr, pr, cf = truth[s][:n], r["pred"][s][:n], r["conf"][s][:n]
        tch = changes(tr, t)
        mask_b = np.ones(n, bool)
        for tc, _ in tch:
            mask_b &= np.abs(t - tc) > grace
        delays, missed, fa_up, fa_down = events_and_delay(tch, pr, t, grace, max_delay, t_end)
        occ_c = cf[(tr == 1) & mask_b]
        per[s] = {"tr": tr, "pr": pr, "mask_b": mask_b, "delays": delays, "missed": missed,
                  "fa_up": fa_up, "fa_down": fa_down, "n_ch": len(tch), "conf_occ": occ_c}

    dt = float(t[1] - t[0]) if n > 1 else 0.0

    def block(scope, slots):
        tp = fp = fn = tn = 0
        d_fp = d_fn = 0
        s_fp = s_fn = 0.0
        for s in slots:
            p = per[s]
            m = p["mask_b"] if scope == "b" else np.ones(n, bool)
            a_, b_, c_, d_ = wrong_runs(p["tr"], p["pr"], m, dt)   # khung bị loại (±grace) cắt đôi đoạn sai
            d_fp += a_; d_fn += b_; s_fp += c_; s_fn += d_
            tr, pr = p["tr"][m], p["pr"][m]
            tp += int(((pr == 1) & (tr == 1)).sum()); fp += int(((pr == 1) & (tr == 0)).sum())
            fn += int(((pr == 0) & (tr == 1)).sum()); tn += int(((pr == 0) & (tr == 0)).sum())
        acc, pre, rec, f1 = prf(tp, fp, fn, tn)
        delays = [d for s in slots for d in per[s]["delays"]]
        cc = np.concatenate([per[s]["conf_occ"] for s in slots]) if slots else np.array([])
        cv = cc[~np.isnan(cc)]
        return {"TP": tp, "FP": fp, "FN": fn, "TN": tn, "Accuracy": acc, "Precision": pre, "Recall": rec, "F1": f1,
                "truth_doi": sum(per[s]["n_ch"] for s in slots), "bat_kip": len(delays),
                "bo_sot": sum(per[s]["missed"] for s in slots),
                "tre_tb_s": float(np.mean(delays)) if delays else np.nan,
                "tre_max_s": float(np.max(delays)) if delays else np.nan,
                # số LẦN ĐỔI trạng thái dự đoán không ứng với lần đổi truth nào trong ±grace
                "lan_doi_nham_trong_sang_xe": sum(per[s]["fa_up"] for s in slots),
                "lan_doi_nham_xe_sang_trong": sum(per[s]["fa_down"] for s in slots),
                # số ĐOẠN liên tục dự đoán sai và tổng thời lượng sai (giây)
                "doan_sai_FP": d_fp, "doan_sai_FN": d_fn, "tg_sai_FP_s": s_fp, "tg_sai_FN_s": s_fn,
                "conf_tb": float(cv.mean()) if cv.size else np.nan,
                "conf_min": float(cv.min()) if cv.size else np.nan,
                "conf_max": float(cv.max()) if cv.size else np.nan,
                "conf_duoi_nguong": int((cv < conf_thr).sum()), "conf_khong_co": int(np.isnan(cc).sum()),
                "khung_co_xe": int(cc.size)}

    for scope in ("b", "a"):
        for slot in ["TONG"] + S:
            d = block(scope, S if slot == "TONG" else [slot])
            row = {"config": name, "ban": scope, "o": slot, **d}
            if slot == "TONG":
                row.update({"so_khung": n, "ms_khung_tb": float(r["ms"].mean()) if n else np.nan,
                            "fps_tuong_duong": 1000.0 / r["ms"].mean() if n and r["ms"].mean() > 0 else np.nan,
                            "yolo_goi": r["yolo_calls"], "doi_do_ambig": r["doi_do_ambig"],
                            "yolo_ms_tb": float(r["yolo_ms"].mean()) if r["yolo_ms"].size else np.nan,
                            "yolo_ms_p95": float(np.percentile(r["yolo_ms"], 95)) if r["yolo_ms"].size else np.nan})
            rows.append(row)
    return rows, per


# ---------- Xuất file ----------
COLS = ["video", "may", "kien_truc", "thoi_diem", "config", "ban", "o", "TP", "FP", "FN", "TN",
        "Accuracy", "Precision", "Recall", "F1", "truth_doi", "bat_kip", "bo_sot", "tre_tb_s", "tre_max_s",
        "lan_doi_nham_trong_sang_xe", "lan_doi_nham_xe_sang_trong",
        "doan_sai_FP", "doan_sai_FN", "tg_sai_FP_s", "tg_sai_FN_s", "conf_tb", "conf_min", "conf_max",
        "conf_duoi_nguong", "conf_khong_co", "khung_co_xe", "so_khung", "ms_khung_tb", "fps_tuong_duong",
        "yolo_goi", "yolo_ms_tb", "yolo_ms_p95", "doi_do_ambig", "grace_s", "max_delay_s"]


def fmt(v):
    if isinstance(v, float):
        return "" if math.isnan(v) else f"{v:.4f}"
    return v


def write_csv(path, rows, cols):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in rows:
            w.writerow([fmt(r.get(c, "")) for c in cols])


def safe(name):
    return name.replace("@", "")


def make_plots(out, results, truth, times, rows, grace):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    plt.rcParams["font.family"] = ["Segoe UI", "Arial", "DejaVu Sans"]
    names = list(results)

    # Ma trận nhầm lẫn (bản b, tổng 6 ô)
    for name in names:
        r = next(x for x in rows if x["config"] == name and x["ban"] == "b" and x["o"] == "TONG")
        m = np.array([[r["TN"], r["FP"]], [r["FN"], r["TP"]]])
        fig, ax = plt.subplots(figsize=(4.2, 3.8))
        ax.imshow(m, cmap="Blues")
        tot = m.sum() or 1
        for (y, x), v in np.ndenumerate(m):
            ax.text(x, y, f"{v}\n{100 * v / tot:.1f}%", ha="center", va="center",
                    color="white" if v > m.max() / 2 else "black", fontsize=11)
        ax.set_xticks([0, 1], ["Trống", "Có xe"]); ax.set_yticks([0, 1], ["Trống", "Có xe"])
        ax.set_xlabel("Dự đoán"); ax.set_ylabel("Thực tế")
        ax.set_title(f"{name} – bản (b), bỏ ±{grace:g}s\nAccuracy {r['Accuracy']:.3f} | F1 {r['F1']:.3f}")
        fig.tight_layout(); fig.savefig(os.path.join(out, f"confusion_{safe(name)}.png"), dpi=200); plt.close(fig)

    # Dòng thời gian: mỗi ô 1 hình con, làn Truth + từng cấu hình; chỗ sai tô đỏ
    lanes = ["Thực tế"] + names
    fig, axes = plt.subplots(len(S), 1, figsize=(12, 1.0 + 0.32 * len(lanes) * len(S)), sharex=True)
    dt = times[1] - times[0] if len(times) > 1 else 1.0
    for ax, s in zip(axes, S):
        for k, lane in enumerate(lanes):
            y = len(lanes) - 1 - k
            n = results[lane]["n"] if lane in results else len(truth[s])
            arr = truth[s][:n] if lane == "Thực tế" else results[lane]["pred"][s][:n]
            on = [(times[j], dt) for j in np.nonzero(arr == 1)[0]]
            ax.broken_barh(on, (y - 0.35, 0.7), facecolors="#495057" if lane == "Thực tế" else "#1c7ed6")
            if lane != "Thực tế":
                bad = np.nonzero(arr != truth[s][:n])[0]
                ax.broken_barh([(times[j], dt) for j in bad], (y - 0.35, 0.7), facecolors="#e03131")
        ax.set_yticks(range(len(lanes)), lanes[::-1], fontsize=7)
        ax.set_ylabel(s, rotation=0, labelpad=18, fontsize=10, fontweight="bold")
        ax.set_ylim(-0.6, len(lanes) - 0.4)
    axes[-1].set_xlim(0, len(times) * dt)            # luôn hiện đủ độ dài video
    axes[-1].set_xlabel("Thời gian (s) – xám: có xe (thực tế), xanh: dự đoán có xe, đỏ: dự đoán sai")
    fig.suptitle("Dòng thời gian thực tế và dự đoán từng ô")
    fig.tight_layout(); fig.savefig(os.path.join(out, "timeline.png"), dpi=200); plt.close(fig)

    # So sánh cấu hình (bản b)
    tot = [next(x for x in rows if x["config"] == n and x["ban"] == "b" and x["o"] == "TONG") for n in names]
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(12, 4.2))
    w, xs = 0.2, np.arange(len(names))
    for k, met in enumerate(["Accuracy", "Precision", "Recall", "F1"]):
        a1.bar(xs + (k - 1.5) * w, [np.nan_to_num(r[met]) for r in tot], w, label=met)
    a1.set_xticks(xs, names, rotation=15); a1.set_ylim(0, 1.05); a1.legend(fontsize=8)
    a1.set_title(f"Độ chính xác – bản (b), bỏ ±{grace:g}s")
    bars = a2.bar(xs, [np.nan_to_num(r["fps_tuong_duong"]) for r in tot], color="#2b8a3e")
    for b_, r in zip(bars, tot):
        a2.text(b_.get_x() + b_.get_width() / 2, b_.get_height(), f"YOLO x{r['yolo_goi']}",
                ha="center", va="bottom", fontsize=8)
    a2.set_xticks(xs, names, rotation=15); a2.set_ylabel("FPS tương đương")
    a2.set_title(f"Tốc độ xử lý ({platform.machine()})")
    fig.tight_layout(); fig.savefig(os.path.join(out, "so_sanh.png"), dpi=200); plt.close(fig)


def write_xlsx(path, rows):
    try:
        from openpyxl import Workbook
    except ImportError:
        print("[CANH BAO] Thieu openpyxl -> bo qua summary.xlsx")
        return
    wb = Workbook()
    sheets = [("Tong_b", lambda r: r["ban"] == "b" and r["o"] == "TONG"),
              ("Tong_a", lambda r: r["ban"] == "a" and r["o"] == "TONG"),
              ("Tung_o_b", lambda r: r["ban"] == "b" and r["o"] != "TONG"),
              ("Tat_ca", lambda r: True)]
    for k, (title, cond) in enumerate(sheets):
        ws = wb.active if k == 0 else wb.create_sheet()
        ws.title = title
        ws.append(COLS)
        for r in rows:
            if cond(r):
                ws.append([None if isinstance(v, float) and math.isnan(v) else v for v in (r.get(c, "") for c in COLS)])
    wb.save(path)


# ---------- Chương trình ----------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True)
    ap.add_argument("--truth", required=True)
    ap.add_argument("--model", default=None, help="best_car.pt (can cho yolo/hybrid)")
    ap.add_argument("--configs", default="roi,yolo@416,yolo@640,hybrid@416,hybrid@640")
    ap.add_argument("--out", default="results/")
    ap.add_argument("--ref", default=None, help="anh nen (mac dinh: khung dau cua video, da bien doi phoi canh)")
    ap.add_argument("--ref-empty", default=None,
                    help="anh nen bai trong (da bien doi phoi canh) cho cac cau hinh co hau to _ref, vd roi_ref")
    ap.add_argument("--max-frames", type=int, default=0, help="chi danh gia N khung dau (0 = ca video)")
    ap.add_argument("--grace", type=float, default=2.0)
    ap.add_argument("--max-delay", type=float, default=15.0)
    ap.add_argument("--conf", type=float, default=ph.YOLO_CONF, help="nguong tin cay YOLO (mac dinh YOLO_CONF)")
    ap.add_argument("--no-plots", action="store_true", help="chi xuat frames.csv, summary.csv (chay tren Pi)")
    a = ap.parse_args()

    ph.YOLO_CONF = a.conf
    hm, size = C.load_scene(a.video)
    cap, fps, n_frames = C.open_video(a.video)
    ok, first = cap.read()
    cap.release()
    if not ok:
        raise SystemExit("Video rong")
    if a.max_frames:
        n_frames = min(n_frames, a.max_frames)

    def read_ref(path):
        import cv2
        img = cv2.imread(path)
        if img is None:
            raise SystemExit(f"Khong doc duoc anh nen {path}")
        return cv2.resize(img, size) if img.shape[:2] != (size[1], size[0]) else img

    ref = read_ref(a.ref) if a.ref else C.warp(first, hm, size)
    ref_empty = read_ref(a.ref_empty) if a.ref_empty else None
    times = np.arange(n_frames) / fps
    ev = C.load_truth(a.truth)
    truth = {s: np.array([C.value_at(ev[s], t) for t in times], np.int8) for s in S}

    configs = []
    for c in a.configs.split(","):
        c = c.strip()
        base, alt = (c[:-4], True) if c.endswith("_ref") else (c, False)   # hậu tố _ref: dùng --ref-empty
        kind, _, sz = base.partition("@")
        if kind not in ("roi", "yolo", "hybrid", "hybrid2"):
            raise SystemExit(f"Cau hinh khong hop le: {c}")
        if alt and ref_empty is None:
            raise SystemExit(f"Cau hinh {c} can --ref-empty")
        configs.append((c, kind, int(sz) if sz else ph.YOLO_IMGSZ, ref_empty if alt else ref))
    model = None
    if any(k != "roi" for _, k, _, _ in configs):
        if not a.model:
            raise SystemExit("Can --model cho cau hinh yolo/hybrid")
        from ultralytics import YOLO
        model = YOLO(a.model)

    vname = C.video_name(a.video)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = os.path.join(a.out, f"{vname}_{stamp}")
    os.makedirs(out, exist_ok=True)
    print(f"[EVAL] {a.video}: {n_frames} khung, {fps:g} fps | truth {a.truth} | grace {a.grace}s | -> {out}")

    results, rows = {}, []
    meta = {"video": vname, "may": platform.node(), "kien_truc": platform.machine(), "thoi_diem": stamp,
            "grace_s": a.grace, "max_delay_s": a.max_delay}
    for name, kind, sz, ref_c in configs:
        t0 = time.time()
        r = run_config(kind, sz, a.video, hm, size, ref_c, model, n_frames, fps)
        results[name] = r
        rr, _ = analyse(name, r, truth, times, a.grace, a.max_delay, a.conf)
        rows += [{**meta, **x} for x in rr]
        tb = rr[0]
        print(f"[EVAL] {name:11s} xong sau {time.time() - t0:6.1f}s | (b) Acc {tb['Accuracy']:.3f} "
              f"F1 {tb['F1']:.3f} | doi nham {tb['lan_doi_nham_trong_sang_xe']}+{tb['lan_doi_nham_xe_sang_trong']} | doan sai FP {tb['doan_sai_FP']} FN {tb['doan_sai_FN']} "
              f"| bo sot {tb['bo_sot']}/{tb['truth_doi']} | {tb['fps_tuong_duong']:.1f} FPS | YOLO x{tb['yolo_goi']}")

    # frames.csv
    with open(os.path.join(out, "frames.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["config", "frame", "t", "o", "pred", "pending", "truth", "conf"])
        for name, r in results.items():
            for i in range(r["n"]):
                for s in S:
                    c = r["conf"][s][i]
                    w.writerow([name, i, f"{times[i]:.3f}", s, int(r["pred"][s][i]), int(r["pend"][s][i]),
                                int(truth[s][i]), "" if np.isnan(c) else f"{c:.3f}"])
    write_csv(os.path.join(out, "summary.csv"), rows, COLS)
    if not a.no_plots:
        write_xlsx(os.path.join(out, "summary.xlsx"), rows)
        make_plots(out, results, truth, times, rows, a.grace)
    print(f"[EVAL] Da xuat: {', '.join(sorted(os.listdir(out)))}")


if __name__ == "__main__":
    main()
