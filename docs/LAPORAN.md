# LAPORAN AKHIR UAS — KEAMANAN WEB DAN CLOUD

## SecureVault: Layanan Berbagi Dokumen Aman pada Arsitektur AWS Berlapis

> **Cara memakai dokumen ini:** semua teks bertanda `[isi]`, `[Gambar n]`, dan `[Tanggal]` diganti dengan data dan screenshot hasil implementasi kelompok. Kolom "Hasil aktual" sengaja dikosongkan; isi hanya dengan hasil pengujian yang benar-benar dijalankan. Konversi ke PDF sebelum dikumpulkan di edlink (batas 4 Januari 2027). Sistematika mengikuti Bagian 5 dokumen soal.

---

## BAB 1. Halaman Judul dan Pembagian Tugas

| | |
|---|---|
| **Mata kuliah** | Keamanan Web dan Cloud |
| **Jenis** | Ujian Akhir Semester (proyek) |
| **Kelas** | 3B |
| **Judul proyek** | SecureVault: Layanan Berbagi Dokumen Aman pada Arsitektur AWS Berlapis |
| **Kelompok** | [isi nama/nomor kelompok] |
| **Platform** | AWS Academy Learner Lab (`us-east-1`) |
| **Akun utama (production/demo)** | Milik [isi nama anggota]; ID akun [sembunyikan sebagian, mis. 1234-xxxx-xxxx] |
| **Akun sandbox** | [isi anggota dan fungsi] |
| **Tanggal** | [Tanggal] |

### 1.1 Anggota dan peran

| No | Nama | NIM | Peran utama | Tanggung jawab | Penguasaan seluruh arsitektur |
|---|---|---|---|---|---|
| 1 | [isi] | [isi] | Network Engineer | VPC, subnet, route table, IGW, NAT, endpoint | Ya |
| 2 | [isi] | [isi] | Security Engineer | SG, NACL, bucket policy, hardening, uji serangan | Ya |
| 3 | [isi] | [isi] | Application Developer | Aplikasi Flask, skema DB, integrasi S3 | Ya |
| 4 | [isi] | [isi] | Cloud/DevOps | EC2 DB (MySQL), Proxy+NAT, Lambda, biaya | Ya |
| 5 | [isi] | [isi] | Monitoring dan Dokumentasi | CloudWatch, SNS, Flow Logs, laporan | Ya |

> Setiap anggota wajib menguasai keseluruhan arsitektur, bukan hanya bagian yang dikerjakannya (penilaian lisan individu 30%). Sesuaikan jumlah baris dengan anggota kelompok.

### 1.2 Ringkasan eksekutif

SecureVault adalah aplikasi web berbagi dokumen dengan tautan sementara, verifikasi integritas, dan audit log. Aplikasi berjalan pada VPC kustom dengan tier publik (`EC2 Proxy+NAT`), tier aplikasi privat (`EC2 Web`), dan tier data privat (`EC2 DB` MySQL 8.4). Seluruh komputasi dan database berjalan di EC2 (tanpa RDS, ALB, NAT Gateway, atau Elastic IP) agar otomatis berhenti saat sesi lab berakhir. Berkas disimpan di S3 privat dan divalidasi oleh AWS Lambda, akses admin memakai SSM Session Manager tanpa SSH, dan serangan login memicu alarm CloudWatch yang dikirim lewat SNS. Total layanan fungsional yang terintegrasi: **7 jenis** (EC2, S3, Lambda, CloudWatch, SNS, Systems Manager, CloudTrail), memenuhi target nilai 100 (> 4 layanan di Bagian 3B dan > 5 layanan di Bagian 6). Total biaya yang terpakai: **[isi] dari $50** (lihat Bab 4).

### 1.3 Latar belakang dan studi kasus

Dokumen sensitif di lingkungan kampus (berkas penelitian, data mahasiswa, laporan kerentanan) sering dibagikan lewat tautan tanpa masa berlaku dan tanpa jejak akses. Studi kasus SecureVault memperlihatkan cara membangun layanan penyimpanan dan berbagi dokumen dengan kontrol berlapis: segmentasi jaringan, firewall stateful dan stateless, enkripsi, kontrol akses aplikasi, serta deteksi dan peringatan insiden.

**Tujuan:**

1. Membangun jaringan kustom yang terisolasi dan terstruktur.
2. Mengintegrasikan layanan komputasi, basis data, penyimpanan, dan monitoring.
3. Menjelaskan dan membuktikan alur trafik, pembatasan akses, dan mekanisme komunikasi antar-subnet.

**Batasan:** Learner Lab (kredit $50, sesi 4 jam, IAM terbatas pada `LabRole`, WAF/GuardDuty/Route 53 registrasi domain tidak digunakan).

---

