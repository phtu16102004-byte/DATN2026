# Môi trường thử nghiệm

## Laptop

Thử nghiệm chạy trên laptop cùng model, cùng cấu hình với bảng dưới; phiên bản phần mềm lấy từ venv dự án.

### Phần cứng và hệ điều hành
| Thành phần | Thông số |
|---|---|
| CPU | 12th Gen Intel Core i5-12450H (8 nhân, 12 luồng) |
| RAM | 16 GB (2 × 8 GB, 3200 MT/s) |
| GPU rời | NVIDIA GeForce GTX 1650, 4 GB VRAM, driver 581.83 (hỗ trợ CUDA tối đa 13.0) |
| GPU tích hợp | Intel UHD Graphics |
| Hệ điều hành | Windows 11 Pro 25H2 (build 10.0.26200), 64-bit |

### Phần mềm (venv dự án `smart_parking/venv`)
| Gói | Phiên bản |
|---|---|
| Python | 3.12.8 |
| ultralytics | 8.4.173 |
| torch | 2.5.1+cu121 (bản hỗ trợ CUDA 12.1) |
| torchvision | 0.20.1+cu121 |
| opencv-python | 5.0.0.93 (kèm opencv-python-headless 5.0.0.93) |
| easyocr | 1.7.2 |
| numpy | 2.5.2 |
| flask | 3.1.3 |

Ghi chú: venv `cho_trong/venv` (dùng để thu ảnh/train) là Python 3.12.8, ultralytics 8.4.183,
torch 2.14.1 (bản CPU), torchvision 0.29.1, opencv-python 5.0.0.93, numpy 2.5.4.

## Raspberry Pi 4

### Phần cứng và hệ điều hành
| Thành phần | Thông số |
|---|---|
| Model | Raspberry Pi 4 Model B Rev 1.5 |
| CPU | ARM Cortex-A72, 4 nhân, tối đa 1.8 GHz |
| RAM | 4 GB (hệ thống báo 3.7 GiB khả dụng), swap 2 GB |
| Thẻ nhớ | 29 GB (phân vùng gốc) |
| Hệ điều hành | Raspberry Pi OS dựa trên Debian GNU/Linux 13 (trixie), 64-bit (aarch64), kernel 6.18.50+rpt-rpi-v8 |
| Python hệ thống | 3.13.5 |

### Phần mềm (venv dự án `~/smart_parking/venv`, tạo với `--system-site-packages`)
| Gói | Phiên bản |
|---|---|
| Python | 3.13.5 |
| ultralytics | 8.4.177 |
| torch | 2.14.1+cpu |
| torchvision | 0.29.1+cpu |
| opencv-python-headless | 5.0.0.93 |
| easyocr | 1.7.2 |
| numpy | 2.2.4 |
| flask | 3.1.3 |
| gpiozero | 2.0.1 |
| lgpio | 0.2.2.0 (kèm rpi-lgpio 0.6) |
| picamera2 | 0.3.37 |
| requests | 2.32.3 |

## Camera

Loại camera: 3 × webcam USB VOVOVA Webcam Máy Tính 1080p/720p.

3 camera USB cắm vào Raspberry Pi 4 (driver `uvcvideo`, tên thiết bị "USB Composite Device: USB Camer").
Định dạng hỗ trợ: MJPG 1920x1080 / 1280x720 / 640x480 / 640x360 / 352x288 @ 30 hoặc 25 fps;
YUYV 640x480 / 640x360 / 352x288 / 320x240 @ 30 fps.

Camera được mở bằng đường dẫn cố định theo cổng USB (`CAM_BY_PATH` trong `pi/pi_config.py`):
`/dev/v4l/by-path/platform-fd500000.pcie-pci-0000:01:00.0-usb-0:<cổng>:1.0-video-index0`

| Cổng USB | Vai trò | Biến cấu hình | /dev/videoN (28/11) | /dev/videoN (sau khởi động lại 29/11) |
|---|---|---|---|---|
| 1.1 | Cổng vào | `CAMERA_INDEX["in"]` | video0 | video0 |
| 1.4 | Cổng ra | `CAMERA_INDEX["out"]` | video2 | video4 |
| 1.2 | Giám sát ô đỗ (từ trên xuống) | `CAMERA_TOP` (--source mặc định của parking_hybrid.py) | video4 | video2 |

Mỗi camera còn một nút metadata (`-video-index1`, số lẻ kế tiếp), không lấy được ảnh.

Độ phân giải sử dụng theo vai trò:

| Vai trò | Độ phân giải thu | Ghi chú |
|---|---|---|
| Cổng vào | 1280x720, MJPG | `CAMERA_SIZE` trong `pi/pi_config.py` |
| Cổng ra | 1280x720, MJPG | `CAMERA_SIZE` trong `pi/pi_config.py` |
| Giám sát ô đỗ (từ trên xuống) | 640x480, MJPG | `CAM_SIZE`, `CAM_FOURCC` trong `pi/parking_slots.py`; ảnh được nắn phối cảnh thành 500x460 px (`BOARD_W` × `BOARD_H` = 50 × 46 cm, `SCALE` = 10 px/cm trong `pi/parking_slots.py`) |

Cả 3 camera cùng loại (USB ID 4c4a:4a55), không có số serial riêng; số /dev/videoN đổi sau khi khởi động lại
(xem bảng trên: cổng ra và camera ô đỗ đã tráo số), chỉ cổng USB vật lý (1.1 / 1.2 / 1.4) là cố định -> phải cắm đúng cổng.

Các thiết bị /dev/video10–16, 18–23, 31 là bộ mã hóa/giải mã và ISP nội bộ của Raspberry Pi, không phải camera.
