# Template Ekspor Pengajuan Sarana dan Prasarana

Template default berada di:

`superapp-be/app/templates/sarpras_submission.docx`

## Cara mengganti template

1. Siapkan file `.docx` dengan placeholder yang sama seperti daftar di bawah.
2. Ganti file `app/templates/sarpras_submission.docx`, **atau**
3. Simpan file di lokasi lain lalu atur environment variable:

   `SARPRAS_TEMPLATE_PATH=/path/absolut/atau/relatif/terhadap/folder/superapp-be/template-baru.docx`

Jika tidak diisi, backend memakai template default di atas.

Saat memakai Docker Compose, atur `SARPRAS_TEMPLATE_PATH` di `.env` dengan path relatif di dalam folder `superapp-be`, misalnya `app/templates/template-baru.docx`, atau langsung ganti file default. Path absolut host perlu di-mount ke container.

## Placeholder data utama

| Placeholder | Keterangan |
|---|---|
| `{{receipt_number}}` | Nomor tanda terima, contoh `PGJ-202612-ABCDEF12` |
| `{{submitted_at}}` | Waktu pengiriman, format `dd-mm-yyyy HH:MM WIB` |
| `{{status}}` | Status pengajuan, contoh `Diajukan` |
| `{{teacher_name}}` | Nama guru |
| `{{education_level_code}}` | Kode jenjang, contoh `SD` |
| `{{education_level_name}}` | Nama jenjang, contoh `Sekolah Dasar` |
| `{{education_level}}` | Gabungan kode dan nama jenjang |
| `{{subject}}` | Mata pelajaran |
| `{{classroom}}` | Kelas yang diajar |
| `{{submission_month}}` | Bulan pengajuan format `YYYY-MM` |
| `{{submission_month_label}}` | Bulan pengajuan format Indonesia, contoh `Desember 2026` |
| `{{item_count}}` | Jumlah baris kebutuhan |
| `{{total_amount}}` | Total keseluruhan, format `Rp 12.500,00` |
| `{{generated_at}}` | Waktu dokumen dibuat, format `dd-mm-yyyy HH:MM WIB` |

## Placeholder baris tabel kebutuhan

Buat **satu baris contoh** di tabel rincian yang memuat placeholder berikut. Saat ekspor, baris tersebut digandakan otomatis untuk setiap barang lalu baris contohnya dihapus.

| Placeholder | Keterangan |
|---|---|
| `{{item_no}}` | Nomor urut baris |
| `{{item_name}}` | Nama barang atau kebutuhan |
| `{{unit_price}}` | Harga satuan, format Rupiah |
| `{{quantity}}` | Jumlah, format angka Indonesia |
| `{{line_total}}` | Total per baris, format Rupiah |

Contoh struktur tabel:

| No | Nama Barang / Kebutuhan | Harga Satuan | Jumlah | Total Harga |
|---|---|---|---|---|
| `{{item_no}}` | `{{item_name}}` | `{{unit_price}}` | `{{quantity}}` | `{{line_total}}` |

Placeholder boleh berada di paragraf, tabel, header, atau footer. Gunakan kurung kurawal ganda persis seperti contoh.