## BAB 2. Diagram Arsitektur dan Penjelasan Alur Kerja

### 2.1 Diagram arsitektur

[Gambar 1: diagram arsitektur dari draw.io dengan ikon AWS: VPC, 3 subnet (public-a, private-app-a, private-db-a), IGW, EC2 Proxy+NAT, EC2 Web, EC2 DB (MySQL 8.4), S3 Gateway Endpoint, Lambda, CloudWatch, SNS, SSM. Sertakan panah trafik masuk (IGW), trafik keluar (NAT Instance), dan jalur S3.]

Versi teks (Mermaid):

```mermaid
flowchart LR
  U["Pengguna"] -->|HTTPS 443| IGW["Internet Gateway"]

  subgraph VPC["VPC 192.168.0.0/16"]
    subgraph PUB["Public Subnet 192.168.1.0/24"]
      PROXY["EC2 Proxy+NAT (t3.micro)<br/>Nginx HTTPS + iptables NAT"]
    end
    subgraph APP["Private-App 192.168.11.0/24"]
      WEB["EC2 Web (t3.micro)<br/>Gunicorn + Flask"]
    end
    subgraph DB["Private-DB 192.168.21.0/24"]
      MYSQL[("EC2 DB (t3.micro)<br/>MySQL 8.4")]
    end
  end

  subgraph AWS["Layanan Serverless & Monitoring"]
    direction TB
    S3[("S3 Privat<br/>(Gateway Endpoint)")]
    LMB["AWS Lambda<br/>(Validasi Upload)"]
    CW["CloudWatch Logs & Alarms"]
    SNS["SNS Email"]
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
  WEB --> CW
  CW --> SNS
```

### 2.2 Fungsi setiap komponen

| Komponen | Fungsi | Kontrol keamanan terkait |
|---|---|---|
| VPC `192.168.0.0/16` | Jaringan privat terisolasi milik kelompok (bukan Default VPC) | Segmentasi dasar |
| Public subnet (`192.168.1.0/24`) | Menampung `EC2 Proxy+NAT` | `NACL-Public`, rute ke IGW |
| Private-App subnet (`192.168.11.0/24`) | Menampung server aplikasi tanpa IP publik | `NACL-App`, `SG-Web`, rute ke NAT Instance |
| Private-DB subnet (`192.168.21.0/24`) | Menampung `EC2 DB` MySQL 8.4 tanpa IP publik | `NACL-DB`, `SG-DB` |
| Internet Gateway | Pintu dua arah antara VPC dan internet | Hanya ditunjuk oleh `rtb-public` |
| EC2 Proxy+NAT | Berfungsi ganda sebagai Reverse Proxy HTTPS (Nginx) dan NAT Instance (`iptables`) untuk akses keluar subnet privat; otomatis berhenti saat lab tutup | `SG-ProxyNAT`, tanpa Elastic IP (Auto Public IPv4) |
| S3 Gateway Endpoint | Jalur privat ke S3, tanpa lewat NAT dan tanpa biaya | Ditunjuk oleh `rtb-private-app` |
| EC2 Web | Menjalankan Gunicorn & Flask di subnet privat | `SG-Web`, IMDSv2, tanpa SSH, tanpa IP publik |
| EC2 DB (MySQL 8.4) | Menyimpan pengguna, metadata berkas, tautan, audit log; otomatis berhenti saat lab tutup | `SG-DB`, akun DB hak minimum, TLS wajib |
| S3 | Menyimpan berkas dengan enkripsi dan Block Public Access | Bucket policy wajib TLS, presigned URL 60 detik |
| AWS Lambda | Memvalidasi objek baru yang diunggah ke S3 (`ObjectCreated`) dan mencatat ke CloudWatch | `LabRole`, serverless (\$0 saat idle) |
| AWS CloudTrail | Mencatat aktivitas API kontrol plane AWS (create/modify/delete resource) ke bucket S3 | Audit level akun AWS (tanpa CloudWatch sesuai batasan lab) |
| CloudWatch | Mengumpulkan log, metric filter, dan alarm | Deteksi brute force dan anomali |
| SNS | Mengirim email peringatan | Langganan email tim |
| SSM Session Manager | Akses admin ke server tanpa port 22 | Tanpa kunci SSH, tanpa bastion SSH |
| VPC Flow Logs | Merekam trafik jaringan | Bukti SG/NACL bekerja (REJECT) |

### 2.3 Alur kerja

**Trafik masuk:** pengguna → IGW → `EC2 Proxy+NAT` (public-a, HTTPS 443) → `EC2 Web` di private-app-a (HTTP 80) → `EC2 DB` (3306) dan S3 (via endpoint).
**Trafik keluar:** `EC2 Web` (private-app-a) → `EC2 Proxy+NAT` (public-a) → IGW → internet (hanya 443).
**Alur aplikasi:** unggah (validasi → hash SHA-256 → S3 → trigger Lambda → metadata ke DB → audit) → buat tautan (token acak, kedaluwarsa, kuota) → penerima membuka `/s/<token>` → validasi → redirect ke presigned URL 60 detik → audit.

