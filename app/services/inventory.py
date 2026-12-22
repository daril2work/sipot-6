from app.models import (
    db, BatchObat, Obat, TransaksiMasuk, TransaksiMasukItem,
    TransaksiKeluar, TransaksiKeluarItem, SubUnit, PenyesuaianStok
)
from datetime import date, datetime

def process_pengeluaran_fefo(obat_id, jumlah_dibutuhkan):
    """
    Mengeluarkan stok obat berdasarkan prinsip FEFO (First Expired First Out).
    Mengembalikan list of dict [{'batch': batch_obj, 'jumlah': qty_diambil}]
    """
    obat = Obat.query.get(obat_id)
    if not obat:
        raise ValueError(f"Obat dengan ID {obat_id} tidak ditemukan.")

    if obat.total_stok < jumlah_dibutuhkan:
        raise ValueError(f"Stok obat '{obat.nama_obat}' tidak mencukupi. Tersedia: {obat.total_stok}, Dibutuhkan: {jumlah_dibutuhkan}")

    # Ambil batch aktif yang memiliki stok > 0, diurutkan dari Expired Date terdekat
    batches = BatchObat.query.filter(
        BatchObat.obat_id == obat_id,
        BatchObat.stok_sekarang > 0
    ).order_by(BatchObat.expired_date.asc()).all()

    sisa_kebutuhan = jumlah_dibutuhkan
    alokasi = []

    for batch in batches:
        if sisa_kebutuhan <= 0:
            break

        if batch.stok_sekarang >= sisa_kebutuhan:
            batch.stok_sekarang -= sisa_kebutuhan
            alokasi.append({
                'batch_id': batch.id,
                'batch': batch,
                'jumlah': sisa_kebutuhan
            })
            sisa_kebutuhan = 0
        else:
            diambil = batch.stok_sekarang
            sisa_kebutuhan -= diambil
            batch.stok_sekarang = 0
            alokasi.append({
                'batch_id': batch.id,
                'batch': batch,
                'jumlah': diambil
            })

    return alokasi

def tambah_stok_batch(obat_id, no_batch, expired_date, jumlah, harga=0.0, sumber_dana='APBD'):
    """
    Menambah stok batch obat baru atau memperbarui batch yang sudah ada.
    """
    batch = BatchObat.query.filter_by(obat_id=obat_id, no_batch=no_batch).first()
    
    if batch:
        batch.stok_sekarang += jumlah
        batch.stok_awal += jumlah
        if expired_date:
            batch.expired_date = expired_date
        if harga and float(harga) > 0:
            batch.harga_batch = float(harga)
    else:
        batch = BatchObat(
            obat_id=obat_id,
            no_batch=no_batch,
            expired_date=expired_date,
            stok_awal=jumlah,
            stok_sekarang=jumlah,
            harga_batch=harga,
            sumber_dana=sumber_dana
        )
        db.session.add(batch)

    return batch


def get_kartu_stok(obat_id, bulan=None, tahun=None):
    """
    Menghasilkan Kartu Stok (riwayat mutasi kronologis) untuk satu obat.
    Mendukung filter opsional bulan & tahun serta menjaga saldo akhir == obat.total_stok.
    """
    obat = Obat.query.get(obat_id)
    if not obat:
        return None

    events = []

    masuk_items = db.session.query(TransaksiMasukItem, TransaksiMasuk, BatchObat).join(
        TransaksiMasuk, TransaksiMasukItem.transaksi_masuk_id == TransaksiMasuk.id
    ).join(
        BatchObat, TransaksiMasukItem.batch_id == BatchObat.id
    ).filter(
        TransaksiMasukItem.obat_id == obat_id
    ).all()

    for item, trx, batch in masuk_items:
        events.append({
            'event_id': item.id,
            'sort_order': 1,
            'tanggal': trx.tanggal_terima,
            'created_at': trx.created_at or datetime.min,
            'jenis': 'Masuk',
            'no_dokumen': trx.no_sbbk,
            'uraian': f"Penerimaan - {trx.sumber_penerimaan}",
            'no_batch': batch.no_batch,
            'expired_date': batch.expired_date,
            'masuk': int(item.jumlah),
            'keluar': 0,
            'delta': int(item.jumlah),
            'keterangan': trx.keterangan or '',
        })

    keluar_items = db.session.query(TransaksiKeluarItem, TransaksiKeluar, SubUnit, BatchObat).join(
        TransaksiKeluar, TransaksiKeluarItem.transaksi_keluar_id == TransaksiKeluar.id
    ).join(
        SubUnit, TransaksiKeluar.subunit_id == SubUnit.id
    ).join(
        BatchObat, TransaksiKeluarItem.batch_id == BatchObat.id
    ).filter(
        TransaksiKeluarItem.obat_id == obat_id
    ).all()

    for item, trx, subunit, batch in keluar_items:
        events.append({
            'event_id': item.id,
            'sort_order': 2,
            'tanggal': trx.tanggal_keluar,
            'created_at': trx.created_at or datetime.min,
            'jenis': 'Keluar',
            'no_dokumen': trx.no_penyerahan,
            'uraian': f"Distribusi ke {subunit.nama_subunit}",
            'no_batch': batch.no_batch,
            'expired_date': batch.expired_date,
            'masuk': 0,
            'keluar': int(item.jumlah),
            'delta': -int(item.jumlah),
            'keterangan': trx.keterangan or '',
        })

    penyesuaian_items = db.session.query(PenyesuaianStok, BatchObat).join(
        BatchObat, PenyesuaianStok.batch_id == BatchObat.id
    ).filter(
        PenyesuaianStok.obat_id == obat_id
    ).all()

    for p, batch in penyesuaian_items:
        is_add = p.jenis_penyesuaian == 'Penambahan'
        qty = int(p.jumlah_penyesuaian)
        events.append({
            'event_id': p.id,
            'sort_order': 3,
            'tanggal': p.tanggal_penyesuaian,
            'created_at': p.created_at or datetime.min,
            'jenis': 'Penyesuaian (+)' if is_add else 'Penyesuaian (-)',
            'no_dokumen': f"ADJ-{p.id:04d}",
            'uraian': f"Penyesuaian ({p.kategori_alasan})",
            'no_batch': batch.no_batch,
            'expired_date': batch.expired_date,
            'masuk': qty if is_add else 0,
            'keluar': 0 if is_add else qty,
            'delta': qty if is_add else -qty,
            'keterangan': p.keterangan or '',
        })

    events.sort(key=lambda e: (e['tanggal'], e['created_at'], e['sort_order'], e['event_id']))

    total_delta = sum(e['delta'] for e in events)
    opening_balance_all = max(0, int(obat.total_stok) - total_delta)

    running = opening_balance_all
    for e in events:
        running += e['delta']
        e['saldo'] = running

    if bulan and tahun:
        period_start = date(int(tahun), int(bulan), 1)
        prior_events = [e for e in events if e['tanggal'] < period_start]
        saldo_awal = prior_events[-1]['saldo'] if prior_events else opening_balance_all
        rows = [e for e in events if e['tanggal'].month == int(bulan) and e['tanggal'].year == int(tahun)]
    else:
        saldo_awal = opening_balance_all
        rows = events

    total_masuk = sum(r['masuk'] for r in rows)
    total_keluar = sum(r['keluar'] for r in rows)
    saldo_akhir = rows[-1]['saldo'] if rows else saldo_awal

    return {
        'saldo_awal': saldo_awal,
        'rows': rows,
        'total_masuk': total_masuk,
        'total_keluar': total_keluar,
        'saldo_akhir': saldo_akhir,
    }
