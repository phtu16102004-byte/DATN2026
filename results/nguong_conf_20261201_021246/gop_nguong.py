"""Gộp kết quả quét ngưỡng conf: bảng tổng S1..S7 và riêng S3, S4, S6, S7, V1; áp dụng quy tắc chọn đặt trước."""
import csv
import glob
import os
import sys

D = sys.argv[1]
rows = {}
for f in glob.glob(os.path.join(D, "c*", "*", "summary.csv")):
    c = os.path.basename(os.path.dirname(os.path.dirname(f)))[1:]
    for r in csv.DictReader(open(f, encoding="utf-8-sig")):
        if r["ban"] == "b" and r["o"] == "TONG":
            rows[(c, r["config"], r["video"])] = r


def n(r, k):
    try:
        return float(r[k])
    except ValueError:
        return 0.0


def agg(rs):
    s = {k: sum(n(r, k) for r in rs) for k in ["TP", "FP", "FN", "TN", "doan_sai_FP", "doan_sai_FN", "bo_sot",
                                                 "truth_doi", "yolo_goi", "tg_sai_FP_s", "tg_sai_FN_s"]}
    tot = s["TP"] + s["FP"] + s["FN"] + s["TN"]
    p = s["TP"] / (s["TP"] + s["FP"]) if s["TP"] + s["FP"] else float("nan")
    rc = s["TP"] / (s["TP"] + s["FN"]) if s["TP"] + s["FN"] else float("nan")
    s["Acc"] = (s["TP"] + s["TN"]) / tot
    s["F1"] = 2 * p * rc / (p + rc) if s["TP"] else float("nan")
    return s


confs = sorted({k[0] for k in rows})
res = {}
for cfg in ["hybrid2@416_ref", "hybrid2@416"]:
    print(f"\n### {cfg}")
    print("| Pham vi | Nguong | Acc | F1 | doan sai FP/FN | tg sai FP/FN (s) | bo sot | goi YOLO |")
    print("|---|---|---|---|---|---|---|---|")
    for scope, vids in [("Tong S1..S7", [f"S{i}" for i in range(1, 8)]), ("S3", ["S3"]), ("S4", ["S4"]),
                        ("S6", ["S6"]), ("S7", ["S7"]), ("V1", ["V1"])]:
        for c in confs:
            rs = [rows[(c, cfg, v)] for v in vids if (c, cfg, v) in rows]
            if len(rs) != len(vids):
                print(f"| {scope} | {c} | THIEU {len(rs)}/{len(vids)} |")
                continue
            s = agg(rs)
            res[(cfg, scope, c)] = s
            print(f"| {scope} | {c} | {s['Acc']:.4f} | {s['F1']:.4f} | {int(s['doan_sai_FP'])}/{int(s['doan_sai_FN'])} | "
                  f"{s['tg_sai_FP_s']:.1f}/{s['tg_sai_FN_s']:.1f} | {int(s['bo_sot'])}/{int(s['truth_doi'])} | {int(s['yolo_goi'])} |")

# quy tắc chọn (đặt trước)
cfg = "hybrid2@416_ref"
base = "0.85"
ok = []
for c in confs:
    fp3 = res[(cfg, "S3", c)]["doan_sai_FP"]
    fp4 = res[(cfg, "S4", c)]["doan_sai_FP"]
    cond = fp3 <= res[(cfg, "S3", base)]["doan_sai_FP"] and fp4 <= res[(cfg, "S4", base)]["doan_sai_FP"]
    f1 = res[(cfg, "Tong S1..S7", c)]["F1"]
    print(f"[QUY TAC] {c}: F1 tong {f1:.4f} | doan FP S3 {int(fp3)} S4 {int(fp4)} -> {'dat' if cond else 'LOAI'}")
    if cond:
        ok.append((c, f1))
best_f1 = max(f for _, f in ok)
near = [c for c, f in ok if best_f1 - f < 0.005]
print(f"[QUY TAC] F1 cao nhat {best_f1:.4f}; cac nguong chenh < 0.005: {near} -> chon {max(near, key=float)}")
