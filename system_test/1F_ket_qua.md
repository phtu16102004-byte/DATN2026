# Bước 1F – Kết quả thử trên sa bàn

- **Ngày giờ bắt đầu ghi:** 2026-11-29 02:37:04
- **Phiên bản code:** `921c5ef 1E: duong dan camera co dinh theo cong USB` (sha256 `pi_gate.py` trên Pi = repo: `0bf1df84f3b347f9…`)

## Cấu hình đang chạy trên Pi

| Mục | Giá trị |
|---|---|
| Lệnh cổng | `GPIOZERO_PIN_FACTORY=lgpio python -u pi_gate.py --alpr auto` |
| Lệnh ô đỗ | `python -u parking_hybrid.py monitor --source <CAMERA_TOP = USB 1.2 by-path> --serve --no-gui` |
| ALPR_MODE | `auto` (tham số `--alpr auto`; trong `pi_config.py` là `"server"`) |
| ALPR_PRELOAD | `on_offline` |
| SERVER_TIMEOUT | 3 s |
| ALPR_RETRY_SERVER | 30 s |
| SERVER_URL | http://192.168.137.1:5000/recognize (laptop, GPU GTX 1650) |
| SLOTS_STALE | 10 s |
| Camera cổng vào / ra | USB 1.1 / USB 1.4, 1280x720 MJPG |
| YOLO ô đỗ (parking_hybrid) | conf = 0.85, imgsz = 416, cover = 0.35, iou = 0.15, init_frames = 3 |

## Bộ nhớ trên Pi (`free -h`)

| Thời điểm | used | free | available |
|---|---|---|---|
| Chưa chạy chương trình nào (02:27) | 413Mi | 2.5Gi | 3.3Gi |
| Sau khi chạy 30 s (02:29) | 774Mi | 2.1Gi | 3.0Gi |
| Lúc bắt đầu ghi kết quả (02:37) | 783Mi | 2.0Gi | 2.9Gi |
| Sau khi nạp LocalALPR dự phòng (~02:49) | 1.2Gi | 1.5Gi | 2.5Gi |

## Thời gian nạp LocalALPR đã đo

| Nơi | Thời gian | Ghi chú |
|---|---|---|
| Laptop (thử `--sim`, CPU) | 16,1 s – 91,0 s | dao động theo mức bận của CPU; đã gồm lần chạy khởi động |
| Raspberry Pi 4 | 24,4 s | nạp nền (`ALPR_PRELOAD` = on_offline) sau khi tắt server_alpr.py lúc 02:48:49; đã gồm lần chạy khởi động. `best.pt` được chép lên Pi ngay trước đó |

## Bảng kết quả

| Bài | Giờ | Thao tác | Biển số đọc được | Nguồn (server/local) | Thời gian nhận diện (ms) | Tổng thời gian (ms) | Barrier | Phí | Trạng thái ô / cảnh báo | Kết quả (theo nhận xét) | Ghi chú |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 02:38:23 – 02:38:33 | Xe vào (02:38:23), lần chụp cổng vào lặp lại (02:38:33) | 99H743121; lặp lại: 99H743121 | server | 1315 / 1287 | 1315 / 1288 | Mở (theo nhận xét) | | B1 có xe, biển hiện đúng ô (theo [ảnh ô đỗ](anh_1F/bai1_o_do_B1.png)) | Đạt | Biển thật 99H1 431.21 (= 99H143121, theo [ảnh biển](anh_1F/bai1_bien_cong_vao.png)): đọc sai 1 ký tự (1→7) nhưng vẫn "Đáng tin" (OCR 0.973). Lần 02:38:33 bị từ chối "Xe đã trong bãi" |
| 2 | 02:40:45 | Xe ra | 99H143121 (khớp xe trong bãi 99H743121) | server | 1218 | 1218 | Mở (theo nhận xét) | 1.500 VNĐ | Dashboard: vào 02:38:23, ra 02:40:45, tổng 2 phút 22 giây; 6/6 ô trống, ô B1 về xanh (theo [ảnh dashboard](anh_1F/bai2_dashboard_xe_ra.png), [ảnh ô đỗ](anh_1F/bai2_o_do_trong_sau_khi_ra.png)) | Đạt | Lúc ra đọc đúng 99H143121; khớp với 99H743121 trong bãi nhờ cho phép sai 1 ký tự (`resolve`, max_dist=1). Ô biển số cổng ra trên dashboard hiện biển đã khớp (99H743121), không phải biển vừa đọc. Phí = ceil(2,37 phút) × 500 |

