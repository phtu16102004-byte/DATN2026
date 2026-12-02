# V1 – kết quả SAU khi sửa lỗi B3 (chỉ tham khảo, KHÔNG phải số liệu kiểm chứng chính thức)

- Số liệu kiểm chứng chính thức của V1 là results/V1_20261201_005138/ (trước khi sửa).
- Sửa: HybridMonitor._commit – ô được chốt "có xe" (mọi nguồn) mà ratio < OCC_ON -> đánh dấu "nền chưa sạch".
- Cùng video, truth, nền trống ghép (videos/V1_nen_trong_topdown.png), tham số mặc định; chạy hybrid2@416, hybrid2@416_ref.

| Cấu hình (bản b) | Trước sửa | Sau sửa |
|---|---|---|
| hybrid2@416 | Acc 0.919, F1 0.876, đoạn sai FP/FN 1/4, tg sai 42.7/13.7 s, bỏ sót 1/5 | Acc 0.980, F1 0.967, đoạn sai 0/4, tg sai 0.0/13.7 s, bỏ sót 0/5 |
| hybrid2@416_ref | Acc 0.9996, F1 0.9994, đoạn sai 0/2 | không đổi |

- Đoạn FN 13.7 s ở B3 (59–73 s, đèn tối làm YOLO sót xe và nền bị chụp lại khi xe còn đỗ) vẫn còn – bản sửa chỉ
  xử lý đoạn FP 44.8 s sau khi xe rời đi.
- S1–S7: kết quả hybrid2@416 và hybrid2@416_ref giống hệt trước sửa (quy tắc mới không được kích hoạt).
