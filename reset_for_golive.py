"""
CLI helper untuk membersihkan data uji coba SIPOT sebelum go-live (mis. Awal Tahun 2027).

Contoh penggunaan di PythonAnywhere Bash console atau lokal:
  python reset_for_golive.py --dry-run
  python reset_for_golive.py --execute
  python reset_for_golive.py --execute --include-obat
"""
import argparse
import os
import sqlite3
from datetime import datetime

from app import create_app
from app.models import (
    db, Obat, BatchObat, SubUnit, Pegawai, User,
    TransaksiMasuk, TransaksiMasukItem,
    TransaksiKeluar, TransaksiKeluarItem,
    PenyesuaianStok, StokOpname, StokOpnameItem,
    PermintaanObat, PermintaanObatItem,
    LPLPO, LPLPOItem,
)


def _get_sqlite_path(app):
    uri = app.config.get('SQLALCHEMY_DATABASE_URI', '')
    if not uri.startswith('sqlite:///'):
        return None
    path = uri[len('sqlite:///'):]
    if not path or path == ':memory:':
        return None
    return path


def _backup_sqlite(app):
    db_path = _get_sqlite_path(app)
    if not db_path or not os.path.exists(db_path):
        return None
    backup_dir = app.config.get('BACKUP_DIR') or os.path.join(os.path.dirname(os.path.abspath(__file__)), 'backups')
    os.makedirs(backup_dir, exist_ok=True)
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    backup_path = os.path.join(backup_dir, f'farmasi_lplpo_backup_{ts}.db')

    src = sqlite3.connect(db_path)
    dst = sqlite3.connect(backup_path)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return backup_path


def main():
    parser = argparse.ArgumentParser(description='Reset data uji coba SIPOT sebelum go-live.')
    parser.add_argument('--execute', action='store_true', help='Jalankan penghapusan setelah membuat backup otomatis.')
    parser.add_argument('--dry-run', action='store_true', help='Hanya tampilkan ringkasan jumlah data (default).')
    parser.add_argument('--include-obat', action='store_true', help='Ikut hapus Master Obat (selain batch & transaksi).')
    args = parser.parse_args()

    execute = args.execute and not args.dry_run
    app = create_app()

    with app.app_context():
        summary = [
            ('Obat (Master)', Obat.query.count(), args.include_obat),
            ('BatchObat', BatchObat.query.count(), True),
            ('TransaksiMasuk', TransaksiMasuk.query.count(), True),
            ('TransaksiMasukItem', TransaksiMasukItem.query.count(), True),
            ('TransaksiKeluar', TransaksiKeluar.query.count(), True),
            ('TransaksiKeluarItem', TransaksiKeluarItem.query.count(), True),
            ('PenyesuaianStok', PenyesuaianStok.query.count(), True),
            ('StokOpname', StokOpname.query.count(), True),
            ('StokOpnameItem', StokOpnameItem.query.count(), True),
            ('PermintaanObat', PermintaanObat.query.count(), True),
            ('PermintaanObatItem', PermintaanObatItem.query.count(), True),
            ('LPLPO', LPLPO.query.count(), True),
            ('LPLPOItem', LPLPOItem.query.count(), True),
            ('SubUnit (Disimpan)', SubUnit.query.count(), False),
            ('Pegawai (Disimpan)', Pegawai.query.count(), False),
            ('User (Disimpan)', User.query.count(), False),
        ]

        print('=== SIPOT Go-Live Database Summary ===')
        print(f"Database: {app.config.get('SQLALCHEMY_DATABASE_URI')}")
        for name, count, will_delete in summary:
            action = 'HAPUS' if will_delete else 'SIMPAN'
            print(f'  [{action:6s}] {name:22s}: {count}')

        if not execute:
            print('\nMode: DRY-RUN (tidak ada data yang diubah).')
            print('Jalankan dengan --execute untuk membuat backup otomatis & menghapus data bertanda HAPUS.')
            return

        backup_path = _backup_sqlite(app)
        if backup_path:
            print(f'\nBackup otomatis berhasil dibuat: {backup_path}')

        try:
            LPLPOItem.query.delete()
            LPLPO.query.delete()
            StokOpnameItem.query.delete()
            StokOpname.query.delete()
            PenyesuaianStok.query.delete()
            PermintaanObatItem.query.delete()
            PermintaanObat.query.delete()
            TransaksiKeluarItem.query.delete()
            TransaksiKeluar.query.delete()
            TransaksiMasukItem.query.delete()
            TransaksiMasuk.query.delete()
            BatchObat.query.delete()
            if args.include_obat:
                Obat.query.delete()
            db.session.commit()
            print('Reset selesai. Master Pegawai, Sub-Unit, dan Akun User tetap aman.')
        except Exception as exc:
            db.session.rollback()
            raise RuntimeError(f'Reset gagal, transaksi di-rollback: {exc}') from exc


if __name__ == '__main__':
    main()
