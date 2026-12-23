#!/usr/bin/env bash
# Khôi phục bản sao lưu của backup.sh lên Armbian trixie (arm64). Chạy trên box bằng root:
#   ./restore.sh tvbox-config.tar.zst [--images=FILE] [--no-containers] [--force]   ("-" thay tên file: đọc từ stdin)
#   ./restore.sh --check          kiểm tra sau khi khởi động lại
#
# --images=FILE    lấy image từ file của "docker save" thay vì tải từ mạng, để giữ đúng phiên bản đang dùng:
#                  ssh root@BOX 'docker save ghcr.io/home-assistant/home-assistant:stable eclipse-mosquitto' > images.tar
# --no-containers  không tải image Docker, không chép cấu hình Home Assistant (dùng khi chạy thử trên RAM:
#                  image HA giải nén ra 3,6 GB)
# --force          cho phép chạy trên máy không phải Armbian
#
# Mạng vẫn do NetworkManager của Armbian quản lý. Cấu hình WiFi và MAC cũ chỉ có hiệu lực sau khi khởi động lại,
# nên phiên SSH đang mở không bị ngắt.
set -euo pipefail

PACKAGES=(
    docker-ce docker-ce-cli containerd.io docker-compose-plugin tailscale cloudflared
    samba smbclient cifs-utils mpd mpc mpv ffmpeg bluez bluez-tools pipewire pipewire-audio pipewire-pulse
    wireplumber libspa-0.2-bluetooth pulseaudio-utils alsa-utils hostapd dnsmasq iw rfkill
    cockpit cockpit-storaged cockpit-packagekit fish python3 rsync zstd
    mergerfs udevil ntfs-3g smartmontools parted net-tools curl unzip libubootenv-tool speedtest-cli
)
# mpd: tvbox-speaker tự chạy mpd riêng. hostapd, dnsmasq: netcfg tự bật khi cần. rsyslog chép trùng nhật ký xuống eMMC.
# rpcbind, nfs-blkmap: box không dùng NFS.
DISABLE=(
    mpd.service mpd.socket hostapd.service dnsmasq.service syslog.socket rsyslog.service
    rpcbind.socket rpcbind.service nfs-blkmap.service
)
ENABLE=(
    containerd docker bluetooth smbd nmbd tailscaled cloudflared beszel-agent music-stream tvbox-speaker
    netcfgd netcfg-web cockpit.socket rclone casaos-gateway casaos-message-bus casaos-user-service
    casaos-local-storage casaos-app-management casaos devmon@devmon armbian-zram-config
)
META=/var/lib/tvbox-migrate

# Chỉ có trong bản sao lưu làm sau 2026-12-23, khi lịch sử Home Assistant chuyển sang RAM (thư mục ha-history/)
add_ha_history() {
    if [ -f /etc/systemd/system/ha-history.service ]; then ENABLE+=(ha-history ha-history-save.timer); fi
}
add_ha_history

log() { echo "== $*"; }
die() { echo "LỖI: $*" >&2; exit 1; }
live() { [ -d /run/systemd/system ]; }

check() {
    local bad=0 u ip
    for u in "${ENABLE[@]}"; do
        if systemctl is-active -q "$u"; then echo "  OK    $u"; else echo "  LỖI   $u"; bad=1; fi
    done
    if XDG_RUNTIME_DIR=/run/user/0 pactl info >/dev/null 2>&1; then echo "  OK    PipeWire"; else echo "  LỖI   PipeWire"; bad=1; fi
    ip="$(tailscale ip -4 2>/dev/null || true)"
    if [ -n "$ip" ] && [ "$ip" = "$(cat $META/tailscale-ip)" ]; then echo "  OK    Tailscale $ip"
    else echo "  LỖI   Tailscale: '$ip', máy cũ $(cat $META/tailscale-ip)"; bad=1; fi
    if bluetoothctl list 2>/dev/null | grep -iF "$(cat $META/bt-adapter)" >/dev/null; then echo "  OK    Bluetooth đúng MAC cũ"
    else echo "  LỖI   Bluetooth khác MAC cũ ($(cat $META/bt-adapter)): phải ghép đôi lại loa"; bad=1; fi
    if curl -fs -o /dev/null -m 10 http://127.0.0.1:8123/; then echo "  OK    Home Assistant"; else echo "  LỖI   Home Assistant"; bad=1; fi
    if timeout 3 bash -c '</dev/tcp/127.0.0.1/1883' 2>/dev/null; then echo "  OK    Mosquitto"; else echo "  LỖI   Mosquitto"; bad=1; fi
    if curl -fs -o /dev/null -m 10 http://127.0.0.1/; then echo "  OK    CasaOS"; else echo "  LỖI   CasaOS"; bad=1; fi
    return $bad
}

