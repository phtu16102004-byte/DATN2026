# Hệ thống giám sát và quản lý bãi đỗ xe thông minh sử dụng Raspberry Pi 4

Đồ án tốt nghiệp 2026.

- **Sinh viên thực hiện:** Phạm Đức Tú, Trần Văn Vui
- **Giảng viên hướng dẫn:** Đinh Quang Ngọc

Hệ thống chạy trên sa bàn có 6 ô đỗ (A1–A3, B1–B3), gồm các chức năng:
- Nhận diện biển số ở cổng vào và cổng ra, mở barrier tự động và tính phí theo thời gian đỗ.
- Theo dõi trạng thái từng ô đỗ bằng một camera nhìn từ trên xuống.
- Hiển thị toàn bộ trạng thái trên một dashboard web.

## Kiến trúc

```
                 Mobile Hotspot (Wi-Fi)
 ┌──────────────────────────────┐          ┌─────────────────────────────┐
 │ Raspberry Pi 4               │  HTTP    │ Laptop (GPU)                │
 │                              │ ───────► │ server_alpr.py  :5000       │
 │ pi_gate.py        :8000      │  ảnh     │  YOLOv8 (best.pt) + EasyOCR │
 │  - cảm biến IR vào / ra      │ ◄─────── │  -> biển số                 │
 │  - servo barrier vào / ra    │  biển số └─────────────────────────────┘
 │  - camera cổng vào, cổng ra  │
 │  - LocalALPR dự phòng        │  (mất laptop -> tự nhận diện trên Pi)
 │  - SQLite, tính phí,         │
 │    dashboard web             │
 │        ▲ GET /slots          │
 │ parking_hybrid.py :5001      │
 │  - camera nhìn từ trên xuống │
 │  - trừ nền theo vùng ô (ROI) │
 │    + YOLO (best_car.pt)      │
 └──────────────────────────────┘
```

- **3 camera USB:** cổng vào, cổng ra và camera nhìn từ trên xuống. Camera được nhận theo cổng USB cố định (`/dev/v4l/by-path`).
- **2 cảm biến hồng ngoại FC-51** và **2 servo barrier** nối vào GPIO của Pi.
- `pi_gate.py` có 3 chế độ nhận diện biển số:
  - `server`: gửi ảnh lên laptop;
  - `local`: nhận diện ngay trên Pi;
  - `auto`: dùng laptop, khi laptop lỗi thì chuyển sang Pi.

## Cấu trúc thư mục

| Thư mục / file | Vai trò |
|---|---|
| `smart_parking/pi/` | Mã chạy trên Raspberry Pi: `pi_gate.py` (cổng, nhận diện biển số, phí, dashboard), `parking_hybrid.py` và `parking_slots.py` (phát hiện ô đỗ), `record_video.py` (quay video đánh giá), `pi_config.py` (cấu hình), `best_car.pt` (mô hình phát hiện xe) |
| `smart_parking/server_alpr.py` | Server nhận diện biển số chạy trên laptop |
| `smart_parking/best.pt` | Mô hình YOLOv8n phát hiện biển số Việt Nam |
| `smart_parking/eval/` | Công cụ đánh giá: ghi nhãn (`label_truth.py`, `label_boxes.py`), đánh giá ô đỗ (`eval_slots.py`, `tong_hop.py`), đánh giá mô hình (`eval_model.py`), biển số (`gom_anh.py`, `eval_plates.py`), toàn hệ thống (`eval_system.py`) |
| `smart_parking/eval/data_test/` | Tập kiểm tra độc lập cho mô hình phát hiện xe: 100 ảnh, 201 khung xe gán nhãn tay |
| `truth/` | Nhãn trạng thái thực tế của 6 ô theo thời gian cho các video S1–S7 và V1 |
| `plates_test/` | 34 ảnh biển số của buổi thử 20 lượt và nhãn `truth.csv` |
| `system_test/` | Kịch bản thử 20 lượt (`kich_ban.csv`), kết quả (`ket_qua_20_luot.md`, `1F_ket_qua.md`), bằng chứng buổi thử (`buoi_20_luot_0212/`) |
| `results/` | Kết quả đánh giá: mô hình (`model_*`), quét ngưỡng (`nguong_conf_*`), biển số (`plates_*`) |
| `ket_qua_train/` | Kết quả huấn luyện mô hình biển số (Colab): `results.csv`, các đường cong, ma trận nhầm lẫn |
| `MOI_TRUONG_THU_NGHIEM.md` | Mô tả phần cứng, phần mềm, mạng dùng khi thử nghiệm |
| `CLAUDE.md` | Ghi chú kỹ thuật của dự án dùng cho trợ lý AI (xem mục Công cụ hỗ trợ) |

