# Hệ thống giám sát và quản lý bãi đỗ xe thông minh sử dụng Raspberry Pi 4

Đồ án tốt nghiệp. Sa bàn 6 ô đỗ: A1, A2, A3 (hàng trên) và B1, B2, B3 (hàng dưới).
Cổng vào/ra có cảm biến hồng ngoại + servo barrier + camera đọc biển số; 1 camera nhìn từ trên xuống theo dõi ô đỗ.

## Cấu trúc thư mục
```
smart_parking/
  pi/                     # CODE CHẠY TRÊN RASPBERRY PI 4
    pi_config.py          # cấu hình Pi: mạng, GPIO, camera, phí, thời gian
    pi_gate.py            # điều khiển cổng + ALPR cục bộ (LocalALPR) + SQLite + dashboard web :8000
    parking_slots.py      # phát hiện 6 ô bằng ROI/trừ nền (roi-only) + web hiệu chỉnh :5001
    parking_hybrid.py     # ROI + YOLO (best_car.pt) xác nhận ô; import parking_slots
    best_car.pt           # YOLO phát hiện xe mô hình (ảnh top-down)
  server_alpr.py          # Flask server nhận diện biển số chạy trên laptop :5000 (kiến trúc cũ / thử nghiệm)
  pi_client_test.py       # gửi 1 ảnh tới server_alpr để thử
  test_laptop.py          # thử slot_model.pt bằng webcam; test_yolo_nano.py: thử yolov8n.pt
  best.pt                 # YOLOv8n phát hiện biển số VN (= ket_qua_train/.../weights/best.pt)
  slot_model.pt           # mô hình xe đời trước (chỉ dùng trong test_laptop.py)
  yolov8n.pt              # YOLOv8n COCO gốc
  calib.json              # 4 góc sa bàn (có thể từ phiên bản cũ 600x400)
  dataset/ (109 ảnh top_*.jpg, chưa nhãn), debug/ (ảnh _crop/_full), test/ (ảnh thử)
cho_trong/                # công cụ thu ảnh/gán nhãn/train xe: capture.py, autolabel.py, train.py, predict.py
                          # raw/images: 303 ảnh; split_dataset.py hiện trùng nội dung autolabel.py
ket_qua_train/content/runs/detect/runs/plate/   # kết quả train biển số (Colab): args.yaml, results.csv, weights/
videos/ truth/ results/ plates_test/ system_test/   # thư mục đánh giá (xem README.md trong từng thư mục)
code/                     # rỗng
```
Bị .gitignore: venv/, __pycache__/, cho_trong/, dataset/, debug/, nội dung videos/ results/ plates_test/ system_test/, *.db, eval_alpr_log.csv.

## Mô hình
| File | Mục đích | Nạp ở |
|---|---|---|
| best.pt | phát hiện biển số (lớp tên chứa "long" = biển 1 dòng) | `pi_gate.py` LocalALPR (`--model`), `server_alpr.py` (`MODEL_PATH`) |
| EasyOCR `["en"]` | đọc ký tự | `pi_gate.py`, `server_alpr.py` |
| pi/best_car.pt | phát hiện xe trên ảnh top-down | `parking_hybrid.py` `load_detector` (`--model`) |
| slot_model.pt, yolov8n.pt | thử nghiệm | `test_laptop.py`, `test_yolo_nano.py` |

Kết quả train biển số (epoch 50): P 0.985, R 0.990, mAP50 0.993, mAP50-95 0.901.