write_network() {
    python3 - "$META/wifi.conf" "$(cat $META/eth0-mac)" <<'PY'
import os, re, sys, uuid
conf, mac = sys.argv[1:]
out = "/etc/NetworkManager/system-connections"
os.makedirs(out, exist_ok=True)
os.umask(0o077)

def write(name, text):
    with open(f"{out}/{name}.nmconnection", "w") as f:
        f.write(text)
    os.chmod(f"{out}/{name}.nmconnection", 0o600)

def ident(name, label=None):
    return f"id={label or name}\nuuid={uuid.uuid5(uuid.NAMESPACE_DNS, name + '.tvbox-migrate')}\n"

# Giữ MAC cũ để router cấp đúng IP cũ
write("tvbox-eth0", f"[connection]\n{ident('tvbox-eth0')}type=ethernet\ninterface-name=eth0\n"
      f"autoconnect-priority=10\n\n[ethernet]\ncloned-mac-address={mac}\n\n"
      "[ipv4]\nmethod=auto\nroute-metric=1000\n\n[ipv6]\nmethod=auto\nroute-metric=1000\n")

def plain(v):
    """Giá trị của wpa_supplicant: chuỗi trong ngoặc kép hoặc dãy hex."""
    return v[1:-1].encode() if v[:1] == '"' else bytes.fromhex(v)

def esc(v):
    return re.sub(r"^ ", r"\\s", v.replace("\\", "\\\\"))

def wifi_label(raw):
    """Tên cấu hình = tên mạng, như NetworkManager tự đặt: netcfg 0.1.0 so hai tên này để biết mạng đang dùng."""
    try:
        s = raw.decode()
    except UnicodeDecodeError:
        return None
    return esc(s) if s.isprintable() else None

n = 0
for block in re.findall(r"^\s*network=\{\n(.*?)^\s*\}", open(conf).read(), re.S | re.M):
    net = dict(line.strip().split("=", 1) for line in block.splitlines() if "=" in line)
    if "ssid" not in net:
        continue
    n += 1
    name = f"tvbox-wifi-{n}"
    raw = plain(net["ssid"])
    ssid = "".join(f"{b};" for b in raw)
    text = (f"[connection]\n{ident(name, wifi_label(raw))}type=wifi\ninterface-name=wlan0\n"
            f"autoconnect={'false' if net.get('disabled') == '1' else 'true'}\n"
            f"autoconnect-priority={net.get('priority', 0)}\n\n[wifi]\nmode=infrastructure\nssid={ssid}\n\n")
    if "psk" in net:
        psk = net["psk"][1:-1] if net["psk"][:1] == '"' else net["psk"]
        text += f"[wifi-security]\nkey-mgmt=wpa-psk\npsk={esc(psk)}\n\n"
    elif net.get("key_mgmt") != "NONE":
        print(f"  Bỏ qua mạng WiFi thứ {n}: kiểu bảo mật chưa hỗ trợ")
        continue
    write(name, text + "[ipv4]\nmethod=auto\nroute-metric=600\n\n[ipv6]\nmethod=auto\nroute-metric=600\n")
print(f"  eth0 và {n} mạng WiFi")
PY
    # Hồ sơ eth0 tạm của bộ chạy thử trên RAM (magicsee/ramtest), nay đã có tvbox-eth0
    rm -f /etc/NetworkManager/system-connections/ramtest-eth0.nmconnection
    mkdir -p /etc/NetworkManager/conf.d
    printf '[keyfile]\nunmanaged-devices=interface-name:p2p0\n' > /etc/NetworkManager/conf.d/90-tvbox-p2p0.conf
}

archive="" images="" containers=1 force=0
for a in "$@"; do
    case "$a" in
        --check) check; exit ;;
        --images=*) images="${a#*=}"; [ -r "$images" ] || die "Không thấy $images" ;;
        --no-containers) containers=0 ;;
        --force) force=1 ;;
        -) archive=/dev/stdin ;;
        -*) die "Tham số lạ: $a" ;;
        *) archive="$a" ;;
    esac
done
[ -n "$archive" ] || die "Thiếu file sao lưu"
[ -r "$archive" ] || die "Không thấy $archive"
[ "$(id -u)" = 0 ] || die "Cần chạy bằng root"
. /etc/os-release
[ "${VERSION_CODENAME:-}" = trixie ] && [ "$(dpkg --print-architecture)" = arm64 ] || die "Chỉ hỗ trợ trixie arm64"
[ -f /etc/armbian-release ] || [ $force = 1 ] || die "Máy này không phải Armbian. Thêm --force nếu chắc chắn."

