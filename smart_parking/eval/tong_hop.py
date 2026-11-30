"""
tong_hop.py - Gộp summary.csv của nhiều video (chỉ video tên S*, bỏ T*) thành bảng tổng và bảng theo từng kịch bản.
  - Dùng bản (b) (bỏ ±grace quanh lúc truth đổi), dòng TONG của mỗi cấu hình.
  - Độ chính xác lấy theo --accuracy-from: laptop (mặc định; nếu không có thì Pi) hoặc pi (lần chạy trên Pi nếu đủ
    số khung như lần chạy dài nhất, vd yolo chỉ chạy --max-frames trên Pi thì vẫn lấy laptop);
    tốc độ LUÔN ưu tiên lần chạy trên Pi (aarch64). Cùng loại máy có nhiều lần chạy -> lấy lần mới nhất.
Chạy: python tong_hop.py results/ [--accuracy-from pi|laptop]
"""
import argparse
import csv
import glob
import math
import os
from datetime import datetime

import numpy as np

ACC_COLS = ["TP", "FP", "FN", "TN", "truth_doi", "bat_kip", "bo_sot", "tre_tb_s", "tre_max_s",
            "lan_doi_nham_trong_sang_xe", "lan_doi_nham_xe_sang_trong",
            "doan_sai_FP", "doan_sai_FN", "tg_sai_FP_s", "tg_sai_FN_s", "conf_tb", "conf_min", "conf_max",
            "conf_duoi_nguong", "conf_khong_co", "khung_co_xe"]
SPEED_COLS = ["so_khung", "ms_khung_tb", "fps_tuong_duong", "yolo_goi", "yolo_ms_tb", "yolo_ms_p95"]
EXTRA_COLS = ["doi_do_ambig"]   # lấy theo lần chạy độ chính xác
OUT_COLS = ["config", "so_video", "Accuracy", "Precision", "Recall", "F1", "conf_tb", "conf_min", "conf_max",
            "conf_duoi_nguong", "lan_doi_nham_trong_sang_xe", "lan_doi_nham_xe_sang_trong", "lan_doi_nham_tong",
            "doan_sai_FP", "doan_sai_FN", "doan_sai_tong", "tg_sai_FP_s", "tg_sai_FN_s",
            "truth_doi", "bat_kip", "bo_sot", "tre_tb_s", "tre_max_s", "ms_khung_tb", "fps_tuong_duong",
            "yolo_goi", "yolo_ms_tb", "yolo_ms_p95_max", "doi_do_ambig", "nguon_do_chinh_xac", "nguon_toc_do"]


# tên cột cũ (trước khi đổi) -> tên mới
OLD_NAMES = {"lan_doi_nham_trong_sang_xe": "bao_nham_trong_sang_xe",
             "lan_doi_nham_xe_sang_trong": "bao_nham_xe_sang_trong"}


def col(r, c):
    """Đọc cột c của một dòng summary; summary cũ dùng tên cột cũ; thiếu cột -> rỗng."""
    return r.get(c, r.get(OLD_NAMES.get(c, ""), ""))


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return math.nan


def is_pi(r):
    return r["kien_truc"].lower() in ("aarch64", "arm64", "armv7l")


def prf(tp, fp, fn, tn):
    tot = tp + fp + fn + tn
    acc = (tp + tn) / tot if tot else math.nan
    pre = tp / (tp + fp) if tp + fp else math.nan
    rec = tp / (tp + fn) if tp + fn else math.nan
    f1 = 2 * pre * rec / (pre + rec) if not (math.isnan(pre) or math.isnan(rec)) and pre + rec else math.nan
    return acc, pre, rec, f1


def wmean(vals, weights):
    v = [(x, w) for x, w in zip(vals, weights) if not math.isnan(x) and w > 0]
    return sum(x * w for x, w in v) / sum(w for _, w in v) if v else math.nan


def pick(rows, prefer_pi):
    """Chọn lần chạy: ưu tiên loại máy theo prefer_pi, trong cùng loại lấy lần mới nhất."""
    good = [r for r in rows if is_pi(r) == prefer_pi] or rows
    return max(good, key=lambda r: r["thoi_diem"])


def load(results_dir):
    rows = []
    for f in glob.glob(os.path.join(results_dir, "*", "summary.csv")):
        with open(f, newline="", encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh):
                if r["ban"] == "b" and r["o"] == "TONG" and r["video"].upper().startswith("S"):
                    rows.append(r)
    return rows