| 3 | 02:50:17 – 02:51:28 | Tắt server_alpr.py (02:48:49), chờ LocalALPR nạp xong (24,4 s), xe 2 vào; sau đó cảm biến cổng vào kích hoạt lại 1 lần (02:50:56 – 02:51:28) | Lần 1: 994064729 (không tin cậy) → 99AB64359; lần kích hoạt lại: 99AB64359 ×2 | local (sau 1 lần thử server lỗi kết nối 3,0 s mỗi lượt) | 23691 / 8379; lần kích hoạt lại: 16233 / 7884 | 26711 / 8379; lần kích hoạt lại: 19252 / 7884 | Mở (theo nhận xét) | 0 VNĐ (dashboard lúc vào) | A1 có xe, hiện biển 99AB64359; 5/6 trống; Laptop: offline; nhãn PI cạnh biển (theo [ảnh](anh_1F/bai3_dashboard_xe_vao_local.png)) | Nhận xét: 15 s từ lúc chắn cảm biến tới lúc barrier mở | Theo log: lần đọc đầu bắt đầu ≈ 02:50:17 (= 02:50:44 − 26,7 s), [XE VAO] lúc 02:50:53. Lần đọc local đầu 23,7 s (OCR sai, YOLO 0.568), lần 2: 8,4 s. Sau 30 s dùng local, lượt kế tiếp lại thử server trước (thêm 3 s). Lần kích hoạt lại bị từ chối "Xe đã trong bãi" |
| 4 | 02:53:56 – 02:54:45 | Bật lại server_alpr.py (02:53:56), Pi kết nối lại; xe 2 ra | 99AB64359 | server | 2189 | 2189 | | 2.000 VNĐ | Dashboard: vào 02:50:53, ra 02:54:45, tổng 3 phút 52 giây; Laptop: online; nhãn PI (cổng vào) và LAPTOP (cổng ra) (theo [ảnh](anh_1F/bai4_dashboard_xe_ra_server.png)). /slots ngay sau khi xe ra: A1 vẫn có xe; lúc 02:55:30: 6/6 trống | Đạt | Auto quay về server ngay khi /health báo laptop online, không chờ hết 30 s dùng local. Phí = ceil(3,87 phút) × 500. parking.db: 99AB64359, vào 02:50:53, ra 02:54:45, phí 2000 |
| 5 | 02:58:07 – 03:00:30 | Chuẩn bị: 1 xe đỗ sẵn ở B1 (không qua cổng). Dừng parking_hybrid.py (02:58:07, giữ pi_gate.py); cho 1 xe vào | 0011013 (không tin cậy) → 99H142121 | server | 664 / 1105 | 664 / 1105 | Mở bình thường (theo nhận xét) | 0 VNĐ (dashboard lúc vào) | [SLOTS] Mat ket noi (1 lần); dashboard: dòng đỏ "Mất kết nối dịch vụ ô đỗ - trạng thái lúc 02:58:05", 6 ô làm mờ, B1 (Bận) giữ trạng thái cuối; chỗ trống tính dự phòng 6/6 → 5/6 sau khi xe vào (theo [ảnh cảnh báo](anh_1F/bai5_dashboard_canh_bao_mat_ket_noi.png), [ảnh phóng to](anh_1F/bai5_canh_bao_phong_to.png), [ảnh xe vào](anh_1F/bai5_dashboard_xe_vao_khi_mat_ket_noi.png)); web 5001 đen vì dịch vụ đã dừng ([ảnh](anh_1F/bai5_web5001_den_sau_khi_dung.png)) | Đạt | Cổng vẫn hoạt động khi mất dịch vụ ô đỗ. Chỗ trống dự phòng = TOTAL_SLOTS − số xe vào qua cổng, nên không tính xe đỗ sẵn ở B1 (không qua cổng): hiện 5/6 trong khi thực tế 2 ô có xe. /slots_age lúc đọc log: 198,4 s |
| 6 | 03:02:45 – 03:06:16 | Chạy lại parking_hybrid.py (03:02:45, `--source` CAMERA_TOP, log nối tiếp monitor.log); xe 99H142121 (đã vào ở bài 5) đỗ vào ô | | | | | | | [SLOTS] Da ket noi lai; cảnh báo đỏ ẩn; [INIT]: B1=xe; sau đó B1 + B2 có xe, B2 gán biển 99H142121, 4/6 trống (theo [thanh ô đỗ](anh_1F/bai6_thanh_o_do_sau_ket_noi_lai.png), [dashboard](anh_1F/bai6_dashboard_sau_ket_noi_lai.png), [web 5001](anh_1F/bai6_web5001_B1_B2_co_xe.png)) | Đạt | Web 5001 phải Ctrl+F5 mới có hình lại (luồng MJPEG không tự kết nối lại sau khi dịch vụ dừng). Bóng đổ làm tỉ lệ khác nền A2 = 0,969, A3 = 1,0 nhưng YOLO không xác nhận nên vẫn "Trống" (lúc 03:06:16) |

