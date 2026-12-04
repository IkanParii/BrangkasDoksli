-- SecureVault (BrangkasDoksli) MySQL 8.4 Schema
-- Referensi: DESIGN.md Bagian 7.2

CREATE DATABASE IF NOT EXISTS securevault
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_0900_ai_ci;

USE securevault;

CREATE TABLE IF NOT EXISTS users (
  id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  email VARCHAR(255) NOT NULL UNIQUE,
  password_hash VARCHAR(255) NOT NULL,
  role ENUM('user', 'admin') NOT NULL DEFAULT 'user',
  failed_attempts INT NOT NULL DEFAULT 0,
  locked_until DATETIME NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS files (
  id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  owner_id BIGINT UNSIGNED NOT NULL,
  original_name VARCHAR(255) NOT NULL,
  s3_key VARCHAR(255) NOT NULL UNIQUE,
  mime VARCHAR(100) NOT NULL,
  size_bytes BIGINT UNSIGNED NOT NULL,
  sha256 CHAR(64) NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  deleted_at DATETIME NULL,
  CONSTRAINT fk_files_owner FOREIGN KEY (owner_id) REFERENCES users(id),
  INDEX idx_files_owner (owner_id, deleted_at)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS share_links (
  id BIGINT UNSIGNED AUTO_INCREMENT PRIMARY KEY,
  file_id BIGINT UNSIGNED NOT NULL,
  token_hash CHAR(64) NOT NULL UNIQUE,
  expires_at DATETIME NOT NULL,
  max_downloads INT NOT NULL DEFAULT 1,
  download_count INT NOT NULL DEFAULT 0,
  revoked TINYINT(1) NOT NULL DEFAULT 0,
  created_by BIGINT UNSIGNED NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_shares_file FOREIGN KEY (file_id) REFERENCES files(id),
  CONSTRAINT fk_shares_creator FOREIGN KEY (created_by) REFERENCES users(id),
  INDEX idx_shares_file (file_id)
) ENGINE=InnoDB;

CREATE TABLE IF NOT EXISTS audit_log (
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
) ENGINE=InnoDB;

-- Akun aplikasi dengan hak minimum (tanpa DDL; audit_log append-only)
-- Ganti <CHANGE_ME_STRONG_PASSWORD> dengan password dari SSM Parameter Store
CREATE USER IF NOT EXISTS 'sv_app'@'192.168.%'
  IDENTIFIED BY '<CHANGE_ME_STRONG_PASSWORD>'
  REQUIRE SSL;

GRANT SELECT, INSERT, UPDATE, DELETE ON securevault.users       TO 'sv_app'@'192.168.%';
GRANT SELECT, INSERT, UPDATE, DELETE ON securevault.files       TO 'sv_app'@'192.168.%';
GRANT SELECT, INSERT, UPDATE, DELETE ON securevault.share_links TO 'sv_app'@'192.168.%';
GRANT SELECT, INSERT                 ON securevault.audit_log   TO 'sv_app'@'192.168.%';

FLUSH PRIVILEGES;
