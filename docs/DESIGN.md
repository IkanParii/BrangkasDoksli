# DESIGN — SecureVault

Dokumen desain teknis: arsitektur, jaringan, keamanan, aplikasi, monitoring, deployment, dan anggaran.
Turunan dari `PRD.md`. Versi 1.0, 4 Desember 2026.

> Catatan: nilai seperti ID resource (`vpc-xxxx`, `sg-xxxx`) dan nama bucket diisi saat implementasi. Tanda **[CEK]** berarti perlu diverifikasi di console Learner Lab masing-masing.

---

## 1. Prinsip desain

1. **Defense in depth:** kontrol berlapis di tepi, jaringan, host, aplikasi, data, dan deteksi.
2. **Least privilege:** SG hanya membuka port yang perlu dan merujuk SG sumber, bukan CIDR lebar.
3. **Tidak ada akses langsung:** server aplikasi dan database tanpa IP publik; satu pintu masuk (`EC2 Proxy+NAT`).
4. **Tanpa SSH:** admin memakai SSM Session Manager.
5. **Auto-stop & hemat kredit:** seluruh komputasi dan database berjalan di EC2 (tanpa RDS, ALB, NAT Gateway, atau Elastic IP) sehingga otomatis berhenti saat sesi lab berakhir.
6. **Bukti dapat diuji:** setiap kontrol punya skenario uji dan log pendukung.

## 2. Gambaran arsitektur

```mermaid
flowchart LR
  U["Pengguna / Penerima"] -->|HTTPS 443| IGW["Internet Gateway"]

  subgraph VPC["VPC 192.168.0.0/16 (us-east-1)"]
    subgraph PUB["Public Subnet 192.168.1.0/24"]
      PROXY["EC2 Proxy+NAT (t3.micro)<br/>Nginx HTTPS + iptables NAT<br/>SG-ProxyNAT"]
    end
    subgraph APP["Private-App 192.168.11.0/24"]
      WEB["EC2 Web (t3.micro)<br/>Gunicorn + Flask<br/>SG-Web"]
    end
    subgraph DB["Private-DB 192.168.21.0/24"]
      MYSQL[("EC2 DB (t3.micro)<br/>MySQL 8.4<br/>SG-DB")]
    end
  end

  subgraph AWS["Layanan Serverless & Monitoring"]
    direction TB
    S3[("S3 Privat<br/>(Gateway Endpoint)")]
    LMB["AWS Lambda<br/>(Validasi Upload)"]
    CT["AWS CloudTrail<br/>(Audit API ke S3)"]
    CW["CloudWatch Logs & Alarms"]
    SNS["SNS Email Alert"]
  end

  IGW --> PROXY
  PROXY -->|HTTP 80| WEB
  WEB -->|TCP 3306| MYSQL
  WEB -.->|Outbound 443| PROXY
  MYSQL -.->|Outbound 443| PROXY
  PROXY -.->|Outbound| IGW

  WEB -->|Gratis| S3
  S3 -->|ObjectCreated| LMB
  LMB --> CW
  CT -->|Management Events| S3
  WEB --> CW
  CW --> SNS
```

### 2.1 Alur trafik

| Alur | Jalur |
|---|---|
| Masuk (pengguna) | Internet → IGW → `EC2 Proxy+NAT` (public-a, HTTPS 443) → `EC2 Web` (private-app-a, HTTP 80) → `EC2 DB` (3306) dan S3 |
| Keluar (update paket, SSM) | `EC2 Web` / `EC2 DB` → `EC2 Proxy+NAT` (iptables NAT) → IGW → internet |
| Akses S3 | `EC2 Web` → S3 Gateway Endpoint (tanpa melewati NAT, tanpa biaya) |
| Validasi unggahan | S3 `ObjectCreated` → AWS Lambda → log hasil verifikasi ke CloudWatch |
| Admin | Browser console → SSM Session Manager → `EC2 Proxy+NAT` / `EC2 Web` / `EC2 DB` |
| Unduhan penerima | Internet → `EC2 Proxy+NAT` → `EC2 Web` memvalidasi token → redirect 302 ke presigned URL S3 (60 detik) |

## 3. Desain jaringan

### 3.1 Skema IP/CIDR

| Resource | CIDR | AZ | Fungsi |
|---|---|---|---|
| VPC `vpc-securevault` | `192.168.0.0/16` | — | Jaringan kustom (65.536 alamat) |
| `public-a` | `192.168.1.0/24` | us-east-1a | `EC2 Proxy+NAT` (Auto-assign Public IPv4) |
| `private-app-a` | `192.168.11.0/24` | us-east-1a | `EC2 Web` (tanpa IP publik) |
| `private-db-a` | `192.168.21.0/24` | us-east-1a | `EC2 DB` MySQL 8.4 (tanpa IP publik) |

