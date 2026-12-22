import csv
import io
import json
from datetime import datetime, date

import openpyxl
from flask import Blueprint, render_template, request, redirect, url_for, flash, send_file

from app.models import db, Obat, BatchObat, OBAT_KATEGORI_LIST
from app.services.inventory import get_kartu_stok, tambah_stok_batch
from app.utils.excel_exporter import generate_saldo_awal_template

obat_bp = Blueprint('obat', __name__, url_prefix='/obat')


def _get_kategori_options():
    options = list(OBAT_KATEGORI_LIST)
    existing = db.session.query(Obat.kategori).distinct().all()
    for (kat,) in existing:
        if kat and kat not in options:
            options.append(kat)
    return options


def _parse_date_value(raw_val):
    if isinstance(raw_val, datetime):
        return raw_val.date()
    if isinstance(raw_val, date):
        return raw_val
    text = str(raw_val or '').strip()
    if not text:
        return None
    for fmt in ('%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y', '%Y/%m/%d'):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _parse_int(raw_val, default=0):
    if raw_val is None or str(raw_val).strip() == '':
        return default
    try:
        return int(float(str(raw_val).strip().replace(',', '')))
    except (ValueError, TypeError):
        return None


def _parse_float(raw_val, default=0.0):
    if raw_val is None or str(raw_val).strip() == '':
        return default
    try:
        return float(str(raw_val).strip().replace(',', ''))
    except (ValueError, TypeError):
        return None


def _normalize_row(row):
    return {str(k).strip().lower(): v for k, v in row.items() if k is not None}


def _parse_saldo_awal_rows(uploaded_file, raw_text):
    if uploaded_file and uploaded_file.filename:
        filename = uploaded_file.filename.lower()
        if filename.endswith('.xlsx'):
            wb = openpyxl.load_workbook(uploaded_file.stream, data_only=True)
            ws = wb.active
            rows_iter = ws.iter_rows(values_only=True)
            try:
                header_row = next(rows_iter)
            except StopIteration:
                return []
            headers = [str(h).strip().lower() if h is not None else '' for h in header_row]
            parsed = []
            for row_vals in rows_iter:
                if not any(v is not None and str(v).strip() != '' for v in row_vals):
                    continue
                row_dict = {headers[i]: row_vals[i] for i in range(len(headers)) if i < len(row_vals) and headers[i]}
                parsed.append(row_dict)
            return parsed
        content = uploaded_file.read().decode('utf-8-sig', errors='ignore')
    else:
        content = raw_text.lstrip('\ufeff')

    if not content.strip():
        return []

    if content.strip().startswith('[') or content.strip().startswith('{'):
        data = json.loads(content)
        if isinstance(data, dict):
            data = [data]
        return [_normalize_row(item) for item in data if isinstance(item, dict)]

    first_line = content.splitlines()[0] if content.splitlines() else ''
    delimiter = ';' if first_line.count(';') >= first_line.count(',') else ','
    reader = csv.DictReader(io.StringIO(content), delimiter=delimiter)
    return [_normalize_row(row) for row in reader]


@obat_bp.route('/')
def list_obat():
    page = request.args.get('page', 1, type=int)
    query = request.args.get('q', '').strip()
    kategori_filter = request.args.get('kategori', '').strip()

    obats_query = Obat.query

    if query:
        obats_query = obats_query.filter(
            (Obat.nama_obat.ilike(f'%{query}%')) |
            (Obat.kode_obat.ilike(f'%{query}%'))
        )

    if kategori_filter:
        obats_query = obats_query.filter(Obat.kategori == kategori_filter)

    pagination = obats_query.order_by(Obat.nama_obat.asc()).paginate(page=page, per_page=15, error_out=False)
    obats = pagination.items

    kategori_list = sorted({k[0] for k in db.session.query(Obat.kategori).distinct().all() if k[0]})

    return render_template('obat/list.html', obats=obats, pagination=pagination, query=query, kategori_list=kategori_list, selected_kategori=kategori_filter)