def pick_acc(rs, acc_from):
    """Chọn lần chạy lấy độ chính xác. acc_from="pi": lần chạy Pi mới nhất có đủ số khung (không phải --max-frames)."""
    if acc_from == "pi":
        n_full = max((num(col(r, "so_khung")) for r in rs if not math.isnan(num(col(r, "so_khung")))), default=math.nan)
        full = [r for r in rs if is_pi(r) and (math.isnan(n_full) or num(col(r, "so_khung")) >= n_full)]
        if full:
            return max(full, key=lambda r: r["thoi_diem"])
    return pick(rs, prefer_pi=False)


def combine(rows, acc_from="laptop"):
    """Mỗi (video, cấu hình): một dòng độ chính xác + một dòng tốc độ."""
    by = {}
    for r in rows:
        by.setdefault((r["video"], r["config"]), []).append(r)
    per = {}
    for key, rs in by.items():
        acc, spd = pick_acc(rs, acc_from), pick(rs, prefer_pi=True)
        d = {c: num(col(acc, c)) for c in ACC_COLS}
        d.update({c: num(col(spd, c)) for c in SPEED_COLS})
        d.update({c: num(col(acc, c)) for c in EXTRA_COLS})
        d["nguon_do_chinh_xac"] = f"{acc['may']} ({acc['kien_truc']})"
        d["nguon_toc_do"] = f"{spd['may']} ({spd['kien_truc']})"
        per[key] = d
    return per


def summarize(items, label):
    """Gộp nhiều (video) của cùng cấu hình: cộng TP/FP/FN/TN rồi tính lại; trung bình có trọng số cho phần còn lại."""
    s = {c: sum(d[c] for d in items) for c in ("TP", "FP", "FN", "TN", "truth_doi", "bat_kip", "bo_sot",
                                                 "lan_doi_nham_trong_sang_xe", "lan_doi_nham_xe_sang_trong",
                                                 "doan_sai_FP", "doan_sai_FN", "tg_sai_FP_s", "tg_sai_FN_s",
                                                 "conf_duoi_nguong", "yolo_goi", "so_khung")}
    acc, pre, rec, f1 = prf(s["TP"], s["FP"], s["FN"], s["TN"])
    nconf = [d["khung_co_xe"] - d["conf_khong_co"] for d in items]
    out = {"config": label, "so_video": len(items), "Accuracy": acc, "Precision": pre, "Recall": rec, "F1": f1,
           "conf_tb": wmean([d["conf_tb"] for d in items], nconf),
           "conf_min": min((d["conf_min"] for d in items if not math.isnan(d["conf_min"])), default=math.nan),
           "conf_max": max((d["conf_max"] for d in items if not math.isnan(d["conf_max"])), default=math.nan),
           "conf_duoi_nguong": s["conf_duoi_nguong"],
           "lan_doi_nham_trong_sang_xe": s["lan_doi_nham_trong_sang_xe"],
           "lan_doi_nham_xe_sang_trong": s["lan_doi_nham_xe_sang_trong"],
           "lan_doi_nham_tong": s["lan_doi_nham_trong_sang_xe"] + s["lan_doi_nham_xe_sang_trong"],
           "doan_sai_FP": s["doan_sai_FP"], "doan_sai_FN": s["doan_sai_FN"],
           "doan_sai_tong": s["doan_sai_FP"] + s["doan_sai_FN"],
           "tg_sai_FP_s": s["tg_sai_FP_s"], "tg_sai_FN_s": s["tg_sai_FN_s"],
           "truth_doi": s["truth_doi"], "bat_kip": s["bat_kip"], "bo_sot": s["bo_sot"],
           "tre_tb_s": wmean([d["tre_tb_s"] for d in items], [d["bat_kip"] for d in items]),
           "tre_max_s": max((d["tre_max_s"] for d in items if not math.isnan(d["tre_max_s"])), default=math.nan),
           "ms_khung_tb": wmean([d["ms_khung_tb"] for d in items], [d["so_khung"] for d in items]),
           "yolo_goi": s["yolo_goi"],
           "yolo_ms_tb": wmean([d["yolo_ms_tb"] for d in items], [d["yolo_goi"] for d in items]),
           "yolo_ms_p95_max": max((d["yolo_ms_p95"] for d in items if not math.isnan(d["yolo_ms_p95"])),
                                  default=math.nan),
           "doi_do_ambig": sum(0 if math.isnan(d["doi_do_ambig"]) else d["doi_do_ambig"] for d in items),
           "nguon_do_chinh_xac": "; ".join(sorted({d["nguon_do_chinh_xac"] for d in items})),
           "nguon_toc_do": "; ".join(sorted({d["nguon_toc_do"] for d in items}))}
    out["fps_tuong_duong"] = 1000.0 / out["ms_khung_tb"] if out["ms_khung_tb"] and not math.isnan(out["ms_khung_tb"]) else math.nan
    return out


