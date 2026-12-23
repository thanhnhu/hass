#!/usr/bin/env bash
# Giữ một bản nén của hệ đang cài trên TV Box, và đưa box về lại đúng hệ đó sau khi đã nạp ROM khác.
# Chạy trên máy tính (Git Bash hoặc Linux), không chạy trên box:
#   ./rollback.sh save THU-MUC      box đang chạy bình thường; không dừng dịch vụ nào
#   ./rollback.sh restore THU-MUC   box đang ở hệ trong RAM (magicsee/ramtest); XOÁ hệ trên eMMC
#
# Không giữ image và container Docker: sau khi về hệ cũ phải tạo lại (Home Assistant bằng file compose của nó,
# Mosquitto bằng file compose trong restore.sh). Dữ liệu Home Assistant và các ứng dụng lấy từ backup.sh thì chắc hơn,
# vì backup.sh có dừng Home Assistant trong lúc chép. File lưu ra CHỨA MẬT KHẨU VÀ TOKEN.
# Đổi địa chỉ hoặc tuỳ chọn SSH: BOX="ssh -p 2222 root@..." ./rollback.sh ...
set -euo pipefail
BOX="${BOX:-ssh -o LogLevel=ERROR root@192.168.2.18}"
die() { echo "LỖI: $*" >&2; exit 1; }
[ $# = 2 ] || { sed -n '2,6s/^# \{0,1\}//p' "$0"; exit 1; }
mkdir -p "$2"
cd "$2"

# Chạy trên box. File thay đổi trong lúc đọc (log, cơ sở dữ liệu) chỉ là cảnh báo: tar trả về 1.
read_root='
tar -C / --one-file-system --numeric-owner --xattrs --acls --sparse --warning=no-file-changed \
    --exclude=./ramtest --exclude=./var/lib/containerd --exclude=./var/lib/docker --exclude=./var/cache/apt \
    --exclude=./var/tmp --exclude=./tmp -cf - . | zstd -T0 -q -3
s=("${PIPESTATUS[@]}"); [ "${s[0]}" -le 1 ] && [ "${s[1]}" = 0 ]'

prepare='
set -euo pipefail
[ -d /.ramtest/ro ] || { echo "LỖI: box không ở hệ trong RAM" >&2; exit 1; }
systemctl stop ramtest-return.timer 2>/dev/null || true
/.ramtest/ram/ramtest.sh flash | grep -v ramtest.sh
read -r disk _ < <(grep -v "^#" /etc/fw_env.config)
ro="/sys/block/${disk##*/}/force_ro"
if [ -e "$ro" ]; then echo 0 > "$ro"; fi
# Trong lúc ghi, hệ trong RAM là hệ khởi động mặc định, giống như khi nạp ROM
order="$(fw_printenv -n default_boot_order)"
case " $order " in *" ramtest "*) ;; *) fw_setenv default_boot_order "${order/emmc/ramtest emmc}" ;; esac
mkfs.ext4 -F -q -b 4096 -L ROOTFS -U "$uuid" "${disk}p2"
mkdir -p /run/cu
mount "${disk}p2" /run/cu
cp -a /.ramtest/ram /run/cu/ramtest
sync'

write_boot='
set -euo pipefail
read -r disk _ < <(grep -v "^#" /etc/fw_env.config)
cd /run/cu
mkdir -p tmp var/tmp var/cache/apt/archives/partial
chmod 1777 tmp var/tmp
# Mất điện lúc đang ghi thì phân vùng boot còn cờ "chưa tắt đúng cách"
fsck.vfat -a "${disk}p1" >/dev/null || [ $? = 1 ]
fatlabel "${disk}p1" BOOT >/dev/null
mount "${disk}p1" boot
find boot -mindepth 1 -maxdepth 1 ! -name ramtest ! -name ramtest.scr -exec rm -rf {} +
tar -C boot --no-same-owner -xf -
cd /
umount /run/cu/boot /run/cu
e2fsck -fn "${disk}p2" >/dev/null 2>&1
fsck.vfat -n "${disk}p1" >/dev/null
fw_setenv onetime_boot_order emmc
sync
echo "Xong. Khởi động lại sẽ vào hệ cũ. Vào được rồi thì chạy trên đó: /ramtest/ramtest.sh confirm"
echo "Container Docker phải tạo lại, ví dụ: docker compose -f /opt/homeassistant/docker-compose.yml up -d"'

case "$1" in
save)
    $BOX 'findmnt -no SOURCE,UUID /; . /etc/os-release; echo "$PRETTY_NAME, $(uname -r)"' > thong-tin.txt
    $BOX 'tar -C /boot --exclude=./ramtest --exclude=./ramtest.scr -cf - .' > boot.tar
    $BOX "$read_root" > root.tar.zst || die "không đọc hết được hệ trên box"
    n="$($BOX 'zstd -dcq | tar -tf - ./etc/fstab ./etc/shadow ./usr/bin/bash | wc -l' < root.tar.zst)" ||
        die "file lưu ra đọc lại không được"
    [ "$n" = 3 ] || die "file lưu ra thiếu file hệ thống"
    sha256sum root.tar.zst boot.tar thong-tin.txt > SHA256SUMS
    cat thong-tin.txt
    ls -l
    ;;
restore)
    sha256sum -c --quiet SHA256SUMS || die "bản lưu hỏng"
    uuid="$(awk 'NR == 1 {print $2}' thong-tin.txt)"
    echo "Đưa về: $(tail -1 thong-tin.txt)"
    $BOX "uuid=$uuid; $prepare"
    $BOX 'zstd -dcq | tar -C /run/cu --numeric-owner --xattrs --xattrs-include="*" --acls -xpf -' < root.tar.zst
    $BOX "$write_boot" < boot.tar
    ;;
*) die "không có lệnh $1" ;;
esac