## Cách chạy

**Trên laptop** (thư mục `smart_parking`):
```
pip install -r requirements.txt
python server_alpr.py                       # server nhận diện biển số, cổng 5000
```

**Trên Raspberry Pi** (thư mục `smart_parking` trên Pi, chứa các file của `smart_parking/pi/`):
```
python parking_hybrid.py calibrate --source 0              # 1 lần: bãi trống, bấm 4 góc sa bàn
python parking_hybrid.py slots --source 0 --board 50x46    # 1 lần: chọn 6 ô
python -u parking_hybrid.py monitor --serve --no-gui       # theo dõi ô đỗ, web hiệu chỉnh tại :5001
GPIOZERO_PIN_FACTORY=lgpio python -u pi_gate.py --alpr auto   # cổng + dashboard tại :8000
```
Sửa địa chỉ laptop (`SERVER_URL`) và chân GPIO trong `pi_config.py`.

Chạy giả lập trên máy tính, không cần phần cứng: `python pi_gate.py --sim`, sau đó gõ `in anh.jpg` hoặc `out anh.jpg`.

**Đánh giá** (chạy từ thư mục gốc repo), ví dụ:
```
python smart_parking/eval/eval_slots.py --video videos/S2.mp4 --truth truth/truth_S2.csv --model smart_parking/pi/best_car.pt
python smart_parking/eval/eval_model.py                    # mô hình phát hiện xe trên data_test
python smart_parking/eval/eval_plates.py --engine server   # biển số trên plates_test (cần server_alpr.py đang chạy)
python smart_parking/eval/eval_system.py --timing system_test/buoi_20_luot_0212/timing.csv --db system_test/buoi_20_luot_0212/parking_buoi_thu.db
```

## Kết quả đánh giá chính

**1. Phát hiện trạng thái ô đỗ** (7 video kịch bản S1–S7, 32 lần xe vào/ra ô).
- Độ chính xác tính trên mọi khung hình, trừ ±2 s quanh lúc xe vào/ra ô.
- Độ chính xác và tốc độ đều đo trên Raspberry Pi 4.
- Cột "Phương pháp": ROI = chỉ trừ nền theo vùng ô; YOLO = chạy YOLO trên mọi khung.

| Phương pháp | Accuracy | Precision | Recall | F1 | Bỏ sót | FPS trên Pi |
|---|---|---|---|---|---|---|
| ROI | 0.948 | 0.832 | 0.992 | 0.905 | 3/32 | 84.6 |
| YOLO (imgsz 416) | 0.989 | 1.000 | 0.955 | 0.977 | 1/32 | 1.9 |
| ROI + YOLO (hybrid) | 0.985 | 0.953 | 0.989 | 0.970 | 4/32 | 46.1 |
| **ROI + YOLO + kiểm tra ô mập mờ (hệ thống cuối)** | **0.990** | **0.982** | **0.978** | **0.980** | 3/32 | **44.2** |

- Hàng ROI, hybrid và hệ thống cuối dùng ảnh nền chụp lúc bãi trống.
- Hàng YOLO: độ chính xác đo trên laptop, tốc độ đo trên Pi.
- Nguồn số liệu bảng trên: [`results/tong_hop_20261201_013415/`](results/tong_hop_20261201_013415/) (`tong_hop.csv`, `theo_kich_ban.csv`, `tong_hop.xlsx`).
- So sánh trước và sau cải tiến "kiểm tra ô mập mờ" (số liệu laptop): [`results/tong_hop_20261201_002106/`](results/tong_hop_20261201_002106/).
- Video kiểm chứng V1 (quay sau, có đổi ánh sáng): hệ thống cuối đạt Accuracy 0.9996, F1 0.9994, không bỏ sót.
  - Số liệu chính thức: [`results/V1_20261201_005138/`](results/V1_20261201_005138/), cách lấy ảnh nền ghi trong `GHI_CHU.md`.
  - Kết quả sau khi sửa lỗi B3, chỉ để tham khảo: [`results/V1_20261201_020207/`](results/V1_20261201_020207/).
- Ngưỡng confidence 0.85 được giữ nguyên, chọn theo quy tắc đặt trước khi xem kết quả quét ngưỡng: [`results/nguong_conf_20261201_021246/`](results/nguong_conf_20261201_021246/) (`ket_qua_gop.md`).
- Nhãn trạng thái thực tế: [`truth/`](truth/).

