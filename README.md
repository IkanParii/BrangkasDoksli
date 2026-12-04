# SecureVault (BrangkasDoksli)

Aplikasi penyimpanan dan berbagi berkas terenkripsi berbasis **Python 3.11 + Flask**, **MySQL 8.4**, dan **Amazon S3**, dirancang untuk arsitektur **3 EC2 Auto-Stop + Serverless** di AWS Academy Learner Lab (`us-east-1`).

---

## Arsitektur Singkat

| Komponen | Subnet / Layanan | Spesifikasi & Fungsi |
|---|---|---|
| `EC2 Proxy+NAT` | `public-a` (`192.168.1.0/24`) | `t3.micro`, Auto-assign Public IPv4, Source/Dest Check **Disabled**, Nginx HTTPS self-signed (443 → HTTP 80) + `iptables` NAT |
| `EC2 Web` | `private-app-a` (`192.168.11.0/24`) | `t3.micro`, tanpa IP publik, Python 3.11 + Gunicorn (`run:app` di port 80) + CloudWatch Agent |
| `EC2 DB` | `private-db-a` (`192.168.21.0/24`) | `t3.micro`, tanpa IP publik, MySQL 8.4 + TLS (`REQUIRE SSL`) |
| S3 + Endpoint | `securevault-data-<id>` | S3 Privat (SSE-S3, Versioning, Block Public Access) diakses lewat S3 Gateway Endpoint |
| AWS Lambda | `sv-upload-validator` | Trigger `s3:ObjectCreated:*`, validasi ukuran & prefix ke CloudWatch Logs |
| Monitoring | CloudWatch + SNS | Log group `/securevault/app` (retensi 7 hari), metric filter `LOGIN_FAILED`, SNS email alert |

---

## 1. Menjalankan di Lokal (Laptop)

### Prasyarat
- Python 3.11+
- MySQL 8.x lokal (atau Docker)
- `libmagic` (Linux/macOS) atau `python-magic-bin` (Windows, jika diperlukan)
- Kredensial AWS (opsional jika ingin menguji upload S3; atau gunakan S3 bucket sandbox)

### Langkah Menjalankan

1. **Buat virtualenv dan instal dependensi**
   ```bash
   python -m venv .venv
   # Linux/macOS:
   source .venv/bin/activate
   # Windows PowerShell:
   .venv\Scripts\Activate.ps1

   pip install -r requirements.txt
   ```

2. **Siapkan database MySQL lokal**
   ```bash
   mysql -u root -p < sql/schema.sql
   ```
   Sesuaikan password user `sv_app` jika perlu:
   ```sql
   ALTER USER 'sv_app'@'localhost' IDENTIFIED BY 'password-lokal-kuat';
   GRANT SELECT, INSERT, UPDATE, DELETE ON securevault.users       TO 'sv_app'@'localhost';
   GRANT SELECT, INSERT, UPDATE, DELETE ON securevault.files       TO 'sv_app'@'localhost';
   GRANT SELECT, INSERT, UPDATE, DELETE ON securevault.share_links TO 'sv_app'@'localhost';
   GRANT SELECT, INSERT                 ON securevault.audit_log   TO 'sv_app'@'localhost';
   FLUSH PRIVILEGES;
   ```

3. **Buat file `.env` di root proyek**
   ```env
   FLASK_SECRET_KEY=dev-secret-key-ubah-di-produksi
   DB_HOST=127.0.0.1
   DB_PORT=3306
   DB_NAME=securevault
   DB_USER=sv_app
   DB_PASSWORD=password-lokal-kuat
   S3_BUCKET=securevault-data-sandbox
   AWS_REGION=us-east-1
   MAX_UPLOAD_MB=10
   SHARE_MAX_MINUTES=1440
   ```

4. **Jalankan server Flask**
   ```bash
   python run.py
   ```
   Buka `http://127.0.0.1:5000` (atau port sesuai `run.py`) dan cek `http://127.0.0.1:5000/health`.

---

## 2. Panduan Deploy ke AWS Academy Learner Lab

