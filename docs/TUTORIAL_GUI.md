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

## TAHAP 4: Setup Manual 3 EC2 Tanpa Skrip (Via Session Manager di Browser)

Untuk setiap instance, centang instance → klik **Connect** → pilih tab **Session Manager** → klik **Connect**.

### A. Di `EC2-ProxyNAT` (Jalankan PERTAMA kali agar NAT aktif)

1. **Aktifkan IP Forwarding, NAT (`iptables`), dan install Nginx:**
   ```bash
   echo "net.ipv4.ip_forward = 1" | sudo tee /etc/sysctl.d/99-nat.conf
   sudo sysctl -p /etc/sysctl.d/99-nat.conf

   sudo dnf install -y iptables-services nginx openssl
   IFACE=$(ip -o -4 route show to default | awk '{print $5}' | head -n1)
   sudo iptables -t nat -A POSTROUTING -s 192.168.0.0/16 -o "$IFACE" -j MASQUERADE
   sudo service iptables save
   sudo systemctl enable --now iptables
   ```

2. **Buat sertifikat HTTPS self-signed:**
   ```bash
   sudo mkdir -p /etc/nginx/ssl
   sudo openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
     -keyout /etc/nginx/ssl/selfsigned.key \
     -out /etc/nginx/ssl/selfsigned.crt \
     -subj "/CN=brangkasdoksli.local"
   sudo chmod 600 /etc/nginx/ssl/selfsigned.key
   ```