Subnet berukuran /24 (251 alamat usable; AWS menyisihkan 5). Ruang `192.168.2.0/24` dan seterusnya dicadangkan bila perlu perluasan multi-AZ.

### 3.2 Gateway dan endpoint

| Komponen | Letak | Catatan |
|---|---|---|
| Internet Gateway `igw-securevault` | Attached ke VPC | Satu-satunya jalur dua arah ke internet |
| EC2 NAT Instance (`EC2 Proxy+NAT`) | `public-a` (Auto Public IP) | Menggantikan NAT Gateway; otomatis berhenti saat sesi lab berakhir (tanpa biaya 24/7) |
| S3 Gateway Endpoint `vpce-s3` | Terasosiasi ke `rtb-private-app` | Tidak memiliki biaya per jam maupun per GB; trafik S3 tidak lewat NAT |

### 3.3 Route table

| Route table | Subnet terasosiasi | Destination | Target | Keterangan |
|---|---|---|---|---|
| `rtb-public` | `public-a` | `192.168.0.0/16` | local | Rute internal VPC |
| | | `0.0.0.0/0` | `igw-securevault` | Akses internet dua arah |
| `rtb-private-app` | `private-app-a` | `192.168.0.0/16` | local | |
| | | `0.0.0.0/0` | ENI `EC2 Proxy+NAT` | Keluar saja lewat NAT Instance |
| | | `pl-xxxx` (S3 prefix list) | `vpce-s3` | Akses S3 privat |
| `rtb-private-db` | `private-db-a` | `192.168.0.0/16` | local | Tanpa rute internet (atau lewat NAT sementara hanya saat instalasi awal) |

## 4. Keamanan jaringan

### 4.1 Security Group (stateful)

| SG | Arah | Protokol/Port | Sumber/Tujuan | Alasan |
|---|---|---|---|---|
| **SG-ProxyNAT** | Inbound | TCP 80 | `0.0.0.0/0` | Diterima hanya untuk redirect ke HTTPS |
| | Inbound | TCP 443 | `0.0.0.0/0` | Trafik HTTPS pengguna |
| | Inbound | TCP 443 | `SG-Web`, `SG-DB` | Trafik outbound dari private subnet menuju NAT Instance |
| | Outbound | TCP 80 | `SG-Web` | Meneruskan trafik aplikasi ke `EC2 Web` |
| | Outbound | TCP 443 | `0.0.0.0/0` | Trafik NAT keluar ke internet & SSM |
| **SG-Web** | Inbound | TCP 80 | `SG-ProxyNAT` | Hanya Proxy yang boleh menjangkau aplikasi |
| | Outbound | TCP 3306 | `SG-DB` | Akses database MySQL |
| | Outbound | TCP 443 | `0.0.0.0/0` | Update paket, SSM, S3 (lewat NAT/endpoint) |
| **SG-DB** | Inbound | TCP 3306 | `SG-Web` | Hanya server web yang boleh ke database |
| | Outbound | TCP 443 | `0.0.0.0/0` | Hanya untuk update paket / agen SSM saat instalasi (dapat dihapus setelah selesai) |

Tidak ada aturan TCP 22 di SG mana pun.

### 4.2 Network ACL (stateless)

NACL tidak mengingat koneksi, sehingga lalu lintas **balasan** harus diizinkan eksplisit melalui ephemeral port **1024–65535**. Aturan dievaluasi dari nomor terkecil; aturan `*` (deny all) di akhir bersifat bawaan.

**NACL-Public** (`public-a`)

| Arah | Rule | Protokol | Port | Sumber/Tujuan | Aksi | Tujuan |
|---|---|---|---|---|---|---|
| Inbound | 50 | TCP | 22 | `0.0.0.0/0` | DENY | Blokir SSH eksplisit (bukti di Flow Logs) |
| Inbound | 60 | TCP | 3389 | `0.0.0.0/0` | DENY | Blokir RDP eksplisit |
| Inbound | 100 | TCP | 80 | `0.0.0.0/0` | ALLOW | HTTP ke Proxy |
| Inbound | 110 | TCP | 443 | `0.0.0.0/0` | ALLOW | HTTPS ke Proxy + NAT dari private subnet |
| Inbound | 120 | TCP | 1024-65535 | `0.0.0.0/0` | ALLOW | Balasan (internet ke NAT, app ke Proxy) |
| Inbound | * | ALL | ALL | `0.0.0.0/0` | DENY | Bawaan |
| Outbound | 100 | TCP | 80 | `192.168.11.0/24` | ALLOW | Proxy ke `private-app-a` |
| Outbound | 110 | TCP | 443 | `0.0.0.0/0` | ALLOW | NAT ke internet |
| Outbound | 120 | TCP | 1024-65535 | `0.0.0.0/0` | ALLOW | Balasan ke pengguna dan ke subnet privat |
| Outbound | * | ALL | ALL | `0.0.0.0/0` | DENY | Bawaan |

