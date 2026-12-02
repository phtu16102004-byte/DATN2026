# ===== Cấu hình Raspberry Pi 4: chỉ cần sửa file này =====

# --- Mạng ---
SERVER_URL = "http://192.168.137.1:5000/recognize"  # laptop chạy server_alpr.py (địa chỉ laptop khi phát Mobile Hotspot)
SLOTS_URL = "http://127.0.0.1:5001/slots"            # parking_hybrid.py monitor --serve (chạy trên Pi)
SLOTS_TIMEOUT = 1.0         # giây, chờ /slots tối đa
SLOTS_POLL = 1.0            # giây, chu kỳ hỏi /slots
SLOTS_STALE = 10.0          # giây, quá hạn từ lần nhận /slots thành công gần nhất thì coi dữ liệu ô đỗ là cũ
DASHBOARD_PORT = 8000                                # trang giám sát cho màn hình HDMI

# --- Nhận diện biển số ---
ALPR_MODE = "server"        # "server" (laptop), "local" (LocalALPR trên Pi), "auto" (server, lỗi thì Pi); ghi đè bằng --alpr
SERVER_TIMEOUT = 3          # giây, chờ server_alpr.py trả lời tối đa
SEND_MAX_WIDTH = 1280       # ảnh rộng hơn mức này thì thu nhỏ trước khi gửi lên server
ALPR_RETRY_SERVER = 30      # giây, chế độ auto: laptop lỗi thì dùng LocalALPR chừng này rồi mới thử lại server
ALPR_PRELOAD = "startup"    # chế độ auto - lúc nạp LocalALPR dự phòng (nạp nền, nạp xong thì giữ lại):
                            #   "on_offline" = ngay khi kiểm tra thấy laptop mất kết nối | "startup" = khi khởi động
                            #   "lazy" = chỉ nạp khi có xe mà laptop không trả lời (xe phải chờ nạp)
SERVER_HEALTH_EVERY = 5     # giây, chu kỳ kiểm tra laptop (/health) cho đèn trạng thái trên dashboard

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

# --- Camera ---
# 3 camera USB cùng loại, không có số serial: số /dev/videoN có thể đổi sau khi khởi động lại.
# Dùng đường dẫn cố định theo CỔNG USB VẬT LÝ (/dev/v4l/by-path/...), cắm đúng cổng:
#   cổng 1.1 = cổng vào, cổng 1.4 = cổng ra, cổng 1.2 = camera từ trên xuống. Vẫn chấp nhận số như cũ (vd 0, 2, 4).
CAM_BY_PATH = "/dev/v4l/by-path/platform-fd500000.pcie-pci-0000:01:00.0-usb-0:{port}:1.0-video-index0"
CAMERA_BACKEND = "opencv"             # "opencv" (webcam USB) hoặc "picamera2" (camera CSI, chỉ dùng số)
CAMERA_INDEX = {"in": CAM_BY_PATH.format(port="1.1"),    # camera cổng vào và cổng ra của pi_gate.py
                "out": CAM_BY_PATH.format(port="1.4")}   # (in == out -> hai cổng dùng chung 1 camera)
CAMERA_TOP = CAM_BY_PATH.format(port="1.2")              # camera từ trên xuống: --source mặc định của parking_hybrid.py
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
TIMING_CSV = "timing.csv"   # mỗi lần cảm biến kích hoạt + mỗi lần gán biển cho ô ghi 1 dòng (đánh giá toàn hệ thống)

# --- Thời gian (giây) ---
DEBOUNCE_SECONDS = 0.4      # cảm biến phải báo liên tục chừng này mới tính là có xe
MAX_ATTEMPTS = 3            # số lần chụp và đọc biển cho mỗi xe
RETRY_DELAY = 0.5
BARRIER_OPEN_SECONDS = 6.0  # chờ xe đi qua tối đa chừng này
CLOSE_DELAY = 1.0           # xe qua rồi, chờ thêm chừng này mới đóng barrier
CLEAR_STABLE = 0.5          # cảm biến phải trống liên tục chừng này mới tính là xe đã rời
DENY_CLEAR_TIMEOUT = 15.0   # bị từ chối: chờ xe lùi ra khỏi cảm biến
REPEAT_IGNORE_SECONDS = 20  # cảm biến kích hoạt lại bởi chính xe vừa qua cổng đó trong chừng này giây -> bỏ qua
COOLDOWN = 2.0
