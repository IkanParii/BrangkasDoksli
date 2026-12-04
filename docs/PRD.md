# PRD — SecureVault: Layanan Berbagi Dokumen Aman untuk Civitas Akademika

| Item | Isi |
|---|---|
| Versi | 1.0 (Draft) |
| Tanggal | 4 Desember 2026 |
| Mata kuliah | Keamanan Web dan Cloud (UAS berbasis proyek) |
| Platform | AWS Academy Learner Lab (region `us-east-1`, kredit $50 per akun) |
| Tim | [isi nama kelompok dan anggota] |
| Dokumen terkait | `DESIGN.md` (desain teknis), `LAPORAN.md` (laporan UAS) |
| Tenggat | Laporan 4 Januari 2027 (edlink), presentasi 8 Januari 2027 |

---

## 1. Ringkasan

SecureVault adalah aplikasi web untuk menyimpan dan membagikan dokumen sensitif (misalnya berkas penelitian, data mahasiswa, laporan kerentanan) secara aman. Pengguna mengunggah berkas, sistem menghitung hash integritas, menyimpannya terenkripsi di S3 privat, lalu pemilik dapat membuat **tautan berbagi sementara** yang kedaluwarsa. Setiap aksi dicatat dalam audit log.

Nilai utama proyek ini bukan fitur aplikasinya, melainkan **bagaimana aplikasi dan infrastrukturnya diamankan secara berlapis (defense in depth)** dan dapat dibuktikan lewat pengujian serangan.

## 2. Latar belakang dan masalah

Dokumen sensitif di lingkungan kampus sering dibagikan lewat grup chat atau tautan publik tanpa masa berlaku, tanpa jejak akses, dan tanpa pemeriksaan integritas. Risikonya:

1. Tautan bocor dan berlaku selamanya.
2. Tidak ada bukti siapa mengakses apa.
3. Berkas bisa diubah tanpa terdeteksi.
4. Server aplikasi terbuka langsung ke internet sehingga mudah dipindai dan diserang.

SecureVault menjawab masalah tersebut sekaligus menjadi studi kasus implementasi arsitektur AWS yang aman untuk UAS.

## 3. Tujuan dan non-tujuan

### 3.1 Tujuan

| ID | Tujuan | Ukuran keberhasilan |
|---|---|---|
| G1 | Membangun jaringan kustom yang terisolasi (VPC, public/private subnet, IGW, NAT Instance, NACL, SG) | Seluruh uji isolasi (T-03 sampai T-07) lulus |
| G2 | Mengintegrasikan minimal 7 jenis layanan AWS yang saling terhubung (>5 layanan untuk nilai 100) | Alur upload, simpan DB, validasi Lambda, unduh, alarm, dan audit CloudTrail berjalan end-to-end |
| G3 | Menyediakan layanan berbagi dokumen dengan kontrol akses ketat | Uji IDOR, SQLi, dan upload berbahaya ditolak |
| G4 | Menyediakan deteksi dan peringatan insiden | Brute force memicu alarm dan email SNS |
| G5 | Menjaga total biaya di bawah anggaran dan bebas kebocoran saat lab tutup | Pemakaian ≤ $10 dari $50; seluruh EC2 auto-stop saat sesi tutup |
| G6 | Menghasilkan artefak portofolio (repo, diagram, threat model, video demo) | Repo dan dokumentasi lengkap |

### 3.2 Non-tujuan

- Bukan layanan produksi. Tidak memakai Multi-AZ, ALB, RDS, atau NAT Gateway agar seluruh komponen komputasi otomatis berhenti saat sesi lab berakhir.
- Tidak ada WAF, GuardDuty, domain kustom, atau IAM role kustom (dibatasi Learner Lab; lihat bagian 11).
- Tidak ada verifikasi email, pemulihan password lewat email, atau aplikasi mobile.

## 4. Pengguna

| Persona | Deskripsi | Kebutuhan utama |
|---|---|---|
| **Pengguna (pemilik berkas)** | Dosen, mahasiswa, atau staf yang menyimpan dokumen | Unggah mudah, bagikan sementara, tahu siapa mengakses |
| **Penerima tautan** | Pihak yang diberi tautan (tanpa akun) | Unduh sekali atau terbatas, tanpa login |
| **Admin/auditor** | Pengelola sistem | Melihat audit log, mengunci atau membuka akun, memantau alarm |
| **Penyerang (aktor ancaman)** | Pihak luar atau pengguna berniat jahat | Dijadikan skenario uji: SQLi, IDOR, brute force, upload berbahaya, pemindaian port |