**NACL-App** (`private-app-a`)

| Arah | Rule | Protokol | Port | Sumber/Tujuan | Aksi | Tujuan |
|---|---|---|---|---|---|---|
| Inbound | 50 | TCP | 22 | `0.0.0.0/0` | DENY | Blokir SSH eksplisit |
| Inbound | 100 | TCP | 80 | `192.168.1.0/24` | ALLOW | Dari `EC2 Proxy+NAT` |
| Inbound | 110 | TCP | 1024-65535 | `0.0.0.0/0` | ALLOW | Balasan dari NAT, S3, SSM, dan DB |
| Inbound | * | ALL | ALL | `0.0.0.0/0` | DENY | Bawaan |
| Outbound | 100 | TCP | 3306 | `192.168.21.0/24` | ALLOW | Ke `EC2 DB` |
| Outbound | 110 | TCP | 443 | `0.0.0.0/0` | ALLOW | NAT, SSM, S3 endpoint |
| Outbound | 120 | TCP | 1024-65535 | `192.168.1.0/24` | ALLOW | Balasan ke `EC2 Proxy+NAT` |
| Outbound | * | ALL | ALL | `0.0.0.0/0` | DENY | Bawaan |

**NACL-DB** (`private-db-a`)

| Arah | Rule | Protokol | Port | Sumber/Tujuan | Aksi | Tujuan |
|---|---|---|---|---|---|---|
| Inbound | 100 | TCP | 3306 | `192.168.11.0/24` | ALLOW | Dari `private-app-a` |
| Inbound | 110 | TCP | 1024-65535 | `192.168.1.0/24` | ALLOW | Balasan instalasi paket via NAT (opsional) |
| Inbound | * | ALL | ALL | `0.0.0.0/0` | DENY | Bawaan |
| Outbound | 100 | TCP | 1024-65535 | `192.168.11.0/24` | ALLOW | Balasan ke `private-app-a` |
| Outbound | 110 | TCP | 443 | `0.0.0.0/0` | ALLOW | Instalasi paket / SSM (opsional) |
| Outbound | * | ALL | ALL | `0.0.0.0/0` | DENY | Bawaan |

### 4.3 Perbandingan SG dan NACL (ringkas untuk lisan)

| Aspek | Security Group | Network ACL |
|---|---|---|
| Tingkat | Instance/ENI | Subnet |
| Sifat | Stateful (balasan otomatis) | Stateless (balasan harus diizinkan, ephemeral port) |
| Aturan | Hanya allow | Allow dan deny, berurutan |
| Sumber | CIDR atau SG lain | CIDR saja |
| Peran di proyek | Kontrol utama antar-tier | Lapisan kedua dan pemblokiran eksplisit |

### 4.4 Perbandingan IGW dan NAT

| Aspek | Internet Gateway | NAT Gateway |
|---|---|---|
| Arah | Dua arah | Hanya keluar (inisiasi dari dalam) |
| Dipakai oleh | Public subnet (ALB, NAT) | Private subnet |
| Alamat | Alamat publik resource | Elastic IP milik NAT |
| Biaya | Tanpa biaya per jam | Per jam + per GB |

## 5. Compute

### 5.1 Spesifikasi 3 Instance EC2

| Parameter | `EC2 Proxy+NAT` (`public-a`) | `EC2 Web` (`private-app-a`) | `EC2 DB` (`private-db-a`) |
|---|---|---|---|
| AMI | Amazon Linux 2023 (`us-east-1`) | Amazon Linux 2023 | Amazon Linux 2023 |
| Tipe | `t3.micro` | `t3.micro` | `t3.micro` |
| Instance profile | `LabInstanceProfile` | `LabInstanceProfile` | `LabInstanceProfile` |
| Security group | `SG-ProxyNAT` | `SG-Web` | `SG-DB` |
| Public IP | **Auto-assign Public IPv4** (tanpa Elastic IP) | Nonaktif | Nonaktif |
| Source/Dest Check | **Disabled** (wajib untuk NAT) | Enabled | Enabled |
| Metadata | IMDSv2 wajib | IMDSv2 wajib | IMDSv2 wajib |
| EBS | `gp3` 8 GB | `gp3` 8 GB | `gp3` 8 GB |

### 5.2 Bootstrap `EC2 Web` (user data, garis besar)

