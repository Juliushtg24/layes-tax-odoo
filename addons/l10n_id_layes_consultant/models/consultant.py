# -*- coding: utf-8 -*-
"""Data kerja konsultan per klien (satu company = satu klien): bukti lapor SPT Masa dan catatan tim."""
from odoo import api, fields, models
from odoo.exceptions import ValidationError

OBLIGATION_CODES = [('ppn', 'PPN'), ('pph21', 'PPh 21'), ('pph23', 'PPh 23'), ('pph4_2', 'PPh 4(2)'),
                    ('pph25', 'PPh 25'), ('pph_final', 'PPh Final UMKM'), ('pph22', 'PPh 22'), ('pph15', 'PPh 15'),
                    ('pph26', 'PPh 26'), ('spt_tahunan', 'SPT Tahunan')]
# Hanya muncul di masa terakhir tahun buku. SPT Tahunan tetap tampil sampai tenggatnya selama belum dilapor.
YEAR_END_CODES = {'pph22', 'pph15', 'pph26'}
ANNUAL_CODE = 'spt_tahunan'


class TaxFiling(models.Model):
    """Satu SPT Masa yang sudah dilapor. Ada record = sudah lapor; status setor tetap dihitung dari buku besar."""
    _name = 'l10n_id_layes.tax.filing'
    _description = 'Lapor SPT Masa'
    _order = 'period desc, obligation'
    _rec_name = 'obligation'

    company_id = fields.Many2one('res.company', string='Klien', required=True, index=True,
                                 default=lambda self: self.env.company)
    period = fields.Date(string='Masa Pajak', required=True, help='Tanggal 1 bulan masa pajak.')
    obligation = fields.Selection(OBLIGATION_CODES, string='Jenis SPT', required=True)
    report_date = fields.Date(string='Tanggal Lapor', required=True, default=fields.Date.context_today)
    bpe_number = fields.Char(string='Nomor BPE / Tanda Terima')
    ntpn = fields.Char(string='NTPN', help='Nomor Transaksi Penerimaan Negara dari bukti setor.')
    payment_date = fields.Date(string='Tanggal Setor')
    note = fields.Text(string='Catatan')
    # res_model/res_id menunjuk ke record ini, jadi Odoo ikut menghapus lampiran saat record dihapus.
    attachment_id = fields.Many2one('ir.attachment', string='Bukti Lapor', ondelete='set null')

    _period_uniq = models.Constraint('unique(company_id, period, obligation)',
                                     'SPT masa ini sudah ditandai dilapor.')

    @api.constrains('period')
    def _check_period(self):
        if any(f.period.day != 1 for f in self):
            raise ValidationError('Masa pajak harus tanggal 1.')


class TaxPlan(models.Model):
    """Pajak yang ditangani untuk satu klien. once = hanya masa itu; selain itu berlaku mulai masa itu dan seterusnya,
    jadi mengubah daftar tidak menulis ulang masa yang sudah lewat."""
    _name = 'l10n_id_layes.tax.plan'
    _description = 'Pajak yang Ditangani'
    _order = 'period desc, once desc'
    _rec_name = 'codes'

    company_id = fields.Many2one('res.company', string='Klien', required=True, index=True, ondelete='cascade')
    period = fields.Date(string='Mulai Masa', required=True)
    once = fields.Boolean(string='Hanya Masa Ini')
    codes = fields.Char(string='Kode Pajak', help='Kode dipisah koma; kosong = tidak ada pajak.')

    _plan_uniq = models.Constraint('unique(company_id, period, once)', 'Daftar pajak masa ini sudah ada.')


class ClientNote(models.Model):
    _name = 'l10n_id_layes.client.note'
    _description = 'Catatan Klien'
    _order = 'pinned desc, create_date desc, id desc'
    _rec_name = 'body'

    company_id = fields.Many2one('res.company', string='Klien', required=True, index=True,
                                 default=lambda self: self.env.company)
    body = fields.Text(string='Catatan', required=True)
    pinned = fields.Boolean(string='Disematkan')


class ResCompany(models.Model):
    _inherit = 'res.company'

    l10n_id_layes_filing_since = fields.Date(
        string='Lapor SPT Dipantau Sejak',
        help='Masa pertama yang lapor SPT Masa-nya dicatat di aplikasi konsultan (tanggal 1). Masa sebelumnya '
             'tidak dihitung terlambat lapor, karena lapornya tidak dicatat di sini.')

    def _l10n_id_layes_year_end(self, start):
        """Awal masa terakhir tahun buku yang sudah berakhir (atau berakhir di masa ini) per masa `start`."""
        month = int(self.fiscalyear_last_month or 12)
        return start.replace(year=start.year - (start.month < month), month=month)

    def _l10n_id_layes_tax_codes(self, start):
        """Kode pajak yang ditangani di masa yang dimulai `start` (tanpa SPT Tahunan masa lain, lihat controller)."""
        self.ensure_one()
        plans = self.env['l10n_id_layes.tax.plan'].search(
            [('company_id', '=', self.id), ('period', '<=', start)], order='period desc, once desc')
        pkp = set() if self.l10n_id_pkp else {'ppn'}
        exact = plans.filtered(lambda p: p.once and p.period == start)
        if exact:  # pilihan satu masa dipakai apa adanya, termasuk pajak akhir tahun
            return set(filter(None, (exact.codes or '').split(','))) - pkp
        codes = self._l10n_id_layes_recurring_codes(plans)
        if start != self._l10n_id_layes_year_end(start):
            codes -= YEAR_END_CODES
        return codes - pkp

    def _l10n_id_layes_recurring_codes(self, plans):
        base = plans.filtered(lambda p: not p.once)[:1]
        if base:
            return set(filter(None, (base.codes or '').split(',')))
        return {'ppn', 'pph21', 'pph23', 'pph4_2'} | (
            {ANNUAL_CODE} if 'annual' in self._l10n_id_layes_services() else set())
