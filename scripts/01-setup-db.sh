#!/usr/bin/env bash
# ==============================================================================
# 01-setup-db.sh — Setup EC2 DB (Amazon Linux 2023) untuk SecureVault
# ==============================================================================
# Komponen:
#   - MySQL 8.4 Community Server
#   - Sertifikat TLS lokal (/etc/mysql/ssl/) + require_secure_transport=ON
#   - bind-address = 0.0.0.0 (dibatasi oleh SG-DB & NACL-DB)
#   - Impor sql/schema.sql dan konfigurasi user 'sv_app'@'192.168.%' REQUIRE SSL
#
# Penggunaan:
#   sudo DB_APP_PASSWORD='<password-kuat>' ./scripts/01-setup-db.sh [path/to/schema.sql]
# ==============================================================================
set -euo pipefail

if [[ "${EUID}" -ne 0 ]]; then
  echo "[ERROR] Jalankan skrip ini sebagai root (sudo)." >&2
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEFAULT_SCHEMA="${SCRIPT_DIR}/../sql/schema.sql"
SCHEMA_FILE="${1:-${DEFAULT_SCHEMA}}"

if [[ -z "${DB_APP_PASSWORD:-}" ]]; then
  echo "[INFO] DB_APP_PASSWORD tidak diset; membuat password acak untuk sv_app..."
  DB_APP_PASSWORD="$(openssl rand -base64 24 | tr -d '/+=')"
  GENERATED_PASS=1
else
  GENERATED_PASS=0
fi

if [[ -z "${DB_ROOT_PASSWORD:-}" ]]; then
  DB_ROOT_PASSWORD="$(openssl rand -base64 24 | tr -d '/+=')"
fi

echo "[1/6] Memperbarui paket dan menginstal MySQL 8.4 Community Server..."
dnf update -y
dnf install -y openssl

if ! rpm -q mysql84-community-release >/dev/null 2>&1; then
  dnf install -y https://dev.mysql.com/get/mysql84-community-release-el9-1.noarch.rpm
fi
dnf install -y mysql-community-server

echo "[2/6] Membuat sertifikat TLS lokal di /etc/mysql/ssl..."
SSL_DIR="/etc/mysql/ssl"
mkdir -p "${SSL_DIR}"

openssl genrsa 2048 > "${SSL_DIR}/ca-key.pem"
openssl req -new -x509 -nodes -days 3650 \
  -key "${SSL_DIR}/ca-key.pem" \
  -out "${SSL_DIR}/ca.pem" \
  -subj "/CN=SecureVault-DB-CA"

openssl req -newkey rsa:2048 -nodes \
  -keyout "${SSL_DIR}/server-key.pem" \
  -out "${SSL_DIR}/server-req.pem" \
  -subj "/CN=securevault-db.internal"

openssl x509 -req -in "${SSL_DIR}/server-req.pem" -days 3650 \
  -CA "${SSL_DIR}/ca.pem" -CAkey "${SSL_DIR}/ca-key.pem" -set_serial 01 \
  -out "${SSL_DIR}/server-cert.pem"

rm -f "${SSL_DIR}/server-req.pem"
chown -R mysql:mysql "${SSL_DIR}"
chmod 750 "${SSL_DIR}"
chmod 600 "${SSL_DIR}/ca-key.pem" "${SSL_DIR}/server-key.pem"
chmod 644 "${SSL_DIR}/ca.pem" "${SSL_DIR}/server-cert.pem"

echo "[3/6] Menulis konfigurasi MySQL (/etc/my.cnf.d/securevault.cnf)..."
mkdir -p /etc/my.cnf.d
cat <<'EOF' > /etc/my.cnf.d/securevault.cnf
[mysqld]
bind-address = 0.0.0.0
require_secure_transport = ON
ssl_ca = /etc/mysql/ssl/ca.pem
ssl_cert = /etc/mysql/ssl/server-cert.pem
ssl_key = /etc/mysql/ssl/server-key.pem
EOF

echo "[4/6] Mengaktifkan dan menjalankan layanan mysqld..."
systemctl enable --now mysqld

echo "[5/6] Mengamankan akun root MySQL..."
MYSQL_CNF_TMP="$(mktemp)"
chmod 600 "${MYSQL_CNF_TMP}"
trap 'rm -f "${MYSQL_CNF_TMP}"' EXIT

if grep -q "A temporary password is generated" /var/log/mysqld.log 2>/dev/null; then
  TEMP_PASS="$(awk '/A temporary password is generated/ {print $NF}' /var/log/mysqld.log | tail -n1)"
  mysql --connect-expired-password -u root -p"${TEMP_PASS}" <<SQL
ALTER USER 'root'@'localhost' IDENTIFIED BY '${DB_ROOT_PASSWORD}';
DELETE FROM mysql.user WHERE User='';
DROP DATABASE IF EXISTS test;
FLUSH PRIVILEGES;
SQL
fi

cat <<EOF > "${MYSQL_CNF_TMP}"
[client]
user=root
password=${DB_ROOT_PASSWORD}
ssl-mode=REQUIRED
EOF

echo "[6/6] Mengimpor skema database dan mengonfigurasi user sv_app..."
if [[ -f "${SCHEMA_FILE}" ]]; then
  mysql --defaults-extra-file="${MYSQL_CNF_TMP}" < "${SCHEMA_FILE}"
  echo "[OK] Skema berhasil diimpor dari ${SCHEMA_FILE}."
else
  echo "[WARN] File skema tidak ditemukan di ${SCHEMA_FILE}. Melewati impor skema."
fi

mysql --defaults-extra-file="${MYSQL_CNF_TMP}" <<SQL
CREATE DATABASE IF NOT EXISTS securevault CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE USER IF NOT EXISTS 'sv_app'@'192.168.%' IDENTIFIED BY '${DB_APP_PASSWORD}' REQUIRE SSL;
ALTER USER 'sv_app'@'192.168.%' IDENTIFIED BY '${DB_APP_PASSWORD}' REQUIRE SSL;
GRANT SELECT, INSERT, UPDATE, DELETE ON securevault.users       TO 'sv_app'@'192.168.%';
GRANT SELECT, INSERT, UPDATE, DELETE ON securevault.files       TO 'sv_app'@'192.168.%';
GRANT SELECT, INSERT, UPDATE, DELETE ON securevault.share_links TO 'sv_app'@'192.168.%';
GRANT SELECT, INSERT                 ON securevault.audit_log   TO 'sv_app'@'192.168.%';
FLUSH PRIVILEGES;
SQL

systemctl status mysqld --no-pager -l || true
echo ""
echo "============================================================"
echo "Setup EC2 DB selesai."
echo "  - Port     : 3306 (bind-address=0.0.0.0, TLS wajib)"
echo "  - User App : sv_app@192.168.% (REQUIRE SSL)"
if [[ "${GENERATED_PASS}" -eq 1 ]]; then
  echo "  - Password sv_app (simpan ke SSM Parameter Store): ${DB_APP_PASSWORD}"
fi
echo "============================================================"
