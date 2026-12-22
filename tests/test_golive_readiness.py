import io
import os
import tempfile
import unittest
from datetime import date

import openpyxl

from app import create_app
from app.models import (
    db, User, SubUnit, Obat, BatchObat, Pegawai,
    TransaksiMasuk, TransaksiMasukItem,
    TransaksiKeluar, TransaksiKeluarItem,
    PenyesuaianStok, LPLPO, LPLPOItem,
)
from app.services.inventory import get_kartu_stok
from app.services.lplpo_engine import generate_lplpo_periode


class GoLiveReadinessTestCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmpdir.name, 'test_sipot.db')
        self.backup_dir = os.path.join(self.tmpdir.name, 'backups')

        class TestConfig:
            TESTING = True
            SECRET_KEY = 'test-secret-key'
            SQLALCHEMY_DATABASE_URI = f'sqlite:///{self.db_path}'
            SQLALCHEMY_TRACK_MODIFICATIONS = False
            ALLOW_QUICK_SWITCH = False
            BACKUP_DIR = self.backup_dir
            TELEGRAM_BOT_TOKEN = ''
            TELEGRAM_CHAT_ID = ''

        self.app = create_app(TestConfig)
        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()
            self.subunit = SubUnit(nama_subunit='Poli Umum', penanggung_jawab='dr. Budi', keterangan='Lantai 1')
            db.session.add(self.subunit)
            db.session.flush()

            self.admin = User(username='admin', nama_lengkap='Admin Farmasi', role='Admin')
            self.admin.set_password('RahasiaAdmin2027!')
            db.session.add(self.admin)

            self.unit_user = User(
                username='poli.umum',
                nama_lengkap='Petugas Poli Umum',
                role='SubUnit',
                subunit_id=self.subunit.id,
            )
            self.unit_user.set_password('PoliPass123!')
            db.session.add(self.unit_user)
            db.session.commit()

            self.subunit_id = self.subunit.id
            self.admin_id = self.admin.id
            self.unit_user_id = self.unit_user.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()
        self.tmpdir.cleanup()

    def _login(self, username, password):
        return self.client.post(
            '/auth/login',
            data={'username': username, 'password': password},
            follow_redirects=False,
        )

    def _logout(self):
        return self.client.get('/auth/logout', follow_redirects=False)

    def test_01_login_page_no_hardcoded_credentials(self):
        resp = self.client.get('/auth/login')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertNotIn('admin123', html)
        self.assertNotIn('123456', html)
        self.assertNotIn('value="admin"', html)
        self.assertNotIn('Pilihan Cepat Login', html)
        self.assertIn('Lupa password', html)

    def test_02_rbac_subunit_blocked_from_admin_routes(self):
        login_resp = self._login('poli.umum', 'PoliPass123!')
        self.assertEqual(login_resp.status_code, 302)
        self.assertIn('/auth/unit-dashboard', login_resp.location)

        for path in [
            '/',
            '/obat/',
            '/pegawai/',
            '/lplpo/',
            '/pos/',
            '/auth/users',
            '/auth/persiapan-tahun-baru',
            '/auth/switch-account/admin',
        ]:
            r = self.client.get(path, follow_redirects=False)
            self.assertEqual(r.status_code, 302, f'Expected redirect for SubUnit on {path}')
            self.assertIn('/auth/unit-dashboard', r.location)

        for allowed in ['/auth/unit-dashboard', '/permintaan/saya', '/auth/ganti-password']:
            r = self.client.get(allowed, follow_redirects=False)
            self.assertEqual(r.status_code, 200, f'Expected 200 for SubUnit on {allowed}')

        r_json = self.client.get('/obat/', headers={'Accept': 'application/json'})
        self.assertEqual(r_json.status_code, 403)

    def test_03_change_password_flow(self):
        self._login('poli.umum', 'PoliPass123!')

        r_wrong = self.client.post('/auth/ganti-password', data={
            'old_password': 'salah',
            'new_password': 'NewPassword123',
            'confirm_password': 'NewPassword123',
        }, follow_redirects=True)
        self.assertIn('Password lama tidak sesuai', r_wrong.get_data(as_text=True))

        r_short = self.client.post('/auth/ganti-password', data={
            'old_password': 'PoliPass123!',
            'new_password': '123',
            'confirm_password': '123',
        }, follow_redirects=True)
        self.assertIn('minimal 6 karakter', r_short.get_data(as_text=True))

        r_ok = self.client.post('/auth/ganti-password', data={
            'old_password': 'PoliPass123!',
            'new_password': 'NewPassword2027!',
            'confirm_password': 'NewPassword2027!',
        }, follow_redirects=True)
        self.assertIn('berhasil diperbarui', r_ok.get_data(as_text=True))

        self._logout()
        r_login_new = self._login('poli.umum', 'NewPassword2027!')
        self.assertEqual(r_login_new.status_code, 302)
        self.assertIn('/auth/unit-dashboard', r_login_new.location)

    def test_04_user_management_crud(self):
        self._login('admin', 'RahasiaAdmin2027!')

        r_add = self.client.post('/auth/users/tambah', data={
            'username': 'poli.gigi',
            'nama_lengkap': 'Petugas Poli Gigi',
            'password': 'GigiPassword1!',
            'role': 'SubUnit',
            'subunit_id': str(self.subunit_id),
            'telegram_chat_id': '999888777',
        }, follow_redirects=True)
        self.assertIn('berhasil dibuat', r_add.get_data(as_text=True))

        with self.app.app_context():
            u = User.query.filter_by(username='poli.gigi').first()
            self.assertIsNotNone(u)
            self.assertEqual(u.telegram_chat_id, '999888777')
            gigi_id = u.id

        r_edit = self.client.post(f'/auth/users/{gigi_id}/edit', data={
            'nama_lengkap': 'Petugas Poli Gigi Updated',
            'role': 'SubUnit',
            'subunit_id': str(self.subunit_id),
            'telegram_chat_id': '111222333',
        }, follow_redirects=True)
        self.assertIn('berhasil diperbarui', r_edit.get_data(as_text=True))

        r_reset = self.client.post(f'/auth/users/{gigi_id}/reset-password', data={
            'new_password': 'ResetPassword99!',
        }, follow_redirects=True)
        self.assertIn('berhasil direset', r_reset.get_data(as_text=True))

        r_self_del = self.client.post(f'/auth/users/{self.admin_id}/hapus', follow_redirects=True)
        self.assertIn('tidak dapat menghapus akun', r_self_del.get_data(as_text=True))

        r_del = self.client.post(f'/auth/users/{gigi_id}/hapus', follow_redirects=True)
        self.assertIn('berhasil dihapus', r_del.get_data(as_text=True))

        with self.app.app_context():
            self.assertIsNone(User.query.get(gigi_id))
            self.assertIsNotNone(User.query.get(self.admin_id))

    def test_05_pegawai_bulk_delete_guard_and_total_counter(self):
        with self.app.app_context():
            for i in range(1, 21):
                db.session.add(Pegawai(nip=f'1990010120200110{i:02d}', nama_pegawai=f'Pegawai {i:02d}', jabatan='Staf'))
            db.session.commit()

        self._login('admin', 'RahasiaAdmin2027!')

        r_list = self.client.get('/pegawai/')
        self.assertEqual(r_list.status_code, 200)
        html = r_list.get_data(as_text=True)
        self.assertIn('Total: 20 Pegawai', html)
        self.assertNotIn('Kosongkan Semua', html)

        r_blocked = self.client.post('/pegawai/hapus-semua', data={}, follow_redirects=True)
        self.assertIn('dibatalkan', r_blocked.get_data(as_text=True))
        with self.app.app_context():
            self.assertEqual(Pegawai.query.count(), 20)

    def test_06_category_consistency_and_pos_dynamic_filters(self):
        with self.app.app_context():
            o1 = Obat(kode_obat='OBT-1', nama_obat='Paracetamol', kategori='Obat Oral', satuan='Tablet')
            o2 = Obat(kode_obat='OBT-2', nama_obat='Lidocain Inj', kategori='Obat Injeksi', satuan='Ampul')
            db.session.add_all([o1, o2])
            db.session.flush()
            db.session.add_all([
                BatchObat(obat_id=o1.id, no_batch='B1', expired_date=date(2028, 1, 1), stok_awal=100, stok_sekarang=100),
                BatchObat(obat_id=o2.id, no_batch='B2', expired_date=date(2028, 1, 1), stok_awal=50, stok_sekarang=50),
            ])
            db.session.commit()

        self._login('admin', 'RahasiaAdmin2027!')

        form_html = self.client.get('/obat/tambah').get_data(as_text=True)
        self.assertIn('Obat Oral', form_html)
        self.assertIn('Obat Injeksi', form_html)
        self.assertIn('Sirup &amp; Drops', form_html)

        pos_html = self.client.get('/pos/').get_data(as_text=True)
        self.assertIn('Obat Oral', pos_html)
        self.assertIn('Obat Injeksi', pos_html)
        self.assertNotIn("kategoriFilter = 'Generik'", pos_html)

    def test_07_dashboard_lplpo_kpi_full_count(self):
        with self.app.app_context():
            for i in range(1, 13):
                o = Obat(kode_obat=f'OBT-{i:03d}', nama_obat=f'Obat {i:02d}', kategori='Obat Oral')
                db.session.add(o)
                db.session.flush()
                db.session.add(BatchObat(obat_id=o.id, no_batch=f'B{i}', expired_date=date(2028, 6, 1), stok_awal=100, stok_sekarang=100))
            db.session.commit()
            generate_lplpo_periode(1, 2027, 'Puskesmas Kunjang')

        self._login('admin', 'RahasiaAdmin2027!')
        html = self.client.get('/?mode=lplpo').get_data(as_text=True)
        self.assertIn('12 <span class="text-xs text-slate-500 font-normal">jenis</span>', html)

    def test_08_lplpo_opening_stock_math_and_breakdown_modal(self):
        with self.app.app_context():
            o = Obat(kode_obat='OBT-PCM', nama_obat='Paracetamol 500 mg', kategori='Obat Oral', satuan='Tablet')
            db.session.add(o)
            db.session.flush()

            b1 = BatchObat(obat_id=o.id, no_batch='PCM-AWAL', expired_date=date(2028, 1, 1), stok_awal=1000, stok_sekarang=700)
            b2 = BatchObat(obat_id=o.id, no_batch='PCM-JAN', expired_date=date(2028, 6, 1), stok_awal=500, stok_sekarang=500)
            db.session.add_all([b1, b2])
            db.session.flush()

            tm = TransaksiMasuk(no_sbbk='SBBK-01', tanggal_terima=date(2027, 1, 10))
            db.session.add(tm)
            db.session.flush()
            db.session.add(TransaksiMasukItem(transaksi_masuk_id=tm.id, obat_id=o.id, batch_id=b2.id, jumlah=500))

            tk = TransaksiKeluar(no_penyerahan='PK-01', subunit_id=self.subunit_id, tanggal_keluar=date(2027, 1, 15))
            db.session.add(tk)
            db.session.flush()
            db.session.add(TransaksiKeluarItem(transaksi_keluar_id=tk.id, obat_id=o.id, batch_id=b1.id, jumlah=300))
            db.session.commit()

            lplpo = generate_lplpo_periode(1, 2027, 'Puskesmas Kunjang')
            item = LPLPOItem.query.filter_by(lplpo_id=lplpo.id, obat_id=o.id).first()
            self.assertEqual(item.stok_awal, 1000)
            self.assertEqual(item.penerimaan, 500)
            self.assertEqual(item.persediaan, 1500)
            self.assertEqual(item.pemakaian, 300)
            self.assertEqual(item.sisa_stok, 1200)
            lplpo_id, obat_id = lplpo.id, o.id

        self._login('admin', 'RahasiaAdmin2027!')
        detail_html = self.client.get(f'/lplpo/{lplpo_id}').get_data(as_text=True)
        self.assertIn('loadingBreakdown', detail_html)
        self.assertIn('breakdownError', detail_html)

        bd = self.client.get(f'/lplpo/{lplpo_id}/item-breakdown/{obat_id}').get_json()
        self.assertEqual(bd['status'], 'success')
        self.assertEqual(bd['breakdown'], [{'nama_subunit': 'Poli Umum', 'jumlah': 300}])

    def test_09_kartu_stok_chronological_and_print(self):
        with self.app.app_context():
            o = Obat(kode_obat='OBT-KS', nama_obat='Amoxicillin 500 mg', kategori='Obat Oral', satuan='Kaplet')
            db.session.add(o)
            db.session.flush()
            b = BatchObat(obat_id=o.id, no_batch='AMX-01', expired_date=date(2028, 5, 1), stok_awal=100, stok_sekarang=120)
            db.session.add(b)
            db.session.flush()

            tm = TransaksiMasuk(no_sbbk='SBBK-JAN', tanggal_terima=date(2027, 1, 5))
            db.session.add(tm)
            db.session.flush()
            db.session.add(TransaksiMasukItem(transaksi_masuk_id=tm.id, obat_id=o.id, batch_id=b.id, jumlah=50))

            tk = TransaksiKeluar(no_penyerahan='OUT-JAN', subunit_id=self.subunit_id, tanggal_keluar=date(2027, 1, 12))
            db.session.add(tk)
            db.session.flush()
            db.session.add(TransaksiKeluarItem(transaksi_keluar_id=tk.id, obat_id=o.id, batch_id=b.id, jumlah=20))

            adj = PenyesuaianStok(
                batch_id=b.id, obat_id=o.id, jenis_penyesuaian='Pengurangan',
                kategori_alasan='Rusak', stok_sebelum=130, jumlah_penyesuaian=10,
                stok_setelah=120, tanggal_penyesuaian=date(2027, 1, 20),
            )
            db.session.add(adj)
            db.session.commit()

            ks = get_kartu_stok(o.id, bulan=1, tahun=2027)
            self.assertEqual(ks['saldo_awal'], 100)
            self.assertEqual(ks['total_masuk'], 50)
            self.assertEqual(ks['total_keluar'], 30)
            self.assertEqual(ks['saldo_akhir'], 120)
            self.assertEqual(ks['saldo_akhir'], o.total_stok)
            self.assertEqual([r['saldo'] for r in ks['rows']], [150, 130, 120])
            obat_id = o.id

        self._login('admin', 'RahasiaAdmin2027!')
        r_detail = self.client.get(f'/obat/{obat_id}?bulan=1&tahun=2027')
        self.assertEqual(r_detail.status_code, 200)
        self.assertIn('Kartu Stok', r_detail.get_data(as_text=True))
        self.assertIn('SBBK-JAN', r_detail.get_data(as_text=True))

        r_print = self.client.get(f'/obat/{obat_id}/kartu-stok/print?bulan=1&tahun=2027')
        self.assertEqual(r_print.status_code, 200)
        self.assertIn('Kartu Stok Obat', r_print.get_data(as_text=True))

    def test_10_import_saldo_awal_xlsx_and_csv(self):
        self._login('admin', 'RahasiaAdmin2027!')

        r_tpl = self.client.get('/obat/template-saldo-awal')
        self.assertEqual(r_tpl.status_code, 200)
        wb = openpyxl.load_workbook(io.BytesIO(r_tpl.data))
        ws = wb.active
        headers = [cell.value for cell in ws[1]]
        self.assertIn('kode_obat', headers)
        self.assertIn('no_batch', headers)
        self.assertIn('expired_date', headers)
        self.assertIn('stok_awal', headers)

        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)

        r_up = self.client.post('/obat/import-saldo-awal', data={
            'file': (buf, 'saldo_awal_2027.xlsx'),
        }, content_type='multipart/form-data', follow_redirects=True)
        self.assertIn('Impor Saldo Awal berhasil', r_up.get_data(as_text=True))

        csv_text = (
            "kode_obat;nama_obat;bentuk_sediaan;satuan;kategori;stok_minimum;no_batch;expired_date;stok_awal;harga_satuan;sumber_dana\n"
            "OBT-CSV-1;CTM 4 mg;Tablet;Tablet;Obat Oral;100;CTM-27-01;2028-09-30;400;75;JKN\n"
        )
        r_csv = self.client.post('/obat/import-saldo-awal', data={'raw_data': csv_text}, follow_redirects=True)
        self.assertIn('Impor Saldo Awal berhasil', r_csv.get_data(as_text=True))

        with self.app.app_context():
            self.assertEqual(Obat.query.count(), 3)
            self.assertEqual(BatchObat.query.count(), 3)
            self.assertEqual(TransaksiMasuk.query.count(), 0)
            ctm = Obat.query.filter_by(kode_obat='OBT-CSV-1').first()
            self.assertEqual(ctm.total_stok, 400)
            self.assertEqual(ctm.batches[0].expired_date, date(2028, 9, 30))

    def test_11_persiapan_tahun_baru_reset_with_backup(self):
        with self.app.app_context():
            o = Obat(kode_obat='OBT-RST', nama_obat='Ibuprofen 400 mg', kategori='Obat Oral')
            p = Pegawai(nip='198001012010011001', nama_pegawai='Dr. Uji', jabatan='Dokter')
            db.session.add_all([o, p])
            db.session.flush()
            b = BatchObat(obat_id=o.id, no_batch='IBU-01', expired_date=date(2026, 9, 1), stok_awal=50, stok_sekarang=50)
            db.session.add(b)
            db.session.flush()
            tm = TransaksiMasuk(no_sbbk='SBBK-TEST', tanggal_terima=date(2026, 8, 1))
            db.session.add(tm)
            db.session.flush()
            db.session.add(TransaksiMasukItem(transaksi_masuk_id=tm.id, obat_id=o.id, batch_id=b.id, jumlah=50))
            db.session.commit()
            generate_lplpo_periode(8, 2026, 'Puskesmas Kunjang')

        self._login('admin', 'RahasiaAdmin2027!')

        r_bad_pass = self.client.post('/auth/persiapan-tahun-baru', data={
            'mode': 'transaksi_dan_batch',
            'admin_password': 'salah',
            'confirm_phrase': 'RESET TRANSAKSI',
        }, follow_redirects=True)
        self.assertIn('Password Admin salah', r_bad_pass.get_data(as_text=True))

        r_bad_phrase = self.client.post('/auth/persiapan-tahun-baru', data={
            'mode': 'transaksi_dan_batch',
            'admin_password': 'RahasiaAdmin2027!',
            'confirm_phrase': 'SALAH',
        }, follow_redirects=True)
        self.assertIn('Frasa konfirmasi salah', r_bad_phrase.get_data(as_text=True))

        with self.app.app_context():
            self.assertEqual(BatchObat.query.count(), 1)

        r_ok = self.client.post('/auth/persiapan-tahun-baru', data={
            'mode': 'transaksi_dan_batch',
            'admin_password': 'RahasiaAdmin2027!',
            'confirm_phrase': 'RESET TRANSAKSI',
        }, follow_redirects=True)
        self.assertIn('Reset berhasil', r_ok.get_data(as_text=True))

        self.assertTrue(os.path.isdir(self.backup_dir))
        backups = [f for f in os.listdir(self.backup_dir) if f.endswith('.db')]
        self.assertEqual(len(backups), 1)

        with self.app.app_context():
            self.assertEqual(BatchObat.query.count(), 0)
            self.assertEqual(TransaksiMasuk.query.count(), 0)
            self.assertEqual(TransaksiMasukItem.query.count(), 0)
            self.assertEqual(LPLPO.query.count(), 0)
            self.assertEqual(LPLPOItem.query.count(), 0)
            self.assertEqual(Obat.query.count(), 1)
            self.assertEqual(Pegawai.query.count(), 1)
            self.assertEqual(SubUnit.query.count(), 1)
            self.assertEqual(User.query.count(), 2)


if __name__ == '__main__':
    unittest.main()
