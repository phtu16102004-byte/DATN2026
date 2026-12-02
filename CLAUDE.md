# Hệ thống giám sát và quản lý bãi đỗ xe thông minh sử dụng Raspberry Pi 4

Đồ án tốt nghiệp. Sa bàn 6 ô đỗ: A1, A2, A3 (hàng trên) và B1, B2, B3 (hàng dưới).
Cổng vào/ra có cảm biến hồng ngoại + servo barrier + camera đọc biển số; 1 camera nhìn từ trên xuống theo dõi ô đỗ.

## Cấu trúc thư mục
```
smart_parking/
  pi/                     # CODE CHẠY TRÊN RASPBERRY PI 4
    pi_config.py          # cấu hình Pi: mạng, GPIO, camera, phí, thời gian
    pi_gate.py            # điều khiển cổng + nhận diện biển số (--alpr server|local|auto) + SQLite + dashboard :8000
    parking_slots.py      # phát hiện 6 ô bằng ROI/trừ nền (roi-only) + web hiệu chỉnh :5001
    parking_hybrid.py     # ROI + YOLO (best_car.pt) xác nhận ô + kiểm tra ô mập mờ (ambig); import parking_slots
    record_video.py       # quay video camera từ trên xuống (ảnh gốc) + chép kèm calib/slots/reference để đánh giá
    best_car.pt           # YOLO phát hiện xe mô hình (ảnh top-down)
  eval/                   # đánh giá ô đỗ: label_truth.py (ghi nhãn bằng phím), eval_slots.py (phát lại video qua
                          #   các cấu hình roi / yolo@N / hybrid@N / hybrid2@N, hậu tố _ref = nền --ref-empty),
                          #   tong_hop.py (gộp S*, độ chính xác từ laptop, tốc độ từ Pi), common.py
  pi_tren_pi/             # bản code + calib.json/slots.json/reference.png đang chạy trên Pi (lưu ngày 29/11, chỉ để đối chiếu)
  server_alpr.py          # Flask server nhận diện biển số trên laptop :5000 (PHƯƠNG ÁN CHÍNH của pi_gate --alpr server)
  pi_client_test.py       # gửi 1 ảnh tới server_alpr để thử
  test_laptop.py          # thử slot_model.pt bằng webcam; test_yolo_nano.py: thử yolov8n.pt
  best.pt                 # YOLOv8n phát hiện biển số VN (= ket_qua_train/.../weights/best.pt)
  slot_model.pt           # mô hình xe đời trước (chỉ dùng trong test_laptop.py)
  yolov8n.pt              # YOLOv8n COCO gốc
  calib.json              # 4 góc sa bàn từ phiên bản cũ 600x400, KHÔNG được dùng (Pi đọc calib.json trong thư mục chạy)
  dataset/ (109 ảnh top_*.jpg, chưa nhãn), debug/ (ảnh _crop/_full), test/ (ảnh thử)
cho_trong/                # công cụ thu ảnh/gán nhãn/train xe: capture.py, autolabel.py, train.py, predict.py
                          # raw/images: 303 ảnh; split_dataset.py hiện trùng nội dung autolabel.py
ket_qua_train/content/runs/detect/runs/plate/   # kết quả train biển số (Colab): args.yaml, results.csv, weights/
videos/ truth/ results/ plates_test/ system_test/   # thư mục đánh giá (xem README.md trong từng thư mục)
                          # truth/truth_S1..S7.csv (start,end,A1..B3) được lưu trong git; video và kết quả thì không
code/                     # rỗng
```
Bị .gitignore: venv/, __pycache__/, cho_trong/, dataset/, debug/, nội dung videos/ results/ plates_test/ system_test/, *.db, eval_alpr_log.csv.

