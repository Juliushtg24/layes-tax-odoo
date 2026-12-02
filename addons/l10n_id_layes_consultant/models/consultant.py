# -*- coding: utf-8 -*-
"""Data kerja konsultan per klien (satu company = satu klien): bukti lapor SPT Masa dan catatan tim."""
from odoo import api, fields, models
from odoo.exceptions import ValidationError

OBLIGATION_CODES = [('ppn', 'PPN'), ('pph21', 'PPh 21'), ('pph23', 'PPh 23'), ('pph4_2', 'PPh 4(2)')]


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
