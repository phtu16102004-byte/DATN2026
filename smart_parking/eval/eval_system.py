"""
eval_system.py - Đánh giá toàn hệ thống theo kịch bản (chạy trên laptop, sau khi chép timing.csv + parking.db từ Pi)
  So system_test/kich_ban.csv với timing.csv (+ parking.db): mỗi lượt kịch bản ghép với dòng cổng kế tiếp cùng cổng
  (bỏ các dòng trước --from và các dòng có thoi_gian trong --skip). Dòng bo_qua ngay sau lượt thuộc về lượt đó.
  Chỉ tiêu: % lượt đúng kết quả (vào/ra/từ chối + lý do), % đúng biển số, % đúng nguồn ALPR, % đúng ô, % phí đúng,
  thời gian cảm biến -> mở cổng (TB, P95, max) tách nhóm bình thường / có sự cố.
Chạy: python eval_system.py --timing system_test/timing.csv --db system_test/parking.db
          [--kich-ban system_test/kich_ban.csv] [--from "2026-12-02 21:53:00"] [--skip "2026-12-02 21:52:52.676,..."]
"""
import argparse
import csv
import math
import os
import sqlite3
import sys
from datetime import datetime

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "smart_parking", "pi"))
import pi_config as cfg  # noqa: E402

GATE_RESULTS = ("vao", "ra", "tu_choi")
EXCLUDE_PLATE_FAULTS = ("che_bien",)        # lượt cố ý che biển: không tính % đúng biển số
FEE_TOLERANCE = 0                            # VNĐ, chênh lệch phí cho phép


def read_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def ts(s):
    return datetime.strptime(s[:23], "%Y-%m-%d %H:%M:%S.%f") if "." in s else datetime.strptime(s, "%Y-%m-%d %H:%M:%S")


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return math.nan


def stats(vals):
    v = np.array([x for x in vals if not math.isnan(x)])
    if not v.size:
        return {"n": 0, "tb": math.nan, "p95": math.nan, "max": math.nan}
    return {"n": int(v.size), "tb": float(v.mean()), "p95": float(np.percentile(v, 95)), "max": float(v.max())}


def expected_fee(t_in, t_out):
    billable = max(0.0, (t_out - t_in) / 60.0 - cfg.FREE_MINUTES)
    return int(math.ceil(billable)) * cfg.FEE_PER_MINUTE