> **Penting:** Tidak ada port SSH (22) yang dibuka di Security Group maupun NACL. Semua akses konfigurasi ke EC2 dilakukan lewat **AWS Systems Manager (SSM) Session Manager**.

### Langkah 1 — Jaringan (VPC, Subnet, IGW, Endpoint, NACL)
1. Buat VPC `vpc-securevault` (`192.168.0.0/16`) di `us-east-1`.
2. Buat 3 subnet di `us-east-1a`:
   - `public-a` (`192.168.1.0/24`) — aktifkan **Auto-assign public IPv4 address**.
   - `private-app-a` (`192.168.11.0/24`) — tanpa IP publik.
   - `private-db-a` (`192.168.21.0/24`) — tanpa IP publik.
3. Buat **Internet Gateway** (`igw-securevault`) dan attach ke VPC.
4. Buat **S3 Gateway Endpoint** (`vpce-s3`) dan asosiasikan ke `rtb-private-app`.
5. Buat Route Table:
   - `rtb-public` (`public-a`): `0.0.0.0/0` → `igw-securevault`.
   - `rtb-private-app` (`private-app-a`): `0.0.0.0/0` → ENI `EC2 Proxy+NAT` (diisi setelah `EC2 Proxy+NAT` dibuat); prefix list S3 → `vpce-s3`.
   - `rtb-private-db` (`private-db-a`): `192.168.0.0/16` → `local` (tambahkan sementara `0.0.0.0/0` → ENI `EC2 Proxy+NAT` saat instalasi paket `EC2 DB`, lalu boleh dihapus).
6. Konfigurasi **NACL** (`NACL-Public`, `NACL-App`, `NACL-DB`) sesuai `DESIGN.md` (pastikan ephemeral port `1024-65535` diizinkan pada Inbound & Outbound).

### Langkah 2 — Security Groups
- **`SG-ProxyNAT`**:
  - Inbound: TCP 80 (`0.0.0.0/0`), TCP 443 (`0.0.0.0/0`), TCP 443 (`SG-Web`, `SG-DB`).
  - Outbound: TCP 80 (`SG-Web`), TCP 443 (`0.0.0.0/0`).
- **`SG-Web`**:
  - Inbound: TCP 80 (`SG-ProxyNAT`).
  - Outbound: TCP 3306 (`SG-DB`), TCP 443 (`0.0.0.0/0`).
- **`SG-DB`**:
  - Inbound: TCP 3306 (`SG-Web`).
  - Outbound: TCP 443 (`0.0.0.0/0`) — untuk instalasi awal & SSM.

### Langkah 3 — S3 & AWS Lambda
1. Buat bucket **`securevault-data-<id>`** (`us-east-1`):
   - Aktifkan seluruh 4 opsi **Block Public Access**.
   - Aktifkan **Default Encryption: SSE-S3 (AES-256)** dan **Bucket Versioning**.
   - Tambahkan Lifecycle rule untuk menghapus versi non-current setelah 7 hari.
   - Pasang Bucket Policy `DenyInsecureTransport` (`aws:SecureTransport == false`).
2. Buat bucket **`securevault-artifacts-<id>`** untuk menyimpan arsip kode deploy (`app.zip`).
3. Buat fungsi **Lambda** `sv-upload-validator` (Runtime: Python 3.11, IAM Role: `LabRole`) dengan trigger `s3:ObjectCreated:*` pada `securevault-data-<id>` (prefix `users/`).

### Langkah 4 — SSM Parameter Store
Simpan rahasia aplikasi di **AWS Systems Manager → Parameter Store** (SecureString untuk kredensial):
- `/securevault/db/host` → IP privat `EC2 DB`
- `/securevault/db/name` → `securevault`
- `/securevault/db/user` → `sv_app`
- `/securevault/db/password` → password kuat untuk `sv_app`
- `/securevault/flask/secret_key` → string acak 64 karakter

### Langkah 5 — Luncurkan 3 EC2 Instance
Gunakan AMI **Amazon Linux 2023**, tipe **`t3.micro`**, IAM Instance Profile **`LabInstanceProfile`**, EBS `gp3` 8 GB, IMDSv2 **Required**, tanpa Key Pair (pakai SSM):

