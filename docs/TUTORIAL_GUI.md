# Panduan Deploy GUI AWS Console — BrangkasDoksli

Panduan langkah demi langkah membangun arsitektur **BrangkasDoksli (3 EC2 Auto-Stop + S3 + Lambda + SSM + CloudWatch + SNS + CloudTrail)** di **AWS Academy Learner Lab** menggunakan **GUI AWS Management Console**.

> **Penting:** Pastikan region di pojok kanan atas AWS Console selalu **`us-east-1` (N. Virginia)**.

---

## TAHAP 1: Fondasi Jaringan (Menu: VPC)

1. **Buat VPC Kustom**
   * Buka **VPC → Your VPCs → Create VPC**
   * Pilih **VPC only**
   * **Name tag:** `vpc-brangkas` | **IPv4 CIDR:** `192.168.0.0/16` → **Create VPC**
   * Klik VPC yang baru dibuat → **Actions → Edit VPC settings** → centang **Enable DNS hostnames** → **Save**.

2. **Buat 3 Subnet (semua di AZ `us-east-1a`)**
   * Masuk **Subnets → Create subnet** → pilih `vpc-brangkas`, lalu buat 3 subnet berikut:
     1. `public-a` | AZ: `us-east-1a` | CIDR: `192.168.1.0/24`
     2. `private-app-a` | AZ: `us-east-1a` | CIDR: `192.168.11.0/24`
     3. `private-db-a` | AZ: `us-east-1a` | CIDR: `192.168.21.0/24`
   * Klik `public-a` → **Actions → Edit subnet settings** → centang **Enable auto-assign public IPv4 address** → **Save**.

3. **Buat Internet Gateway (IGW)**
   * Masuk **Internet gateways → Create internet gateway** → Name: `igw-brangkas` → **Create**.
   * Klik **Actions → Attach to VPC** → pilih `vpc-brangkas` → **Attach**.

4. **Buat S3 Gateway Endpoint (Gratis)**
   * Masuk **Endpoints → Create endpoint**
   * **Name:** `vpce-s3` | **Type:** AWS services
   * Cari & pilih **`com.amazonaws.us-east-1.s3`** (yang kolom Type-nya **Gateway**).
   * **VPC:** `vpc-brangkas` → **Create endpoint**.

5. **Buat 3 Route Table & Asosiasi Subnet**
   * Masuk **Route tables → Create route table** (VPC: `vpc-brangkas`):
     * **`rtb-public`:**
       * Tab **Routes → Edit routes → Add route**: `0.0.0.0/0` → Target: **Internet Gateway (`igw-brangkas`)**.
       * Tab **Subnet associations → Edit**: centang `public-a`.
     * **`rtb-private-app`:**
       * Tab **Subnet associations → Edit**: centang `private-app-a`.
       * Buka menu **Endpoints** → pilih `vpce-s3` → **Route tables → Manage route tables** → centang `rtb-private-app`.
     * **`rtb-private-db`:**
       * Tab **Subnet associations → Edit**: centang `private-db-a`. *(Biarkan hanya rute `192.168.0.0/16 -> local` dulu).*

---

## TAHAP 2: Security Groups (Menu: VPC → Security Groups)

Buat 3 Security Group pada VPC `vpc-brangkas`:

1. **`SG-ProxyNAT`**
   * **Inbound rules:**
     * `HTTP (80)` | Source: `0.0.0.0/0`
     * `HTTPS (443)` | Source: `0.0.0.0/0`
   * **Outbound rules:** Biarkan `All traffic` → `0.0.0.0/0`.

2. **`SG-Web`**
   * **Inbound rules:**
     * `HTTP (80)` | Source: pilih **`SG-ProxyNAT`**
   * **Outbound rules:** Biarkan `All traffic` → `0.0.0.0/0`.

3. **`SG-DB`**
   * **Inbound rules:**
     * `MYSQL/Aurora (3306)` | Source: pilih **`SG-Web`**
   * **Outbound rules:** Biarkan `All traffic` → `0.0.0.0/0` selama instalasi.

4. **Tambahkan Aturan NAT ke `SG-ProxyNAT`:**
   * Buka lagi **`SG-ProxyNAT` → Inbound rules → Edit** → tambahkan:
     * `HTTPS (443)` | Source: pilih **`SG-Web`**
     * `HTTPS (443)` | Source: pilih **`SG-DB`**

> *Tips: Buat dan pasangkan **Network ACL** setelah Tahap 4 berhasil agar lebih mudah saat troubleshooting koneksi awal.*

---

## TAHAP 3: Luncurkan 3 EC2 (Menu: EC2 → Instances → Launch instances)

Buat ketiga instance ini dengan spesifikasi dasar yang sama:
* **AMI:** Amazon Linux 2023
* **Instance type:** `t3.micro`
* **Key pair:** *Proceed without a key pair* (akses memakai SSM Session Manager)
* **Advanced details → IAM instance profile:** pilih **`LabInstanceProfile`** *(WAJIB agar Session Manager & S3 berjalan)*