def align(plan, rows):
    """Ghép từng lượt kịch bản với dòng cổng kế tiếp cùng cổng; trả về {luot: (dòng chính, [dòng bo_qua])}, dòng thừa."""
    gate_rows = [r for r in rows if r["cong"] in ("in", "out")]
    used, out, i = set(), {}, 0
    for p in plan:
        while i < len(gate_rows) and (gate_rows[i]["cong"] != p["cong"] or gate_rows[i]["ket_qua"] not in GATE_RESULTS):
            i += 1
        if i >= len(gate_rows):
            out[p["luot"]] = (None, [])
            continue
        main = gate_rows[i]
        used.add(id(main))
        extra = []
        j = i + 1
        while j < len(gate_rows) and gate_rows[j]["ket_qua"] == "bo_qua" and gate_rows[j]["cong"] == p["cong"]:
            extra.append(gate_rows[j])
            used.add(id(gate_rows[j]))
            j += 1
        out[p["luot"]] = (main, extra)
        i = j
    leftover = [r for r in gate_rows if id(r) not in used]
    return out, leftover


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kich-ban", default=os.path.join(ROOT, "system_test", "kich_ban.csv"))
    ap.add_argument("--timing", required=True)
    ap.add_argument("--db", default=None, help="parking.db cua buoi thu (de kiem tra phi)")
    ap.add_argument("--from", dest="t_from", default=None, help="bo cac dong truoc thoi diem nay")
    ap.add_argument("--skip", default="", help="thoi_gian (dung nhu trong timing.csv) cac dong bo qua, phan cach dau phay")
    ap.add_argument("--out", default=os.path.join(ROOT, "results"))
    a = ap.parse_args()

    plan = read_csv(a.kich_ban)
    rows = read_csv(a.timing)
    skip = {s.strip() for s in a.skip.split(",") if s.strip()}
    if a.t_from:
        t0 = ts(a.t_from)
        rows = [r for r in rows if ts(r["thoi_gian"]) >= t0]
    rows = [r for r in rows if r["thoi_gian"] not in skip]
    aligned, leftover = align(plan, rows)
    slot_rows = [r for r in rows if r["ket_qua"] == "gan_o"]

    sessions = []
    if a.db and os.path.exists(a.db):
        con = sqlite3.connect(a.db)
        sessions = con.execute("SELECT plate, t_in, t_out, fee FROM sessions ORDER BY id").fetchall()
        con.close()

    detail = []
    for p in plan:
        main_row, extra = aligned[p["luot"]]
        exp_res = p["ky_vong_ket_qua"]
        d = {"luot": p["luot"], "cong": p["cong"], "xe": p["xe"], "su_co": p["su_co"] or "",
             "ky_vong": exp_res + (f" ({p['ky_vong_ly_do']})" if p["ky_vong_ly_do"] else ""),
             "thuc_te": "", "dung_ket_qua": False, "bien_ky_vong": p["bien_so"], "bien_doc": "",
             "dung_bien": "", "nguon_ky_vong": p["ky_vong_nguon"], "nguon": "", "dung_nguon": "",
             "o_ky_vong": p["o"], "o_gan": "", "dung_o": "", "phi": "", "phi_ky_vong": "", "dung_phi": "",
             "so_lan_doc": "", "ms_on_dinh": math.nan, "ms_nhan_dien": math.nan, "ms_den_mo_cong": math.nan,
             "ms_tong": math.nan, "thoi_gian": ""}
        if main_row is None:
            d["thuc_te"] = "KHONG CO DONG"
            detail.append(d)
            continue
        r = main_row
        d.update(thoi_gian=r["thoi_gian"], bien_doc=r["bien_so"], nguon=r["nguon_alpr"], so_lan_doc=r["so_lan_doc"],
                 ms_on_dinh=num(r["ms_on_dinh"]), ms_nhan_dien=num(r["ms_nhan_dien"]),
                 ms_den_mo_cong=num(r["ms_den_mo_cong"]), ms_tong=num(r["ms_tong"]))
        d["thuc_te"] = r["ket_qua"] + (f" ({r['ly_do']})" if r["ly_do"] else "") + (" + bo_qua" if extra else "")
        if exp_res == "vao+bo_qua":
            d["dung_ket_qua"] = r["ket_qua"] == "vao" and bool(extra)
        else:
            d["dung_ket_qua"] = r["ket_qua"] == exp_res and (not p["ky_vong_ly_do"] or r["ly_do"] == p["ky_vong_ly_do"])
        if p["su_co"] not in EXCLUDE_PLATE_FAULTS:
            d["dung_bien"] = r["bien_so"] == p["bien_so"]
        if p["ky_vong_nguon"]:
            d["dung_nguon"] = r["nguon_alpr"] == p["ky_vong_nguon"]
        if p["o"] and r["ket_qua"] == "vao":
            t_v = ts(r["thoi_gian"])
            g = next((s for s in slot_rows if s["bien_so"] == r["bien_so"] and ts(s["thoi_gian"]) >= t_v.replace(microsecond=0)
                      or (s["bien_so"] == r["bien_so"] and abs((ts(s["thoi_gian"]) - t_v).total_seconds()) < 15)), None)
            d["o_gan"] = g["o"] if g else "CHUA GAN"
            d["dung_o"] = bool(g) and g["o"] == p["o"]
        if r["ket_qua"] == "ra":
            d["phi"] = r["phi"]
            s = next((s for s in sessions if s[0] == r["bien_so"] and s[2] is not None
                      and abs(s[2] - ts(r["thoi_gian"]).timestamp()) < 60), None)
            if s:
                d["phi_ky_vong"] = expected_fee(s[1], s[2])
                d["dung_phi"] = abs(int(num(r["phi"])) - d["phi_ky_vong"]) <= FEE_TOLERANCE and s[3] == d["phi_ky_vong"]
        detail.append(d)

    def pct(key):
        v = [d[key] for d in detail if d[key] != ""]
        return (sum(bool(x) for x in v) / len(v) if v else math.nan), len(v)

    summary = []
    for key, name in [("dung_ket_qua", "luot dung ket qua"), ("dung_bien", "dung bien so"), ("dung_nguon", "dung nguon ALPR"),
                      ("dung_o", "dung o do"), ("dung_phi", "phi dung")]:
        p_, n_ = pct(key)
        summary.append({"chi_so": name, "ti_le": p_, "so_luot": n_})
    groups = {"tat ca": detail, "binh thuong": [d for d in detail if not d["su_co"]],
              "co su co": [d for d in detail if d["su_co"]]}
    for gname, items in groups.items():
        opened = [d["ms_den_mo_cong"] for d in items if d["thuc_te"].startswith(("vao", "ra"))]
        st = stats(opened)
        summary.append({"chi_so": f"cam bien -> mo cong ({gname}) ms TB/P95/max",
                        "ti_le": f"{st['tb']:.0f} / {st['p95']:.0f} / {st['max']:.0f}", "so_luot": st["n"]})
    for src in ("server", "local"):
        st = stats([d["ms_nhan_dien"] for d in detail if d["nguon"] == src])
        summary.append({"chi_so": f"nhan dien ({src}) ms TB/P95/max",
                        "ti_le": f"{st['tb']:.0f} / {st['p95']:.0f} / {st['max']:.0f}", "so_luot": st["n"]})

    out = os.path.join(a.out, f"system_{datetime.now().strftime('%Y%m%d_%H%M%S')}")
    os.makedirs(out, exist_ok=True)
    for name, data in [("chi_tiet.csv", detail), ("tong_hop.csv", summary)]:
        with open(os.path.join(out, name), "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=list(data[0].keys()))
            w.writeheader()
            w.writerows(data)
    if leftover:
        with open(os.path.join(out, "dong_thua.csv"), "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=list(leftover[0].keys()))
            w.writeheader()
            w.writerows(leftover)
    try:
        from openpyxl import Workbook
        wb = Workbook()
        wb.remove(wb.active)
        for title, data in [("Tong_hop", summary), ("Chi_tiet", detail), ("Dong_thua", leftover or [{"": ""}])]:
            ws = wb.create_sheet(title)
            ws.append(list(data[0].keys()))
            for r in data:
                ws.append([None if isinstance(v, float) and math.isnan(v) else v for v in r.values()])
        wb.save(os.path.join(out, "system.xlsx"))
    except ImportError:
        print("[CANH BAO] Thieu openpyxl -> bo qua system.xlsx")
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        plt.rcParams["font.family"] = ["Segoe UI", "Arial", "DejaVu Sans"]
        fig, ax = plt.subplots(figsize=(10, 4.5))
        xs = np.arange(len(detail))
        on = [0 if math.isnan(d["ms_on_dinh"]) else d["ms_on_dinh"] for d in detail]
        nd = [0 if math.isnan(d["ms_nhan_dien"]) else d["ms_nhan_dien"] for d in detail]
        rest = [0 if math.isnan(d["ms_den_mo_cong"]) else max(0, d["ms_den_mo_cong"] - o - n)
                for d, o, n in zip(detail, on, nd)]
        ax.bar(xs, on, label="chờ ổn định cảm biến")
        ax.bar(xs, nd, bottom=on, label="nhận diện biển số")
        ax.bar(xs, rest, bottom=np.add(on, nd), label="còn lại đến lệnh mở cổng")
        for x, d in zip(xs, detail):
            if d["su_co"]:
                ax.text(x, ax.get_ylim()[1] * 0.02, "!", ha="center", color="red")
        ax.set_xticks(xs, [d["luot"] for d in detail])
        ax.set_xlabel("Lượt (\"!\" = có sự cố; từ chối không có phần mở cổng)"); ax.set_ylabel("ms")
        ax.set_title("Thời gian từ cảm biến đến lệnh mở cổng theo lượt")
        ax.legend(fontsize=8); fig.tight_layout()
        fig.savefig(os.path.join(out, "thoi_gian_theo_luot.png"), dpi=200); plt.close(fig)
    except ImportError:
        pass
    for s in summary:
        v = s["ti_le"]
        print(f"[SYSTEM] {s['chi_so']}: {v if isinstance(v, str) else f'{v:.1%}'} (n={s['so_luot']})")
    if leftover:
        print(f"[SYSTEM] {len(leftover)} dong timing khong ghep duoc voi luot nao -> dong_thua.csv")
    print(f"[SYSTEM] Da xuat -> {out}")


if __name__ == "__main__":
    main()
