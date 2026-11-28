from ultralytics import YOLO

# 1. Load mô hình YOLOv8n gốc (hoặc thay bằng "slot_model.pt" của bạn)
model = YOLO("yolov8n.pt")

# 2. Bật camera thử nghiệm trực tiếp
model.predict(source=0, show=True, imgsz=416, conf=0.35)