## 5. Ruang lingkup

**Dalam lingkup (MVP):** registrasi dan login, unggah, daftar berkas, hapus, tautan berbagi sementara, verifikasi integritas, audit log, halaman admin sederhana, health check, seluruh infrastruktur jaringan dan keamanan, monitoring dan alert.

**Di luar lingkup:** MFA (stretch goal), berbagi antar-akun dengan izin granular, pratinjau dokumen, antivirus scanning (opsional: Lambda validasi, stretch goal), kuota penyimpanan.

## 6. User stories

| ID | Sebagai | Saya ingin | Agar |
|---|---|---|---|
| US-01 | Pengguna | mendaftar dan login dengan password kuat | akun saya aman |
| US-02 | Pengguna | mengunggah dokumen (PDF, PNG, JPG, TXT, maks 10 MB) | tersimpan aman |
| US-03 | Pengguna | melihat daftar berkas milik saya saja | tidak ada kebocoran data antar-pengguna |
| US-04 | Pengguna | membuat tautan berbagi yang kedaluwarsa dan terbatas jumlah unduhnya | tautan tidak berlaku selamanya |
| US-05 | Pengguna | mencabut tautan yang sudah dibuat | saya bisa membatalkan akses |
| US-06 | Pengguna | memverifikasi bahwa berkas tidak berubah | integritas terjamin |
| US-07 | Pengguna | menghapus berkas saya | data bisa ditarik kembali |
| US-08 | Penerima | mengunduh lewat tautan tanpa akun | proses sederhana |
| US-09 | Admin | melihat audit log (siapa, apa, kapan, dari IP mana) | investigasi insiden |
| US-10 | Admin | menerima email saat ada serangan login | respons cepat |
| US-11 | Admin | mengakses server tanpa membuka port SSH | permukaan serangan kecil |

## 7. Kebutuhan fungsional

Prioritas: **P0** wajib untuk demo, **P1** penting, **P2** tambahan.

| ID | Kebutuhan | Prioritas | Story |
|---|---|---|---|
| FR-01 | Registrasi dengan email unik dan password minimal 10 karakter; password di-hash | P0 | US-01 |
| FR-02 | Login/logout dengan sesi aman; akun terkunci 15 menit setelah 5 kegagalan berturut-turut | P0 | US-01 |
| FR-03 | Unggah berkas: validasi ekstensi, MIME (magic bytes), ukuran ≤ 10 MB; nama objek diacak (UUID) | P0 | US-02 |
| FR-04 | Hitung SHA-256 saat unggah dan simpan di database | P0 | US-02, US-06 |
| FR-05 | Simpan berkas di S3 privat dengan enkripsi at-rest | P0 | US-02 |
| FR-06 | Daftar berkas hanya milik pengguna yang login | P0 | US-03 |
| FR-07 | Buat tautan berbagi dengan masa berlaku (default 15 menit, maks 60 menit) dan batas unduhan (default 1) | P0 | US-04 |
| FR-08 | Endpoint tautan publik memvalidasi token, kedaluwarsa, kuota, status cabut, lalu mengalihkan ke presigned URL berumur 60 detik | P0 | US-08 |
| FR-09 | Cabut tautan berbagi | P1 | US-05 |
| FR-10 | Verifikasi integritas: hitung ulang SHA-256 dari S3 dan bandingkan dengan database | P0 | US-06 |
| FR-11 | Hapus berkas (soft delete di DB, hapus objek di S3) | P1 | US-07 |
| FR-12 | Audit log untuk: REGISTER, LOGIN_OK, LOGIN_FAILED, LOGOUT, UPLOAD, SHARE_CREATE, SHARE_DOWNLOAD, SHARE_DENIED, VERIFY_OK, VERIFY_FAIL, ACCESS_DENIED, DELETE | P0 | US-09 |
| FR-13 | Halaman admin: lihat audit log dengan filter, buka kunci akun | P1 | US-09 |
| FR-14 | Endpoint `/health` untuk pemeriksaan status aplikasi (tanpa data sensitif) | P0 | — |
| FR-15 | Log aplikasi terstruktur (`LOGIN_FAILED`, `ACCESS_DENIED`) dikirim ke CloudWatch Logs | P0 | US-10 |
| FR-16 | MFA TOTP | P2 | US-01 |
| FR-17 | Lambda memvalidasi ukuran/ekstensi objek baru di S3 dan mencatat ke CloudWatch | P0 | US-02 |