3. **Buat konfigurasi Nginx** (ganti `<IP-EC2-WEB>` dengan IP privat `EC2-Web`, misal `192.168.11.15`):
   ```bash
   sudo nano /etc/nginx/conf.d/brangkasdoksli.conf
   ```
   Isi dengan:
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

     location = /login {
       limit_req zone=login burst=5 nodelay;
       proxy_pass http://<IP-EC2-WEB>:80;
       proxy_set_header Host $host;
       proxy_set_header X-Real-IP $remote_addr;
       proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
       proxy_set_header X-Forwarded-Proto $scheme;
     }

     location / {
       proxy_pass http://<IP-EC2-WEB>:80;
       proxy_set_header Host $host;
       proxy_set_header X-Real-IP $remote_addr;
       proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
       proxy_set_header X-Forwarded-Proto $scheme;
     }
   }
   ```

4. **Uji dan jalankan Nginx:**
   ```bash
   sudo nginx -t
   sudo systemctl enable --now nginx
   ```

---

### B. Di `EC2-DB` (Tunggu ±1 menit setelah NAT aktif)

1. **Install MySQL 8.4 & jalankan:**
   ```bash
   sudo dnf update -y
   sudo dnf install -y https://dev.mysql.com/get/mysql84-community-release-el9-1.noarch.rpm
   sudo dnf install -y mysql-community-server git

   echo -e "[mysqld]\nbind-address = 0.0.0.0" | sudo tee /etc/my.cnf.d/brangkas.cnf
   sudo systemctl enable --now mysqld
   ```

2. **Lihat password root sementara, clone repo, lalu masuk ke MySQL:**
   ```bash
   sudo grep 'temporary password' /var/log/mysqld.log
   cd ~
   git clone https://github.com/IkanParii/BrangkasDoksli.git
   mysql -u root -p
   ```

3. **Di dalam prompt `mysql>`** (ganti `<PASSWORD_BARU>` & `<PASSWORD_SV_APP>` dengan password yang mengandung **huruf besar, kecil, angka, dan simbol**):
   ```sql
   ALTER USER 'root'@'localhost' IDENTIFIED BY '<PASSWORD_BARU>';
   SOURCE /home/ssm-user/BrangkasDoksli/sql/schema.sql;
   ALTER USER 'sv_app'@'192.168.%' IDENTIFIED BY '<PASSWORD_SV_APP>';
   FLUSH PRIVILEGES;
   EXIT;
   ```

---

### C. Di `EC2-Web`

1. **Install Python 3.11, clone repo, dan buat virtualenv:**
   ```bash
   sudo dnf update -y
   sudo dnf install -y python3.11 python3.11-pip git
   cd ~
   git clone https://github.com/IkanParii/BrangkasDoksli.git

   sudo mkdir -p /opt/securevault /var/log/securevault
   sudo cp -r ~/BrangkasDoksli/app ~/BrangkasDoksli/run.py ~/BrangkasDoksli/requirements.txt /opt/securevault/
   sudo python3.11 -m venv /opt/securevault/venv
   sudo /opt/securevault/venv/bin/pip install -r /opt/securevault/requirements.txt
   ```

2. **Isi file `.env`:**
   ```bash
   sudo nano /opt/securevault/.env
   ```
   Isi dengan:
   ```env
   FLASK_SECRET_KEY=ganti-dengan-string-acak-minimal-32-karakter
   SESSION_COOKIE_SECURE=1
   DB_HOST=<IP-PRIVAT-EC2-DB>
   DB_PORT=3306
   DB_NAME=securevault
   DB_USER=sv_app
   DB_PASSWORD=<PASSWORD_SV_APP>
   DB_SSL_REQUIRED=0
   S3_BUCKET=<NAMA-BUCKET-S3-DATA>
   AWS_REGION=us-east-1
   LOG_FILE=/var/log/securevault/app.log
   ```

3. **Buat service systemd agar Gunicorn berjalan otomatis di port 80:**
   ```bash
   sudo nano /etc/systemd/system/securevault.service
   ```
   Isi dengan:
   ```ini
   [Unit]
   Description=BrangkasDoksli Gunicorn
   After=network.target

   [Service]
   WorkingDirectory=/opt/securevault
   EnvironmentFile=/opt/securevault/.env
   ExecStart=/opt/securevault/venv/bin/gunicorn --workers 3 --bind 0.0.0.0:80 run:app
   Restart=always

   [Install]
   WantedBy=multi-user.target
   ```

4. **Aktifkan service & cek status:**
   ```bash
   sudo systemctl daemon-reload
   sudo systemctl enable --now securevault
   sudo systemctl status securevault
   curl http://127.0.0.1/health
   ```

---

## TAHAP 5: S3, Lambda, CloudWatch, SNS & CloudTrail (100% GUI)

1. **Amazon S3 (Create bucket):**
   * Buat bucket data, misal `brangkasdoksli-data-<nim>` (**Block all public access:** ON, **Default encryption:** SSE-S3). *(Masukkan nama bucket ini ke `.env` di `EC2-Web`).*
   * Buat 1 bucket lagi untuk log, misal `brangkasdoksli-logs-<nim>`.

2. **AWS Lambda (Create function):**
   * **Name:** `brangkas-upload-validator` | **Runtime:** Python 3.11.
   * Klik **Additional settings** → aktifkan **Custom execution role** → pilih **`LabRole`** → **Save** → **Create function**.
   * Setelah fungsi jadi, buka tab **Code** (`lambda_function.py`), *paste* isi file `lambda/upload_validator.py` → klik **Deploy**.
   * Scroll ke atas di bagian **Function overview** → klik **+ Add trigger** → pilih **S3** → Bucket: `brangkasdoksli-data-<nim>` → Event types: `All object create events` → centang pernyataan konfirmasi → **Add**.

3. **Amazon SNS (Topics → Create topic):**
   * **Type:** Standard | **Name:** `brangkasdoksli-alerts` → **Create topic**.
   * Klik **Create subscription** → Protocol: **Email**, Endpoint: email kamu → **Create subscription** → **buka inbox email & klik Confirm subscription**.

4. **Amazon CloudWatch (Agent, Log Group, Metric Filter & Alarms):**
   * Pasang & jalankan CloudWatch Agent di `EC2-Web` (via Session Manager) agar `/var/log/securevault/app.log` dikirim ke CloudWatch:
     ```bash
     sudo dnf install -y amazon-cloudwatch-agent
     sudo cp ~/BrangkasDoksli/scripts/cloudwatch-agent.json /opt/aws/amazon-cloudwatch-agent/etc/amazon-cloudwatch-agent.json
     sudo /opt/aws/amazon-cloudwatch-agent/bin/amazon-cloudwatch-agent-ctl -a fetch-config -m ec2 -s -c file:/opt/aws/amazon-cloudwatch-agent/etc/amazon-cloudwatch-agent.json
     ```
   * *(Jika `/securevault/app` belum muncul karena `app.log` masih 0 byte, pancing 1 baris tes di `EC2-Web`:)*
     ```bash
     echo "2026-12-05T08:05:00Z INFO [test] CloudWatch test" | sudo tee -a /var/log/securevault/app.log
     ```
   * Buka **CloudWatch → Logs → Log management (Log groups)** → klik tulisan **`/securevault/app`** → buka tab **Metric filters** → **Create metric filter**:
     * **Step 1 (Define pattern):** Filter pattern: `LOGIN_FAILED` → **Next**.
     * **Step 2 (Assign metric):**
       * Filter name: `login-failed-filter`
       * Metric namespace: `BrangkasDoksli`
       * Metric name: `LoginFailedCount`
       * Metric value: `1`
       * Default value: `0`
       * Klik **Next** → **Create metric filter**.
   * Centang metric filter `login-failed-filter` → klik **Create alarm**:
     * **Metric:** Statistic `Sum` | Period `5 minutes`
     * **Conditions:** Threshold type `Static` | Whenever `LoginFailedCount` is `Greater/Equal (>=)` `5` → **Next**.
     * **Notification:** pilih **In alarm** → **Select an existing SNS topic** → **`brangkasdoksli-alerts`** → **Next**.
     * **Name:** Alarm name `sv-login-failed` → **Next** → **Create alarm**.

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
