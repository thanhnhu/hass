# CLAUDE.md

# Quy ước build

**Mọi thứ cần build/compile (ESPHome, PlatformIO, firmware, image, ...) chạy trên VPS Oracle qua `ssh oracle`.**
Không build trên máy Windows này và không dùng WSL (kể cả `wsl -d Debian -e ...` trong tài liệu cũ).

- VPS: `ssh oracle` (alias trong `~/.ssh/config`), Ubuntu **aarch64**, 4 core, ~23 GB RAM, có Docker.
- Từ oracle với tới được LAN nhà (qua Tailscale), nên build xong nạp OTA thẳng từ đó được
  (đã kiểm tra: ping được hub IR `192.168.2.4` và TV Box `192.168.2.18`).
- ESPHome trên oracle nằm trong venv: `~/esphome-venv` (2026.12.1) và `~/esphome-2026.9.1-venv` (cho board giọng nói
  `esp32-s3-aiagent`; từ 2026.12 ESPHome chuyển sang ESP-IDF 6, chưa thử trên board này). Thiếu gì thì cài vào venv,
  đừng cài vào Python hệ thống.
- Source trên Windows là bản gốc: đồng bộ lên oracle rồi mới build. File bí mật (`secrets.yaml`, đã gitignore)
  phải copy riêng, đừng commit.
- Chỉ dùng máy Windows để sửa file, git, và nạp qua cổng COM khi buộc phải nạp dây.

# Home Assistant (TV Box `192.168.2.18`)

- Chạy bằng Docker Compose **ngoài CasaOS**, không dùng giao diện CasaOS để cập nhật hay gỡ HA:
  `/opt/homeassistant/docker-compose.yml`, config ở `/opt/homeassistant/config`, container `homeassistant`.
- Cập nhật: `ssh root@192.168.2.18 'cd /opt/homeassistant && docker compose pull && docker compose up -d'`.
  Trước khi nâng cấp lớn: `docker compose stop`, `ha-history save`, tar thư mục `config` vào `/opt/homeassistant/backups/`.
- Lịch sử (biểu đồ, nhật ký hoạt động) nằm trong RAM: `/run/ha_history/home-assistant_v2.db`. Dịch vụ `ha-history` chép xuống
  `config/home-assistant_v2.db` mỗi 12 giờ và khi tắt máy, nên file trong `config` có thể cũ đến 12 giờ. Mã nguồn: `ha-history/`.
- Log chi tiết ở `/opt/homeassistant/config/home-assistant.log` (log của container rất ít).
  Nhật ký hệ thống của box (`journalctl`) chỉ nằm trong RAM, mất khi khởi động lại.
- Trợ lý giọng nói nối tới voice-router qua integration Wyoming (`conversation.voice_router`, `100.92.183.123:10310`).
- Điều hoà: `ar-smart-ir/ha-package-dieuhoa.yaml` (chép vào `/opt/homeassistant/config/packages/dieuhoa.yaml`), điều khiển `climate.dieu_hoa_samsung`.
- Mọi thiết bị IR (điều hoà, quạt, TV) dùng integration **Smart IR Hub** (`custom_components/smart_ir_hub`, mã nguồn `d:\Working\Projects\ha-smart-ir-hub`).
  AR Smart IR đã gỡ khỏi HA ngày 2026-12-22.
- Quạt Mitsubishi phòng khách (`fan.quat_phong_khach`) dùng codeset tự tạo 9001, có sẵn trong Smart IR Hub (`codes/fan/9001.json`,
  cùng mã với `ar-smart-ir/fan-mitsubishi-phong-khach.json`). Remote chỉ có nút nguồn kiểu bật/tắt chung, nên bấm remote thật thì trạng thái trong HA lệch.