### 2.4 Skema IP/CIDR

| Resource | CIDR | AZ | Fungsi |
|---|---|---|---|
| VPC | `192.168.0.0/16` | — | Jaringan kustom |
| `public-a` | `192.168.1.0/24` | us-east-1a | `EC2 Proxy+NAT` |
| `private-app-a` | `192.168.11.0/24` | us-east-1a | `EC2 Web` |
| `private-db-a` | `192.168.21.0/24` | us-east-1a | `EC2 DB` (MySQL 8.4) |

**Alasan pemilihan rentang IP dan ukuran CIDR:**

1. **Mengapa `192.168.0.0/16` (RFC 1918):** Merupakan blok alamat privat standar RFC 1918 yang tidak dapat dirutekan di internet publik, dan sengaja dipilih berbeda dari blok Default VPC AWS (`172.31.0.0/16`) maupun blok umum `10.0.0.0/8` yang sering dipakai jaringan internal/VPN korporat, sehingga mencegah konflik alamat (*IP overlap*) bila kelak dihubungkan dengan VPC lain.
2. **Mengapa ukuran VPC `/16` dan tiap subnet `/24`:** Prefix `/16` memberi ruang hingga 65.536 alamat IP sehingga cukup untuk pertumbuhan jangka panjang. Sementara ukuran `/24` pada tiap subnet menyediakan 256 alamat IP (**251 alamat usable** karena AWS menyisihkan 5 alamat per subnet: `.0` network, `.1` VPC router, `.2` DNS, `.3` cadangan masa depan, dan `.255` broadcast)—ukuran ini jauh lebih rapi dan cukup untuk ratusan server per tier tanpa pemborosan.
3. **Mengapa penomoran oktet ketiga `.1`, `.11`, dan `.21`:** Penomoran dikelompokkan berdasarkan **tier keamanan** (`1–9` untuk *Public Tier*, `10–19` untuk *Private-App Tier*, dan `20–29` untuk *Private-DB Tier*). Pola ini memudahkan pembacaan *VPC Flow Logs*, penulisan aturan NACL, dan audit insiden (cukup melihat oktet ketiga untuk tahu tier sumber/tujuan), sekaligus menyisakan blok `.2`, `.12`, `.22` bila arsitektur diperluas ke Multi-AZ (`us-east-1b`).

### 2.5 Tabel routing

| Route table | Subnet | Destination | Target |
|---|---|---|---|
| `rtb-public` | `public-a` | `192.168.0.0/16` | local |
| | | `0.0.0.0/0` | IGW |
| `rtb-private-app` | `private-app-a` | `192.168.0.0/16` | local |
| | | `0.0.0.0/0` | ENI `EC2 Proxy+NAT` |
| | | prefix list S3 | S3 Gateway Endpoint |
| `rtb-private-db` | `private-db-a` | `192.168.0.0/16` | local (tanpa rute internet) |

### 2.6 Aturan Security Group

| SG | Arah | Protokol/Port | Sumber/Tujuan | Alasan (least privilege) |
|---|---|---|---|---|
| SG-ProxyNAT | Inbound | TCP 80, 443 | `0.0.0.0/0` | Pintu publik; 80 hanya untuk redirect ke HTTPS |
| | Inbound | TCP 443 | SG-Web, SG-DB | Trafik keluar dari subnet privat lewat NAT Instance |
| | Outbound | TCP 80 | SG-Web | Meneruskan ke server aplikasi |
| | Outbound | TCP 443 | `0.0.0.0/0` | Trafik NAT keluar ke internet & SSM |
| SG-Web | Inbound | TCP 80 | SG-ProxyNAT | Hanya Proxy yang boleh ke aplikasi |
| | Outbound | TCP 3306 | SG-DB | Ke database |
| | Outbound | TCP 443 | `0.0.0.0/0` | Update, SSM, S3 |
| SG-DB | Inbound | TCP 3306 | SG-Web | Hanya server web ke database |
| | Outbound | TCP 443 | `0.0.0.0/0` | Hanya saat instalasi/SSM (dapat dihapus setelah selesai) |

### 2.7 Aturan Network ACL

Ephemeral port **1024-65535** diizinkan untuk lalu lintas balasan karena NACL bersifat stateless.

**NACL-Public** (`public-a`)

