#!/usr/bin/env bash
# Gom cấu hình ứng dụng trên TV Box (không gồm hệ điều hành) và xuất tar.zst ra stdout. Chạy từ máy khác:
#   ssh root@192.168.2.18 'bash -s' < backup.sh > tvbox-config.tar.zst
# Home Assistant và Mosquitto chỉ dừng trong lúc chép file. File xuất ra CHỨA MẬT KHẨU VÀ TOKEN.
#
# Bên trong: files/ chép lại vào /, reference/ chỉ để tra cứu, meta/ thông tin máy cũ và checksum.
set -euo pipefail

FILES=(
    # Home Assistant, Mosquitto, dữ liệu chung
    /opt/homeassistant/docker-compose.yml /opt/homeassistant/config /DATA
    # Lịch sử Home Assistant trong RAM (thư mục ha-history/)
    /usr/local/sbin/ha-history /etc/systemd/system/run-ha_history.mount /etc/systemd/system/ha-history.service
    /etc/systemd/system/ha-history-save.service /etc/systemd/system/ha-history-save.timer
    # Nhạc và loa Bluetooth
    /opt/music-stream /etc/systemd/system/music-stream.service /etc/systemd/system/tvbox-speaker.service
    /etc/wireplumber/wireplumber.conf.d /etc/mpv/mpv.conf /var/lib/bluetooth /root/.local/state/wireplumber
    /etc/systemd/user/pipewire.service.d /etc/systemd/user/pipewire-pulse.service.d
    /etc/systemd/user/wireplumber.service.d /usr/local/bin/yt-dlp /usr/local/bin/deno
    # Truy cập từ xa, giám sát
    /var/lib/tailscale /etc/default/tailscaled
    /etc/systemd/system/cloudflared.service /etc/systemd/system/cloudflared-update.service
    /etc/systemd/system/cloudflared-update.timer
    /etc/beszel-agent.conf /usr/bin/beszel-agent /usr/lib/systemd/system/beszel-agent.service /var/lib/beszel-agent
    /etc/ssh/ssh_host_ecdsa_key /etc/ssh/ssh_host_ecdsa_key.pub /etc/ssh/ssh_host_ed25519_key
    /etc/ssh/ssh_host_ed25519_key.pub /etc/ssh/ssh_host_rsa_key /etc/ssh/ssh_host_rsa_key.pub
    /etc/cockpit/disallowed-users
    # Mạng, chia sẻ file, Docker
    /etc/netcfg-web/config.json /var/lib/netcfg-web/tls /etc/default/netcfgd /etc/samba/smb.conf
    /etc/modprobe.d/cfg80211.conf /etc/sysctl.d/98-emmc-lifetime.conf /etc/sysctl.d/99-multihome.conf
    /etc/sysctl.d/99-panic.conf /etc/docker/daemon.json /etc/systemd/system/docker.service.d/override.conf
    /etc/fw_env.config
    # Kho gói của hãng thứ ba
    /etc/apt/keyrings/docker.asc /etc/apt/sources.list.d/docker.list
    /etc/apt/sources.list.d/tailscale.list /usr/share/keyrings/tailscale-archive-keyring.gpg
    /etc/apt/sources.list.d/cloudflared.list /usr/share/keyrings/cloudflare-main.gpg
    # CasaOS (cài bằng script của hãng, không có gói deb) và tự gắn USB
    /usr/bin/casaos /usr/bin/casaos-app-management /usr/bin/casaos-cli /usr/bin/casaos-gateway
    /usr/bin/casaos-local-storage /usr/bin/casaos-message-bus /usr/bin/casaos-uninstall
    /usr/bin/casaos-user-service /usr/bin/appfile2compose /usr/bin/rclone /usr/local/bin/mergerfs.ctl
    /usr/lib/systemd/system/casaos.service /usr/lib/systemd/system/casaos-app-management.service
    /usr/lib/systemd/system/casaos-gateway.service /usr/lib/systemd/system/casaos-local-storage.service
    /usr/lib/systemd/system/casaos-message-bus.service /usr/lib/systemd/system/casaos-user-service.service
    /usr/lib/systemd/system/rclone.service /usr/share/casaos /etc/casaos /var/lib/casaos
    /etc/bash_completion.d/casaos-cli-completion /etc/logrotate.d/casaos
    /etc/conf.d/devmon /etc/udevil/udevil.conf
    # Tài khoản root
    /root/.ssh /root/.bashrc /root/.config/fish /root/.local/share/fish /root/.local/share/blesh
)
CONTAINERS=(homeassistant mosquitto)