**2. Mô hình phát hiện xe `best_car.pt`** trên tập kiểm tra độc lập `data_test` (100 ảnh, imgsz 416):

| | Precision | Recall | mAP50 | mAP50-95 |
|---|---|---|---|---|
| Validation lúc huấn luyện | 0.999 | 0.988 | 0.995 | 0.892 |
| Tập kiểm tra độc lập | 0.963 | 0.965 | 0.982 | 0.601 |

Kết quả chi tiết (đường PR, ma trận nhầm lẫn, P/R/F1 theo ngưỡng, danh sách ảnh lỗi): [`results/model_20261201_020830/`](results/model_20261201_020830/). Tập kiểm tra: [`smart_parking/eval/data_test/`](smart_parking/eval/data_test/).

**3. Mô hình biển số `best.pt`**, kết quả huấn luyện (epoch 50): P 0.985, R 0.990, mAP50 0.993, mAP50-95 0.901. Nguồn: [`ket_qua_train/content/runs/detect/runs/plate/`](ket_qua_train/content/runs/detect/runs/plate/) (`results.csv`).

**4. Nhận diện biển số** trên 31 ảnh của buổi thử, 6 biển khác nhau:

| Nơi chạy | Phát hiện vùng biển | Đúng toàn biển | Đúng ký tự | Thời gian TB / P95 |
|---|---|---|---|---|
| Laptop (server, GPU) | 100 % | 96.8 % | 99.3 % | 0.66 / 0.78 s |
| Raspberry Pi 4 (LocalALPR) | 100 % | 96.8 % | 99.6 % | 4.6 / 8.0 s |

Nguồn số liệu:
- Laptop: [`results/plates_server_DESKTOP-R7GDRLA_20261202_222154/`](results/plates_server_DESKTOP-R7GDRLA_20261202_222154/).
- Raspberry Pi: [`results/plates_pi_raspberrypi_20261202_222504/`](results/plates_pi_raspberrypi_20261202_222504/).
- Ảnh và nhãn: [`plates_test/`](plates_test/).

**5. Thử toàn hệ thống: 20 lượt xe theo kịch bản**, gồm các tình huống tắt laptop, dừng dịch vụ ô đỗ, thao tác sai và che biển số. Kết quả đúng 100 % ở cả 5 tiêu chí: kết quả từng lượt, biển số, nguồn nhận diện, ô đỗ và phí.

| Thời gian từ cảm biến đến lúc mở barrier | TB | P95 | Lớn nhất |
|---|---|---|---|
| Bình thường (nhận diện trên laptop) | 2.64 s | 2.78 s | 2.82 s |
| Có sự cố (gồm lượt nhận diện trên Pi) | 4.47 s | 8.76 s | 9.20 s |

Nguồn số liệu:
- Kết quả từng lượt và các hạn chế ghi nhận: [`system_test/ket_qua_20_luot.md`](system_test/ket_qua_20_luot.md).
- Bảng tính từ `eval_system.py`: [`results/system_20261202_221606/`](results/system_20261202_221606/).
- Dữ liệu gốc của buổi thử (`timing.csv`, `parking.db`, log): [`system_test/buoi_20_luot_0212/`](system_test/buoi_20_luot_0212/).

## Công cụ hỗ trợ

Nhóm sử dụng trợ lý AI (Claude) để hỗ trợ lập trình một phần mã nguồn, chủ yếu là các công cụ đánh giá và việc sửa lỗi, và hỗ trợ trình bày tài liệu. Ghi chú kỹ thuật dùng cho trợ lý AI nằm trong `CLAUDE.md`.

Nhóm tự thực hiện các phần sau:
- thiết kế hệ thống;
- làm phần cứng và sa bàn;
- thu thập và gán nhãn dữ liệu;
- huấn luyện mô hình;
- thực hiện các thí nghiệm;
- đưa ra các quyết định kỹ thuật.

## Ghi chú

- Ảnh huấn luyện mô hình (`cho_trong/`, `smart_parking/dataset/`) và các video đánh giá (`videos/`) không đưa lên git vì dung lượng lớn. Nhóm có thể cung cấp khi cần.
- `smart_parking/pi_tren_pi/` là bản lưu mã đang chạy trên Pi ngày 29/11, chỉ dùng để đối chiếu.
- `test_laptop.py`, `test_yolo_nano.py` và `slot_model.pt` là các thử nghiệm ban đầu, không dùng trong hệ thống cuối.