## Log từng bài

### Bài 1

Ảnh: [ô đỗ B1](anh_1F/bai1_o_do_B1.png) · [biển số cổng vào](anh_1F/bai1_bien_cong_vao.png)

`gate.log`:
```
[ALPR in] khung 1280x720 -> gửi 1280x720 (123 KB) | mã hóa 0.01s, server 1.30s | kết quả: 99H743121 (conf 0.973, ok=True, err=None)
[XE VAO] 99H743121 lúc 02:38:23 - 29/11/2026
[ALPR in] khung 1280x720 -> gửi 1280x720 (101 KB) | mã hóa 0.01s, server 1.28s | kết quả: 99H743121 (conf 0.86, ok=True, err=None)
[TU CHOI VAO] Từ chối (99H743121): Xe đã trong bãi
```

`monitor.log`: không có dòng mới (parking_hybrid.py không ghi log khi ô đổi trạng thái).

`eval_alpr_log.csv`:
```
2026-11-29 02:38:23,…_full.jpg,…_crop.jpg,99H743121,,0.973,0.917,True,1315,server,1315,
2026-11-29 02:38:33,…_full.jpg,…_crop.jpg,99H743121,,0.86,0.919,True,1288,server,1287,
```

### Bài 2

Ảnh: [dashboard lúc xe ra](anh_1F/bai2_dashboard_xe_ra.png) · [ô đỗ sau khi xe ra](anh_1F/bai2_o_do_trong_sau_khi_ra.png)

`gate.log`:
```
[ALPR out] khung 1280x720 -> gửi 1280x720 (74 KB) | mã hóa 0.01s, server 1.21s | kết quả: 99H143121 (conf 0.967, ok=True, err=None)
[XE RA] 99H743121 | Phí: 1.500 VNĐ
```

`monitor.log`: không có dòng mới.

`eval_alpr_log.csv`:
```
2026-11-29 02:40:45,…_full.jpg,…_crop.jpg,99H143121,,0.967,0.918,True,1218,server,1218,
```

`parking.db` (bảng sessions): `99H743121 | vào 02:38:23 | ra 02:40:45 | phí 1500`

### Bài 3

Ảnh: [dashboard lúc xe 2 vào bằng LocalALPR](anh_1F/bai3_dashboard_xe_vao_local.png)

`gate.log` (bỏ 2 dòng cảnh báo UserWarning của torch):
```
[ALPR] Server laptop MAT KET NOI: http://192.168.137.1:5000/recognize
[ALPR] Bat dau nap nen LocalALPR du phong (laptop mat ket noi)
[ALPR LOCAL] Đang nạp YOLO: best.pt ...
[ALPR LOCAL] Đang nạp EasyOCR (CPU)...
Using CPU. Note: This module is much faster with a GPU.
[ALPR LOCAL] Sẵn sàng nhận diện trực tiếp trên Raspberry Pi 4.
[ALPR] Da nap LocalALPR du phong sau 24.4s
[ALPR in] khung 1280x720 -> gửi 1280x720 (160 KB) | mã hóa 0.01s, server 3.01s | kết quả: None (conf None, ok=False, err=Lỗi kết nối server: ... Connection to 192.168.137.1 timed out. (connect timeout=3))
[ALPR] auto: laptop khong tra loi -> dung LocalALPR 30s
[ALPR in] LOCAL 23.69s | kết quả: 994064729 (conf 0.711, ok=True, err=None)
[ALPR in] LOCAL 8.38s | kết quả: 99AB64359 (conf 0.995, ok=True, err=None)
[XE VAO] 99AB64359 lúc 02:50:53 - 29/11/2026
[ALPR in] khung 1280x720 -> gửi 1280x720 (196 KB) | mã hóa 0.01s, server 3.01s | kết quả: None (conf None, ok=False, err=Lỗi kết nối server: ... timed out. (connect timeout=3))
[ALPR] auto: laptop khong tra loi -> dung LocalALPR 30s
[ALPR in] LOCAL 16.23s | kết quả: 99AB64359 (conf 0.656, ok=True, err=None)
[ALPR in] LOCAL 7.88s | kết quả: 99AB64359 (conf 0.995, ok=True, err=None)
[TU CHOI VAO] Từ chối (99AB64359): Xe đã trong bãi
```

