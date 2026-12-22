import os
import sqlite3
from datetime import datetime
from flask import Blueprint, render_template, request, redirect, url_for, flash, session, current_app
from app.models import (
    db, User, SubUnit, Obat, BatchObat, Pegawai,
    TransaksiMasuk, TransaksiMasukItem,
    TransaksiKeluar, TransaksiKeluarItem,
    PenyesuaianStok, StokOpname, StokOpnameItem,
    PermintaanObat, PermintaanObatItem,
    LPLPO, LPLPOItem,
)

auth_bp = Blueprint('auth', __name__, url_prefix='/auth')


def _get_sqlite_db_path():
    uri = current_app.config.get('SQLALCHEMY_DATABASE_URI', '')
    if not uri.startswith('sqlite:///'):
        return None
    db_path = uri[len('sqlite:///'):]
    if not db_path or db_path == ':memory:':
        return None
    return db_path


def _backup_sqlite_db():
    db_path = _get_sqlite_db_path()
    if not db_path or not os.path.exists(db_path):
        return None

    backup_dir = current_app.config.get('BACKUP_DIR') or os.path.join(current_app.root_path, '..', 'backups')
    os.makedirs(backup_dir, exist_ok=True)
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    filename = f'farmasi_lplpo_backup_{timestamp}.db'
    backup_path = os.path.join(backup_dir, filename)

    db.session.flush()
    src = sqlite3.connect(db_path)
    dst = sqlite3.connect(backup_path)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()

    return filename


def _list_backups():
    backup_dir = current_app.config.get('BACKUP_DIR') or os.path.join(current_app.root_path, '..', 'backups')
    if not os.path.isdir(backup_dir):
        return []
    files = []
    for name in sorted(os.listdir(backup_dir), reverse=True):
        if name.endswith('.db'):
            full = os.path.join(backup_dir, name)
            if os.path.isfile(full):
                stat = os.stat(full)
                files.append({
                    'name': name,
                    'size_kb': round(stat.st_size / 1024, 1),
                    'modified': datetime.fromtimestamp(stat.st_mtime).strftime('%d-%m-%Y %H:%M:%S'),
                })
    return files[:20]


@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if 'user_id' in session:
        if session.get('role') == 'Admin':
            return redirect(url_for('dashboard.index'))
        else:
            return redirect(url_for('auth.unit_dashboard'))

    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '').strip()

        user = User.query.filter_by(username=username).first()

        if user and user.check_password(password):
            session.clear()
            session['user_id'] = user.id
            session['username'] = user.username
            session['role'] = user.role
            session['nama_lengkap'] = user.nama_lengkap or user.username
            session['subunit_id'] = user.subunit_id
            session['subunit_nama'] = user.subunit.nama_subunit if user.subunit else 'Gudang Farmasi Utama'

            flash(f'Selamat datang kembali, {session["nama_lengkap"]}!', 'success')

            if user.role == 'Admin':
                return redirect(url_for('dashboard.index'))
            else:
                return redirect(url_for('auth.unit_dashboard'))
        else:
            flash('Username atau password salah. Silakan coba lagi.', 'danger')

    return render_template('auth/login.html')


@auth_bp.route('/logout')
def logout():
    session.clear()
    flash('Anda telah berhasil keluar dari sistem.', 'info')
    return redirect(url_for('auth.login'))


@auth_bp.route('/switch-account/<username>')
def switch_account(username):
    if not current_app.config.get('ALLOW_QUICK_SWITCH'):
        flash('Fitur Alih Peran dinonaktifkan pada mode produksi.', 'warning')
        if session.get('role') == 'Admin':
            return redirect(url_for('dashboard.index'))
        return redirect(url_for('auth.unit_dashboard'))

    original_admin_id = session.get('original_admin_id')
    if session.get('role') != 'Admin' and not original_admin_id:
        flash('Anda tidak memiliki izin untuk menggunakan fitur Alih Peran.', 'danger')
        return redirect(url_for('auth.unit_dashboard'))

    user = User.query.filter_by(username=username).first()
    if user:
        if session.get('role') == 'Admin' and user.id != session.get('user_id'):
            session['original_admin_id'] = session.get('user_id')
        elif original_admin_id and user.id == original_admin_id:
            session.pop('original_admin_id', None)

        session['user_id'] = user.id
        session['username'] = user.username
        session['role'] = user.role
        session['nama_lengkap'] = user.nama_lengkap or user.username
        session['subunit_id'] = user.subunit_id
        session['subunit_nama'] = user.subunit.nama_subunit if user.subunit else 'Gudang Farmasi Utama'

        flash(f'Berhasil beralih ke akun {session["nama_lengkap"]} ({session["subunit_nama"]}).', 'info')

        if user.role == 'Admin':
            return redirect(url_for('dashboard.index'))
        else:
            return redirect(url_for('auth.unit_dashboard'))

    flash('Akun pengguna tidak ditemukan.', 'danger')
    return redirect(request.referrer or url_for('dashboard.index'))