1. `dnf update -y`, pasang `python3.11`, `python3.11-pip`, `amazon-cloudwatch-agent`.
2. Buat pengguna sistem `svapp` tanpa shell login.
3. Unduh artefak aplikasi dari bucket `securevault-artifacts-<id>/deploy/app.zip` lewat S3 Endpoint.
4. Buat virtualenv, `pip install -r requirements.txt` (lewat NAT Instance).
5. Ambil parameter DB dari SSM Parameter Store (`/securevault/db/*`, SecureString) **[CEK]**.
6. Pasang unit systemd `securevault.service` (Gunicorn bind `0.0.0.0:80` atau `127.0.0.1:8000` di belakang Nginx lokal, 3 worker, user `svapp`).
7. Pasang konfigurasi CloudWatch Agent dan aktifkan layanan (`systemctl enable --now`).

## 6. Nginx Reverse Proxy, HTTPS, dan NAT Instance (`EC2 Proxy+NAT`)

### 6.1 Konfigurasi NAT (`iptables`)

1. Aktifkan IP forwarding: `sysctl -w net.ipv4.ip_forward=1` (simpan di `/etc/sysctl.d/99-nat.conf`).
2. Pasang aturan masquerade pada interface utama (`ens5`/`eth0`):
   ```bash
   iptables -t nat -A POSTROUTING -s 192.168.0.0/16 -o ens5 -j MASQUERADE
   ```
3. Simpan aturan dengan `iptables-services` agar aktif otomatis saat lab dinyalakan ulang.

### 6.2 Konfigurasi Nginx (Terminasi HTTPS & Reverse Proxy)

```nginx
server_tokens off;
limit_req_zone $binary_remote_addr zone=login:10m rate=5r/m;
client_max_body_size 10m;

server {
  listen 80 default_server;
  return 301 https://$host$request_uri;
}

server {
  listen 443 ssl default_server;
  ssl_certificate /etc/nginx/ssl/selfsigned.crt;
  ssl_certificate_key /etc/nginx/ssl/selfsigned.key;

  add_header X-Content-Type-Options "nosniff" always;
  add_header X-Frame-Options "DENY" always;
  add_header Referrer-Policy "no-referrer" always;
  add_header Content-Security-Policy "default-src 'self'; frame-ancestors 'none'" always;
  add_header Strict-Transport-Security "max-age=31536000" always;

  location = /login {
    limit_req zone=login burst=5 nodelay;
    proxy_pass http://<IP-PRIVAT-EC2-WEB>:80;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
  }
  location / {
    proxy_pass http://<IP-PRIVAT-EC2-WEB>:80;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
  }
}
```

> Catatan: Sertifikat self-signed memunculkan peringatan peramban saat demo dan dicatat sebagai risiko sisa.

## 7. Data dan Serverless

### 7.1 Database MySQL 8.4 (`EC2 DB`)

| Parameter | Nilai |
|---|---|
| Engine | MySQL **8.4** (atau MariaDB) terpasang di `EC2 DB` (`private-db-a`) |
| Keuntungan | Otomatis berhenti (`stopped`) saat sesi lab 4 jam berakhir (biaya compute \$0 saat lab tutup) |
| Public access | Tidak ada IP publik |
| Security group | `SG-DB` (hanya menerima port 3306 dari `SG-Web`) |
| Keamanan koneksi | `require_secure_transport=ON` (TLS wajib) dan `bind-address = 0.0.0.0` (dibatasi SG/NACL) |

### 7.2 Skema database

```sql
CREATE DATABASE securevault CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
USE securevault;

CREATE TABLE users (
  id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  email VARCHAR(255) NOT NULL UNIQUE,
  password_hash VARCHAR(255) NOT NULL,
  role ENUM('user','admin') NOT NULL DEFAULT 'user',
  failed_attempts INT NOT NULL DEFAULT 0,
  locked_until DATETIME NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE files (
  id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  owner_id BIGINT UNSIGNED NOT NULL,
  original_name VARCHAR(255) NOT NULL,
  s3_key VARCHAR(255) NOT NULL UNIQUE,
  mime VARCHAR(100) NOT NULL,
  size_bytes BIGINT UNSIGNED NOT NULL,
  sha256 CHAR(64) NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  deleted_at DATETIME NULL,
  FOREIGN KEY (owner_id) REFERENCES users(id),
  INDEX idx_files_owner (owner_id, deleted_at)
);

CREATE TABLE share_links (
  id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  file_id BIGINT UNSIGNED NOT NULL,
  token_hash CHAR(64) NOT NULL UNIQUE,
  expires_at DATETIME NOT NULL,
  max_downloads INT NOT NULL DEFAULT 1,
  download_count INT NOT NULL DEFAULT 0,
  revoked TINYINT(1) NOT NULL DEFAULT 0,
  created_by BIGINT UNSIGNED NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  FOREIGN KEY (file_id) REFERENCES files(id),
  FOREIGN KEY (created_by) REFERENCES users(id)
);

CREATE TABLE audit_log (
  id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  user_id BIGINT UNSIGNED NULL,
  action VARCHAR(40) NOT NULL,
  file_id BIGINT UNSIGNED NULL,
  ip VARCHAR(45) NOT NULL,
  user_agent VARCHAR(255) NULL,
  detail VARCHAR(255) NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX idx_audit_time (created_at),
  INDEX idx_audit_user (user_id)
);

-- Akun aplikasi dengan hak minimum (tanpa DDL, audit append-only)
CREATE USER 'sv_app'@'192.168.%' IDENTIFIED BY '<dari Parameter Store>' REQUIRE SSL;
GRANT SELECT, INSERT, UPDATE, DELETE ON securevault.users       TO 'sv_app'@'192.168.%';
GRANT SELECT, INSERT, UPDATE, DELETE ON securevault.files       TO 'sv_app'@'192.168.%';
GRANT SELECT, INSERT, UPDATE, DELETE ON securevault.share_links TO 'sv_app'@'192.168.%';
GRANT SELECT, INSERT                 ON securevault.audit_log   TO 'sv_app'@'192.168.%';
```

