import sys
import requests

SERVER_URL = "http://192.168.16.110:5000/recognize"  # IP laptop đang chạy server_alpr.py


def send_image(path):
    with open(path, "rb") as f:
        r = requests.post(SERVER_URL, files={"image": f}, timeout=60)
    try:
        return r.json()
    except ValueError:
        return {"success": False,
                "error": f"Server trả về không phải JSON (HTTP {r.status_code}). Xem terminal của server để biết lỗi.",
                "body": r.text[:300]}


if __name__ == "__main__":
    result = send_image(sys.argv[1] if len(sys.argv) > 1 else "test.jpg")
    print(result)
    if result.get("success"):
        print("Bien so:", result["plate"])