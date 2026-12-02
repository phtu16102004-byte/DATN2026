# V1 – số liệu kiểm chứng chính thức (giữ nguyên, không chạy lại)

- Video: videos/V1.mp4 (120 s, 1800 khung, 15 fps, 0 khung hỏng), quay 01/12/2026 trên Pi bằng record_video.py.
- Truth: truth/truth_V1.csv (commit d410b7e). 5 lần đổi trạng thái; đầu video A2 và B3 đã có xe.
- Cấu hình: roi_ref, yolo@416, hybrid@416_ref, hybrid2@416_ref, hybrid2@416. Tham số mặc định, KHÔNG chỉnh theo V1.
- Khoảng 59–66 s ánh sáng sa bàn đổi mạnh (tối/vàng rồi sáng lại).

**Ghi chú: calib khác buổi quay S1–S7 do lắp đặt lại; nền trống ghép từ chính V1.**

## Ảnh nền trống cho các cấu hình _ref (cần ghi rõ trong báo cáo)
- Calib của V1 khác S1–S7 do lắp đặt lại camera sau khi di chuyển (calib.json, slots.json đặt lại lúc 01/12/2026 00:29,
  trước khi quay V1), và V1_reference.png có xe ở A2, B3 -> không có ảnh bãi trống đúng hình học V1.
- Thử chuyển S1_nen_trong_topdown.png sang hình học V1: không dùng được (ánh sáng khác, ô A3 trống có ratio ~0.85).
- Vì vậy nền trống được GHÉP TỪ CHÍNH V1: khung 115 s (đã biến đổi phối cảnh, chỉ B1 có xe), vùng ô B1 (nới 15 px)
  lấy từ khung 80 s (B1 trống). Lưu ở videos/V1_nen_trong_topdown.png. Các ô trống có ratio 0.00 với nền này.
- Hạn chế: nền có cùng điều kiện ánh sáng với cuối video nên các cấu hình _ref trên V1 có phần thuận lợi hơn
  thực tế (thực tế nền trống được chụp trước phiên).

## Trạng thái của thư mục này
- Đây là kết quả V1 TRƯỚC khi sửa lỗi B3 (parking_hybrid.py ở commit 8c963a7) = SỐ LIỆU KIỂM CHỨNG CHÍNH THỨC.
- Kết quả sau khi sửa lỗi B3 ("danh dau lai nen chua sach") ghi riêng ở results/V1_20261201_020207/ – chỉ để tham khảo,
  vì cách sửa được nghĩ ra sau khi xem V1 nên V1 không còn là dữ liệu kiểm chứng độc lập cho bản sau sửa.

## Lệnh đã chạy
python eval_slots.py --video videos/V1.mp4 --truth truth/truth_V1.csv --model smart_parking/pi/best_car.pt
  --configs roi_ref,yolo@416,hybrid@416_ref,hybrid2@416_ref,hybrid2@416 --ref-empty videos/V1_nen_trong_topdown.png --out results/