### 7.3 S3

| Parameter | Nilai |
|---|---|
| Bucket data | `securevault-data-<id>`, region `us-east-1` |
| Block Public Access | Semua 4 opsi aktif |
| Enkripsi | **SSE-S3 (AES-256) sebagai baseline**. SSE-KMS dengan `aws/s3` atau key kustom bersifat opsional (key kustom $1/bulan) |
| Versioning | Aktif (membantu demo integritas dan pemulihan) |
| Struktur key | `users/<user_id>/<uuid>` (tanpa nama asli berkas) |
| Lifecycle | Hapus versi non-current setelah 7 hari (hemat biaya) |
| Akses | Aplikasi memakai kredensial `LabInstanceProfile`; penerima memakai presigned URL |
| Bucket lain | `securevault-artifacts-<id>` (artefak deploy), `securevault-flowlogs-<id>` (opsional cadangan Flow Logs) |

Bucket policy (wajib TLS):

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Sid": "DenyInsecureTransport",
    "Effect": "Deny",
    "Principal": "*",
    "Action": "s3:*",
    "Resource": ["arn:aws:s3:::BUCKET", "arn:aws:s3:::BUCKET/*"],
    "Condition": { "Bool": { "aws:SecureTransport": "false" } }
  }]
}
```

Bucket policy tidak dibatasi ke VPC endpoint karena penerima tautan mengunduh langsung dari internet melalui presigned URL.

### 7.4 AWS Lambda (Validasi Upload S3)

| Parameter | Nilai |
|---|---|
| Runtime | Python 3.11 (IAM Role: `LabRole`) |
| Trigger | S3 Event Notification (`s3:ObjectCreated:*`) pada bucket `securevault-data-<id>` |
| Fungsi | Memeriksa ukuran objek (≤ 10 MB) dan prefix key (`users/`), lalu menulis status validasi ke CloudWatch Logs (`/aws/lambda/sv-upload-validator`) |
| Biaya | Serverless (1 juta request gratis/bulan; \$0 saat tidak ada upload) |

## 8. Desain aplikasi

### 8.1 Teknologi

| Lapisan | Pilihan |
|---|---|
| Bahasa/framework | Python 3.11, Flask 3 |
| Pustaka | Flask-Login, Flask-WTF (CSRF), SQLAlchemy + PyMySQL, boto3, python-magic |
| Server | Gunicorn di belakang Nginx |
| Frontend | HTML (Jinja2) + Bootstrap, tanpa JS berat |

### 8.2 Struktur proyek

```
securevault/
├── app/
│   ├── __init__.py        # factory, konfigurasi, logging
│   ├── auth.py            # register, login, logout, lockout
│   ├── files.py           # upload, list, delete, verify
│   ├── share.py           # buat/cabut tautan, endpoint publik /s/<token>
│   ├── admin.py           # audit log, buka kunci akun
│   ├── audit.py           # helper pencatatan audit + log baris aplikasi
│   ├── storage.py         # wrapper S3 (put, delete, presign, hash stream)
│   ├── db.py              # engine dan session
│   └── templates/
├── iac/                   # template CloudFormation
├── scripts/               # teardown, rebuild, demo serangan
├── requirements.txt
└── README.md
```

### 8.3 Endpoint

| Metode | Path | Auth | Fungsi | Audit |
|---|---|---|---|---|
| GET | `/health` | tidak | Health check (`{"status":"ok"}`) | — |
| GET/POST | `/register` | tidak | Registrasi | REGISTER |
| GET/POST | `/login` | tidak | Login | LOGIN_OK / LOGIN_FAILED |
| POST | `/logout` | ya | Logout | LOGOUT |
| GET | `/files` | ya | Daftar berkas milik sendiri | — |
| GET/POST | `/upload` | ya | Unggah berkas | UPLOAD |
| POST | `/files/<id>/delete` | ya | Hapus berkas | DELETE |
| POST | `/files/<id>/verify` | ya | Verifikasi hash | VERIFY_OK / VERIFY_FAIL |
| POST | `/files/<id>/share` | ya | Buat tautan berbagi | SHARE_CREATE |
| POST | `/shares/<id>/revoke` | ya | Cabut tautan | SHARE_REVOKE |
| GET | `/s/<token>` | tidak | Unduh lewat tautan (redirect 302 ke presigned URL) | SHARE_DOWNLOAD / SHARE_DENIED |
| GET | `/admin/audit` | admin | Audit log | — |
| POST | `/admin/users/<id>/unlock` | admin | Buka kunci akun | ADMIN_UNLOCK |

Seluruh metode POST dilindungi token CSRF.

### 8.4 Alur unggah

```mermaid
sequenceDiagram
  participant B as Browser
  participant A as App (EC2)
  participant S as S3
  participant D as RDS
  B->>A: POST /upload (file, CSRF)
  A->>A: Validasi ukuran, ekstensi, magic bytes
  A->>A: Hitung SHA-256, buat key acak
  A->>S: PutObject (SSE-S3) via S3 Endpoint
  A->>D: INSERT files (owner_id, s3_key, sha256, ...)
  A->>D: INSERT audit_log UPLOAD
  A-->>B: 302 /files