| Arah | Rule | Proto | Port | Sumber/Tujuan | Aksi |
|---|---|---|---|---|---|
| In | 50 | TCP | 22 | `0.0.0.0/0` | DENY |
| In | 60 | TCP | 3389 | `0.0.0.0/0` | DENY |
| In | 100 | TCP | 80 | `0.0.0.0/0` | ALLOW |
| In | 110 | TCP | 443 | `0.0.0.0/0` | ALLOW |
| In | 120 | TCP | 1024-65535 | `0.0.0.0/0` | ALLOW |
| Out | 100 | TCP | 80 | `192.168.11.0/24` | ALLOW |
| Out | 110 | TCP | 443 | `0.0.0.0/0` | ALLOW |
| Out | 120 | TCP | 1024-65535 | `0.0.0.0/0` | ALLOW |
| In/Out | * | ALL | ALL | `0.0.0.0/0` | DENY |

**NACL-App** (`private-app-a`)

| Arah | Rule | Proto | Port | Sumber/Tujuan | Aksi |
|---|---|---|---|---|---|
| In | 50 | TCP | 22 | `0.0.0.0/0` | DENY |
| In | 100 | TCP | 80 | `192.168.1.0/24` | ALLOW |
| In | 110 | TCP | 1024-65535 | `0.0.0.0/0` | ALLOW |
| Out | 100 | TCP | 3306 | `192.168.21.0/24` | ALLOW |
| Out | 110 | TCP | 443 | `0.0.0.0/0` | ALLOW |
| Out | 120 | TCP | 1024-65535 | `192.168.1.0/24` | ALLOW |
| In/Out | * | ALL | ALL | `0.0.0.0/0` | DENY |

**NACL-DB** (`private-db-a`)

| Arah | Rule | Proto | Port | Sumber/Tujuan | Aksi |
|---|---|---|---|---|---|
| In | 100 | TCP | 3306 | `192.168.11.0/24` | ALLOW |
| In | 110 | TCP | 1024-65535 | `192.168.1.0/24` | ALLOW |
| Out | 100 | TCP | 1024-65535 | `192.168.11.0/24` | ALLOW |
| Out | 110 | TCP | 443 | `0.0.0.0/0` | ALLOW |
| In/Out | * | ALL | ALL | `0.0.0.0/0` | DENY |

### 2.8 Ringkasan konsep (dalam bahasa sendiri)

**Security Group vs NACL.** SG adalah firewall stateful di tingkat instance: bila permintaan masuk diizinkan, balasannya otomatis lolos, dan hanya mengenal aturan allow. NACL adalah firewall stateless di tingkat subnet: permintaan dan balasan dinilai terpisah sehingga ephemeral port 1024-65535 harus dibuka untuk balasan; mendukung allow dan deny berurutan. Di proyek ini SG menjadi kontrol utama antar-tier (merujuk SG lain), sedangkan NACL menjadi lapisan kedua dan pemblokiran eksplisit (SSH, RDP).

**IGW vs NAT.** IGW membuka jalur dua arah antara public subnet dan internet. NAT Gateway hanya memungkinkan koneksi yang dimulai dari dalam (private subnet) ke internet; internet tidak dapat memulai koneksi ke server privat. Pembeda di route table: public subnet menunjuk `0.0.0.0/0` ke IGW, private-app menunjuk ke NAT, private-db tidak punya rute internet.

[Tambahkan penjelasan kelompok dengan kalimat sendiri.]

### 2.9 Threat model ringkas

| Aset | Ancaman | Kontrol | Risiko sisa |
|---|---|---|---|
| Server aplikasi | Akses langsung/pemindaian dari internet | Private subnet tanpa IP publik, SG-Web hanya dari SG-ProxyNAT, NACL | Rendah |
| Akses admin | SSH brute force | Tanpa SSH, SSM, NACL deny 22 | Rendah |
| Database | Akses dari luar, SQLi | Private-DB, SG-DB, NACL-DB, query berparameter, akun hak minimum | Rendah |
| Berkas | Akses publik, penyadapan | Block Public Access, TLS wajib, SSE-S3 | Enkripsi tanpa kontrol kunci terpisah (SSE-S3) |
| Akun pengguna | Brute force, pencurian sesi | Rate limit, kunci akun, alarm, cookie aman | Self-signed TLS memunculkan peringatan peramban |
| Tautan berbagi | Kebocoran tautan | Token 256-bit di-hash, kedaluwarsa, kuota, presigned 60 detik | Tautan dapat diteruskan selama masih berlaku |
| Data antar-pengguna | IDOR | Filter `owner_id` pada setiap query | Rendah |
| Jejak aksi | Penyangkalan | Audit log append-only | Admin DB tetap dapat mengubah |
| Ketersediaan | Sesi lab 4 jam berakhir | `systemctl enable` pada seluruh layanan; mulai ulang sesi sebelum demo | Single-AZ (batasan hemat biaya lab) |
| Izin cloud | Izin `LabRole` luas | SG, NACL, bucket policy, akun DB hak minimum | Tidak dapat dibuat role least privilege di lab |