def fmt(v):
    if isinstance(v, float):
        return "" if math.isnan(v) else round(v, 4)
    return v


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("results", nargs="?", default="results/")
    ap.add_argument("--no-plots", action="store_true")
    ap.add_argument("--accuracy-from", choices=["laptop", "pi"], default="laptop",
                    help="lay do chinh xac tu lan chay laptop hay Pi (Pi chi khi chay du khung)")
    a = ap.parse_args()

    rows = load(a.results)
    if not rows:
        raise SystemExit(f"Khong thay summary.csv cua video S* trong {a.results}")
    per = combine(rows, a.accuracy_from)
    configs = sorted({c for _, c in per}, key=lambda c: (c.split("@")[0] != "roi", c.split("@")[0], c))
    videos = sorted({v for v, _ in per})
    total = [summarize([per[(v, c)] for v in videos if (v, c) in per], c) for c in configs]
    scen = []
    for v in videos:
        for c in configs:
            if (v, c) in per:
                scen.append({"kich_ban": v, **summarize([per[(v, c)]], c)})

    out = os.path.join(a.results, f"tong_hop_{datetime.now().strftime('%Y%m%d_%H%M%S')}")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "tong_hop.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(OUT_COLS)
        for r in total:
            w.writerow([fmt(r[c]) for c in OUT_COLS])
    with open(os.path.join(out, "theo_kich_ban.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["kich_ban"] + OUT_COLS)
        for r in scen:
            w.writerow([r["kich_ban"]] + [fmt(r[c]) for c in OUT_COLS])
    try:
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.title = "Tong"
        ws.append(OUT_COLS)
        for r in total:
            ws.append([fmt(r[c]) if fmt(r[c]) != "" else None for c in OUT_COLS])
        ws2 = wb.create_sheet("Theo_kich_ban")
        ws2.append(["kich_ban"] + OUT_COLS)
        for r in scen:
            ws2.append([r["kich_ban"]] + [fmt(r[c]) if fmt(r[c]) != "" else None for c in OUT_COLS])
        wb.save(os.path.join(out, "tong_hop.xlsx"))
    except ImportError:
        print("[CANH BAO] Thieu openpyxl -> bo qua tong_hop.xlsx")

    if not a.no_plots:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        plt.rcParams["font.family"] = ["Segoe UI", "Arial", "DejaVu Sans"]
        fig, (a1, a2) = plt.subplots(1, 2, figsize=(13, 4.5))
        xs, w = np.arange(len(configs)), 0.2
        for k, met in enumerate(["Accuracy", "Precision", "Recall", "F1"]):
            a1.bar(xs + (k - 1.5) * w, [np.nan_to_num(r[met]) for r in total], w, label=met)
        a1.set_xticks(xs, configs, rotation=15); a1.set_ylim(0, 1.05); a1.legend(fontsize=8)
        a1.set_title(f"Độ chính xác – tổng {len(videos)} kịch bản (bản b)")
        bars = a2.bar(xs, [np.nan_to_num(r["fps_tuong_duong"]) for r in total], color="#2b8a3e")
        for b_, r in zip(bars, total):
            a2.text(b_.get_x() + b_.get_width() / 2, b_.get_height(), f"YOLO x{int(r['yolo_goi'])}",
                    ha="center", va="bottom", fontsize=8)
        a2.set_xticks(xs, configs, rotation=15); a2.set_ylabel("FPS tương đương")
        a2.set_title("Tốc độ (ưu tiên số đo trên Raspberry Pi 4)")
        fig.tight_layout(); fig.savefig(os.path.join(out, "tong_hop.png"), dpi=200); plt.close(fig)

        m = np.array([[np.nan_to_num(next((r["F1"] for r in scen if r["kich_ban"] == v and r["config"] == c),
                                          np.nan)) for c in configs] for v in videos])
        fig, ax = plt.subplots(figsize=(1.6 + 1.3 * len(configs), 1.2 + 0.5 * len(videos)))
        im = ax.imshow(m, cmap="RdYlGn", vmin=0, vmax=1)
        for (y, x), v in np.ndenumerate(m):
            ax.text(x, y, f"{v:.3f}", ha="center", va="center", fontsize=9)
        ax.set_xticks(range(len(configs)), configs, rotation=15); ax.set_yticks(range(len(videos)), videos)
        ax.set_title("F1 theo kịch bản (bản b)"); fig.colorbar(im, ax=ax, fraction=0.03)
        fig.tight_layout(); fig.savefig(os.path.join(out, "f1_theo_kich_ban.png"), dpi=200); plt.close(fig)
    print(f"[TONG HOP] {len(videos)} kich ban x {len(configs)} cau hinh -> {out}: {', '.join(sorted(os.listdir(out)))}")


if __name__ == "__main__":
    main()