## 8. Kebutuhan non-fungsional

| ID | Kategori | Kebutuhan |
|---|---|---|
| NFR-01 | Isolasi & kesederhanaan | Arsitektur 3-tier terisolasi (Public, Private-App, Private-DB) dengan 3 instance EC2 yang seluruhnya otomatis berhenti saat sesi lab berakhir |
| NFR-02 | Kinerja | Halaman utama < 2 detik; unggah 10 MB < 10 detik pada jaringan normal |
| NFR-03 | Keamanan transport | Seluruh trafik pengguna lewat HTTPS (terminasi di Nginx Proxy); HTTP dialihkan ke HTTPS |
| NFR-04 | Observabilitas | Log aplikasi, Nginx, Lambda, dan VPC Flow Logs tersedia di CloudWatch; retensi 7 hari |
| NFR-05 | Biaya | Total pemakaian ≤ $10 dari $50; tidak menggunakan layanan berbayar per jam yang tetap menyala saat lab ditutup (tanpa RDS, ALB, NAT Gateway, Elastic IP) |
| NFR-06 | Reproduksibilitas | Infrastruktur dapat dibangun ulang dengan CloudFormation dalam < 20 menit |
| NFR-07 | Portabilitas kode | Aplikasi dikonfigurasi lewat environment variable; tanpa kredensial di repositori |
| NFR-08 | Dokumentasi | Setiap konfigurasi memiliki bukti (screenshot) dan alasan desain |

## 9. Kebutuhan keamanan

| ID | Ancaman | Kontrol yang diwajibkan | Pengujian |
|---|---|---|---|
| SR-01 | Akses langsung ke server dari internet | Server aplikasi dan DB di private subnet tanpa IP publik; hanya EC2 Proxy di public subnet sebagai pintu masuk | T-04 |
| SR-02 | Akses SSH/port 22 | Tidak ada aturan SSH; akses admin lewat SSM Session Manager; NACL menolak 22 | T-03, T-17 |
| SR-03 | Akses database dari luar atau tier salah | SG-DB hanya menerima dari SG-Web; NACL DB hanya menerima dari subnet aplikasi; tanpa public access | T-05, T-06 |
| SR-04 | SQL injection | Query berparameter, akun DB hak minimum | T-12 |
| SR-05 | IDOR (membuka berkas pengguna lain) | Setiap query berkas memfilter `owner_id` sesi | T-13 |
| SR-06 | Upload berbahaya | Daftar putih tipe, cek magic bytes, ukuran maks, nama acak, bucket privat | T-14 |
| SR-07 | Brute force login | Rate limit Nginx, penguncian akun, alarm CloudWatch, email SNS | T-15 |
| SR-08 | Kebocoran tautan | Token acak 256-bit (hash disimpan), kedaluwarsa, batas unduhan, presigned URL 60 detik | T-11 |
| SR-09 | Akses publik ke S3 | Block Public Access, bucket policy tolak non-TLS | T-10 |
| SR-10 | Penyadapan | HTTPS, cookie `Secure`/`HttpOnly`/`SameSite` | T-02 |
| SR-11 | Pengubahan berkas diam-diam | Hash SHA-256 dan verifikasi integritas | T-16 |
| SR-12 | Penyangkalan aksi | Audit log append-only (akun DB aplikasi tanpa UPDATE/DELETE pada tabel audit) | T-20 |
| SR-13 | Pencurian kredensial instance | IMDSv2 wajib; kredensial DB tidak di kode | T-19 |
| SR-14 | Pemindaian dan serangan umum | Header keamanan, `server_tokens off`, hanya port 80/443 terbuka di publik | T-19 |

## 10. Kebutuhan infrastruktur dan keterlacakan ke soal UAS

### 10.1 Komponen wajib (Bagian 3A soal)

| Syarat soal | Pemenuhan di SecureVault |
|---|---|
| VPC kustom, bukan Default VPC, public + private subnet | VPC `192.168.0.0/16`, 3 subnet (`public-a`, `private-app-a`, `private-db-a`) |
| Internet Gateway di route table public | `igw-securevault` pada `rtb-public` |
| NAT (tidak wajib menurut soal) di public subnet, rute dari private subnet | EC2 NAT Instance (tergabung di `EC2 Proxy+NAT` pada `public-a`); rute di `rtb-private-app` |
| Security Group kustom per fungsi | `SG-ProxyNAT`, `SG-Web`, `SG-DB` |
| NACL kustom inbound/outbound eksplisit termasuk ephemeral 1024-65535 | `NACL-Public`, `NACL-App`, `NACL-DB` |