---

## BAB 3. Dokumentasi Langkah Konfigurasi dan Bukti Implementasi

> Setiap langkah diikuti screenshot dari AWS Management Console dengan caption "apa" dan "mengapa". Nama dan ID resource tampak jelas. Samarkan Account ID dan kredensial.

### Tahap 1. Perancangan topologi

| Langkah | Bukti |
|---|---|
| 1.1 Merancang diagram di draw.io/Lucidchart | [Gambar 1] |
| 1.2 Menyusun skema CIDR dan tabel NACL/SG | Bab 2 |
| 1.3 Mengecek layanan Learner Lab yang tersedia (ACM, Flow Logs, Parameter Store) | [Gambar 2] |

### Tahap 2. Fondasi jaringan

| Langkah | Ringkasan konfigurasi | Bukti |
|---|---|---|
| 2.1 Buat VPC | Nama `vpc-securevault`, IPv4 `192.168.0.0/16`, DNS hostnames aktif | [Gambar 3] |
| 2.2 Buat 3 subnet | `public-a`, `private-app-a`, `private-db-a` sesuai tabel 2.4 | [Gambar 4] |
| 2.3 Buat dan pasang IGW | Attach ke VPC | [Gambar 5] |
| 2.4 Buat EC2 Proxy+NAT | Di `public-a`, Auto-assign Public IPv4, Source/Dest Check Disabled, `iptables` NAT | [Gambar 6] |
| 2.5 Buat route table | `rtb-public`, `rtb-private-app`, `rtb-private-db` sesuai 2.5 dan asosiasi subnet | [Gambar 7, 8] |
| 2.6 Buat S3 Gateway Endpoint | Asosiasikan ke `rtb-private-app` | [Gambar 9] |

### Tahap 3. Keamanan berlapis

| Langkah | Ringkasan konfigurasi | Bukti |
|---|---|---|
| 3.1 Buat NACL-Public, NACL-App, NACL-DB | Aturan sesuai 2.7; asosiasikan ke subnet | [Gambar 10-12] |
| 3.2 Buat SG-ALB, SG-Web, SG-DB | Aturan sesuai 2.6 (sumber memakai ID SG) | [Gambar 13-15] |
| 3.3 Aktifkan VPC Flow Logs | Filter ALL; tujuan CloudWatch Logs (cadangan: S3) | [Gambar 16] |

### Tahap 4. Deploy dan integrasi layanan

| Langkah | Ringkasan konfigurasi | Bukti |
|---|---|---|
| 4.1 Buat bucket S3 | Block Public Access, SSE-S3, versioning, bucket policy wajib TLS | [Gambar 17, 18] |
| 4.2 Buat AWS Lambda validator | Python 3.11 (`LabRole`), trigger `s3:ObjectCreated:*`, log ke CloudWatch | [Gambar 19, 20] |
| 4.3 Simpan kredensial | SSM Parameter Store (SecureString) | [Gambar 21] |
| 4.4 Luncurkan `EC2 DB` | AL2023 `t3.micro` di `private-db-a`, tanpa IP publik, pasang MySQL 8.4 + TLS + DDL skema | [Gambar 22, 23] |
| 4.5 Luncurkan `EC2 Web` | AL2023 `t3.micro` di `private-app-a`, tanpa IP publik, `LabInstanceProfile`, IMDSv2 wajib, Gunicorn+Flask | [Gambar 24, 25] |
| 4.6 Konfigurasi `EC2 Proxy+NAT` | Nginx HTTPS self-signed + redirect 80→443 + `iptables` masquerade | [Gambar 26] |
| 4.7 Pasang CloudWatch Agent dan log group | `/securevault/app`, `nginx-access`, `nginx-error` | [Gambar 27] |
| 4.8 Buat metric filter, alarm, SNS | Sesuai DESIGN bagian 9.2; konfirmasi email | [Gambar 28-30] |
| 4.9 Aktifkan AWS CloudTrail | Trail `brangkasdoksli-trail` ke bucket S3 (tanpa CloudWatch Logs) | [Gambar 31] |

### Tahap 5. Pengujian end-to-end dan konektivitas

Isi kolom hasil aktual setelah menjalankan pengujian. Sertakan screenshot atau potongan keluaran perintah pada kolom bukti.

