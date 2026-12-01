# -*- coding: utf-8 -*-
# Aset tetap seperti sheet "FA Register" + "FA Jurnal" Excel (Community tidak punya account_asset).
from dateutil.relativedelta import relativedelta

from odoo import Command, api, fields, models
from odoo.exceptions import UserError, ValidationError

# Akun akumulasi & biaya penyusutan default per akun aset (FA Register kolom AB/AC)
DEFAULT_ACCOUNTS = {
    '15000-00': ('16000-00', '64000-00'),
    '15200-00': ('16200-00', '64020-00'),
    '15300-00': ('16300-00', '64040-00'),
    '15400-00': ('16400-00', '64050-00'),
}
# Kelompok harta fiskal (UU PPh Pasal 11): masa manfaat dalam tahun. Bangunan hanya boleh garis lurus.
FISCAL_GROUPS = [
    ('kelompok_1', 'Kelompok 1 (4 tahun)'), ('kelompok_2', 'Kelompok 2 (8 tahun)'),
    ('kelompok_3', 'Kelompok 3 (16 tahun)'), ('kelompok_4', 'Kelompok 4 (20 tahun)'),
    ('bangunan_permanen', 'Bangunan Permanen (20 tahun)'),
    ('bangunan_tidak_permanen', 'Bangunan Tidak Permanen (10 tahun)'),
]
FISCAL_LIFE = {'kelompok_1': 4, 'kelompok_2': 8, 'kelompok_3': 16, 'kelompok_4': 20,
               'bangunan_permanen': 20, 'bangunan_tidak_permanen': 10}