`monitor.log`: không có dòng mới.

`eval_alpr_log.csv`:
```
2026-11-29 02:50:44,…_full.jpg,…_crop.jpg,994064729,,0.711,0.568,False,26711,local,23691,Lỗi server sau 3019 ms (Lỗi kết nối server); chuyển sang LocalALPR
2026-11-29 02:50:53,…_full.jpg,…_crop.jpg,99AB64359,,0.995,0.9,True,8379,local,8379,
2026-11-29 02:51:19,…_full.jpg,…_crop.jpg,99AB64359,,0.656,0.912,False,19252,local,16233,Lỗi server sau 3018 ms (Lỗi kết nối server); chuyển sang LocalALPR
2026-11-29 02:51:28,…_full.jpg,…_crop.jpg,99AB64359,,0.995,0.902,True,7884,local,7884,
```

### Bài 4

Ảnh: [dashboard lúc xe 2 ra bằng server](anh_1F/bai4_dashboard_xe_ra_server.png)

`gate.log`:
```
[ALPR] Server laptop DA KET NOI: http://192.168.137.1:5000/recognize
[ALPR out] khung 1280x720 -> gửi 1280x720 (81 KB) | mã hóa 0.01s, server 2.18s | kết quả: 99AB64359 (conf 0.988, ok=True, err=None)
[XE RA] 99AB64359 | Phí: 2.000 VNĐ
```

`monitor.log`: không có dòng mới.

`eval_alpr_log.csv`:
```
2026-11-29 02:54:45,…_full.jpg,…_crop.jpg,99AB64359,,0.988,0.91,True,2189,server,2189,
```

`parking.db` (bảng sessions): `99AB64359 | vào 02:50:53 | ra 02:54:45 | phí 2000`

### Bài 5

Ảnh: [dashboard báo mất kết nối](anh_1F/bai5_dashboard_canh_bao_mat_ket_noi.png) · [cảnh báo phóng to](anh_1F/bai5_canh_bao_phong_to.png) · [dashboard lúc xe vào khi mất kết nối](anh_1F/bai5_dashboard_xe_vao_khi_mat_ket_noi.png) · [web 5001 sau khi dừng](anh_1F/bai5_web5001_den_sau_khi_dung.png)

Thao tác ngoài log: dừng `parking_hybrid.py` (PID 1779) lúc 02:58:07 bằng `kill`, `pi_gate.py` (PID 1781) vẫn chạy.

`gate.log`:
```
[SLOTS] Mat ket noi http://127.0.0.1:5001/slots: ConnectionError: HTTPConnectionPool(host='127.0.0.1', port=5001): Max retries exceeded with url: /slots (Caused by NewCo...
[ALPR in] khung 1280x720 -> gửi 1280x720 (169 KB) | mã hóa 0.01s, server 0.65s | kết quả: 0011013 (conf 0.229, ok=True, err=None)
[ALPR in] khung 1280x720 -> gửi 1280x720 (191 KB) | mã hóa 0.01s, server 1.09s | kết quả: 99H142121 (conf 0.997, ok=True, err=None)
[XE VAO] 99H142121 lúc 03:00:30 - 29/11/2026
```

`monitor.log`: không có dòng mới (chương trình đã dừng).

`eval_alpr_log.csv`:
```
2026-11-29 03:00:28,…_full.jpg,…_crop.jpg,0011013,,0.229,0.906,False,664,server,664,
2026-11-29 03:00:30,…_full.jpg,…_crop.jpg,99H142121,,0.997,0.921,True,1105,server,1105,
```