@obat_bp.route('/tambah', methods=['GET', 'POST'])
def tambah_obat():
    if request.method == 'POST':
        kode_obat = request.form.get('kode_obat', '').strip()
        nama_obat = request.form.get('nama_obat', '').strip()
        bentuk_sediaan = request.form.get('bentuk_sediaan', 'Tablet').strip()
        satuan = request.form.get('satuan', 'Tablet').strip()
        kategori = request.form.get('kategori', 'Obat Oral').strip()
        harga_satuan = float(request.form.get('harga_satuan', 0) or 0)
        stok_minimum = int(request.form.get('stok_minimum', 10) or 10)

        if not kode_obat or not nama_obat:
            flash('Kode obat dan nama obat wajib diisi.', 'danger')
            return redirect(url_for('obat.tambah_obat'))

        if Obat.query.filter_by(kode_obat=kode_obat).first():
            flash(f'Kode obat "{kode_obat}" sudah terdaftar.', 'warning')
            return redirect(url_for('obat.tambah_obat'))

        obat = Obat(
            kode_obat=kode_obat,
            nama_obat=nama_obat,
            bentuk_sediaan=bentuk_sediaan,
            satuan=satuan,
            kategori=kategori,
            harga_satuan=harga_satuan,
            stok_minimum=stok_minimum
        )
        db.session.add(obat)
        db.session.commit()
        flash(f'Obat "{nama_obat}" berhasil ditambahkan.', 'success')
        return redirect(url_for('obat.list_obat'))

    return render_template('obat/form.html', obat=None, kategori_options=_get_kategori_options())


@obat_bp.route('/<int:id>/edit', methods=['GET', 'POST'])
def edit_obat(id):
    obat = Obat.query.get_or_404(id)

    if request.method == 'POST':
        obat.kode_obat = request.form.get('kode_obat', '').strip()
        obat.nama_obat = request.form.get('nama_obat', '').strip()
        obat.bentuk_sediaan = request.form.get('bentuk_sediaan', 'Tablet').strip()
        obat.satuan = request.form.get('satuan', 'Tablet').strip()
        obat.kategori = request.form.get('kategori', 'Obat Oral').strip()
        obat.harga_satuan = float(request.form.get('harga_satuan', 0) or 0)
        obat.stok_minimum = int(request.form.get('stok_minimum', 10) or 10)

        db.session.commit()
        flash(f'Data obat "{obat.nama_obat}" berhasil diperbarui.', 'success')
        return redirect(url_for('obat.list_obat'))

    return render_template('obat/form.html', obat=obat, kategori_options=_get_kategori_options())


@obat_bp.route('/<int:id>')
def detail_obat(id):
    obat = Obat.query.get_or_404(id)
    batches = BatchObat.query.filter_by(obat_id=id).order_by(BatchObat.expired_date.asc()).all()

    selected_bulan = request.args.get('bulan', type=int)
    selected_tahun = request.args.get('tahun', type=int)
    if selected_bulan and not (1 <= selected_bulan <= 12):
        selected_bulan = None

    kartu_stok = get_kartu_stok(id, bulan=selected_bulan, tahun=selected_tahun)
    current_yr = date.today().year
    available_years = list(range(current_yr - 2, current_yr + 3))

    return render_template(
        'obat/detail.html',
        obat=obat,
        batches=batches,
        kartu_stok=kartu_stok,
        selected_bulan=selected_bulan,
        selected_tahun=selected_tahun,
        available_years=available_years,
    )


@obat_bp.route('/<int:id>/kartu-stok/print')
def print_kartu_stok(id):
    obat = Obat.query.get_or_404(id)
    selected_bulan = request.args.get('bulan', type=int)
    selected_tahun = request.args.get('tahun', type=int)
    if selected_bulan and not (1 <= selected_bulan <= 12):
        selected_bulan = None

    kartu_stok = get_kartu_stok(id, bulan=selected_bulan, tahun=selected_tahun)
    nama_bulan_list = [
        '', 'Januari', 'Februari', 'Maret', 'April', 'Mei', 'Juni',
        'Juli', 'Agustus', 'September', 'Oktober', 'November', 'Desember'
    ]
    periode_label = 'Semua Periode'
    if selected_bulan and selected_tahun:
        periode_label = f"{nama_bulan_list[selected_bulan]} {selected_tahun}"

    return render_template(
        'obat/kartu_stok_print.html',
        obat=obat,
        kartu_stok=kartu_stok,
        periode_label=periode_label,
        today=date.today(),
    )