## Kết nối giữa các khối
- **pi_gate.py** (Pi, cổng `DASHBOARD_PORT`=8000) tự nhận diện biển số trên Pi; luồng nền gọi
  `GET SLOTS_URL` (http://127.0.0.1:5001/slots) mỗi 1 s để lấy trạng thái ô.
  - `GET /` dashboard; `GET /api/state` → `{mode, count_inside, total, free, snap_in_v, snap_out_v,
    plate_in, plate_out, info:{time_in, time_out, duration, fee, status_msg, status_ok}, gate:{in,out}, slots:{A1:{occupied, plate}}}`
  - `GET /snap/<in|out>` (JPEG), `GET /video_feed/<in|out>` (MJPEG)
  - `POST /api/mode/<auto|manual>`, `POST /api/trigger/<in|out>`
  - SQLite `parking.db`, bảng `sessions(id, plate, t_in, t_out, fee)`; log `eval_alpr_log.csv`, ảnh `debug/`.
- **parking_slots.py / parking_hybrid.py** (Pi, cổng 5001, chỉ khi `--serve`):
  - `GET /slots` → `{mode:"roi-only"|"hybrid", slots:{A1:{occupied, pending, ratio}}, free, total, [yolo_calls], ts}`
  - `GET /` web hiệu chỉnh; `GET /slots_geometry` → `{board:[W,H], slots:{A1:[x1,y1,x2,y2] cm}}`
  - `POST /set_calib {corners:[[x,y]x4]}`, `POST /set_slots {slots:{...cm}}`, `POST /reset_bg`, `POST /picking {on}`
  - `GET /video_feed/camera`, `GET /video_feed/topdown` (MJPEG)
  - File: `calib.json` `{corners}`, `reference.png` (ảnh nền), `slots.json` `{board, slots}`.
- **server_alpr.py** (laptop, cổng 5000): `POST /recognize[?debug=1]` (multipart trường `image`) →
  `{success, plate, plate_display, ocr_confidence, variant, agree, reliable, plate_shape, detect_confidence, bbox, time_ms}`;
  `GET /health`, `GET /` trang thử. `pi_config.SERVER_URL` hiện không còn được pi_gate.py dùng.

## Cách chạy
```
# Trên Pi (thư mục smart_parking/pi)
python parking_hybrid.py calibrate --source 0          # bãi trống, bấm 4 góc, s = lưu
python parking_hybrid.py slots --source 0 --board 50x46 # chọn 6 ô (2 góc/ô)
python parking_hybrid.py monitor --source 0 --serve [--no-gui] [--model best_car.pt] [--keep car] [--port 5001]
python parking_slots.py monitor --source 0 --serve [--no-gui]   # chỉ ROI, không YOLO
GPIOZERO_PIN_FACTORY=lgpio python pi_gate.py [--model best.pt]
python pi_gate.py --sim                                   # giả lập: gõ "in anh.jpg" / "out anh.jpg"
# Trên laptop (smart_parking)
python server_alpr.py      # env: MODEL_PATH, DET_CONF, PLATE_CLASS, DEBUG_DIR, EXTRA_PASSES
python pi_client_test.py anh.jpg
```
`--source`: số camera, file video, URL hoặc ảnh tĩnh. Phím OpenCV: r = chụp lại nền, q = thoát.

## Tham số / ngưỡng quan trọng
- `pi/pi_config.py`: `PIN_IR_IN`=22, `PIN_IR_OUT`=23, `PIN_SERVO_IN`=12, `PIN_SERVO_OUT`=13, `IR_ACTIVE_LOW`,
  `SERVO_CLOSED_ANGLE`=0, `SERVO_OPEN_ANGLE`=90, `CAMERA_BACKEND`, `CAMERA_INDEX`={in:0,out:2}, `CAMERA_SIZE`=1280x720,
  `PLATE_ROI`, `REGISTERED`=[], `TOTAL_SLOTS`=6, `FEE_PER_MINUTE`=500, `FREE_MINUTES`=0, `DB_FILE`,
  `DEBOUNCE_SECONDS`=0.4, `MAX_ATTEMPTS`=3, `RETRY_DELAY`=0.5, `BARRIER_OPEN_SECONDS`=6, `CLOSE_DELAY`=1,
  `CLEAR_STABLE`=0.5, `DENY_CLEAR_TIMEOUT`=15, `COOLDOWN`=2.
- `pi/pi_gate.py`: `det_conf`=0.4 (`cfg.ALPR_DET_CONF` nếu có), padding 0.12, crop phóng tới cao 140 px,
  2 phiên bản ảnh (clahe, sharp), thoát sớm khi hợp lệ và conf ≥ 0.80, `reliable` = hợp lệ và (agree ≥ 2 hoặc conf ≥ 0.70),
  `resolve(max_dist=1)`, regex `VN_PLATE`.
- `pi/parking_slots.py`: `SCALE`=10 px/cm, `BOARD_W, BOARD_H`=50x46 cm, `SLOTS` (cm), `MARGIN`=0.8, `DIFF_T`=35,
  `OCC_ON`=0.25, `OCC_OFF`=0.10, `CONFIRM`=6, `ALPHA`=0.02.
- `pi/parking_hybrid.py`: `ROI_CONFIRM`=3, `YOLO_CONFIRM`=2, `YOLO_INTERVAL`=0.6, `BLOCK_SECONDS`=2.5,
  `AUDIT_EVERY`=30, `YOLO_CONF`=0.85, `YOLO_IMGSZ`=416, `COVER_T`=0.35, `IOU_T`=0.15.
- `server_alpr.py`: `DET_CONF`=0.4, `PAD_RATIO`=0.12, crop cao 160 px, 4 phiên bản ảnh, `EXTRA_PASSES`,
  `reliable` = hợp lệ và agree ≥ 2.

## Quy ước khi sửa code
* Chỉ sửa đúng phần được yêu cầu, không định dạng lại hay "tiện tay" sửa code khác.
* Chú thích trong code viết tiếng Việt có dấu; chuỗi print giữ kiểu tiếng Việt KHÔNG dấu như hiện tại.
* Không đổi tên trường JSON mà API/giao diện web đang dùng; chỉ được THÊM trường mới.
* Không phá chế độ dự phòng "roi-only" khi không có mô hình YOLO.
* Ngưỡng mới phải là hằng số ở khối cấu hình đầu file hoặc tham số dòng lệnh, không viết số cứng.
* Code chạy trên Raspberry Pi 4 (CPU, RAM hạn chế): không thêm thư viện nặng.
* Trước khi sửa: nêu kế hoạch ngắn và chờ đồng ý. Sau khi sửa: tóm tắt thay đổi theo từng file và cách kiểm tra.
* Không xóa file dữ liệu, mô hình, kết quả; không push lên GitHub khi chưa được yêu cầu.