## Mô hình
| File | Mục đích | Nạp ở |
|---|---|---|
| best.pt | phát hiện biển số (lớp tên chứa "long" = biển 1 dòng) | `server_alpr.py` (`MODEL_PATH`); `pi_gate.py` LocalALPR (`--model`, chỉ khi local/auto) |
| EasyOCR `["en"]` | đọc ký tự | `server_alpr.py`; `pi_gate.py` LocalALPR (torch/easyocr chỉ import khi nạp LocalALPR) |
| pi/best_car.pt | phát hiện xe trên ảnh top-down | `parking_hybrid.py` `load_detector` (`--model`) |
| slot_model.pt, yolov8n.pt | thử nghiệm | `test_laptop.py`, `test_yolo_nano.py` |

Kết quả train biển số (epoch 50): P 0.985, R 0.990, mAP50 0.993, mAP50-95 0.901.

## Kết nối giữa các khối
- **pi_gate.py** (Pi, cổng `DASHBOARD_PORT`=8000). Nhận diện biển số qua `PlateReader` theo `--alpr` (mặc định `ALPR_MODE`):
  `server` = POST ảnh (JPEG q92, thu nhỏ theo `SEND_MAX_WIDTH`) tới `SERVER_URL`, lỗi kết nối -> từ chối;
  `local` = `LocalALPR` trên Pi; `auto` = /health đang báo offline -> đi thẳng LocalALPR (không thử server);
  /health online -> server, lỗi kết nối -> LocalALPR; luồng /health không chạy -> LocalALPR trong `ALPR_RETRY_SERVER` s
  rồi thử lại server. `ALPR_PRELOAD` quyết định lúc nạp nền LocalALPR ở chế độ auto.
  Kích hoạt lặp lại: cùng biển (sai ≤ 1 ký tự) với xe vừa qua cổng đó trong `REPEAT_IGNORE_SECONDS` -> bỏ qua,
  không từ chối, không đổi dashboard, log `[GATE] Bo qua kich hoat lap lai <biển> (vao|ra)`.
  Luồng nền: `GET SLOTS_URL` (http://127.0.0.1:5001/slots) mỗi `SLOTS_POLL` s, timeout `SLOTS_TIMEOUT`; log chỉ khi đổi
  trạng thái (`[SLOTS] Mat ket noi` / `[SLOTS] Da ket noi lai`). `free_slots()` chỉ tin /slots khi lần hỏi gần nhất thành công,
  chưa quá `SLOTS_STALE` s và không có `"initializing": true`; ngược lại dùng `TOTAL_SLOTS - số xe trong bãi`.
  Bản "initializing" cũng không dùng để gán biển cho ô. `GET <SERVER_URL host>/health` mỗi `SERVER_HEALTH_EVERY` s.
  - `GET /` dashboard; `GET /api/state` → `{mode, count_inside, total, free, snap_in_v, snap_out_v,
    plate_in, plate_out, info:{time_in, time_out, duration, fee, status_msg, status_ok}, gate:{in,out}, slots:{A1:{occupied, plate}},
    alpr_mode, alpr_source, server_online, alpr_loading, plate_in_source, plate_out_source,
    slots_online, slots_age, slots_updated}`
    (alpr_mode: server|local|auto; alpr_source: nguồn lần đọc gần nhất server|local; server_online: laptop trả lời /health;
    alpr_loading: đang nạp LocalALPR; slots_online: /slots còn dùng được; slots_age: giây từ lần nhận /slots thành công;
    slots_updated: "HH:MM:SS" lần nhận đó). Dashboard: nhãn LAPTOP/PI cạnh biển, "ALPR: … | Laptop: ●",
    dòng đỏ "Mất kết nối dịch vụ ô đỗ - trạng thái lúc HH:MM:SS" + làm mờ 6 ô khi slots_online = false.
  - `GET /snap/<in|out>` (JPEG), `GET /video_feed/<in|out>` (MJPEG)
  - `POST /api/mode/<auto|manual>`, `POST /api/trigger/<in|out>`
  - SQLite `parking.db`, bảng `sessions(id, plate, t_in, t_out, fee)`; ảnh vừa gửi server: `<tmp>/last_sent_<cổng>.jpg`.
  - `eval_alpr_log.csv` (cả 2 nguồn) + ảnh `debug/` (`_crop`, `_full`, `_miss`): Thời gian, Ảnh toàn cảnh, Ảnh cắt biển, Pred
    (biển | NONE | UNREADABLE | SERVER_ERROR), True (điền tay), OCR_Conf, YOLO_Conf, Đáng tin, Thời gian (ms) tổng, Nguồn,
    Thời gian nhận diện (ms), Ghi chú. Tiêu đề cũ khác -> tự đổi tên thành `eval_alpr_log_cu.csv`.
  - `timing.csv` (`TIMING_CSV`): 1 dòng mỗi lần cảm biến kích hoạt (ket_qua vao|ra|tu_choi|bo_qua, ly_do = khóa MESSAGES
    hoặc repeat) + 1 dòng `gan_o` khi biển được gán cho ô; cột ms_on_dinh, ms_nhan_dien, ms_den_mo_cong, ms_tong, phi,
    server_online, slots_online, cho_trong. Kịch bản thử 20 lượt: `system_test/kich_ban.csv`.
- **parking_slots.py / parking_hybrid.py** (Pi, cổng 5001, chỉ khi `--serve`):
  - `GET /slots` → `{mode:"roi-only"|"hybrid", slots:{A1:{occupied, pending, ratio}}, free, total, [yolo_calls], ts}`
  - `GET /` web hiệu chỉnh; `GET /slots_geometry` → `{board:[W,H], slots:{A1:[x1,y1,x2,y2] cm}}`
  - `POST /set_calib {corners:[[x,y]x4]}`, `POST /set_slots {slots:{...cm}}`, `POST /reset_bg`, `POST /picking {on}`
  - `GET /video_feed/camera`, `GET /video_feed/topdown` (MJPEG)
  - File: `calib.json` `{corners}`, `reference.png` (ảnh nền), `slots.json` `{board, slots}`.
- **server_alpr.py** (laptop, cổng 5000): `POST /recognize[?debug=1]` (multipart trường `image`) →
  `{success, plate, plate_display, ocr_confidence, variant, agree, reliable, plate_shape, detect_confidence, bbox, time_ms}`;
  `GET /health` → `{status, gpu}`, `GET /` trang thử. Tường lửa Windows phải cho Python nhận kết nối từ 192.168.137.0/24.

## Cách chạy
```
# Trên Pi (thư mục smart_parking/pi)
python parking_hybrid.py calibrate --source 0          # bãi trống, bấm 4 góc, s = lưu
python parking_hybrid.py slots --source 0 --board 50x46 # chọn 6 ô (2 góc/ô)
python parking_hybrid.py monitor --serve [--no-gui] [--source ...] [--model best_car.pt] [--keep car] [--port 5001]
       [--imgsz 416] [--conf 0.85] [--cover 0.35] [--iou 0.15]   # --source mặc định = CAMERA_TOP (USB 1.2)
python parking_slots.py monitor --serve [--no-gui] [--source ...]   # chỉ ROI, không YOLO
GPIOZERO_PIN_FACTORY=lgpio python pi_gate.py [--alpr server|local|auto] [--server URL] [--model best.pt]
python pi_gate.py --sim [--alpr ...] [--server http://127.0.0.1:5000/recognize]   # giả lập: gõ "in anh.jpg" / "out anh.jpg"
# Trên laptop (smart_parking)
python server_alpr.py      # env: MODEL_PATH, DET_CONF, PLATE_CLASS, DEBUG_DIR, EXTRA_PASSES
python pi_client_test.py anh.jpg
```
`--source`: số camera, đường dẫn /dev/... (by-path), file video, URL hoặc ảnh tĩnh; camera (số hoặc /dev/...) được ép MJPG.
Camera theo CỔNG USB cố định (số /dev/videoN đổi sau khi khởi động lại): 1.1 = cổng vào, 1.4 = cổng ra, 1.2 = từ trên xuống. Phím OpenCV: r = chụp lại nền, q = thoát.

## Tham số / ngưỡng quan trọng
- `pi/pi_config.py` (ALPR): `SERVER_URL`=http://192.168.137.1:5000/recognize, `ALPR_MODE`="server", `SERVER_TIMEOUT`=3,
  `SEND_MAX_WIDTH`=1280, `ALPR_RETRY_SERVER`=30, `ALPR_PRELOAD`="startup" (|"on_offline"|"lazy"), `SERVER_HEALTH_EVERY`=5.
- `pi/pi_config.py` (ô đỗ): `SLOTS_URL`=http://127.0.0.1:5001/slots, `SLOTS_TIMEOUT`=1.0, `SLOTS_POLL`=1.0, `SLOTS_STALE`=10.0.
- `pi/pi_config.py`: `PIN_IR_IN`=22, `PIN_IR_OUT`=23, `PIN_SERVO_IN`=12, `PIN_SERVO_OUT`=13, `IR_ACTIVE_LOW`,
  `SERVO_CLOSED_ANGLE`=0, `SERVO_OPEN_ANGLE`=90, `CAMERA_BACKEND`, `CAM_BY_PATH` (mẫu /dev/v4l/by-path/...usb-0:{port}:1.0-video-index0),
  `CAMERA_INDEX`={in: USB 1.1, out: USB 1.4} (nhận cả số), `CAMERA_TOP`=USB 1.2, `CAMERA_SIZE`=1280x720,
  `PLATE_ROI`, `REGISTERED`=[], `TOTAL_SLOTS`=6, `FEE_PER_MINUTE`=500, `FREE_MINUTES`=0, `DB_FILE`,
  `DEBOUNCE_SECONDS`=0.4, `MAX_ATTEMPTS`=3, `RETRY_DELAY`=0.5, `BARRIER_OPEN_SECONDS`=6, `CLOSE_DELAY`=1,
  `CLEAR_STABLE`=0.5, `DENY_CLEAR_TIMEOUT`=15, `COOLDOWN`=2, `REPEAT_IGNORE_SECONDS`=20.
- `pi/pi_gate.py` LocalALPR: `det_conf`=0.4 (`cfg.ALPR_DET_CONF` nếu có), padding 0.12, crop phóng tới cao 140 px,
  2 phiên bản ảnh (clahe, sharp), thoát sớm khi hợp lệ và conf ≥ 0.80, `reliable` = hợp lệ và (agree ≥ 2 hoặc conf ≥ 0.70),
  `resolve(max_dist=1)`, regex `VN_PLATE`.
- `pi/parking_slots.py`: `CAM_FOURCC`="MJPG", `CAM_SIZE`=640x480, `SCALE`=10 px/cm, `BOARD_W, BOARD_H`=50x46 cm, `SLOTS` (cm), `MARGIN`=0.8, `DIFF_T`=35,
  `OCC_ON`=0.25, `OCC_OFF`=0.10, `CONFIRM`=6, `ALPHA`=0.02.
- `pi/parking_hybrid.py` (log `[SLOT] HH:MM:SS A1: trong -> xe (roi+yolo|roi|audit|ambig)` khi ô đổi trạng thái): `ROI_CONFIRM`=3, `YOLO_CONFIRM`=2, `YOLO_INTERVAL`=0.6, `BLOCK_SECONDS`=2.5,
  `AUDIT_EVERY`=30, `YOLO_CONF`=0.85, `YOLO_IMGSZ`=416, `COVER_T`=0.35, `IOU_T`=0.15,
  `AMBIG_SECONDS`=2, `AMBIG_INTERVAL`=3, `AMBIG_CONFIRM`=2. Ô mập mờ = ratio kẹt trong (OCC_OFF, OCC_ON) ≥ 2 s
  hoặc nền chưa sạch -> hỏi YOLO tối đa mỗi 3 s, khác trạng thái 2 lần liên tiếp thì đổi (nguồn ambig); ô nền chưa
  sạch chỉ đổi sang trống khi ratio ≥ OCC_OFF. `HybridMonitor(..., ambig=True)` (chạy thật bật; eval hybrid@N tắt).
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