`/api/state` lúc đọc log: `inside 1 | free 5 | slots_online False | slots_age 198.4 | occupied: B1 (không biển)`

### Bài 6

Ảnh: [thanh ô đỗ sau khi kết nối lại](anh_1F/bai6_thanh_o_do_sau_ket_noi_lai.png) · [dashboard sau khi kết nối lại](anh_1F/bai6_dashboard_sau_ket_noi_lai.png) · [web 5001: B1, B2 có xe](anh_1F/bai6_web5001_B1_B2_co_xe.png)

`gate.log`:
```
[SLOTS] Da ket noi lai
```

`monitor.log` (bỏ các dòng khởi động của Flask):
```
--- khoi dong lai luc 03:02:45 ---
[CFG] imgsz=416 conf=0.85 cover=0.35 iou=0.15 init_frames=3
[INFO] Da nap thanh cong YOLO: best_car.pt (Classes: {0: 'car'})
[STREAM & CALIB] Mo trinh duyet tai: http://localhost:5001/ | API: http://localhost:5001/slots
[INIT] Trang thai ban dau: A1=trong A2=trong A3=trong B1=xe B2=trong B3=trong | nen chua sach: khong
```

`eval_alpr_log.csv`: không có dòng mới.

Lúc 03:06:16: `/slots` free 4, yolo_calls 84, tỉ lệ khác nền A1 0.131, A2 0.969, A3 1.0, B1 0.63 (xe), B2 0.273 (xe), B3 0.309;
`/api/state` free 4, inside 1, slots_online True, B1 (không biển), B2 = 99H142121. `free -h`: used 1.2Gi, available 2.5Gi.

## Tổng kết

**Số bài đạt:** 5/6 (bài 1, 2, 4, 5, 6). Bài 3 chưa có kết luận Đạt/Không đạt — nhận xét: "15 s từ lúc chắn cảm biến tới lúc barrier mở" (log cho thấy ≈ 36 s từ lúc bắt đầu nhận diện tới [XE VAO]).

**Thời gian nhận diện** (cột "Thời gian nhận diện (ms)" của eval_alpr_log.csv trong 6 bài):

| Nguồn | Số lần | Các giá trị (ms) | Nhỏ nhất | Lớn nhất | Trung bình |
|---|---|---|---|---|---|
| server (laptop, GPU) | 6 | 1315, 1287, 1218, 2189, 664, 1105 | 664 | 2189 | 1296 |
| local (Pi 4, CPU) | 4 | 23691, 8379, 16233, 7884 | 7884 | 23691 | 14047 |

- Local: lần đọc đầu mỗi lượt chậm (23,7 s; 16,2 s), các lần sau ổn định ≈ 8 s. Mỗi lượt local ở chế độ auto còn mất thêm 3 s (SERVER_TIMEOUT) cho lần thử server trước.
- Nạp LocalALPR dự phòng trên Pi: 24,4 s (nạp nền, không chặn cổng); RAM dùng tăng từ 783Mi lên 1.2Gi.

**Điểm cần xem xét sau 1F** (chưa sửa):
1. OCR có lúc đọc sai 1 ký tự mà vẫn "Đáng tin" (bài 1: 99H1 431.21 → 99H743121); xe vẫn ra được nhờ cho phép sai 1 ký tự nhưng biển sai được lưu vào parking.db.
2. LocalALPR trên Pi chậm (≈ 8–24 s/lần); bước chạy khởi động lúc nạp chưa làm lần đọc đầu nhanh lên.
3. Chế độ auto: sau mỗi ALPR_RETRY_SERVER = 30 s lại thử server (mất 3 s) dù /health đang báo offline.
4. Cảm biến cổng vào kích hoạt lại sau khi xe đã vào (bài 1, bài 3) → thêm 1 lượt nhận diện và từ chối "Xe đã trong bãi".
5. Khi mất dịch vụ ô đỗ, chỗ trống dự phòng chỉ đếm xe vào qua cổng (bài 5: hiện 5/6, thực tế 2 ô có xe).
6. Web 5001 không tự kết nối lại luồng hình sau khi parking_hybrid.py khởi động lại (phải Ctrl+F5).
