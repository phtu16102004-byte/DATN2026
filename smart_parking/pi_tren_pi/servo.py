from gpiozero import AngularServo
from time import sleep

# Khai báo MG90S kết nối chân GPIO 18
# Dải xung tiêu chuẩn của MG90S: 0.5ms (0 deg) đến 2.5ms (180 deg)
servo = AngularServo(
    26,
    min_angle=0,
    max_angle=180,
    min_pulse_width=0.5 / 1000,
    max_pulse_width=2.5 / 1000
)

print("Đang kiểm tra Servo MG90S...")

try:
    while True:
        print("Quay về 0 độ")
        servo.angle = 0
        sleep(3)

        print("Quay về 90 độ (Chính giữa)")
        servo.angle = 90
        sleep(3)

        print("Quay về 180 độ")
        servo.angle = 180
        sleep(3)

except KeyboardInterrupt:
    servo.value = None  # Tắt phát xung để chống nóng servo khi nghỉ
    print("\nĐã dừng chương trình.")