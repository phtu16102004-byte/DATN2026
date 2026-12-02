"""
gom_anh.py - Gom ảnh của mọi lần đọc biển số trong một buổi thử vào plates_test/ + tạo plates_test/truth.csv (chạy trên laptop)
  Đầu vào (chép từ Pi): eval_alpr_log.csv (chỉ các dòng của buổi thử), thư mục debug/ tương ứng, timing.csv của buổi thử,
  system_test/kich_ban.csv.
  - Mỗi dòng log -> 1 ảnh. Ảnh _full trong debug/ đã bị vẽ khung xanh quanh biển: khôi phục ảnh gốc bằng cách dán ảnh _crop
    (cắt từ ảnh gốc, không có khung) về đúng chỗ rồi inpaint phần viền xanh còn lại. Ảnh _miss là ảnh gốc, chép nguyên.
  - Ghép ảnh với lượt kịch bản: thời điểm ảnh (tên file = epoch ms) nằm trong khoảng xử lý của một dòng timing.csv; dòng
    timing ghép với lượt như eval_system.align; dòng thừa (từ chối lặp) thuộc lượt gần nhất trước đó cùng cổng.
  - truth.csv: bien_that lấy từ kich_ban.csv; lượt có su_co che_bien -> danh_gia = 0 (loại khỏi đánh giá).
Chạy: python gom_anh.py --src plates_test/nguon_buoi_0212 --timing system_test/buoi_20_luot_0212/timing.csv
          [--timing-them .../timing_luot1_nham_215221.csv --bien-them 99H142121] [--from "2026-12-02 21:53:00"]
"""
import argparse
import csv
import os
import re
import sys

import cv2
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, HERE)
import eval_system as ES  # noqa: E402

GREEN_MIN_G, GREEN_MAX_RB = 170, 110      # điểm ảnh "xanh lá" của khung vẽ (sau nén JPEG)
INPAINT_RADIUS = 3
MATCH_PAD_S = 1.0                         # giây, nới khoảng xử lý của dòng timing khi ghép ảnh
EXCLUDE_FAULTS = ("che_bien",)


def link_name(cell):
    m = re.search(r'HYPERLINK\("([^"]+)"', cell or "")
    return os.path.basename(m.group(1)) if m else ""