Urutan peluncuran:

1. **`EC2-ProxyNAT`**
   * **Network:** `vpc-brangkas` | **Subnet:** `public-a` | **Auto-assign public IP:** Enable | **SG:** `SG-ProxyNAT`.
   * **WAJIB setelah status *Running*:** Centang `EC2-ProxyNAT` → **Actions → Networking → Change source/destination check** → centang **Stop** (Disable) → **Save**.
   * **Pasang Rute NAT:** Kembali ke **VPC → Route tables**:
     * Di `rtb-private-app` → **Edit routes → Add route**: `0.0.0.0/0` → Target: **Instance → `EC2-ProxyNAT`**.
     * Di `rtb-private-db` → lakukan hal yang sama sementara (untuk install MySQL; nanti setelah selesai boleh dihapus).

2. **`EC2-DB`**
   * **Subnet:** `private-db-a` | **Auto-assign public IP:** Disable | **SG:** `SG-DB`.
   * Catat **Private IPv4 address** miliknya (misal `192.168.21.x`).

3. **`EC2-Web`**
   * **Subnet:** `private-app-a` | **Auto-assign public IP:** Disable | **SG:** `SG-Web`.
   * Catat **Private IPv4 address** miliknya (misal `192.168.11.x`).

---

## TAHAP 4: Setup Aplikasi di 3 EC2 (Via Session Manager di Browser)

Untuk setiap instance, centang instance → klik **Connect** → pilih tab **Session Manager** → klik **Connect**.

### A. Di `EC2-ProxyNAT` (Jalankan PERTAMA kali agar NAT aktif)
```bash
sudo dnf install -y git
git clone https://github.com/IkanParii/BrangkasDoksli.git
cd BrangkasDoksli
sudo chmod +x scripts/03-setup-proxynat.sh
sudo ./scripts/03-setup-proxynat.sh <IP-PRIVAT-EC2-WEB>
```
*(Ganti `<IP-PRIVAT-EC2-WEB>` dengan IP privat `EC2-Web`, misal `192.168.11.15`).*

### B. Di `EC2-DB` (Tunggu ±1 menit setelah NAT aktif)
```bash
sudo dnf install -y git
git clone https://github.com/IkanParii/BrangkasDoksli.git
cd BrangkasDoksli
sudo chmod +x scripts/01-setup-db.sh
sudo ./scripts/01-setup-db.sh
```
*(Catat password untuk user `sv_app` yang diminta/dibuat saat menjalankan skrip).*

### C. Di `EC2-Web`
```bash
sudo dnf install -y git
git clone https://github.com/IkanParii/BrangkasDoksli.git
cd BrangkasDoksli
sudo chmod +x scripts/02-setup-web.sh
sudo ./scripts/02-setup-web.sh
```

Lalu isi konfigurasi `.env` di `/opt/securevault/.env`:
```bash
sudo nano /opt/securevault/.env
```
Isi variabel berikut:
* `FLASK_SECRET_KEY=<isi-string-acak-panjang>`
* `SESSION_COOKIE_SECURE=1`
* `DB_HOST=<IP-PRIVAT-EC2-DB>`
* `DB_PASSWORD=<password-sv_app-tadi>`
* `S3_BUCKET=<nama-bucket-s3-dari-Tahap-5>`

Simpan (`Ctrl+O`, `Enter`, `Ctrl+X`), lalu restart aplikasi:
```bash
sudo systemctl restart securevault
```

---

## TAHAP 5: S3, Lambda, CloudWatch, SNS & CloudTrail (100% GUI)

1. **Amazon S3 (Create bucket):**
   * Buat bucket data, misal `brangkasdoksli-data-<nim>` (**Block all public access:** ON, **Default encryption:** SSE-S3). *(Masukkan nama bucket ini ke `.env` di `EC2-Web`).*
   * Buat 1 bucket lagi untuk log, misal `brangkasdoksli-logs-<nim>`.

2. **AWS Lambda (Create function):**
   * **Name:** `brangkas-upload-validator` | **Runtime:** Python 3.11.
   * **Permissions → Change default execution role:** pilih **Use an existing role** → **`LabRole`**.
   * Copy-paste isi file `lambda/upload_validator.py` → klik **Deploy**.
   * Klik **+ Add trigger** → pilih **S3** → Bucket: `brangkasdoksli-data-<nim>` → Event types: `All object create events` → **Add**.

3. **Amazon SNS (Topics → Create topic):**
   * **Type:** Standard | **Name:** `brangkasdoksli-alerts`
   * **Create subscription** (Protocol: **Email**, Endpoint: email kamu) → **buka email & klik Confirm subscription**.