@auth_bp.route('/unit-dashboard')
def unit_dashboard():
    if 'user_id' not in session:
        flash('Silakan login terlebih dahulu.', 'warning')
        return redirect(url_for('auth.login'))

    role = session.get('role')
    subunit_id = session.get('subunit_id')

    if role == 'Admin':
        return redirect(url_for('dashboard.index'))

    subunit = SubUnit.query.get(subunit_id) if subunit_id else None
    if not subunit:
        flash('Akun Anda belum ditautkan ke Sub-Unit. Hubungi Admin Farmasi.', 'warning')
        return redirect(url_for('auth.change_password'))

    transaksi_list = TransaksiKeluar.query.filter_by(subunit_id=subunit_id).order_by(TransaksiKeluar.tanggal_keluar.desc()).all()
    total_transaksi = len(transaksi_list)
    total_item_diterima = sum(len(t.items) for t in transaksi_list)

    return render_template(
        'auth/unit_dashboard.html',
        subunit=subunit,
        transaksi_list=transaksi_list,
        total_transaksi=total_transaksi,
        total_item_diterima=total_item_diterima,
    )


@auth_bp.route('/ganti-password', methods=['GET', 'POST'])
def change_password():
    user = User.query.get(session.get('user_id'))
    if not user:
        session.clear()
        return redirect(url_for('auth.login'))

    if request.method == 'POST':
        old_password = request.form.get('old_password', '')
        new_password = request.form.get('new_password', '')
        confirm_password = request.form.get('confirm_password', '')

        if not user.check_password(old_password):
            flash('Password lama tidak sesuai.', 'danger')
            return redirect(url_for('auth.change_password'))

        if len(new_password) < 6:
            flash('Password baru minimal 6 karakter.', 'danger')
            return redirect(url_for('auth.change_password'))

        if new_password != confirm_password:
            flash('Konfirmasi password baru tidak cocok.', 'danger')
            return redirect(url_for('auth.change_password'))

        user.set_password(new_password)
        db.session.commit()
        flash('Password Anda berhasil diperbarui.', 'success')

        if user.role == 'Admin':
            return redirect(url_for('dashboard.index'))
        return redirect(url_for('auth.unit_dashboard'))

    return render_template('auth/change_password.html', current_user=user)


# ---- MANAJEMEN USER (ADMIN ONLY via RBAC guard) ----
@auth_bp.route('/users')
def manage_users():
    users = User.query.order_by(User.role.asc(), User.username.asc()).all()
    subunits = SubUnit.query.order_by(SubUnit.nama_subunit.asc()).all()
    return render_template('auth/users.html', users=users, subunits=subunits)


@auth_bp.route('/users/tambah', methods=['POST'])
def tambah_user():
    username = request.form.get('username', '').strip()
    nama_lengkap = request.form.get('nama_lengkap', '').strip()
    password = request.form.get('password', '')
    role = request.form.get('role', 'SubUnit').strip()
    subunit_id_raw = request.form.get('subunit_id', '').strip()
    telegram_chat_id = request.form.get('telegram_chat_id', '').strip() or None

    if not username or not password:
        flash('Username dan password wajib diisi.', 'danger')
        return redirect(url_for('auth.manage_users'))

    if len(password) < 6:
        flash('Password minimal 6 karakter.', 'danger')
        return redirect(url_for('auth.manage_users'))

    if role not in ('Admin', 'SubUnit'):
        flash('Peran tidak valid.', 'danger')
        return redirect(url_for('auth.manage_users'))

    if User.query.filter_by(username=username).first():
        flash(f'Username "{username}" sudah digunakan.', 'warning')
        return redirect(url_for('auth.manage_users'))

    subunit_id = None
    if role == 'SubUnit':
        if subunit_id_raw:
            try:
                subunit_id = int(subunit_id_raw)
            except ValueError:
                subunit_id = None
        if not subunit_id or not SubUnit.query.get(subunit_id):
            flash('Akun Sub-Unit wajib ditautkan ke salah satu Sub-Unit/Poli.', 'danger')
            return redirect(url_for('auth.manage_users'))

    new_user = User(
        username=username,
        nama_lengkap=nama_lengkap or username,
        role=role,
        subunit_id=subunit_id,
        telegram_chat_id=telegram_chat_id,
    )
    new_user.set_password(password)
    db.session.add(new_user)
    db.session.commit()
    flash(f'Akun "{username}" ({role}) berhasil dibuat.', 'success')
    return redirect(url_for('auth.manage_users'))


