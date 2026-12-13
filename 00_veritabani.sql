-- 00_veritabani.sql
-- Veritabanını oluşturur ve PostGIS uzantısını açar.
-- Çalıştırma (postgres kullanıcısıyla, herhangi bir veritabanına bağlıyken):
--   psql -U postgres -f 00_veritabani.sql

\encoding UTF8

CREATE DATABASE ionosfer ENCODING 'UTF8';

\connect ionosfer
\encoding UTF8

CREATE EXTENSION IF NOT EXISTS postgis;

SELECT postgis_full_version();
