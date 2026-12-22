# Firmware IR ESP32-S3 (thử nghiệm, không dùng)

> Thử nghiệm cũ, không nạp trên board nào. Board ESP32-S3 đang chạy [`esp32-s3-aiagent`](../esp32-s3-aiagent/README.md), dùng chung
> hostname nên chỉ nạp một trong hai. IR hiện do [Smart IR Hub](https://github.com/thanhnhu/ha-smart-ir-hub) điều khiển.

## Cấu trúc thư mục

```
esp32-s3/
├── custom_components/
│   └── samsung_raw_climate/         # Custom Climate platform điều khiển Samsung Raw IR
├── devices/
│   ├── samsung_ac/
│   │   └── samsung_ac_codes.h       # Mảng xung điều khiển điều hoà Samsung (18°C-30°C, các chế độ, Bật/Tắt)
│   └── fan/
│       └── fan_codes.h              # Mảng xung quạt (tăng/giảm tốc độ, xoay)
├── ir_dispatch.h                    # Bộ định tuyến tìm mã IR theo tên gọi
├── esp32-s3.yaml                    # File cấu hình ESPHome cho ESP32-S3 (RMT, Web Server, WiFi, API Service)
├── ha-package-esphome-ir.yaml       # Package Home Assistant (helpers, automation gọi service ESPHome)
├── generate_ir_codes.py             # Script trích xuất và dịch mã từ Tuya JSON sang C++ header
└── tuya_ir_codes.json               # Mã nguồn hồng ngoại gốc dạng base64
```

## Điểm kỹ thuật quan trọng của Điều hoà Samsung & Phần cứng
- **Wake-up pulse**: Điều hoà Samsung yêu cầu xung mồi đầu tiên `+468us, -17827us` để đánh thức mắt nhận trước khi nhận các block dữ liệu.
- **RMT Driver trên ESP-IDF 5.x**: ESP32-S3 dùng streaming encoder, chỉ cần đặt `rmt_symbols: 64` (không đặt quá cao tránh lỗi `out of RMT symbol memory`).
- **Logic kích tín hiệu (Chân Signal)**:
  - Cấu hình hiện tại đặt `inverted: true` (kích mức **LOW** - Active LOW) phù hợp với các module dùng transistor PNP (mã dán `2TY` / `S8550` như `transmitter v1221`).
  - Khi kích mức LOW, chân `VCC` của module nên cắm vào **3.3V** của ESP32 (thay vì 5V) để mức HIGH từ GPIO ngắt hoàn toàn transistor.
  - Nếu module dùng transistor NPN (`J3Y` / `S8050`), đổi lại `inverted: false` và cắm `VCC` vào 5V.
  - *Mẹo test nhanh:* Rút dây `DAT`, chạm vào `GND` (nếu đèn báo sáng $\rightarrow$ kích LOW) hoặc `VCC` (nếu đèn sáng $\rightarrow$ kích HIGH).
- **Web Server**: firmware này bật `web_server: port: 80` — truy cập `http://<IP của board>` khi board đang chạy firmware IR.

## Tích hợp Home Assistant (khi nạp firmware này)
1. Expose thực thể climate "Điều Hoà Samsung" (Cool, Dry, Fan only, Auto, 18–30°C) và service
   `esphome.esphome_esp32_s3_send_ir_code`.
2. `tuya-s06-ir/ha-package-tuya-ir.yaml` bắn song song `tuya_ir.send_code` và
   `esphome.esphome_esp32_s3_send_ir_code`, cả hai có `continue_on_error: true`.
3. `esp32-s3/ha-package-esphome-ir.yaml` là package thay thế chỉ dùng ESP32-S3 (không dùng song song với `tuya_ir.yaml`).