```

### 8.5 Alur berbagi dan unduh

```mermaid
sequenceDiagram
  participant O as Pemilik
  participant R as Penerima
  participant A as App
  participant D as RDS
  participant S as S3
  O->>A: POST /files/<id>/share (menit, kuota)
  A->>D: cek owner_id = sesi
  A->>A: token = random 256-bit
  A->>D: INSERT share_links (token_hash, expires_at, max_downloads)
  A-->>O: Tautan /s/<token> (token tampil sekali)
  R->>A: GET /s/<token>
  A->>D: cari token_hash, cek expires_at, revoked, kuota
  alt valid
    A->>D: download_count +1, audit SHARE_DOWNLOAD
    A->>S: generate presigned URL (60 detik)
    A-->>R: 302 ke presigned URL
    R->>S: GET objek
  else tidak valid
    A->>D: audit SHARE_DENIED
    A-->>R: 404 generik
  end
```

### 8.6 Cuplikan kode kritis

Query berparameter dan pemeriksaan kepemilikan (anti-SQLi dan anti-IDOR):

```python
row = db.execute(
    text("SELECT id, s3_key, sha256 FROM files "
         "WHERE id = :fid AND owner_id = :uid AND deleted_at IS NULL"),
    {"fid": file_id, "uid": current_user.id},
).first()
if row is None:
    audit("ACCESS_DENIED", file_id=file_id, detail="not owner or not found")
    abort(404)  # 404, bukan 403, agar keberadaan berkas tidak bocor
```

Validasi unggahan:

```python
ALLOWED = {"application/pdf": "pdf", "image/png": "png",
           "image/jpeg": "jpg", "text/plain": "txt"}
MAX_BYTES = 10 * 1024 * 1024

data = request.files["file"].read(MAX_BYTES + 1)
if len(data) > MAX_BYTES:
    abort(413)
mime = magic.from_buffer(data[:4096], mime=True)
if mime not in ALLOWED:
    audit("UPLOAD_REJECTED", detail=mime)
    abort(400)
