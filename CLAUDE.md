# CLAUDE.md

# Quy ước build

**Mọi thứ cần build/compile (ESPHome, PlatformIO, firmware, image, ...) chạy trên VPS Oracle qua `ssh oracle`.**
Không build trên máy Windows này và không dùng WSL (kể cả `wsl -d Debian -e ...` trong tài liệu cũ).

- VPS: `ssh oracle` (alias trong `~/.ssh/config`), Ubuntu **aarch64**, 4 core, ~23 GB RAM, có Docker.
- Từ oracle với tới được LAN nhà (qua Tailscale), nên build xong nạp OTA thẳng từ đó được
  (đã kiểm tra: ping được hub IR `192.168.2.4` và TV Box `192.168.2.18`).
- Chưa cài sẵn `esphome` / `platformio` trên oracle (kiểm tra 2026-12-17): cài trong venv hoặc dùng
  Docker image trước khi build lần đầu, đừng cài vào Python hệ thống.
- Source trên Windows là bản gốc: đồng bộ lên oracle rồi mới build. File bí mật (`secrets.yaml`, đã gitignore)
  phải copy riêng, đừng commit.
- Chỉ dùng máy Windows để sửa file, git, và nạp qua cổng COM khi buộc phải nạp dây.

# Home Assistant (TV Box `192.168.2.18`)

- Chạy bằng Docker Compose **ngoài CasaOS**, không dùng giao diện CasaOS để cập nhật hay gỡ HA:
  `/opt/homeassistant/docker-compose.yml`, config ở `/opt/homeassistant/config`, container `homeassistant`.
- Cập nhật: `ssh root@192.168.2.18 'cd /opt/homeassistant && docker compose pull && docker compose up -d'`.
  Trước khi nâng cấp lớn: `docker compose stop`, tar thư mục `config` vào `/opt/homeassistant/backups/`.
- Log chi tiết ở `/opt/homeassistant/config/home-assistant.log` (log của container rất ít).
- Config cũ còn ở `/DATA/AppData/big-bear-home-assistant` (container `big-bear-home-assistant`, đang dừng) làm đường lùi; được phép xoá sau khi mọi thứ ổn định.
- Integration `extended_openai_conversation` đã sửa `manifest.json` (`openai>=2.21.0`, bỏ cận `<3`) vì HA 2026.12 ghim `openai==3.26.0`; bản trong repo: `esp32-s3-aiagent/compat/extended_openai_conversation/manifest.json`. Cập nhật lại integration này phải sửa lại như vậy.
- Điều hoà: `ar-smart-ir/ha-package-dieuhoa.yaml` (chép vào `/opt/homeassistant/config/packages/dieuhoa.yaml`).
- **AR Smart IR đã vá tay** (mất khi cập nhật integration, phải vá lại): `custom_components/ar_smart_ir/fan.py`, hàm `send_command`,
  thêm nhánh `elif isinstance(self._commands.get("default"), dict): command = self._commands["default"][speed]`
  (bản gốc 1.7.4 bỏ sót lớp `default` của codeset quạt, gây `KeyError`).
- Quạt Mitsubishi phòng khách dùng codeset tự tạo `ar-smart-ir/fan-mitsubishi-phong-khach.json`
  (chép vào `/opt/homeassistant/config/ar_smart_ir_import/fan/9001.json`, rồi gọi `ar_smart_ir.import_codes`).
  Quạt IR chỉ có nút nguồn toggle nên HA không có nút "bật" riêng: bật bằng cách chọn tốc độ.

