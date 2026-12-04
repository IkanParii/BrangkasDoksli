#!/usr/bin/env bash
# ==============================================================================
# 03-setup-proxynat.sh — Setup EC2 Proxy+NAT (Amazon Linux 2023)
# ==============================================================================
# Komponen:
#   - IP forwarding (net.ipv4.ip_forward = 1) + iptables MASQUERADE untuk 192.168.0.0/16
#   - Sertifikat SSL self-signed (/etc/nginx/ssl/selfsigned.{crt,key})
#   - Nginx Reverse Proxy HTTPS (443) -> EC2 Web (HTTP 80), redirect 80 -> 443
#
# Penggunaan:
#   sudo ./scripts/03-setup-proxynat.sh <IP_EC2_WEB>
# Contoh:
#   sudo ./scripts/03-setup-proxynat.sh 192.168.11.15
# ==============================================================================
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "[ERROR] Jalankan skrip ini sebagai root (sudo)." >&2
  exit 1
fi

if [[ $# -lt 1 || -z "${1:-}" ]]; then
  echo "Penggunaan: sudo $0 <IP_EC2_WEB>" >&2
  exit 1
fi

WEB_IP="$1"
if ! [[ "${WEB_IP}" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]]; then
  echo "[ERROR] Format IP tidak valid: ${WEB_IP}" >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "[1/6] Menginstal nginx, iptables-services, dan openssl..."
dnf update -y
dnf install -y nginx iptables-services openssl

echo "[2/6] Mengaktifkan IP forwarding untuk NAT..."
cat <<'EOF' > /etc/sysctl.d/99-nat.conf
net.ipv4.ip_forward = 1
EOF
sysctl -p /etc/sysctl.d/99-nat.conf

echo "[3/6] Mengonfigurasi iptables NAT MASQUERADE..."
IFACE="$(ip route show default | awk '/default/ {print $5; exit}')"
if [[ -z "${IFACE}" ]]; then
  echo "[ERROR] Gagal mendeteksi network interface default." >&2
  exit 1
fi
echo "[INFO] Interface default terdeteksi: ${IFACE}"

if ! iptables -t nat -C POSTROUTING -s 192.168.0.0/16 -o "${IFACE}" -j MASQUERADE 2>/dev/null; then
  iptables -t nat -A POSTROUTING -s 192.168.0.0/16 -o "${IFACE}" -j MASQUERADE
fi

mkdir -p /etc/sysconfig
iptables-save > /etc/sysconfig/iptables
systemctl enable --now iptables

echo "[4/6] Membuat sertifikat SSL self-signed di /etc/nginx/ssl..."
mkdir -p /etc/nginx/ssl
if [[ ! -f /etc/nginx/ssl/selfsigned.crt || ! -f /etc/nginx/ssl/selfsigned.key ]]; then
  openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
    -keyout /etc/nginx/ssl/selfsigned.key \
    -out /etc/nginx/ssl/selfsigned.crt \
    -subj "/CN=securevault.local"
fi
chmod 600 /etc/nginx/ssl/selfsigned.key
chmod 644 /etc/nginx/ssl/selfsigned.crt

echo "[5/6] Memasang konfigurasi Nginx untuk EC2 Web (${WEB_IP}:80)..."
# Nonaktifkan server block bawaan di /etc/nginx/nginx.conf agar tidak bentrok pada port 80
if grep -q "listen       80;" /etc/nginx/nginx.conf; then
  cp /etc/nginx/nginx.conf /etc/nginx/nginx.conf.bak
  sed -i '/^[[:space:]]*server[[:space:]]*{/,/^[[:space:]]*}/s/^/# /' /etc/nginx/nginx.conf
fi

sed "s|<IP_EC2_WEB>|${WEB_IP}|g" "${SCRIPT_DIR}/nginx-securevault.conf" \
  > /etc/nginx/conf.d/securevault.conf

nginx -t

echo "[6/6] Mengaktifkan dan menjalankan layanan nginx..."
systemctl enable --now nginx
systemctl restart nginx

echo ""
echo "============================================================"
echo "Setup EC2 Proxy+NAT selesai."
echo "  - NAT Interface : ${IFACE} (192.168.0.0/16 -> MASQUERADE)"
echo "  - Reverse Proxy : HTTPS 443 -> http://${WEB_IP}:80"
echo "  - Catatan       : Pastikan Source/Dest Check di console EC2 = Disabled!"
echo "============================================================"