sha256 = hashlib.sha256(data).hexdigest()
key = f"users/{current_user.id}/{uuid.uuid4()}"
```

Token berbagi (hanya hash yang disimpan):

```python
token = secrets.token_urlsafe(32)
token_hash = hashlib.sha256(token.encode()).hexdigest()
```

Presigned URL berumur pendek:

```python
url = s3.generate_presigned_url(
    "get_object",
    Params={"Bucket": BUCKET, "Key": key,
            "ResponseContentDisposition": 'attachment; filename="download"'},
    ExpiresIn=60,
)
```

Pencatatan login gagal (dibaca CloudWatch metric filter):

```python
logger.warning("LOGIN_FAILED email=%s ip=%s", email_hash, client_ip)
```

Aturan log: jangan mencatat password, token, atau isi berkas. Email di-hash atau dipotong.

### 8.7 Pengaturan sesi dan password

| Item | Nilai |
|---|---|
| Hash password | `werkzeug.security` (scrypt) |
| Kebijakan password | Minimal 10 karakter |
| Penguncian | 5 kegagalan berturut-turut, kunci 15 menit |
| Cookie sesi | `Secure`, `HttpOnly`, `SameSite=Lax`, masa berlaku 30 menit tidak aktif |
| Pesan error login | Generik ("email atau password salah") |
| Secret key Flask | Dari Parameter Store, bukan di kode |

### 8.8 Konfigurasi (environment)

| Variabel | Sumber |
|---|---|
| `DB_HOST`, `DB_NAME`, `DB_USER`, `DB_PASSWORD` | SSM Parameter Store (`/securevault/db/*`) |
| `FLASK_SECRET_KEY` | SSM Parameter Store |
| `S3_BUCKET`, `AWS_REGION` | Parameter biasa |
| `MAX_UPLOAD_MB`, `SHARE_MAX_MINUTES` | Parameter biasa |

## 9. Observabilitas dan respons insiden

### 9.1 Log group

| Log group | Sumber | Retensi |
|---|---|---|
| `/securevault/app` | `/var/log/securevault/app.log` | 7 hari |
| `/securevault/nginx-access` | `/var/log/nginx/access.log` | 7 hari |
| `/securevault/nginx-error` | `/var/log/nginx/error.log` | 7 hari |
| `/securevault/vpc-flow` | VPC Flow Logs (filter ALL) | 7 hari |

Cadangan Flow Logs: kirim ke bucket S3 bila role untuk CloudWatch Logs tidak dapat dibuat **[CEK]**.

### 9.2 Metric filter dan alarm

| Alarm | Sumber | Kondisi | Aksi |
|---|---|---|---|
| `sv-login-failed` | Metric filter `LOGIN_FAILED` pada `/securevault/app` | Sum ≥ 5 dalam 5 menit | SNS |
| `sv-access-denied` | Metric filter `ACCESS_DENIED` | Sum ≥ 5 dalam 5 menit | SNS |
| `sv-nginx-5xx` | Metric filter `50[0-9]` pada `/securevault/nginx-error` | ≥ 10 dalam 5 menit | SNS |
| `sv-ec2-health` | `StatusCheckFailed` pada `EC2 Web` | ≥ 1 selama 2 periode | SNS |

SNS topic `securevault-alerts` dengan langganan email anggota tim (konfirmasi langganan wajib diklik).

### 9.3 Kueri Logs Insights untuk demo Flow Logs

```
fields @timestamp, srcAddr, dstAddr, dstPort, action
| filter action = "REJECT"
| stats count() as hits by srcAddr, dstPort
| sort hits desc
| limit 20
```

### 9.4 AWS CloudTrail (Audit API Akun)

| Parameter | Nilai |
|---|---|
| Nama trail | `brangkasdoksli-trail` (Single-region `us-east-1`) |
| Tujuan log | Bucket S3 `securevault-flowlogs-<id>` (atau bucket khusus `brangkasdoksli-cloudtrail-<id>`) |
| Event | Management events (Read/Write) |
| CloudWatch Logs | **Nonaktif** (sesuai batasan Learner Lab: CloudTrail tidak mendukung pengiriman ke CloudWatch) |
| Biaya | \$0 untuk trail pertama (hanya biaya storage S3 kecil) |

### 9.5 Runbook singkat

| Kejadian | Langkah |
|---|---|
| Email `sv-login-failed` | Cek `/securevault/app`, identifikasi IP dan akun; periksa audit log; buka kunci akun sah bila perlu |
| `sv-unhealthy-hosts` | Cek target group, log Nginx/Gunicorn, NACL/SG; ASG mengganti instance bila terus gagal |
| Kenaikan `REJECT` pada port 22/3306 | Tinjau Flow Logs; konfirmasi kontrol bekerja; tidak perlu tindakan bila hanya pemindaian |

## 10. IAM dan rahasia

| Item | Keputusan | Alasan |
|---|---|---|
| Role instance | `LabInstanceProfile` (`LabRole`) | Role kustom tidak dapat dibuat di Learner Lab |
| Pembatasan akses | Dilakukan di lapisan SG, NACL, bucket policy, akun DB hak minimum | Mengimbangi izin `LabRole` yang luas |
| Penyimpanan rahasia | SSM Parameter Store (SecureString) **[CEK]**; cadangan Secrets Manager | Tidak ada kredensial di kode atau repo |
| Kredensial sementara | Presigned URL ≤ 60 detik | Masa berlaku dibatasi umur kredensial sesi |

Risiko sisa: izin `LabRole` lebih luas daripada least privilege sejati. Dicatat di threat model laporan.

## 11. IaC dan Deployment

### 11.1 Tumpukan CloudFormation (Opsional / Reproducible)

| Stack | Isi | Biaya saat lab tutup? |
|---|---|---|
| `01-network` | VPC, 3 subnet, IGW, route table, S3 endpoint, NACL | \$0 |
| `02-security` | `SG-ProxyNAT`, `SG-Web`, `SG-DB` | \$0 |
| `03-data` | S3 bucket + `EC2 DB` (MySQL 8.4) + Lambda validator | **Auto-stop** (hanya EBS) |
| `04-compute` | `EC2 Proxy+NAT` + `EC2 Web` | **Auto-stop** (hanya EBS) |
| `05-monitoring` | Log group, metric filter, alarm, SNS, Flow Logs | \$0 saat idle |

### 11.2 Kebijakan Saat Sesi Lab Berakhir

Karena seluruh komputasi dan database berjalan di EC2 (tanpa RDS, ALB, NAT Gateway, atau Elastic IP), saat sesi lab 4 jam berakhir atau tombol **End Lab** diklik, seluruh instance otomatis `stopped` dan Public IPv4 otomatis dilepas. Tidak perlu menghapus stack tiap akhir sesi.

### 11.3 Strategi akun

| Akun | Peran |
|---|---|
| Utama (production/demo) | Bangun arsitektur final, uji, demo |
| Sandbox anggota | Uji komponen (jaringan, aplikasi, Lambda) sebelum digabung ke akun utama |

## 12. Anggaran

Tarif us-east-1 hasil pengecekan pada 4 Desember 2026:

| Resource | Tarif | Per jam (saat lab nyala) |
|---|---|---|
| `EC2 Proxy+NAT` (`t3.micro` + Auto Public IPv4) | \$0,0104/jam + \$0,005/jam | \$0,0154 |
| `EC2 Web` (`t3.micro`, tanpa IP publik) | \$0,0104/jam | \$0,0104 |
| `EC2 DB` (`t3.micro`, tanpa IP publik) | \$0,0104/jam | \$0,0104 |
| Lambda, S3, SSM, CloudWatch, SNS, S3 Endpoint | Free Tier / volume kecil | ≈ \$0,000 |
| **Total saat lab menyala** | | **≈ \$0,036/jam** |
| **Total saat lab tutup** | Hanya EBS `3 × 8 GB gp3` (\$0,08/GB-bln) | **≈ \$1,92/bulan (≈ \$0,064/hari)** |

| Fase | Jam aktif | Biaya |
|---|---|---|
| 1. Sandbox & integrasi penuh | 46 | ≈ \$1,66 |
| 2. Uji serangan, Lambda, dokumentasi, gladi, demo | 32 | ≈ \$1,15 |
| Storage EBS (1 bulan) + S3/CloudWatch | — | ≈ \$2,20 |
| **Total rencana** | **78 jam aktif** | **≈ \$5,01 dari \$50** |

Aturan hemat: gunakan **Auto-assign Public IPv4** (bukan Elastic IP), instance `t3.micro`, tanpa RDS/ALB/NAT Gateway.

## 13. Mode kegagalan dan mitigasi

| Kegagalan | Dampak | Mitigasi |
|---|---|---|
| Sesi lab 4 jam habis | Seluruh EC2 otomatis *stopped*; IP publik `EC2 Proxy+NAT` berubah saat dinyalakan lagi | Mulai ulang sesi sebelum demo; cek IP publik baru di console; layanan `nginx`/`gunicorn`/`mysqld` diset `systemctl enable` |
| Salah NACL (stateless, lupa ephemeral port) | Koneksi putus | Periksa ephemeral port `1024-65535`, Flow Logs, Reachability Analyzer |
| Sertifikat self-signed ditolak | Peringatan peramban | Catat sebagai keterbatasan; demo dengan menerima pengecualian |

## 14. Keputusan desain dan hal yang perlu dicek

| Keputusan | Alternatif | Alasan |
|---|---|---|
| EC2 Proxy+NAT | ALB + NAT Gateway | Otomatis berhenti saat lab tutup (\$0 compute/IP saat tutup vs ~\$2,16/hari jika lupa hapus) |
| MySQL di EC2 DB | Amazon RDS | Otomatis berhenti saat lab tutup, tetap pakai SQL, dan tidak butuh 2 subnet DB |
| S3 + Lambda validator | Validasi di EC2 saja | Menambah layanan serverless aktif (\$0 saat idle) untuk memenuhi target > 5 layanan |
| SSE-S3 baseline | SSE-KMS | Gratis (\$0), bebas biaya \$1/bulan per key kustom |
| Presigned URL lewat redirect | Streaming lewat aplikasi | Hemat bandwidth EC2; kontrol tetap di token aplikasi |
| Token di-hash di DB | Simpan token mentah | Kebocoran DB tidak membocorkan tautan aktif |
| Nginx rate limit | WAF | WAF tidak tersedia di lab |

**Daftar [CEK] minggu pertama:** ACM impor sertifikat, VPC Flow Logs ke CloudWatch (atau S3), SSM Parameter Store SecureString, EBS/RDS encryption, ketersediaan Reachability Analyzer, listing layanan di README lab.