class Asset(models.Model):
    _name = 'l10n_id_layes.asset'
    _description = 'Aset Tetap'
    _inherit = ['analytic.mixin']
    _order = 'acquisition_date desc, id desc'

    name = fields.Char(string='Nama Aktiva', required=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related='company_id.currency_id')
    state = fields.Selection(
        [('draft', 'Draft'), ('running', 'Berjalan'), ('closed', 'Habis Disusutkan'), ('disposed', 'Dilepas')],
        default='draft', required=True, readonly=True, copy=False)
    acquisition_date = fields.Date(string='Tanggal Perolehan', required=True)
    depreciation_start_date = fields.Date(
        string='Mulai Disusutkan', required=True, help='Bulan ini ikut disusutkan, seperti di FA Register Excel.')
    value = fields.Monetary(string='Harga Perolehan', required=True)
    salvage_value = fields.Monetary(string='Nilai Residu')
    method = fields.Selection(
        [('linear', 'Garis Lurus'), ('degressive', 'Saldo Menurun')], string='Metode', required=True,
        default='linear', help='Saldo Menurun: 2 x tarif garis lurus dari nilai buku awal tahun; '
                               'sisa nilai buku disusutkan di bulan terakhir masa manfaat.')
    useful_life = fields.Integer(string='Masa Manfaat (Tahun)', required=True, default=4)
    opening_accumulated = fields.Monetary(
        string='Akumulasi Penyusutan Awal',
        help='Penyusutan sebelum memakai Odoo (dari Excel). Bulan-bulan yang tercakup tidak diposting lagi.')
    account_asset_id = fields.Many2one('account.account', string='Akun Aset', required=True,
                                       domain="[('account_type', '=', 'asset_fixed')]")
    account_depreciation_id = fields.Many2one('account.account', string='Akun Akumulasi Penyusutan',
                                              required=True, domain="[('account_type', '=', 'asset_fixed')]")
    account_expense_id = fields.Many2one('account.account', string='Akun Biaya Penyusutan', required=True,
                                         domain="[('internal_group', '=', 'expense')]")
    account_disposal_id = fields.Many2one(
        'account.account', string='Akun Laba/Rugi Pelepasan',
        default=lambda self: self.env['account.chart.template'].ref('id_layes_75025_00', raise_if_not_found=False))
    journal_id = fields.Many2one(
        'account.journal', string='Jurnal', required=True, domain="[('type', '=', 'general')]",
        default=lambda self: self.env['account.journal'].search(
            [('company_id', '=', self.env.company.id), ('type', '=', 'general')], limit=1))
    line_ids = fields.One2many('l10n_id_layes.asset.line', 'asset_id', string='Jadwal Penyusutan')
    accumulated = fields.Monetary(string='Akumulasi Penyusutan', compute='_compute_amounts', store=True)
    book_value = fields.Monetary(string='Nilai Buku', compute='_compute_amounts', store=True)
    disposal_date = fields.Date(string='Tanggal Pelepasan', copy=False)
    disposal_move_id = fields.Many2one('account.move', string='Jurnal Pelepasan', readonly=True, copy=False)
    fiscal_group = fields.Selection(
        FISCAL_GROUPS, string='Kelompok Harta (Fiskal)',
        help='Untuk koreksi fiskal & lampiran SPT. Saat Draft, mengisi masa manfaat sesuai UU PPh Pasal 11.')
    invoice_line_id = fields.Many2one('account.move.line', string='Baris Tagihan', readonly=True, copy=False,
                                      index='btree_not_null')
    invoice_id = fields.Many2one(related='invoice_line_id.move_id', string='Tagihan Pembelian')

    @api.depends('value', 'opening_accumulated', 'state', 'line_ids.amount', 'line_ids.move_id.state')
    def _compute_amounts(self):
        for asset in self:
            posted = asset.line_ids.filtered(lambda l: l.move_id.state == 'posted')
            asset.accumulated = asset.opening_accumulated + sum(posted.mapped('amount'))
            asset.book_value = 0.0 if asset.state == 'disposed' else asset.value - asset.accumulated

    @api.constrains('useful_life', 'value', 'salvage_value', 'opening_accumulated')
    def _check_amounts(self):
        for asset in self:
            if asset.useful_life < 1:
                raise ValidationError('Masa manfaat minimal 1 tahun.')
            if not 0 <= asset.salvage_value + asset.opening_accumulated <= asset.value:
                raise ValidationError('Nilai residu + akumulasi awal tidak boleh melebihi harga perolehan.')

    @api.model
    def _default_accounts(self, account):
        """Akun akumulasi & biaya untuk akun aset (kosong jika akun tidak disusutkan, mis. Tanah)."""
        codes = DEFAULT_ACCOUNTS.get(account.code)
        if not codes:
            return {}
        Account = self.env['account.account'].with_company(account.company_ids[:1])
        return {'account_depreciation_id': Account.search([('code', '=', codes[0])], limit=1).id,
                'account_expense_id': Account.search([('code', '=', codes[1])], limit=1).id}

    @api.onchange('account_asset_id')
    def _onchange_account_asset_id(self):
        self.update(self._default_accounts(self.account_asset_id))

    @api.onchange('acquisition_date')
    def _onchange_acquisition_date(self):
        if self.acquisition_date and not self.depreciation_start_date:
            self.depreciation_start_date = self.acquisition_date + relativedelta(months=1, day=1)

    @api.onchange('fiscal_group')
    def _onchange_fiscal_group(self):
        if self.fiscal_group and self.state == 'draft':
            self.useful_life = FISCAL_LIFE[self.fiscal_group]
            if self.fiscal_group.startswith('bangunan'):
                self.method = 'linear'

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft(self):
        if any(asset.state != 'draft' for asset in self):
            raise UserError('Hanya aset Draft yang bisa dihapus. Aset yang sudah berjalan dilepas lewat Pelepasan.')

    # ------------------------------------------------------------------
    def _schedule(self):
        """[(akhir bulan, jumlah)] sepanjang masa manfaat, rumus FA Register Excel."""
        self.ensure_one()
        base = self.value - self.salvage_value
        months = self.useful_life * 12
        start = self.depreciation_start_date.replace(day=1)
        done, monthly, out = 0.0, 0.0, []
        for i in range(months):
            date = start + relativedelta(months=i + 1, days=-1)
            if self.method == 'linear':
                monthly = base / months
            elif i == 0 or date.month == 1:
                monthly = (base - done) * 2 / self.useful_life / 12
            # bulan terakhir mengambil sisa (pembulatan / sisa nilai buku Saldo Menurun)
            amount = self.currency_id.round(base - done if i == months - 1 else min(monthly, base - done))
            if amount > 0:
                out.append((date, amount))
                done += amount
        return out

    def action_confirm(self):
        for asset in self.filtered(lambda a: a.state == 'draft'):
            todo, vals = asset.opening_accumulated, []
            for date, amount in asset._schedule():
                skip = min(todo, amount)  # bulan yang sudah tercakup akumulasi awal (migrasi)
                todo -= skip
                if not asset.currency_id.is_zero(amount - skip):
                    vals.append({'asset_id': asset.id, 'date': date, 'amount': amount - skip})
            self.env['l10n_id_layes.asset.line'].create(vals)
            asset.state = 'running' if vals else 'closed'
        # susulkan penyusutan bulan-bulan yang sudah lewat
        self.line_ids.filtered(lambda l: l.date <= fields.Date.context_today(self))._post()

    def action_draft(self):
        if self.line_ids.move_id:
            raise UserError('Sudah ada jurnal penyusutan. Hapus jurnalnya dulu sebelum kembali ke Draft.')
        self.line_ids.unlink()
        self.state = 'draft'

    def action_dispose(self):
        """Pelepasan/penjualan: Dr Akumulasi, Dr Laba/Rugi Pelepasan (nilai buku); Cr Aset.
        Hasil penjualan dicatat lewat invoice dengan akun yang sama (75025-00), sehingga selisihnya laba/rugi."""
        for asset in self:
            if not asset.disposal_date or not asset.account_disposal_id:
                raise UserError('Isi Tanggal Pelepasan dan Akun Laba/Rugi Pelepasan dulu.')
            if any(l.move_id and l.date > asset.disposal_date for l in asset.line_ids):
                raise UserError('Sudah ada penyusutan terposting setelah tanggal pelepasan. Hapus jurnalnya dulu.')
            pending = asset.line_ids.filtered(lambda l: not l.move_id)
            pending.filtered(lambda l: l.date <= asset.disposal_date)._post()
            pending.filtered(lambda l: not l.move_id).unlink()
            accumulated = asset.accumulated
            label = 'Pelepasan %s' % asset.name
            items = [(asset.account_depreciation_id, accumulated), (asset.account_disposal_id, asset.value - accumulated),
                     (asset.account_asset_id, -asset.value)]
            move = self.env['account.move'].with_company(asset.company_id).create({
                'journal_id': asset.journal_id.id, 'date': asset.disposal_date, 'ref': label,
                'line_ids': [Command.create({'account_id': account.id, 'name': label,
                                             'debit': max(amount, 0.0), 'credit': max(-amount, 0.0)})
                             for account, amount in items if not asset.currency_id.is_zero(amount)],
            })
            move.action_post()
            asset.write({'disposal_move_id': move.id, 'state': 'disposed'})

    @api.model
    def _cron_post_depreciation(self):
        self.env['l10n_id_layes.asset.line'].search([
            ('move_id', '=', False), ('asset_id.state', '=', 'running'),
            ('date', '<=', fields.Date.context_today(self)),
        ])._post()