### 10.2 Layanan tambahan (Bagian 3B & Bagian 6 soal) — target nilai 100

| # | Layanan | Peran dalam alur sistem |
|---|---|---|
| 1 | Amazon EC2 | 3 instance `t3.micro` (Proxy+NAT, Flask Web App, MySQL 8.4 DB); otomatis berhenti saat lab tutup |
| 2 | Amazon S3 | Menyimpan berkas terenkripsi SSE-S3 dan melayani unduhan via presigned URL |
| 3 | AWS Lambda | Validasi otomatis objek baru di S3 (`ObjectCreated`) dan logging hasil cek |
| 4 | Amazon CloudWatch (Logs, Metrics, Alarms) | Log aplikasi, Nginx, Lambda, VPC Flow Logs, metric filter, dan alarm |
| 5 | Amazon SNS | Email peringatan insiden ke tim |
| 6 | AWS Systems Manager (Session Manager, Parameter Store) | Akses admin tanpa SSH dan penyimpanan kredensial DB / secret key |
| 7 | AWS CloudTrail | Mencatat seluruh aktivitas API akun AWS ke bucket S3 untuk audit keamanan (tanpa CloudWatch logging sesuai batasan lab) |

Total: **7 layanan fungsional terintegrasi** (memenuhi target `> 4 layanan` pada Bagian 3B maupun `> 5 layanan` pada rubrik Bagian 6 untuk nilai maksimal). Semua layanan ini otomatis berhenti atau berbiaya \$0 saat sesi lab ditutup.

### 10.3 Pemetaan ke rubrik penilaian (Bagian 6 soal)

| Aspek | Bobot | Bukti yang disiapkan |
|---|---|---|
| Infrastruktur jaringan wajib | 20% | Tabel CIDR, route table, NACL, SG, screenshot console, uji isolasi |
| Kelengkapan jumlah layanan | 25% | 7 layanan terintegrasi aktif + bukti alur end-to-end |
| Integrasi dan live demo | 25% | Skrip demo, gladi, laporan PDF lengkap |
| Uji pemahaman individu | 30% | Bank pertanyaan lisan di `LAPORAN.md`, setiap anggota menguasai seluruh arsitektur |

## 11. Batasan dan asumsi (Learner Lab)

Berdasarkan dokumen *Foundational Services* AWS Academy Learner Lab (versi 2021, perlu dicek ulang pada README lab masing-masing):

- Region terbatas: `us-east-1` dan `us-west-2`. Proyek memakai `us-east-1`.
- IAM sangat terbatas: tidak dapat membuat role kustom. Memakai `LabRole` dan `LabInstanceProfile`.
- EC2: tipe nano sampai large, maksimal 9 instance dan 32 vCPU per region. Proyek memakai `t3.micro`.
- RDS: Multi-AZ dan enhanced monitoring tidak didukung; RDS yang berhenti > 7 hari dinyalakan kembali otomatis.
- CloudTrail tidak dapat mengirim log ke CloudWatch.
- Sesi lab maksimal 4 jam; seluruh EC2 dihentikan otomatis saat sesi berakhir. Resource seperti NAT Gateway, RDS, Load Balancer, dan Elastic IP tetap berbiaya 24/7 jika dipakai—oleh karena itu proyek ini sengaja **tidak menggunakannya** (memakai EC2 Proxy+NAT dengan Auto-assign Public IPv4 dan MySQL di EC2).
- Saldo di dashboard lab hanya perkiraan.
- WAF, GuardDuty, dan Route 53 (registrasi domain) dibatasi di lab; tidak digunakan.
- Pembagian akun: 1 akun utama (final dan demo), akun anggota lain sebagai sandbox.

**Asumsi:** HTTPS diterminasi di Nginx (`EC2 Proxy+NAT`) menggunakan sertifikat self-signed (tanpa domain). Peringatan peramban akibat sertifikat self-signed dicatat sebagai risiko sisa.

## 12. Kriteria penerimaan (Definition of Done)

