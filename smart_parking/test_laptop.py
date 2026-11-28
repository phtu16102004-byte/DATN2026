import cv2
from ultralytics import YOLO

# 1. Nạp mô hình đã huấn luyện
MODEL_PATH = "slot_model.pt"
model = YOLO(MODEL_PATH)

# 2. Khởi tạo Webcam laptop (thay 0 bằng "duong_dan_video.mp4" nếu muốn test bằng video có sẵn)
SOURCE = 0
cap = cv2.VideoCapture(SOURCE)

if not cap.isOpened():
    print("[LỖI] Không thể kết nối với Webcam!")
    exit()

print("[INFO] Đang chạy nhận diện thử nghiệm... Nhấn 'q' để thoát.")

while True:
    ret, frame = cap.read()
    if not ret:
        print("[INFO] Đã kết thúc luồng video.")
        break

    # 3. Nhận diện vật thể với imgsz=416 (ngưỡng tin cậy conf=0.35)
    results = model.predict(
        source=frame,
        imgsz=416,      # Khớp với kích thước đã train cho Pi
        conf=0.35,      # Ngưỡng nhận diện (độ tin cậy > 35%)
        verbose=False   # Tắt log chi tiết ra terminal
    )

    # 4. Vẽ khung nhận diện (bounding box) lên khung hình
    annotated_frame = results[0].plot()

    # 5. Hiển thị lên cửa sổ màn hình
    cv2.imshow("Test Slot Model - Laptop Preview", annotated_frame)

    # Nhấn phím 'q' để thoát chương trình
    if cv2.waitKey(1) & 0xFF == ord('q'):
        break

# Giải phóng tài nguyên
cap.release()
cv2.destroyAllWindows()