| ID | Pengujian | Prosedur | Hasil diharapkan | Hasil aktual | Bukti |
|---|---|---|---|---|---|
| T-01 | Aplikasi dapat diakses | Buka `https://<IP-Proxy>` di browser; cek `GET /health` | Halaman tampil; `/health` mengembalikan `200 OK` | [isi] | [Gambar] |
| T-02 | HTTP ke HTTPS | `curl -I http://<IP-Proxy>`; periksa cookie sesi | 301 ke HTTPS; cookie `Secure`, `HttpOnly`, `SameSite` | [isi] | [Gambar] |
| T-03 | Port 22 tertutup | `nc -vz -w5 <IP-Proxy> 22` dari internet | Timeout (NACL deny port 22, tidak ada SSH di SG) | [isi] | [Gambar] |
| T-04 | Server tidak dapat dijangkau langsung | Cek instance Web & DB: tidak ada IP publik; coba akses IP privat dari internet | Tidak ada rute/timeout | [isi] | [Gambar] |
| T-05 | Database tidak dapat dijangkau dari luar | Koneksi `mysql -h <IP-EC2-DB>` dari komputer lokal | Timeout (private subnet, tanpa IP publik) | [isi] | [Gambar] |
| T-06 | Pembatasan antar-tier ke DB | (a) Dari `EC2 Web` via SSM: `mysql` ke `EC2 DB`. (b) Dari `EC2 Proxy+NAT` (tanpa SG-Web): `mysql` ke `EC2 DB` | (a) Berhasil. (b) Timeout (ditolak SG-DB/NACL-DB) | [isi] | [Gambar] |
| T-07 | Akses keluar lewat NAT Instance | Sesi SSM ke `EC2 Web`: `curl https://checkip.amazonaws.com` | Mengembalikan IP publik `EC2 Proxy+NAT` | [isi] | [Gambar] |
| T-08 | CRUD ke MySQL | Registrasi, login, buat/hapus berkas, cek tabel `files` | Data tersimpan dan terbaca | [isi] | [Gambar] |
| T-09 | Unggah/unduh S3 & Lambda | Unggah berkas, cek log Lambda di CloudWatch, unduh lewat tautan | Objek ada di `users/<id>/<uuid>`; Lambda mencatat validasi; unduhan sukses | [isi] | [Gambar] |
| T-10 | S3 tidak publik | Buka URL objek langsung tanpa tanda tangan | 403 AccessDenied | [isi] | [Gambar] |
| T-11 | Tautan sementara | Buka tautan setelah kedaluwarsa, setelah kuota habis, setelah dicabut | Semua ditolak (404 generik); audit SHARE_DENIED | [isi] | [Gambar] |
| T-12 | SQL injection | Login dengan `' OR 1=1 --`; pencarian dengan payload SQLi | Ditolak; tidak ada kebocoran data | [isi] | [Gambar] |
| T-13 | IDOR | Pengguna A mengganti ID berkas ke milik pengguna B | 404; audit ACCESS_DENIED | [isi] | [Gambar] |
| T-14 | Upload berbahaya | Unggah `.php`, `.exe`, berkas melebihi 10 MB, ekstensi dipalsukan | Ditolak (400/413) | [isi] | [Gambar] |
| T-15 | Brute force login | ≥ 6 kali login gagal pada satu akun | Akun terkunci; alarm `sv-login-failed` ALARM; email SNS masuk | [isi] | [Gambar] |
| T-16 | Integritas berkas | Ganti konten objek di S3 lewat console (versi baru), lalu klik Verifikasi | VERIFY_FAIL tercatat | [isi] | [Gambar] |
| T-17 | Bukti NACL/SG di Flow Logs | Jalankan kueri Logs Insights `action = "REJECT"` setelah T-03 dan T-05 | Muncul REJECT untuk port 22/3306 | [isi] | [Gambar] |
| T-18 | Auto-stop & pemulihan | Hentikan lalu nyalakan ulang instance di console (simulasi sesi lab) | Layanan (`nginx`, `gunicorn`, `mysqld`) otomatis berjalan kembali | [isi] | [Gambar] |
| T-19 | Hardening | Periksa header respons, `Server` tersembunyi, IMDSv2 wajib | Header keamanan ada; versi server tidak tampil; IMDSv1 ditolak | [isi] | [Gambar] |
| T-20 | Audit log | Tinjau `/admin/audit`; coba `UPDATE audit_log` dengan akun `sv_app` | Aksi tercatat lengkap; UPDATE ditolak (hak tidak ada) | [isi] | [Gambar] |

### Tahap 6. Bukti layanan aktif dan saling terhubung

| Bukti | Gambar |
|---|---|
| Daftar resource aktif (VPC, 3 EC2, S3, Lambda, CloudWatch, SNS, SSM, CloudTrail) | [Gambar] |
| Log Lambda memvalidasi objek S3 baru | [Gambar] |
| Tampilan aplikasi berjalan (login, daftar berkas, tautan berbagi, audit log) | [Gambar] |
| Alarm dalam status ALARM dan email SNS | [Gambar] |
| Log di CloudWatch Logs | [Gambar] |

### 3.1 Log troubleshooting