1. Seluruh FR berprioritas P0 berfungsi di akun utama.
2. Seluruh uji T-01 sampai T-20 pada `LAPORAN.md` memiliki hasil dan screenshot.
3. Tidak ada resource tanpa tujuan (semua layanan terhubung dalam alur).
4. Repositori tidak memuat kredensial, kunci, atau Account ID.
5. Laporan PDF sesuai sistematika Bagian 5 soal dan dikumpulkan sebelum 4 Januari 2027.
6. Seluruh anggota dapat menjelaskan alur IGW vs NAT, SG vs NACL, dan fungsi tiap layanan.

## 13. Metrik keberhasilan

| Metrik | Target |
|---|---|
| Uji keamanan lulus | 100% (T-03 sampai T-17) |
| Waktu bangun ulang infrastruktur | < 30 menit |
| Waktu dari serangan login ke email alert | < 10 menit |
| Total biaya | ≤ $10 (dari $50) |
| Kesiapan lisan | Setiap anggota menjawab ≥ 80% bank pertanyaan |

## 14. Risiko

| ID | Risiko | Dampak | Mitigasi |
|---|---|---|---|
| R1 | IP publik `EC2 Proxy+NAT` berubah saat sesi lab dimulai ulang | Alamat akses demo berubah | Cek IP publik baru di console EC2 saat mulai sesi (disengaja agar bebas biaya Elastic IP saat lab tutup) |
| R2 | Lupa menonaktifkan resource berbayar di akun (jika sempat uji coba) | Kredit berkurang | Gunakan hanya EC2 (tanpa Elastic IP), S3, Lambda, SSM, CloudWatch, SNS; cek saldo tiap sesi |
| R3 | Flow Logs / Parameter Store / Lambda dibatasi lab | Fitur perlu penyesuaian | Verifikasi di minggu pertama; rencana cadangan (S3 untuk Flow Logs, env file aman) |
| R4 | Salah NACL (stateless, lupa ephemeral port) | Koneksi putus | Tabel NACL di `DESIGN.md`, uji bertahap, Flow Logs |
| R5 | Sesi lab 4 jam habis saat demo | EC2 berhenti | Mulai ulang sesi sebelum demo; jalankan `systemctl` auto-start layanan di ketiga EC2 |
| R6 | Konflik jadwal/waktu | Keterlambatan | Jadwal bagian 15, tinjauan mingguan |
| R7 | Akun anggota mengalami batas kredit | Sandbox tidak bisa dipakai | Gunakan arsitektur hemat (tanpa NAT GW/ALB/RDS) sejak awal di sandbox |

## 15. Jadwal

| Periode | Kegiatan | Keluaran |
|---|---|---|
| 4–10 Des 2026 | Finalisasi desain, pembagian tugas, cek ketersediaan layanan lab, siapkan repo | Dokumen ini, daftar layanan terverifikasi |
| 11–20 Des | Sandbox: VPC, SG, NACL, 3 EC2 (Proxy+NAT, Web, DB), aplikasi Flask + MySQL, S3 | Aplikasi berjalan di sandbox |
| 21–27 Des | Akun utama: bangun seluruh arsitektur final, Lambda, CloudWatch, SNS, Flow Logs | Arsitektur lengkap berjalan |
| 28–31 Des | Pengujian T-01 sampai T-20, pengumpulan screenshot, perbaikan | Bukti uji |
| 1–3 Jan 2027 | Finalisasi laporan PDF dan screenshot saldo kredit | Laporan final |
| 4 Jan | Pengumpulan laporan di edlink | Laporan terkumpul |
| 5–7 Jan | Gladi demo 2 kali, latihan tanya jawab lisan | Skrip demo |
| 8 Jan | Presentasi dan live demo | — |

## 16. Pertanyaan terbuka untuk dosen

1. Apakah penggunaan **EC2 NAT Instance** (pengganti NAT Gateway) dan **MySQL di EC2** (pengganti RDS) agar biaya otomatis \$0 saat lab ditutup diperbolehkan?
2. Plafon nilai pada Bagian 3B (>4 layanan untuk 100) berbeda dengan Bagian 6 (>5 layanan = 80). Dengan 7 layanan terintegrasi (EC2, S3, Lambda, SSM, CloudWatch, SNS, CloudTrail), apakah sudah memenuhi syarat nilai maksimal?
3. Apakah penggunaan sertifikat self-signed pada Nginx untuk HTTPS dapat diterima?