4. **Amazon CloudWatch (Alarms):**
   * Buka **Log groups** → `/securevault/app` → tab **Metric filters → Create metric filter**
   * **Filter pattern:** `LOGIN_FAILED`
   * Buat **Alarm** jika `Sum >= 5` dalam `5 minutes` → **Action:** kirim ke SNS `brangkasdoksli-alerts`.

5. **AWS CloudTrail (Trails → Create trail):**
   * **Name:** `brangkasdoksli-trail`
   * **Storage location:** pilih bucket `brangkasdoksli-logs-<nim>`
   * **CloudWatch Logs:** jangan dicentang → **Create trail**.

6. **VPC Flow Logs:**
   * Di **VPC → `vpc-brangkas` → Flow logs → Create flow log** → Filter: `All` → kirim ke CloudWatch Logs (`/securevault/vpc-flow`) atau S3 `brangkasdoksli-logs-<nim>`.

7. **Pasang 3 Network ACL Kustom (Menu: VPC → Network ACLs):**
   > *Catatan: Setiap NACL baru otomatis punya aturan `* (ALL Traffic -> DENY)` di paling bawah. Cukup tambahkan rule di bawah ini pada tab **Inbound rules** & **Outbound rules**, lalu kaitkan subnet-nya pada tab **Subnet associations → Edit subnet associations**.*

   **A. `NACL-Public`** → Asosiasikan ke subnet **`public-a`** (`192.168.1.0/24`)
   * **Inbound rules:**
     * Rule `50` | Custom TCP | Port `22` | Source `0.0.0.0/0` | **DENY** *(blokir SSH)*
     * Rule `60` | Custom TCP | Port `3389` | Source `0.0.0.0/0` | **DENY** *(blokir RDP)*
     * Rule `100` | HTTP (80) | Port `80` | Source `0.0.0.0/0` | **ALLOW**
     * Rule `110` | HTTPS (443) | Port `443` | Source `0.0.0.0/0` | **ALLOW**
     * Rule `120` | Custom TCP | Port `1024-65535` | Source `0.0.0.0/0` | **ALLOW** *(balasan)*
   * **Outbound rules:**
     * Rule `100` | HTTP (80) | Port `80` | Dest `192.168.11.0/24` | **ALLOW** *(Proxy → Web)*
     * Rule `110` | HTTPS (443) | Port `443` | Dest `0.0.0.0/0` | **ALLOW** *(NAT → Internet)*
     * Rule `120` | Custom TCP | Port `1024-65535` | Dest `0.0.0.0/0` | **ALLOW** *(balasan)*

   **B. `NACL-App`** → Asosiasikan ke subnet **`private-app-a`** (`192.168.11.0/24`)
   * **Inbound rules:**
     * Rule `50` | Custom TCP | Port `22` | Source `0.0.0.0/0` | **DENY**
     * Rule `100` | HTTP (80) | Port `80` | Source `192.168.1.0/24` | **ALLOW** *(dari Proxy)*
     * Rule `110` | Custom TCP | Port `1024-65535` | Source `0.0.0.0/0` | **ALLOW** *(balasan dari DB, S3, NAT, SSM)*
   * **Outbound rules:**
     * Rule `100` | MySQL/Aurora (3306) | Port `3306` | Dest `192.168.21.0/24` | **ALLOW** *(Web → DB)*
     * Rule `110` | HTTPS (443) | Port `443` | Dest `0.0.0.0/0` | **ALLOW** *(Web → S3, SSM, NAT)*
     * Rule `120` | Custom TCP | Port `1024-65535` | Dest `192.168.1.0/24` | **ALLOW** *(balasan ke Proxy)*

   **C. `NACL-DB`** → Asosiasikan ke subnet **`private-db-a`** (`192.168.21.0/24`)
   * **Inbound rules:**
     * Rule `100` | MySQL/Aurora (3306) | Port `3306` | Source `192.168.11.0/24` | **ALLOW** *(dari Web)*
     * Rule `110` | Custom TCP | Port `1024-65535` | Source `192.168.1.0/24` | **ALLOW** *(balasan via NAT saat instalasi/SSM)*
   * **Outbound rules:**
     * Rule `100` | Custom TCP | Port `1024-65535` | Dest `192.168.11.0/24` | **ALLOW** *(balasan ke Web)*
     * Rule `110` | HTTPS (443) | Port `443` | Dest `0.0.0.0/0` | **ALLOW** *(SSM / update paket via NAT)*

---

## TAHAP 6: Uji Coba di Browser

1. Ambil **Public IPv4 address** milik `EC2-ProxyNAT` di EC2 Console.
2. Buka `https://<PUBLIC-IP-PROXY>` di browser *(klik **Advanced → Proceed** karena sertifikat self-signed)*.
3. Halaman **BrangkasDoksli** akan tampil — lakukan uji **Daftar → Login → Unggah PDF → Buat Link Sementara → Verifikasi SHA-256**.