@obat_bp.route('/import', methods=['GET', 'POST'])
def import_obat_bulk():
    if request.method == 'POST':
        raw_text = request.form.get('raw_data', '').strip()
        uploaded_file = request.files.get('file')

        content = ""
        if uploaded_file and uploaded_file.filename != '':
            content = uploaded_file.read().decode('utf-8-sig', errors='ignore')
        elif raw_text:
            content = raw_text.lstrip('\ufeff')

        if not content:
            flash('Harap masukkan teks CSV/JSON atau unggah file data obat.', 'danger')
            return redirect(url_for('obat.import_obat_bulk'))

        count = 0
        try:
            if content.strip().startswith('[') or content.strip().startswith('{'):
                items = json.loads(content)
                if isinstance(items, dict):
                    items = [items]
                for idx, item in enumerate(items, 1):
                    kode = item.get('kode') or item.get('kode_obat') or f"OBT-{idx:03d}"
                    nama = item.get('nama') or item.get('nama_obat')
                    if not nama:
                        continue

                    existing = Obat.query.filter_by(kode_obat=kode).first()
                    if not existing:
                        obat = Obat(
                            kode_obat=kode,
                            nama_obat=nama,
                            bentuk_sediaan=item.get('sediaan', item.get('bentuk_sediaan', 'Tablet')),
                            satuan=item.get('satuan', 'Tablet'),
                            kategori=item.get('kategori', 'Obat Oral'),
                            harga_satuan=float(item.get('harga', item.get('harga_satuan', 0)) or 0),
                            stok_minimum=int(item.get('min', item.get('stok_minimum', 10)) or 10)
                        )
                        db.session.add(obat)
                        count += 1
            else:
                delimiter = ';' if ';' in content else ','
                reader = csv.DictReader(io.StringIO(content), delimiter=delimiter)
                for idx, row in enumerate(reader, 1):
                    kode = row.get('kode') or row.get('kode_obat') or f"OBT-IMP-{idx:03d}"
                    nama = row.get('nama') or row.get('nama_obat')
                    if not nama:
                        continue

                    existing = Obat.query.filter_by(kode_obat=kode).first()
                    if not existing:
                        obat = Obat(
                            kode_obat=kode,
                            nama_obat=nama,
                            bentuk_sediaan=row.get('sediaan', row.get('bentuk_sediaan', 'Tablet')),
                            satuan=row.get('satuan', 'Tablet'),
                            kategori=row.get('kategori', 'Obat Oral'),
                            harga_satuan=float(row.get('harga', row.get('harga_satuan', 0)) or 0),
                            stok_minimum=int(row.get('min', row.get('stok_minimum', 10)) or 10)
                        )
                        db.session.add(obat)
                        count += 1

            db.session.commit()
            flash(f'Berhasil mengimpor {count} item obat baru secara masal!', 'success')
            return redirect(url_for('obat.list_obat'))
        except Exception as e:
            db.session.rollback()
            flash(f'Gagal mengimpor data: {str(e)}', 'danger')
            return redirect(url_for('obat.import_obat_bulk'))

    return render_template('obat/import.html')


@obat_bp.route('/template-saldo-awal')
def download_template_saldo_awal():
    buffer = generate_saldo_awal_template()
    return send_file(
        buffer,
        as_attachment=True,
        download_name='Template_Saldo_Awal_SIPOT.xlsx',
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )


@obat_bp.route('/import-saldo-awal', methods=['GET', 'POST'])
def import_saldo_awal():
    if request.method == 'POST':
        uploaded_file = request.files.get('file')
        raw_text = request.form.get('raw_data', '').strip()

        if (not uploaded_file or not uploaded_file.filename) and not raw_text:
            flash('Harap unggah file (.xlsx, .csv, .json) atau tempel data saldo awal.', 'danger')
            return redirect(url_for('obat.import_saldo_awal'))

        try:
            rows = _parse_saldo_awal_rows(uploaded_file, raw_text)
        except Exception as e:
            flash(f'Gagal membaca file/data saldo awal: {str(e)}', 'danger')
            return redirect(url_for('obat.import_saldo_awal'))

        if not rows:
            flash('Tidak ada baris data yang ditemukan pada file/teks tersebut.', 'warning')
            return redirect(url_for('obat.import_saldo_awal'))

        created_obat = 0
        updated_obat = 0
        batches_processed = 0
        skipped = []

        try:
            for idx, row in enumerate(rows, 1):
                kode = str(row.get('kode_obat') or row.get('kode') or '').strip()
                nama = str(row.get('nama_obat') or row.get('nama') or '').strip()
                if not kode or not nama:
                    skipped.append(f"Baris {idx}: kode_obat/nama_obat kosong")
                    continue

                bentuk_sediaan = str(row.get('bentuk_sediaan') or row.get('sediaan') or 'Tablet').strip() or 'Tablet'
                satuan = str(row.get('satuan') or 'Tablet').strip() or 'Tablet'
                kategori = str(row.get('kategori') or 'Obat Oral').strip() or 'Obat Oral'
                stok_min = _parse_int(row.get('stok_minimum', row.get('min')), default=10)
                if stok_min is None or stok_min < 0:
                    stok_min = 10
                harga = _parse_float(row.get('harga_satuan', row.get('harga')), default=0.0)
                if harga is None or harga < 0:
                    harga = 0.0
                stok_awal = _parse_int(row.get('stok_awal', row.get('stok', row.get('jumlah'))), default=0)
                if stok_awal is None or stok_awal < 0:
                    skipped.append(f"Baris {idx} ({kode}): nilai stok_awal tidak valid")
                    continue

                no_batch = str(row.get('no_batch') or '').strip()
                expired_date = _parse_date_value(row.get('expired_date') or row.get('ed'))
                if not expired_date and (stok_awal > 0 or no_batch):
                    expired_date = date(date.today().year + 2, 12, 31)
                sumber_dana = str(row.get('sumber_dana') or 'APBD').strip() or 'APBD'

                obat = Obat.query.filter_by(kode_obat=kode).first()
                if not obat:
                    obat = Obat(
                        kode_obat=kode,
                        nama_obat=nama,
                        bentuk_sediaan=bentuk_sediaan,
                        satuan=satuan,
                        kategori=kategori,
                        harga_satuan=harga,
                        stok_minimum=stok_min,
                    )
                    db.session.add(obat)
                    db.session.flush()
                    created_obat += 1
                else:
                    if harga > 0:
                        obat.harga_satuan = harga
                    if row.get('stok_minimum') is not None or row.get('min') is not None:
                        obat.stok_minimum = stok_min
                    updated_obat += 1

                if stok_awal > 0 or no_batch:
                    if not no_batch:
                        no_batch = f"SALDO-AWAL-{date.today().year}-{kode}"
                    tambah_stok_batch(
                        obat_id=obat.id,
                        no_batch=no_batch,
                        expired_date=expired_date,
                        jumlah=stok_awal,
                        harga=harga,
                        sumber_dana=sumber_dana,
                    )
                    batches_processed += 1

            db.session.commit()
            msg = (
                f'Impor Saldo Awal berhasil! Obat baru: {created_obat}, '
                f'Obat diperbarui: {updated_obat}, Batch saldo awal diproses: {batches_processed}.'
            )
            if skipped:
                msg += f' ({len(skipped)} baris dilewati: {", ".join(skipped[:3])})'
            flash(msg, 'success')
            return redirect(url_for('obat.list_obat'))
        except Exception as e:
            db.session.rollback()
            flash(f'Gagal menyimpan saldo awal: {str(e)}', 'danger')
            return redirect(url_for('obat.import_saldo_awal'))

    return render_template('obat/import_saldo_awal.html', kategori_list=OBAT_KATEGORI_LIST)


@obat_bp.route('/<int:id>/hapus', methods=['POST'])
def hapus_obat(id):
    obat = Obat.query.get_or_404(id)
    nama = obat.nama_obat
    db.session.delete(obat)
    db.session.commit()
    flash(f'Obat "{nama}" berhasil dihapus.', 'success')
    return redirect(url_for('obat.list_obat'))