def restore(full_path, crop_path):
    """Khôi phục ảnh gốc từ ảnh có vẽ khung xanh + ảnh cắt biển (cắt từ ảnh gốc)."""
    full = cv2.imread(full_path)
    crop = cv2.imread(crop_path) if crop_path and os.path.exists(crop_path) else None
    b, g, r = cv2.split(full.astype(np.int16))
    green = ((g >= GREEN_MIN_G) & (r <= GREEN_MAX_RB) & (b <= GREEN_MAX_RB)).astype(np.uint8)
    out = full.copy()
    if crop is not None and green.any():
        ys, xs = np.nonzero(green)
        h, w = crop.shape[:2]
        best, pos = None, None
        for dy in range(-3, 4):                       # dò vị trí dán ảnh cắt khớp nhất quanh góc trên trái của khung
            for dx in range(-3, 4):
                y0, x0 = ys.min() + dy, xs.min() + dx
                if y0 < 0 or x0 < 0 or y0 + h > full.shape[0] or x0 + w > full.shape[1]:
                    continue
                reg = full[y0:y0 + h, x0:x0 + w].astype(np.int16)
                keep = green[y0:y0 + h, x0:x0 + w] == 0
                err = np.abs(reg - crop.astype(np.int16))[keep].mean() if keep.any() else 1e9
                if best is None or err < best:
                    best, pos = err, (y0, x0)
        if pos:
            y0, x0 = pos
            out[y0:y0 + h, x0:x0 + w] = crop
            green[y0:y0 + h, x0:x0 + w] = 0
    mask = cv2.dilate(green * 255, np.ones((3, 3), np.uint8))
    if mask.any():
        out = cv2.inpaint(out, mask, INPAINT_RADIUS, cv2.INPAINT_TELEA)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True, help="thu muc chua eval_alpr_log.csv va debug/ cua buoi thu")
    ap.add_argument("--timing", required=True)
    ap.add_argument("--timing-them", default=None, help="timing.csv khac cua buoi thu (vd lan chay bi huy)")
    ap.add_argument("--bien-them", default="", help="bien that cho anh khong thuoc luot nao (truoc --from / timing-them)")
    ap.add_argument("--kich-ban", default=os.path.join(ROOT, "system_test", "kich_ban.csv"))
    ap.add_argument("--from", dest="t_from", default=None)
    ap.add_argument("--out", default=os.path.join(ROOT, "plates_test"))
    a = ap.parse_args()

    plan = ES.read_csv(a.kich_ban)
    by_luot = {p["luot"]: p for p in plan}
    rows = ES.read_csv(a.timing)
    t0 = ES.ts(a.t_from) if a.t_from else None
    main_rows = [r for r in rows if not t0 or ES.ts(r["thoi_gian"]) >= t0]
    aligned, leftover = ES.align(plan, main_rows)
    luot_of = {}
    for luot, (m, extra) in aligned.items():
        for r in ([m] if m else []) + extra:
            luot_of[id(r)] = luot
    gate_rows = [r for r in main_rows if r["cong"] in ("in", "out")]
    last = {}
    for r in gate_rows:                                   # dòng thừa: thuộc lượt gần nhất trước đó cùng cổng
        if id(r) in luot_of:
            last[r["cong"]] = luot_of[id(r)]
        elif r["cong"] in last:
            luot_of[id(r)] = last[r["cong"]]
    other = [r for r in rows if r not in main_rows]
    if a.timing_them:
        other += ES.read_csv(a.timing_them)

    def window(r):
        end = ES.ts(r["thoi_gian"]).timestamp()
        tot = ES.num(r["ms_tong"]) / 1000.0
        return end - (0 if np.isnan(tot) else tot) - MATCH_PAD_S, end + MATCH_PAD_S

    cand = [(r, *window(r)) for r in gate_rows + [x for x in other if x["cong"] in ("in", "out")]]

    log = ES.read_csv(os.path.join(a.src, "eval_alpr_log.csv"))
    img_dir = os.path.join(a.out, "images")
    os.makedirs(img_dir, exist_ok=True)
    out_rows, count = [], {}
    for lr in log:
        keys = list(lr.keys())
        full_name, crop_name = link_name(lr[keys[1]]), link_name(lr[keys[2]])
        if not full_name:
            continue
        t_img = int(full_name.split("_")[0]) / 1000.0
        hit = next((r for r, lo, hi in cand if lo <= t_img <= hi), None)
        luot = luot_of.get(id(hit), "") if hit is not None else ""
        if luot:
            p = by_luot[luot]
            truth, use = p["bien_so"], 0 if p["su_co"] in EXCLUDE_FAULTS else 1
            note = p["su_co"]
        else:
            truth, use, note = a.bien_them, 1 if a.bien_them else 0, "ngoai kich ban / lan chay huy"
        cong = hit["cong"] if hit is not None else "?"
        k = count.get((luot, cong), 0) + 1
        count[(luot, cong)] = k
        name = f"L{luot or 'x'}_{cong}_{k}.jpg"
        full_path = os.path.join(a.src, "debug", full_name)
        if full_name.endswith("_miss.jpg"):
            img = cv2.imread(full_path)
        else:
            img = restore(full_path, os.path.join(a.src, "debug", crop_name))
        cv2.imwrite(os.path.join(img_dir, name), img, [cv2.IMWRITE_JPEG_QUALITY, 95])
        out_rows.append({"file": f"images/{name}", "luot": luot or "", "cong": cong, "bien_that": truth,
                         "danh_gia": use, "nguon_luc_thu": lr[keys[9]], "doc_luc_thu": lr[keys[3]],
                         "anh_goc_debug": full_name, "ghi_chu": note})
    with open(os.path.join(a.out, "truth.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=list(out_rows[0].keys()))
        w.writeheader()
        w.writerows(out_rows)
    used = [r for r in out_rows if r["danh_gia"] == 1]
    print(f"[GOM] {len(out_rows)} anh -> {img_dir}; dung de danh gia {len(used)}, "
          f"{len({r['bien_that'] for r in used})} bien khac nhau; khong ghep duoc luot: "
          f"{sum(1 for r in out_rows if not r['luot'])}")


if __name__ == "__main__":
    main()