# Lần khởi động đầu, Armbian còn gỡ gói và sửa file trong /etc: chờ xong để không giẫm lên nhau
if live; then
    log "Chờ hệ khởi động xong"
    timeout 300 systemctl is-system-running --wait >/dev/null || true
    for _ in $(seq 150); do
        [ "$(systemctl show -p SubState --value armbian-firstrun)" = running ] || break
        sleep 2
    done
    [ "$(systemctl show -p SubState --value armbian-firstrun)" != running ] || die "armbian-firstrun chạy mãi chưa xong"
fi

work="$(mktemp -d /var/tmp/tvbox-restore.XXXXXX)"
policy=0
cleanup() { rm -rf -- "$work"; if [ $policy = 1 ]; then rm -f /usr/sbin/policy-rc.d; fi; }
trap cleanup EXIT

log "Giải nén và kiểm tra checksum"
command -v zstd >/dev/null || { apt-get update -q && apt-get install -yq zstd; }
skip="files/khong-bo-gi"
if [ $containers = 0 ]; then skip="files/opt/homeassistant/config"; fi
zstd -dcq < "$archive" | tar -C "$work" --numeric-owner --exclude="$skip" -xpf - meta files
(cd "$work" && grep -E '  \./(files|meta)/' meta/sha256 | grep -vF "  ./$skip/" | sha256sum -c --quiet) || die "File sao lưu hỏng"
rm -rf "$META"
install -d -m 700 "$META"
cp -a "$work/meta/." "$META/"
chmod 700 "$META"

log "Cài phần mềm"
cd "$work/files"
cp -a --parents etc/apt usr/share/keyrings /
# Không cho gói mới tự chạy dịch vụ trước khi có cấu hình
if [ ! -e /usr/sbin/policy-rc.d ]; then
    policy=1
    printf '#!/bin/sh\nexit 101\n' > /usr/sbin/policy-rc.d
    chmod +x /usr/sbin/policy-rc.d
fi
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -yq --no-install-recommends "${PACKAGES[@]}"
apt-get install -yq --no-install-recommends "$META"/netcfg_*_arm64.deb
id beszel >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin beszel
id music-stream >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin music-stream
id devmon >/dev/null 2>&1 || useradd --system --uid 300 --user-group --no-create-home --home-dir /home/devmon --shell /bin/sh devmon

log "Chép cấu hình"
if live; then
    systemctl stop "${ENABLE[@]}" docker.socket 2>/dev/null || true
fi
saved="/root/truoc-khoi-phuc-$(date +%Y%m%d-%H%M%S).tar.gz"
find . -type f -printf '%P\0' | while IFS= read -r -d '' f; do
    if [ -f "/$f" ]; then printf '%s\0' "$f"; fi
done | (umask 077; tar -C / --null -T - -czf "$saved")
keys="$(cat /root/.ssh/authorized_keys 2>/dev/null || true)"
# Chuyển từng file thay vì chép cả cây: khi chạy thử trên RAM không tốn chỗ hai lần
rsync -aHAXK --numeric-ids --remove-source-files ./ /
add_ha_history
keys="$keys
$(cat /root/.ssh/authorized_keys)"
printf '%s\n' "$keys" | awk 'NF && !seen[$0]++' > /root/.ssh/authorized_keys
chmod 700 /root/.ssh
install -d /var/lib/beszel-agent
chown -R beszel:beszel /etc/beszel-agent.conf /var/lib/beszel-agent
if id netcfg >/dev/null 2>&1; then chown -R netcfg:netcfg /etc/netcfg-web; fi
echo "  File bị thay được giữ ở $saved"

log "Mosquitto: tạo file compose"
mkdir -p /opt/mosquitto
cat > /opt/mosquitto/docker-compose.yml <<'Y'
name: mosquitto
services:
  mosquitto:
    container_name: mosquitto
    image: eclipse-mosquitto
    restart: always
    ports:
      - "1883:1883"
      - "9001:9001"
    volumes:
      - /DATA/AppData/mosquitto/config:/mosquitto/config
      - /DATA/AppData/mosquitto/data:/mosquitto/data
      - /DATA/AppData/mosquitto/log:/mosquitto/log
Y