Isi dengan masalah nyata yang dialami selama pengerjaan. Contoh referensi (potensi masalah) di bawah dapat dipakai sebagai petunjuk, bukan klaim bahwa hal tersebut terjadi.

| No | Gejala | Penyebab | Solusi | Pelajaran |
|---|---|---|---|---|
| 1 | [isi] | [isi] | [isi] | [isi] |
| Ref. | Proxy tidak bisa meneruskan ke `EC2 Web` | NACL-App belum mengizinkan balasan ephemeral ke public subnet, atau SG-Web belum menerima dari SG-ProxyNAT | Tambah rule ephemeral 1024-65535 dan periksa SG | NACL stateless: balasan harus diizinkan |
| Ref. | Agen SSM tidak muncul di Fleet Manager | Tidak ada jalur keluar 443 (NAT Instance Source/Dest Check belum dimatikan atau `iptables` belum aktif) | Matikan Source/Dest Check di `EC2 Proxy+NAT` dan cek `iptables` masquerade | NAT Instance wajib mematikan Source/Dest Check |
| Ref. | Aplikasi timeout ke `EC2 DB` | SG-DB merujuk SG yang salah atau MySQL masih bind `127.0.0.1` | Periksa sumber SG-DB (`SG-Web`) dan `bind-address = 0.0.0.0` di MySQL | Rujuk SG, bukan CIDR lebar |
| Ref. | IP publik berubah setelah sesi lab habis | Memakai Auto-assign Public IPv4 (tanpa Elastic IP) | Cek IP publik baru di console EC2 tiap mulai sesi | Trade-off disengaja agar bebas biaya IP saat lab tutup |

---

## BAB 4. Pengelolaan Biaya dan Kredit

### 4.1 Rencana anggaran

| Resource | Perkiraan per jam (saat lab nyala) |
|---|---|
| `EC2 Proxy+NAT` (`t3.micro` + Auto Public IPv4) | \$0,0154 |
| `EC2 Web` (`t3.micro`, tanpa IP publik) | \$0,0104 |
| `EC2 DB` (`t3.micro`, tanpa IP publik) | \$0,0104 |
| S3, Lambda, SSM, CloudWatch, SNS | ≈ \$0,000 |
| **Total saat lab menyala** | **≈ \$0,036/jam** |
| **Total saat lab tutup** | **≈ \$0,064/hari** (hanya EBS 3×8 GB `gp3` = \$1,92/bulan) |

Rencana total ≈ **\$5 dari \$50** (±78 jam pemakaian aktif + EBS 1 bulan). Tarif adalah estimasi us-east-1 per 4 Desember 2026.

### 4.2 Strategi penghematan

1. **Arsitektur Auto-Stop:** Tidak menggunakan NAT Gateway, ALB, RDS, maupun Elastic IP—seluruh server dan database berjalan di EC2 sehingga otomatis `stopped` saat sesi lab 4 jam berakhir.
2. Instance maksimal `t3.micro`, volume EBS cukup 8 GB per instance.
3. Memakai S3 Gateway Endpoint (gratis) sehingga trafik ke S3 tidak membebani NAT Instance.
4. Memakai AWS Lambda (1 juta request gratis/bulan) untuk validasi objek S3.
5. Saldo dicek di awal dan akhir sesi.

### 4.3 Realisasi pemakaian kredit

| Tanggal | Sesi/Kegiatan | Saldo awal | Saldo akhir | Selisih | Catatan |
|---|---|---|---|---|---|
| [isi] | [isi] | [isi] | [isi] | [isi] | [isi] |

### 4.4 Screenshot saldo kredit akun utama

[Gambar: tangkapan layar status sisa saldo pada dashboard AWS Learner Lab akun utama, diambil setelah seluruh pengujian dan sebelum laporan dikumpulkan.]

---

## BAB 5. Penutup

### 5.1 Kesimpulan

[Tulis 1-2 paragraf: apa yang dibangun, bagaimana kontrol keamanan terbukti bekerja (rujuk T-03 sampai T-17), dan hasil biaya.]

### 5.2 Keterbatasan dan risiko sisa

- Learner Lab membatasi IAM sehingga memakai `LabRole` (izin luas).
- Arsitektur single-AZ tanpa ALB/Auto Scaling dan database di EC2 (batasan hemat kredit agar otomatis berhenti saat lab tutup).
- Sertifikat HTTPS self-signed memunculkan peringatan peramban.
- Tanpa WAF/GuardDuty; perlindungan aplikasi bertumpu pada validasi aplikasi dan rate limit Nginx.
- SSE-S3 tidak memberi kontrol kunci terpisah (KMS kustom sebagai pengembangan).

### 5.3 Pengembangan lanjutan

MFA TOTP, KMS kustom, ALB + Auto Scaling multi-AZ, RDS Multi-AZ, WAF, domain dan sertifikat publik, deteksi anomali otomatis (SOAR).