class AssetLine(models.Model):
    _name = 'l10n_id_layes.asset.line'
    _description = 'Jadwal Penyusutan Aset'
    _order = 'date, id'

    asset_id = fields.Many2one('l10n_id_layes.asset', required=True, index=True, ondelete='cascade')
    currency_id = fields.Many2one(related='asset_id.currency_id')
    date = fields.Date(string='Tanggal', required=True)
    amount = fields.Monetary(string='Penyusutan')
    move_id = fields.Many2one('account.move', string='Jurnal', readonly=True, ondelete='set null')

    def _post(self):
        """Satu jurnal per aset per bulan: Dr Biaya Penyusutan (dengan cost center) / Cr Akumulasi."""
        for line in self.filtered(lambda l: not l.move_id).sorted('date'):
            asset = line.asset_id
            label = 'Penyusutan %s %s' % (asset.name, line.date.strftime('%m/%Y'))
            line.move_id = self.env['account.move'].with_company(asset.company_id).create({
                'journal_id': asset.journal_id.id, 'date': line.date, 'ref': label,
                'line_ids': [
                    Command.create({'account_id': asset.account_expense_id.id, 'name': label, 'debit': line.amount,
                                    'analytic_distribution': asset.analytic_distribution}),
                    Command.create({'account_id': asset.account_depreciation_id.id, 'name': label,
                                    'credit': line.amount}),
                ],
            })
            line.move_id.action_post()
        self.asset_id.filtered(
            lambda a: a.state == 'running' and all(l.move_id for l in a.line_ids)).state = 'closed'
