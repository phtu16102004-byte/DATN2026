# Thử toàn hệ thống – 20 lượt xe theo system_test/kich_ban.csv

- **Ngày giờ bắt đầu:** 2026-12-02 20:51 (pi_gate khởi động lại lúc 20:51:07)
- **Phiên bản code:** `3837fe3` timing.csv trong pi_gate (sha256 `pi_gate.py` trên Pi = repo: `5a3462944a3ac469…`,
  `pi_config.py`: `427675d3ea681c90…`); parking_hybrid.py ở `5959dcf` (đã sửa lỗi B3) chưa đưa lên Pi – Pi đang chạy bản 8c963a7
- **Lệnh:** `GPIOZERO_PIN_FACTORY=lgpio python -u pi_gate.py --alpr auto` (log `gate.log`);
  `python -u parking_hybrid.py monitor --source <CAMERA_TOP> --serve --no-gui` (log `monitor.log`); laptop: `server_alpr.py` (GPU)
- **Bắt đầu sạch:** `parking.db` -> `parking_truoc_danh_gia.db`; chưa có `timing.csv` cũ
- **Mốc trước buổi thử:** `eval_alpr_log.csv` 1544 dòng (kể cả tiêu đề), `debug/` 1579 ảnh (20:51:01)
- **Trạng thái lúc bắt đầu:** server_online = true, slots_online = true, 0 xe trong bãi, 6 chỗ trống

## Kết quả từng lượt