log() { echo "[$(date +%T)] $*" >&2; }

stage="" stopped=()

main() {
    [ "$(id -u)" = 0 ] || { log "Cần chạy bằng root"; exit 1; }
    local c f
    stage="$(mktemp -d /var/tmp/tvbox-migrate.XXXXXX)"
    cleanup() {
        for c in "${stopped[@]}"; do docker start "$c" >/dev/null && log "Đã chạy lại $c"; done
        stopped=()
        if [ -n "$stage" ]; then rm -rf -- "$stage"; fi
    }
    trap cleanup EXIT
    trap 'exit 1' HUP INT TERM PIPE
    mkdir "$stage/files" "$stage/reference" "$stage/meta"

    for c in "${CONTAINERS[@]}"; do
        if [ "$(docker inspect -f '{{.State.Running}}' "$c" 2>/dev/null)" = true ]; then
            stopped+=("$c")
            docker stop -t 90 "$c" >/dev/null
            log "Đã dừng $c"
        fi
    done
    if [ -x /usr/local/sbin/ha-history ]; then
        /usr/local/sbin/ha-history save >&2 || log "KHÔNG lưu được lịch sử Home Assistant mới nhất, dùng bản lưu lần trước"
    fi
    for f in "${FILES[@]}"; do
        if [ -e "$f" ]; then cp -a --parents "$f" "$stage/files/"; else log "THIẾU $f"; echo "$f" >> "$stage/meta/missing"; fi
    done
    for c in "${stopped[@]}"; do docker start "$c" >/dev/null; log "Đã chạy lại $c"; done
    stopped=()

    # Chỉ để tra cứu, script khôi phục không dùng
    cp -a /etc "$stage/reference/etc"
    cp -a /usr/local/sbin "$stage/reference/usr-local-sbin"
    cp -a /var/lib/netcfgd "$stage/reference/netcfgd"
    tar -C /root --exclude=./.cache -cf - . | (mkdir "$stage/reference/root" && tar -C "$stage/reference/root" -xf -)
    fw_printenv > "$stage/reference/uboot-env.txt" 2>/dev/null || true

    cp /root/netcfg_*_arm64.deb "$stage/meta/"
    cp /etc/hostname "$stage/meta/hostname"
    (umask 077; awk -F: '$1 == "root" {print $2}' /etc/shadow > "$stage/meta/root-hash")
    timedatectl show -p Timezone --value > "$stage/meta/timezone"
    cat /sys/class/net/eth0/address > "$stage/meta/eth0-mac"
    cp /etc/wpa_supplicant/wpa_supplicant-wlan0.conf "$stage/meta/wifi.conf"
    (cd /var/lib/bluetooth && ls -d ??:??:??:??:??:??) > "$stage/meta/bt-adapter"
    tailscale ip -4 > "$stage/meta/tailscale-ip"
    docker inspect mosquitto homeassistant > "$stage/meta/containers.json"
    docker exec homeassistant python3 -c 'from homeassistant.const import __version__ as v; print(v)' \
        > "$stage/meta/ha-version" 2>/dev/null || true
    dpkg-query -W > "$stage/meta/packages"
    apt-mark showmanual > "$stage/meta/packages-manual"

    python3 - "$stage/files/opt/homeassistant/config/home-assistant_v2.db" >&2 <<'PY'
import os, sqlite3, sys
if os.path.exists(sys.argv[1]):
    r = sqlite3.connect(sys.argv[1]).execute("pragma quick_check").fetchone()[0]
    print("CSDL Home Assistant:", r)
    sys.exit(r != "ok")
PY
    (cd "$stage" && find . -type f ! -path ./meta/sha256 -print0 | xargs -0 -P4 -n200 sha256sum > meta/sha256)
    log "$(wc -l < "$stage/meta/sha256") file, $(du -sh "$stage" | cut -f1). Đang nén và gửi..."
    tar -C "$stage" --numeric-owner -cf - meta files reference | zstd -T0 -q -6
    log "Xong"
}
main "$@" </dev/null