---

## LAMPIRAN A. Bank Pertanyaan Lisan

| No | Pertanyaan | Jawaban ringkas |
|---|---|---|
| 1 | Mengapa memakai VPC kustom, bukan default? | Kontrol penuh atas CIDR, subnet, rute, dan segmentasi; default VPC bersifat publik dan umum |
| 2 | Apa beda public dan private subnet? | Public subnet punya rute `0.0.0.0/0` ke IGW; private tidak. Penentu adalah route table, bukan namanya |
| 3 | Bagaimana EC2 di private subnet bisa update paket? | Lewat `EC2 Proxy+NAT` (NAT Instance) di public subnet; hanya koneksi keluar |
| 4 | Apa beda IGW dan NAT? | IGW dua arah untuk public; NAT hanya keluar untuk private |
| 5 | Apa beda SG dan NACL? | SG stateful tingkat instance, allow saja; NACL stateless tingkat subnet, allow dan deny berurutan |
| 6 | Mengapa ephemeral port 1024-65535 dibuka di NACL? | NACL stateless: balasan memakai port acak klien sehingga harus diizinkan eksplisit |
| 7 | Mengapa SG-DB merujuk SG-Web, bukan CIDR? | Mengikuti identitas resource, tetap berlaku saat IP berubah, lebih ketat |
| 8 | Bagaimana admin masuk tanpa SSH? | SSM Session Manager lewat `LabInstanceProfile`, agen SSM keluar lewat NAT Instance |
| 9 | Mengapa memilih MySQL di EC2 dan NAT Instance dibanding RDS & NAT Gateway? | RDS, ALB, dan NAT Gateway tetap memotong kredit 24/7 saat lab tutup; EC2 otomatis berhenti saat sesi lab berakhir |
| 10 | Bagaimana mencegah SQL injection? | Query berparameter, validasi input, akun DB tanpa hak DDL |
| 11 | Bagaimana mencegah IDOR? | Setiap query berkas memfilter `owner_id` dari sesi; kembalikan 404 |
| 12 | Bagaimana tautan berbagi diamankan? | Token acak 256-bit (hash di DB), kedaluwarsa, kuota, dicabut, presigned URL 60 detik |
| 13 | Bagaimana alarm brute force bekerja? | Aplikasi menulis `LOGIN_FAILED` → CloudWatch Logs → metric filter → alarm ≥ 5/5 menit → SNS email |
| 14 | Bagaimana membuktikan NACL menolak trafik? | VPC Flow Logs, kueri `action = "REJECT"` |
| 15 | Mengapa S3 tidak dibatasi ke VPC endpoint? | Penerima mengunduh langsung via presigned URL dari internet |
| 16 | Apa peran AWS Lambda di proyek ini? | Validasi otomatis objek S3 baru (`ObjectCreated`) dan logging hasil cek ke CloudWatch; gratis saat idle |
| 17 | Bagaimana menghemat kredit? | Memakai EC2 (auto-stop saat lab tutup), Auto Public IPv4 (tanpa Elastic IP), S3 Gateway Endpoint, dan Lambda |
| 18 | Apa risiko sisa proyek ini? | `LabRole` luas, single-AZ, SSE-S3, tanpa WAF, sertifikat self-signed |

## LAMPIRAN B. Daftar Periksa Sebelum Dikumpulkan

- [ ] Semua `[isi]` dan `[Gambar]` terisi; Account ID dan kredensial disamarkan
- [ ] Bab 1 memuat nama, NIM, peran, dan akun utama
- [ ] Diagram, tabel CIDR, routing, NACL, SG lengkap
- [ ] Screenshot per tahap dan uji T-01 sampai T-20
- [ ] Screenshot saldo kredit akun utama
- [ ] Rujukan repositori GitHub tanpa kredensial
- [ ] PDF diunggah ke edlink sebelum 4 Januari 2027
- [ ] Pastikan tidak ada Elastic IP menganggur, NAT Gateway, ALB, atau RDS tersisa di akun
- [ ] Setiap anggota membaca seluruh dokumen dan siap menjawab bank pertanyaan

## LAMPIRAN C. Referensi

1. Dokumen UAS Keamanan Web dan Cloud, Proyek Implementasi Infrastruktur Cloud.
2. AWS Academy Learner Lab — Foundational Services (batasan layanan).
3. Halaman harga AWS: VPC (NAT Gateway, IPv4 publik), Elastic Load Balancing, RDS, KMS.
4. Dokumentasi AWS: VPC, Security Groups, Network ACLs, Elastic Load Balancing, Auto Scaling, RDS, S3, CloudWatch, SNS, Systems Manager.
5. [Tambahkan referensi lain yang dipakai kelompok.]
