# Home Assistant: hồng ngoại trong LAN và trợ lý giọng nói tiếng Việt

- **Hồng ngoại:** điều hoà, quạt và TV điều khiển trong LAN bằng integration
  [Smart IR Hub](https://github.com/thanhnhu/ha-smart-ir-hub), phát và thu qua hai hub ESPHome.
- **Giọng nói:** micro ESP32-S3 → Home Assistant → voice-router, giao được việc cho Claude Code.

| Máy | Chạy gì |
|---|---|
| TV Box `192.168.2.18` (Armbian) | Home Assistant, Mosquitto, loa Bluetooth, music-stream |
| VPS Oracle `100.92.183.123` | voice-router, claude-runner, stt-proxy, Whisper, Piper, VieNeu-TTS, bot Telegram; build firmware |

Quy ước build và vận hành Home Assistant: [CLAUDE.md](CLAUDE.md).

## Thư mục

| Thư mục | Nội dung | Thiết bị |
|---|---|---|
| [`esp32-s3-aiagent/`](esp32-s3-aiagent/README.md) | Trợ lý giọng nói: firmware và các dịch vụ trên Oracle, TV Box | `esphome-esp32-s3`, `192.168.2.13` (DHCP) |
| `esp-12f/` | Hub IR cho điều hoà phòng ngủ, kèm cảm biến nhiệt độ và độ ẩm | `esphome-hub-ir`, `192.168.2.4` |
| [`tuya-s06-ir-esphome/`](tuya-s06-ir-esphome/README.md) | Hub IR cho quạt và TV phòng khách: Tuya S06 chạy ESPHome | `esphome-s06-ir` |
| `ar-smart-ir/` | Package điều hoà cho HA và bộ mã quạt Mitsubishi (tên thư mục có từ thời AR Smart IR) | — |
| `tvbox-migrate/` | Sao lưu và khôi phục cấu hình TV Box (Home Assistant, CasaOS, Tailscale, loa…) khi cài lại hệ điều hành. Cách dùng ở đầu mỗi script | TV Box |
| `ha-history/` | Giữ lịch sử Home Assistant trong RAM, chép xuống eMMC mỗi 12 giờ và khi tắt máy. Cách cài và cách bỏ ở đầu file `ha-history` | TV Box |
| [`proxmox/network-failover/`](proxmox/network-failover/README.md) | Chuyển mạng dự phòng cho Proxmox | — |

Không còn dùng, giữ để tham khảo: [`esp32-s3/`](esp32-s3/README.md) (firmware IR thử nghiệm) và
[`tuya-s06-ir/`](tuya-s06-ir/README.md) (S06 với firmware Tuya).

## Hồng ngoại

```
Dashboard / giọng nói ──► Home Assistant ──► Smart IR Hub ──► hub ESPHome ──► thiết bị
                                                  ▲                │
                                                  └── mắt thu ◄────┘ ◄── remote thật
```

| Thiết bị | Entity | Hub | Bộ mã |
|---|---|---|---|
| Điều hoà Samsung phòng ngủ | `climate.dieu_hoa_samsung` | ESP-12F | 1408 |
| Quạt Mitsubishi phòng khách | `fan.quat_phong_khach` | S06 | 9001 (tự học từ remote) |
| TV Samsung phòng khách | `media_player.living_room_tv_samsung_phong_khach` | S06 | 1060 |

- Firmware hai hub chỉ phát và thu IR; mã của từng thiết bị nằm trong Smart IR Hub.
- **Thêm thiết bị:** *Cài đặt → Thiết bị & dịch vụ → Smart IR Hub*, chọn hãng rồi chọn hub ở gần thiết bị. Cài đặt và cách
  học remote: xem [README của Smart IR Hub](https://github.com/thanhnhu/ha-smart-ir-hub/blob/main/README.vi.md).
- **Trạng thái có thể lệch:** thiết bị IR không báo lại, HA chỉ biết lần bấm remote nào mà mắt thu nghe được. Remote quạt dùng
  chung một nút bật/tắt nên dễ lệch nhất: bấm nút **Chỉnh lại bật/tắt** trên trang thiết bị.

### Package điều hoà

[`ar-smart-ir/ha-package-dieuhoa.yaml`](ar-smart-ir/ha-package-dieuhoa.yaml) chép vào `/config/packages/dieuhoa.yaml` của HA. Package tạo
các helper và script `dieuhoa_*` cho giọng nói, đồng bộ hai chiều với `climate.dieu_hoa_samsung`, và tắt điều hoà lúc 8 giờ sáng mỗi
ngày. Bật khi HA đã ghi là bật (hoặc tắt khi đã ghi là tắt) vẫn gửi lại mã, để sửa trạng thái lệch.

### Hub ESP-12F

ESP8266, phát IR ở **GPIO13**, thu IR ở **GPIO12**, cảm biến HDC1080 (I2C, SDA=GPIO2, SCL=GPIO0). Firmware đang chạy là
`esp-12f.init.yaml`. `esp-12f.yaml` và các file mã đi kèm là bản cũ, không còn dùng.

## Trợ lý giọng nói

```
ESP32-S3 ("Hey Jarvis") ──► Home Assistant ──► voice-router ──► lệnh nhà, giá vàng, nhạc, hỏi đáp (Gemini)
Telegram ───────────────────────────────────►       └── "Jarvis ơi, ..." ──► Claude Code
```

Chép lời bằng Gemini (Whisper dự phòng), đọc bằng giọng Mỹ Duyên (VieNeu-TTS) hoặc Piper. Tài liệu đầy đủ:
[esp32-s3-aiagent/README.md](esp32-s3-aiagent/README.md).

## Build và nạp firmware

Chạy trên Oracle, trong thư mục đã đồng bộ source. WiFi lấy từ `secrets.yaml` (`wifi_ssid`, `wifi_password`) trong từng thư mục;
file này không commit nên phải chép riêng.

```bash
~/esphome-venv/bin/esphome run  <file>.yaml --device <IP> --no-logs   # kiểm tra, build, nạp OTA
~/esphome-venv/bin/esphome logs <file>.yaml --device <IP>
```

Riêng `esp32-s3-aiagent` dùng `~/esphome-2026.9.1-venv`. Lần đầu, khi board chưa có OTA, phải nạp dây: ESP dùng `firmware.factory.bin`
qua https://web.esphome.io, còn S06 xem [README riêng](tuya-s06-ir-esphome/README.md).