log "Mạng, tên máy, múi giờ"
write_network
old="$(cat /etc/hostname)" new="$(cat $META/hostname)" tz="$(cat $META/timezone)"
if ! grep -qw "$new" /etc/hosts; then printf '127.0.1.1\t%s\n' "$new" >> /etc/hosts; fi
echo "$new" > /etc/hostname
echo "  $old -> $new"
# Mật khẩu root của máy cũ thay mật khẩu mặc định của Armbian, nên không cần trình hỏi ở lần đăng nhập đầu.
# Làm thay hai việc khác của trình đó: tắt tự đăng nhập root ở màn hình, và chờ có mạng khi khởi động.
if [ -s $META/root-hash ]; then
    printf 'root:%s\n' "$(cat $META/root-hash)" | chpasswd -e
    rm -f $META/root-hash /root/.not_logged_in_yet /etc/systemd/system/{,serial-}getty@*.service.d/override.conf
    systemctl enable NetworkManager-wait-online >/dev/null 2>&1
fi
[ -f "/usr/share/zoneinfo/$tz" ] && ln -sf "/usr/share/zoneinfo/$tz" /etc/localtime && echo "$tz" > /etc/timezone

log "Bật dịch vụ"
# Armbian chỉ chờ mỗi dịch vụ 10 giây lúc khởi động và lúc tắt. Trên box này CasaOS mất gần 7 giây để lên, còn Docker
# mất gần 11 giây để tắt (chờ Home Assistant), nên đưa về mức mặc định của systemd như hệ cũ.
mkdir -p /etc/systemd/system.conf.d
printf '[Manager]\nDefaultTimeoutStartSec=90s\nDefaultTimeoutStopSec=90s\n' > /etc/systemd/system.conf.d/90-tvbox-timeout.conf
# ROM này nhận remote hồng ngoại của box. Nút nguồn trên remote khởi động lại box chứ không tắt hẳn, như hệ cũ.
mkdir -p /etc/systemd/logind.conf.d
printf '[Login]\nHandlePowerKey=reboot\n' > /etc/systemd/logind.conf.d/90-tvbox-power-key.conf
# ROM cấp cổng tạm từ 1024 nên có thể chiếm mất cổng 8123, 1883... lúc khởi động. Dùng dải mặc định của Linux như hệ cũ.
echo 'net.ipv4.ip_local_port_range = 32768 60999' > /etc/sysctl.d/99-tvbox-ports.conf
# Nhật ký hệ thống chỉ nằm trong RAM để eMMC đỡ bị ghi (fast-sync.conf của hệ cũ ép ghi xuống eMMC).
mkdir -p /etc/systemd/journald.conf.d
rm -f /etc/systemd/journald.conf.d/fast-sync.conf
cat > /etc/systemd/journald.conf.d/zz-ram-log.conf <<'Y'
# Nhật ký chỉ nằm trong RAM để eMMC đỡ bị ghi: mất khi khởi động lại hoặc mất điện.
# Cần giữ nhật ký để tìm lỗi: xoá file này rồi chạy "systemctl restart systemd-journald".
[Journal]
Storage=volatile
RuntimeMaxUse=128M
RuntimeMaxFileSize=16M
ForwardToSyslog=no
RateLimitIntervalSec=30s
RateLimitBurst=200
Y
# ROM đã tắt dịch vụ armbian-ramlog nhưng file cấu hình của nó vẫn ghi là bật, nên một tác vụ cron của Armbian tưởng /var/log
# nằm trong RAM: khi phân vùng chính đầy 75%, nó xoá trắng các file log.
if [ -f /etc/default/armbian-ramlog ] && ! systemctl is-enabled -q armbian-ramlog 2>/dev/null; then
    sed -i 's/^ENABLED=true/ENABLED=false/' /etc/default/armbian-ramlog
fi
mkdir -p /var/lib/systemd/linger
touch /var/lib/systemd/linger/root
systemctl --global enable pipewire.socket pipewire-pulse.socket wireplumber.service >/dev/null 2>&1
systemctl disable "${DISABLE[@]}" >/dev/null 2>&1 || true
systemctl enable "${ENABLE[@]}" >/dev/null 2>&1
if [ $policy = 1 ]; then rm -f /usr/sbin/policy-rc.d; policy=0; fi

if live; then
    systemctl daemon-reload
    if [ $containers = 1 ]; then
        log "Tạo container"
        systemctl start docker
        if [ -n "$images" ]; then docker load -q -i "$images"; fi
        docker compose -f /opt/mosquitto/docker-compose.yml up -d
        docker compose -f /opt/homeassistant/docker-compose.yml up -d
    fi
else
    echo "  systemd không chạy: bỏ qua phần khởi động dịch vụ và container"
fi
log "Xong. Khởi động lại box rồi chạy: $(basename "$0") --check"