1. **`EC2 Proxy+NAT`** (`public-a`, `SG-ProxyNAT`, Auto-assign Public IPv4 = **Enable**):
   - Setelah instance berjalan, buka **Actions → Networking → Change source/destination check → Stop (Disabled)**.
   - Catat ENI ID `EC2 Proxy+NAT` lalu arahkan rute `0.0.0.0/0` pada `rtb-private-app` (dan sementara `rtb-private-db`) ke ENI ini.
2. **`EC2 DB`** (`private-db-a`, `SG-DB`, Auto-assign Public IPv4 = Disable).
3. **`EC2 Web`** (`private-app-a`, `SG-Web`, Auto-assign Public IPv4 = Disable).

### Langkah 6 — Setup Instance via SSM Session Manager

1. **Setup `EC2 Proxy+NAT` terlebih dahulu** (agar NAT aktif untuk subnet privat):
   Masuk via SSM Session Manager ke `EC2 Proxy+NAT`, unggah/clone repo ke `/opt/securevault-repo`, lalu jalankan:
   ```bash
   sudo /opt/securevault-repo/scripts/03-setup-proxynat.sh <IP_PRIVAT_EC2_WEB>
   ```
   Verifikasi `systemctl status nginx iptables`.

2. **Setup `EC2 DB`**:
   Masuk via SSM Session Manager ke `EC2 DB`, siapkan repo/skrip, lalu jalankan:
   ```bash
   sudo DB_APP_PASSWORD='<password-sama-dengan-ssm>' /opt/securevault-repo/scripts/01-setup-db.sh /opt/securevault-repo/sql/schema.sql
   ```
   Salin `/etc/mysql/ssl/ca.pem` ke `EC2 Web` (misalnya lewat S3 artifacts sementara) jika klien memverifikasi CA secara eksplisit.

3. **Setup `EC2 Web`**:
   Masuk via SSM Session Manager ke `EC2 Web`, unduh artefak aplikasi ke `/opt/securevault`, lalu jalankan:
   ```bash
   sudo /opt/securevault-repo/scripts/02-setup-web.sh
   ```
   Isi `/opt/securevault/.env` dengan nilai produksi dari SSM Parameter Store, lalu restart layanan:
   ```bash
   sudo systemctl restart securevault amazon-cloudwatch-agent
   ```

### Langkah 7 — CloudWatch Alarms & SNS
1. Buat SNS Topic `securevault-alerts` dan daftarkan email anggota tim (wajib klik tautan konfirmasi di inbox).
2. Pada log group `/securevault/app` (otomatis dibuat oleh CloudWatch Agent dengan retensi 7 hari), buat Metric Filter untuk pola `LOGIN_FAILED` dan `ACCESS_DENIED`.
3. Buat CloudWatch Alarm (`sv-login-failed`, `sv-access-denied`, `sv-ec2-health`) dengan aksi mengirim notifikasi ke `securevault-alerts`.

---

## 3. Verifikasi & Catatan Sesi Learner Lab

- **Uji Kesehatan:** Akses `https://<PUBLIC_IP_PROXYNAT>/health` (terima peringatan sertifikat self-signed di browser atau gunakan `curl -k https://<PUBLIC_IP_PROXYNAT>/health`).
- **Uji Redirect HTTP → HTTPS:** `curl -I http://<PUBLIC_IP_PROXYNAT>/health` harus mengembalikan `301 Moved Permanently` ke `https://...`.
- **Uji Rate Limit `/login`:** Lakukan > 10 permintaan beruntun ke `POST /login` dan pastikan Nginx mengembalikan HTTP `429`.
- **Saat Sesi Lab Berakhir (Auto-Stop):** Seluruh 3 EC2 otomatis berhenti (`stopped`) sehingga tidak memakan kredit compute. Saat lab dimulai ulang, IP publik `EC2 Proxy+NAT` akan berubah — cek IP publik baru di console EC2. Layanan `nginx`, `iptables`, `mysqld`, `securevault`, dan `amazon-cloudwatch-agent` sudah diset `systemctl enable` sehingga otomatis berjalan kembali.
