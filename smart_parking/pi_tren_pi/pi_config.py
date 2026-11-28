# ===== Cấu hình Raspberry Pi 4: chỉ cần sửa file này =====

# --- Mạng ---
SERVER_URL = "http://192.168.1.31:5000/recognize"   # IP laptop đang chạy server_alpr.py (xem bằng ipconfig)
SLOTS_URL = "http://172.20.10.4:5001/slots"            # parking_hybrid.py monitor --serve (chạy trên Pi)
DASHBOARD_PORT = 8000                                # trang giám sát cho màn hình HDMI

# --- Chân GPIO (số BCM, KHÔNG phải số thứ tự chân vật lý) ---
PIN_IR_IN = 22          # cảm biến hồng ngoại cổng vào (Chân vật lý 15)
PIN_IR_OUT = 23         # cảm biến hồng ngoại cổng ra (Chân vật lý 16)
PIN_SERVO_IN = 12       # servo barrier vào (Chân vật lý 32)
PIN_SERVO_OUT = 13      # servo barrier ra (Chân vật lý 33)
IR_ACTIVE_LOW = True    # FC-51: có vật cản -> chân OUT xuống mức thấp. Cảm biến đảo mức thì đổi False
SERVO_CLOSED_ANGLE = 0  # góc khi đóng barrier
SERVO_OPEN_ANGLE = 90   # góc khi mở barrier
# Servo bị rung/giật: sudo apt install pigpio, sudo systemctl enable --now pigpiod,
# rồi chạy với biến môi trường GPIOZERO_PIN_FACTORY=pigpio

# --- Camera đọc biển số ---
CAMERA_BACKEND = "opencv"             # "opencv" (webcam USB) hoặc "picamera2" (camera CSI)
CAMERA_INDEX = {"in": 0, "out": 2}    # chỉ số camera của cổng vào và cổng ra (dùng chung 1 camera số 0)
CAMERA_SIZE = (1280, 720)
# Vùng cắt quanh biển trước khi gửi (tỉ lệ 0-1 theo khung hình: x1, y1, x2, y2).
# Camera cố định nên biển luôn ở một chỗ -> cắt sẵn giúp OCR đọc chính xác hơn. None = gửi cả khung.
PLATE_ROI = {"in": None, "out": None}

# --- Xe đã đăng ký (6 xe mô hình của bạn). Để [] = nhận mọi biển đọc chắc chắn ---
REGISTERED = []

# --- Bãi và phí ---
TOTAL_SLOTS = 6
FEE_PER_MINUTE = 500    # đồng / phút (demo; đổi theo ý bạn)
FREE_MINUTES = 0        # số phút đầu miễn phí
DB_FILE = "parking.db"

# --- Thời gian (giây) ---
DEBOUNCE_SECONDS = 0.4      # cảm biến phải báo liên tục chừng này mới tính là có xe
MAX_ATTEMPTS = 3            # số lần chụp và đọc biển cho mỗi xe
RETRY_DELAY = 0.5
BARRIER_OPEN_SECONDS = 6.0  # chờ xe đi qua tối đa chừng này
CLOSE_DELAY = 1.0           # xe qua rồi, chờ thêm chừng này mới đóng barrier
CLEAR_STABLE = 0.5          # cảm biến phải trống liên tục chừng này mới tính là xe đã rời
DENY_CLEAR_TIMEOUT = 15.0   # bị từ chối: chờ xe lùi ra khỏi cảm biến
COOLDOWN = 2.0