| Lượt | Cổng | Xe / biển | Sự cố | Kỳ vọng | Kết quả (timing.csv) | Nguồn | Số lần đọc | Cảm biến→mở cổng (ms) | Tổng (ms) | Ô / phí | Đạt | Nhận xét |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 (lần 1, hủy) | vào | A 99H142121 | – | vào, ô A1 | vào ✔ (21:50:45); +1 dòng bo_qua (kích hoạt lặp lúc 21:50:55) | server (conf 0.993) | 1 | 2713 (ổn định 405 + nhận diện 1587) | 10438 | gán B1 sau 24.3 s – đúng chỗ xe đặt | hủy | người thử đặt nhầm ô B1; hệ thống nhận đúng ô thực tế. Dữ liệu giữ ở timing_luot1_nham_215221.csv, parking_luot1_nham_215221.db; pi_gate khởi động lại sạch lúc 21:52 |
| (ngoài kịch bản) | ra | A 99H142121 | – | – | tu_choi notinside (21:52:52) | server (conf 0.88) | 1 | – | 1959 | – | – | lúc nhấc xe A khỏi B1 xe đi qua cảm biến cổng ra; từ chối đúng vì bãi đã đặt lại. eval_system bỏ dòng này |
| 1 | vào | A 99H142121 | – | vào, ô A1 | vào ✔ (21:53:52) | server (conf 0.996) | 1 | 2730 (ổn định 403 + nhận diện 1563) | 10098 | gán **A1** sau 11.1 s ✔ | ✔ | |
| 2 | vào | B 99H143121 | – | vào, ô A2 | vào ✔ (21:55:44) | server (conf 0.992) | 1 | 2817 (ổn định 403 + nhận diện 1623) | 9891 | gán **A2** sau 10.6 s ✔ | ✔ | |
| 3 | vào | C 99AB64359 | – | vào, ô B1 | vào ✔ (21:56:41) | server (conf 0.999) | 1 | 2703 (ổn định 403 + nhận diện 1520) | 7670 | gán **B1** sau 8.9 s ✔ | ✔ | |
| 4 | ra | A 99H142121 | – | ra, có phí | ra ✔ (21:57:34) | server (conf 0.996) | 1 | 2456 (ổn định 403 + nhận diện 1327) | 10177 | phí 2.000 đ (đỗ 3 phút 43 s -> 4 phút × 500) ✔; A1 trống từ 21:57:20 | ✔ | |
| 5 | vào | D 43A12345 | – | vào, ô A3 | vào ✔ (21:58:19) | server (conf 0.994) | 1 | 2605 (ổn định 403 + nhận diện 1479) | 6564 | gán **A3** sau 7.1 s ✔ | ✔ | |
| 6 | ra | B 99H143121 | – | ra, có phí | ra ✔ (21:58:56) | server (conf 0.932) | 1 | 2566 (ổn định 403 + nhận diện 1441) | 6724 | phí 2.000 đ (đỗ 3 phút 12 s -> 4 phút × 500) ✔; A2 trống từ 21:58:48 | ✔ | |
| 7 | vào | E 99H145219 | – | vào, ô A1 | vào ✔ (21:59:33) | server (conf 0.813) | 1 | 2682 (ổn định 406 + nhận diện 1555) | 10302 | gán **A1** sau 11.8 s ✔ | ✔ | conf OCR thấp nhất từ đầu (0.813) nhưng vẫn đáng tin |
| 8 | vào | F 15A67890 | **server tắt** (22:00) | vào, nguồn local | vào ✔ (22:01:09) | **local** (Pi 7.71 s, conf 0.856) ✔ | 1 | 9196 (ổn định 402 + nhận diện 8072) | 13104 | gán **B2** sau 8.3 s ✔ | ✔ | không thử server (health báo offline) -> vào thẳng LocalALPR; chậm hơn ~6.5 s so với server |
| 9 | ra | C 99AB64359 | server tắt | ra, nguồn local | ra ✔ (22:02:07) | **local** (Pi 6.26 s, conf 1.0) ✔ | 1 | 7747 (ổn định 404 + nhận diện 6622) | 11003 | phí 3.000 đ (đỗ 5 phút 26 s -> 6 phút × 500) ✔; B1 trống từ 22:01:59 | ✔ | |
| 10 | ra | D 43A12345 | **server bật lại** (Pi thấy online sau ~5 s) | ra, về nguồn laptop | ra ✔ (22:03:04) | **server** (conf 1.0) ✔ | 1 | 3903 (ổn định 403 + nhận diện 2775) | 8061 | phí 2.500 đ (đỗ 4 phút 45 s -> 5 phút × 500) ✔; A3 trống từ 22:02:58 | ✔ | lần gọi đầu sau khi bật lại server chậm hơn (server 2.41 s, bình thường ~1.1 s) – khởi động nóng GPU |
| 11 | vào | A 99H142121 | kích hoạt lặp (xe đứng yên trước cảm biến) | vào + bỏ qua lặp | vào ✔ (22:03:58) + **bo_qua repeat** ✔ (22:04:08) | server (conf 0.989 / 1.0) | 1 + 1 | 2616 (ổn định 403 + nhận diện 1480) | 10337 (lần bỏ qua: 1710) | gán **A2** sau 21.4 s ✔ | ✔ | log "Bo qua kich hoat lap lai 99H142121 (vao)"; không từ chối, dashboard không đổi; gán ô chậm hơn vì xe đứng chờ trước cảm biến |
| 12 | vào | E 99H145219 | thao tác sai (E đang trong bãi) | từ chối "đã trong bãi" | **tu_choi inside** ✔ (22:05:11) | server (conf 0.91) | 1 | – (quyết định sau 1966) | 1966 | cho_trong = 4 (xe E được nhấc khỏi A1 để đi qua cổng) | ✔ | barrier không mở; xe đứng lại trước cảm biến nên bị từ chối thêm 2 lần (22:05:30, 22:05:49 – sau DENY_CLEAR_TIMEOUT 15 s + COOLDOWN 2 s), đều đúng "inside" |
| 13 | ra | C 99AB64359 | thao tác sai (C không trong bãi) | từ chối "không có trong bãi" | **tu_choi notinside** ✔ (22:06:10) | server (conf 0.997) | 1 | – (quyết định sau 1975) | 1975 | E đặt lại A1 lúc 22:05:55 -> ô A1 có xe nhưng **không có biển** trên dashboard | ✔ | hạn chế: nhấc xe khỏi ô rồi đặt lại thì mất gán biển (pi_gate chỉ gán biển cho xe vừa qua cổng vào). Xe C đứng lại ở cảm biến ra -> từ chối lặp thêm 4 lần (22:06:29 … 22:07:25), đều đúng "notinside" |
| 14 | vào | B 99H143121 (che biển) | che biển số | từ chối "không đọc được" | **tu_choi unreadable** ✔ (22:08:17) | server – không tìm thấy biển (3 lần, mỗi lần ~0.1 s) | 3 | – (quyết định sau 3331) | 3331 | – | ✔ | đọc đủ MAX_ATTEMPTS = 3 lần rồi từ chối; chỉ 1 lần từ chối (xe được nhấc ra). Loại khỏi đánh giá biển số |
| 15 | vào | B 99H143121 | **parking_hybrid dừng** (22:09:31) | vào; dashboard báo đỏ; cổng vẫn chạy | vào ✔ (22:10:43) + bo_qua repeat (22:10:48) | server (conf 0.992) | 1 | 2375 (ổn định 404 + nhận diện 1244) | 4577 | slots_online = False; chỗ trống tính dự phòng 6 − 4 = 2 ✔; chưa gán ô (chờ hybrid) | ✔ | cổng hoạt động bình thường khi mất dịch vụ ô đỗ |
| 16 | ra | F 15A67890 | hybrid vẫn dừng | ra | ra ✔ (22:12:04) | server (conf 0.995) | 1 | 2685 (ổn định 402 + nhận diện 1554) | 7644 | phí 5.500 đ (đỗ 10 phút 57 s -> 11 phút × 500) ✔; slots_online = False | ✔ | |
| 17 | vào | C 99AB64359 | **parking_hybrid bật lại** (22:12:15) | vào; slots_online trở lại, ô đúng | vào ✔ (22:13:39) + bo_qua repeat (22:13:44) | server (conf 1.0) | 1 | 2762 (ổn định 405 + nhận diện 1629) | 4964 | slots_online = True ✔; gán **B1** sau 14.7 s ✔; xe B (lượt 15) được gán **A3** lúc 22:12:40 (116.9 s sau khi vào, ngay khi hybrid chạy lại) ✔ | ✔ | INIT sau khi bật lại: A1, A2, A3 = xe, nền sạch |
| 18 | ra | A 99H142121 | – | ra, có phí | ra ✔ (22:14:37) | server (conf 0.985) | 1 | 2468 (ổn định 403 + nhận diện 1344) | 5826 | phí 5.500 đ (đỗ 10 phút 39 s -> 11 phút × 500) ✔; A2 trống từ 22:14:31 | ✔ | |
| 19 | ra | E 99H145219 | – | ra, có phí | ra ✔ (22:15:08) | server (conf 0.956) | 1 | 2707 (ổn định 405 + nhận diện 1577) | 5813 | phí 8.000 đ (đỗ 15 phút 35 s -> 16 phút × 500) ✔; A1 trống từ 22:15:06 | ✔ | ra bình thường dù ô A1 mất gán biển từ lượt 13 |
| 20 | ra | B 99H143121 | – | ra, có phí | ra ✔ (22:15:41) | server (conf 0.993) | 1 | 2632 (ổn định 403 + nhận diện 1505) | 5436 | phí 2.500 đ (đỗ 4 phút 59 s -> 5 phút × 500) ✔; A3 trống từ 22:15:40 | ✔ | kết thúc: bãi còn C ở B1 (count_inside 1, free 5) ✔ |

