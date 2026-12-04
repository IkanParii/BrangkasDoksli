#!/usr/bin/env bash
# ==============================================================================
# 02-setup-web.sh — Setup EC2 Web (Amazon Linux 2023) untuk SecureVault
# ==============================================================================
# Komponen:
#   - Python 3.11 + pip + file-libs (untuk python-magic)
#   - Amazon CloudWatch Agent (/securevault/app)
#   - User sistem 'svapp' tanpa shell login
#   - Virtualenv /opt/securevault/venv + requirements.txt
#   - Unit systemd securevault.service (Gunicorn port 80 via CAP_NET_BIND_SERVICE)
#
# Penggunaan:
#   sudo ./scripts/02-setup-web.sh
# ==============================================================================
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "[ERROR] Jalankan skrip ini sebagai root (sudo)." >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
APP_DIR="/opt/securevault"
LOG_DIR="/var/log/securevault"

echo "[1/7] Menginstal Python 3.11, pip, file-libs, dan CloudWatch Agent..."
dnf update -y
dnf install -y python3.11 python3.11-pip amazon-cloudwatch-agent file-libs unzip tar

echo "[2/7] Membuat user sistem 'svapp' dan direktori kerja..."
if ! id -u svapp >/dev/null 2>&1; then
  useradd --system --no-create-home --shell /sbin/nologin svapp
fi

mkdir -p "${APP_DIR}" "${LOG_DIR}"
chown -R svapp:svapp "${APP_DIR}" "${LOG_DIR}"
chmod 750 "${LOG_DIR}"

echo "[3/7] Menyalin file aplikasi ke ${APP_DIR} (jika belum tersedia)..."
if [[ ! -f "${APP_DIR}/requirements.txt" && -f "${REPO_DIR}/requirements.txt" ]]; then
  for item in app run.py requirements.txt; do
    if [[ -e "${REPO_DIR}/${item}" ]]; then
      cp -r "${REPO_DIR}/${item}" "${APP_DIR}/"
    fi
  done
  chown -R svapp:svapp "${APP_DIR}"
fi

echo "[4/7] Menyiapkan Python 3.11 virtualenv di ${APP_DIR}/venv..."
if [[ ! -d "${APP_DIR}/venv" ]]; then
  python3.11 -m venv "${APP_DIR}/venv"
fi

"${APP_DIR}/venv/bin/pip" install --upgrade pip
if [[ -f "${APP_DIR}/requirements.txt" ]]; then
  "${APP_DIR}/venv/bin/pip" install -r "${APP_DIR}/requirements.txt"
else
  echo "[WARN] ${APP_DIR}/requirements.txt tidak ditemukan. Instalasi paket dilewati."
fi
"${APP_DIR}/venv/bin/pip" install gunicorn
chown -R svapp:svapp "${APP_DIR}/venv"

echo "[5/7] Menyiapkan template ${APP_DIR}/.env (jika belum ada)..."
if [[ ! -f "${APP_DIR}/.env" ]]; then
  cat <<'EOF' > "${APP_DIR}/.env"
# Isi nilai berikut dari AWS SSM Parameter Store sebelum menjalankan layanan
FLASK_SECRET_KEY=ganti-dengan-secret-key-acak
DB_HOST=192.168.21.10
DB_PORT=3306
DB_NAME=securevault
DB_USER=sv_app
DB_PASSWORD=ganti-dengan-password-db
DB_SSL_CA=/etc/mysql/ssl/ca.pem
S3_BUCKET=securevault-data-ganti-id
AWS_REGION=us-east-1
MAX_UPLOAD_MB=10
SHARE_MAX_MINUTES=1440
EOF
  chown svapp:svapp "${APP_DIR}/.env"
  chmod 600 "${APP_DIR}/.env"
  echo "[WARN] ${APP_DIR}/.env dibuat sebagai template. Perbarui nilainya sebelum start service!"
fi

echo "[6/7] Memasang unit systemd securevault.service..."
install -m 644 "${SCRIPT_DIR}/securevault.service" /etc/systemd/system/securevault.service
systemctl daemon-reload
systemctl enable securevault.service

echo "[7/7] Memasang dan menjalankan konfigurasi CloudWatch Agent..."
CW_CONF="/opt/aws/amazon-cloudwatch-agent/etc/amazon-cloudwatch-agent.json"
install -m 644 "${SCRIPT_DIR}/cloudwatch-agent.json" "${CW_CONF}"
/opt/aws/amazon-cloudwatch-agent/bin/amazon-cloudwatch-agent-ctl \
  -a fetch-config -m ec2 -s -c "file:${CW_CONF}"

if [[ -f "${APP_DIR}/run.py" ]]; then
  systemctl restart securevault.service || true
fi

echo ""
echo "============================================================"
echo "Setup EC2 Web selesai."
echo "  - Direktori app : ${APP_DIR}"
echo "  - Log aplikasi  : ${LOG_DIR}/app.log -> CloudWatch /securevault/app"
echo "  - Service       : systemctl status securevault"
echo "  - Langkah lanjut: Pastikan ${APP_DIR}/.env sudah diisi nilai produksi,"
echo "                    lalu jalankan: sudo systemctl restart securevault"
echo "============================================================"