@auth_bp.route('/users/<int:id>/edit', methods=['POST'])
def edit_user(id):
    user = User.query.get_or_404(id)
    nama_lengkap = request.form.get('nama_lengkap', '').strip()
    role = request.form.get('role', user.role).strip()
    subunit_id_raw = request.form.get('subunit_id', '').strip()
    telegram_chat_id = request.form.get('telegram_chat_id', '').strip() or None

    if role not in ('Admin', 'SubUnit'):
        flash('Peran tidak valid.', 'danger')
        return redirect(url_for('auth.manage_users'))

    if user.id == session.get('user_id') and role != 'Admin':
        flash('Tidak dapat menurunkan peran akun Admin yang sedang aktif.', 'warning')
        return redirect(url_for('auth.manage_users'))

    subunit_id = None
    if role == 'SubUnit':
        if subunit_id_raw:
            try:
                subunit_id = int(subunit_id_raw)
            except ValueError:
                subunit_id = None
        if not subunit_id or not SubUnit.query.get(subunit_id):
            flash('Akun Sub-Unit wajib ditautkan ke salah satu Sub-Unit/Poli.', 'danger')
            return redirect(url_for('auth.manage_users'))

    user.nama_lengkap = nama_lengkap or user.username
    user.role = role
    user.subunit_id = subunit_id
    user.telegram_chat_id = telegram_chat_id
    db.session.commit()

    if user.id == session.get('user_id'):
        session['nama_lengkap'] = user.nama_lengkap

    flash(f'Akun "{user.username}" berhasil diperbarui.', 'success')
    return redirect(url_for('auth.manage_users'))


@auth_bp.route('/users/<int:id>/reset-password', methods=['POST'])
def reset_user_password(id):
    user = User.query.get_or_404(id)
    new_password = request.form.get('new_password', '')

    if len(new_password) < 6:
        flash('Password baru minimal 6 karakter.', 'danger')
        return redirect(url_for('auth.manage_users'))

    user.set_password(new_password)
    db.session.commit()
    flash(f'Password untuk akun "{user.username}" berhasil direset.', 'success')
    return redirect(url_for('auth.manage_users'))


@auth_bp.route('/users/<int:id>/hapus', methods=['POST'])
def hapus_user(id):
    if id == session.get('user_id'):
        flash('Anda tidak dapat menghapus akun yang sedang digunakan login.', 'warning')
        return redirect(url_for('auth.manage_users'))

    user = User.query.get_or_404(id)
    username = user.username
    db.session.delete(user)
    db.session.commit()
    flash(f'Akun "{username}" berhasil dihapus.', 'success')
    return redirect(url_for('auth.manage_users'))


# ---- PERSIAPAN TAHUN BARU / RESET DATA UJI COBA (ADMIN ONLY) ----
@auth_bp.route('/persiapan-tahun-baru', methods=['GET', 'POST'])
def persiapan_tahun_baru():
    if request.method == 'POST':
        current_user = User.query.get(session.get('user_id'))
        admin_password = request.form.get('admin_password', '')
        mode = request.form.get('mode', '').strip()
        confirm_phrase = request.form.get('confirm_phrase', '').strip()

        if not current_user or not current_user.check_password(admin_password):
            flash('Password Admin salah. Proses reset dibatalkan.', 'danger')
            return redirect(url_for('auth.persiapan_tahun_baru'))

        expected_phrases = {
            'transaksi_dan_batch': 'RESET TRANSAKSI',
            'obat_dan_transaksi': 'RESET OBAT DAN TRANSAKSI',
        }
        if mode not in expected_phrases:
            flash('Mode reset tidak valid.', 'danger')
            return redirect(url_for('auth.persiapan_tahun_baru'))

        if confirm_phrase != expected_phrases[mode]:
            flash(f'Frasa konfirmasi salah. Ketik persis: {expected_phrases[mode]}', 'danger')
            return redirect(url_for('auth.persiapan_tahun_baru'))

        try:
            backup_name = _backup_sqlite_db()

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

            if mode == 'obat_dan_transaksi':
                Obat.query.delete()
                label = 'seluruh data obat, batch, transaksi, stok opname, permintaan, dan LPLPO'
            else:
                label = 'seluruh batch dan transaksi (Master Obat tetap disimpan)'

            db.session.commit()
            backup_info = f' Backup otomatis tersimpan: {backup_name}.' if backup_name else ''
            flash(f'Reset berhasil! {label.capitalize()} telah dibersihkan.{backup_info}', 'success')
        except Exception as e:
            db.session.rollback()
            flash(f'Gagal melakukan reset data: {str(e)}', 'danger')

        return redirect(url_for('auth.persiapan_tahun_baru'))

    counts = {
        'obat': Obat.query.count(),
        'batch': BatchObat.query.count(),
        'subunit': SubUnit.query.count(),
        'pegawai': Pegawai.query.count(),
        'user': User.query.count(),
        'masuk': TransaksiMasuk.query.count(),
        'keluar': TransaksiKeluar.query.count(),
        'penyesuaian': PenyesuaianStok.query.count(),
        'opname': StokOpname.query.count(),
        'permintaan': PermintaanObat.query.count(),
        'lplpo': LPLPO.query.count(),
    }
    backups = _list_backups()
    return render_template('auth/persiapan_tahun_baru.html', counts=counts, backups=backups)