## Tổng hợp (eval_system.py, results/system_20261202_221606)

Bằng chứng buổi thử (lưu trong git): `system_test/buoi_20_luot_0212/` – timing.csv, kich_ban.csv, parking_buoi_thu.db, dong_thua.csv, gate_buoi_thu.log (đoạn log của buổi thử, đã bỏ dòng GET và che IP Pi), timing_luot1_nham_215221.csv (lần chạy lượt 1 bị hủy).
Lệnh: `python smart_parking/eval/eval_system.py --timing system_test/buoi_20_luot_0212/timing.csv --db system_test/buoi_20_luot_0212/parking_buoi_thu.db --from "2026-12-02 21:53:00"`

| Chỉ số | Kết quả | Số lượt |
|---|---|---|
| Lượt đúng kết quả (vào / ra / từ chối đúng lý do / bỏ qua lặp) | 100 % | 20 |
| Đúng biển số (trừ lượt 14 che biển) | 100 % | 19 |
| Đúng nguồn ALPR (server / local theo kịch bản) | 100 % | 20 |
| Đúng ô đỗ | 100 % | 9 |
| Phí đúng (timing.csv = parking.db = công thức) | 100 % | 8 |
| Cảm biến → lệnh mở cổng, tất cả (ms TB / P95 / max) | 3391 / 8037 / 9196 | 17 |
| – bình thường | 2637 / 2778 / 2817 | 10 |
| – có sự cố | 4469 / 8761 / 9196 | 7 |
| Nhận diện bằng server (ms TB / P95 / max) | 1647 / 2796 / 2915 | 18 |
| Nhận diện bằng LocalALPR trên Pi | 7347 / 8000 / 8072 | 2 |

6 dòng timing không thuộc lượt nào (`dong_thua.csv`): từ chối lặp lại khi xe đứng yên trước cảm biến sau lần từ chối
(lượt 12: 2 dòng, lượt 13: 4 dòng) – đều đúng lý do. Hạn chế ghi nhận: nhấc xe khỏi ô rồi đặt lại thì ô mất gán biển (lượt 13).

## Hạn chế ghi nhận

1. **Nhấc xe khỏi ô rồi đặt lại làm mất gán biển (lượt 13).** pi_gate chỉ gán biển cho ô khi ô chuyển trống -> có xe
   và đang có xe vừa qua cổng vào chờ gán (`pending`). Lượt 12–13 xe E được nhấc khỏi A1 (ô trống -> xóa biển của A1)
   rồi đặt lại lúc 22:05:55 -> A1 có xe nhưng dashboard không hiện biển đến khi E ra (lượt 19). Không ảnh hưởng thu phí
   (cổng ra đối chiếu danh sách xe trong bãi), chỉ ảnh hưởng hiển thị biển theo ô.
2. **Từ chối lặp khi xe đứng yên trước cảm biến** (lượt 12: 3 lần, lượt 13: 5 lần): sau mỗi lần từ chối hệ thống chờ
   xe rời cảm biến tối đa `DENY_CLEAR_TIMEOUT` = 15 s, nghỉ `COOLDOWN` = 2 s rồi đọc lại; mỗi lần đều gửi ảnh lên server.
3. **Nhận diện trên Pi chậm** (LocalALPR TB 7.3 s so với server 1.6 s) -> khi mất laptop, thời gian cảm biến -> mở cổng
   tăng lên 7.7–9.2 s.
4. Lần gọi server đầu tiên sau khi khởi động lại server chậm hơn (2.4 s so với ~1.1 s) do khởi động nóng GPU (lượt 10).
