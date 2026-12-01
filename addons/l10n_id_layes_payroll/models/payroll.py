# -*- coding: utf-8 -*-
# Penggajian seperti sheet Gaji/Bonus/THR/T_*/Pot_*, p1 (rekap PPh 21), p2 (jurnal gaji) dan Slip Gaji Excel.
# Bedanya: PPh 21 metode TER (PP 58/2023, PMK 168/2023) + Pasal 17 di masa terakhir, dan BPJS (tidak ada di Excel).
import math
from calendar import monthrange
from collections import defaultdict
from datetime import date

from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import float_round

PTKP_STATUS = [(s, s) for s in ('TK/0', 'TK/1', 'TK/2', 'TK/3', 'K/0', 'K/1', 'K/2', 'K/3')]
# PTKP setahun (PMK 101/2016) dan kategori TER bulanan (PP 58/2023 Pasal 2).
# shortcut: konstanta per Desember 2026; tabel TER ada di data (bisa diubah di menu Tabel TER).
PTKP = {'TK/0': 54_000_000, 'TK/1': 58_500_000, 'TK/2': 63_000_000, 'TK/3': 67_500_000,
        'K/0': 58_500_000, 'K/1': 63_000_000, 'K/2': 67_500_000, 'K/3': 72_000_000}
TER_CATEGORY = {'TK/0': 'A', 'TK/1': 'A', 'K/0': 'A', 'TK/2': 'B', 'TK/3': 'B', 'K/1': 'B', 'K/2': 'B', 'K/3': 'C'}
# Pasal 17 ayat (1) huruf a (UU HPP): (batas atas lapisan PKP, tarif)
PASAL_17 = [(60_000_000, 0.05), (250_000_000, 0.15), (500_000_000, 0.25), (5_000_000_000, 0.30), (None, 0.35)]
BIAYA_JABATAN_RATE, BIAYA_JABATAN_MONTHLY_MAX = 0.05, 500_000  # maks 6 juta setahun
# BPJS: (% perusahaan, % pegawai) dari upah. Kesehatan dibatasi upah 12 juta (Perpres 64/2020);
# JKK (sesuai risiko) & batas upah JP (naik tiap Maret) ada di Setting.
BPJS_KES_CAP = 12_000_000
BPJS_RATES = {'kes': (4.0, 1.0), 'jht': (3.7, 2.0), 'jp': (2.0, 1.0), 'jkm': (0.3, 0.0)}
# Komponen awal (sheet Excel -> akun di sheet p2): kode, nama, jenis, akun, kena BPJS, berulang tiap bulan
DEFAULT_COMPONENTS = [
    ('GAJI', 'Gaji', 'earning', '60010-00', True, True),
    ('LEMBUR', 'Lembur', 'earning', '60030-00', False, False),
    ('BONUS', 'Bonus', 'earning', '60020-00', False, False),
    ('THR', 'THR', 'earning', '60020-00', False, False),
    ('T_TRANSPORT', 'Tunjangan Transport', 'earning', '60040-00', False, True),
    ('T_MAKAN', 'Tunjangan Makan', 'earning', '60040-00', False, True),
    ('T_PENGOBATAN', 'Tunjangan Pengobatan', 'earning', '60050-00', False, False),
    ('T_PAJAK', 'Tunjangan Pajak', 'earning', '60060-00', False, False),
    ('POT_PINJAMAN', 'Potongan Pinjaman', 'deduction', '11200-00', False, True),
    ('POT_KASBON', 'Potongan Kasbon', 'deduction', '11200-00', False, False),
]


def _pasal_17(pkp):
    tax, lower = 0.0, 0
    for upper, rate in PASAL_17:
        top = pkp if upper is None else min(pkp, upper)
        if top > lower:
            tax += (top - lower) * rate
        if upper is None or pkp <= upper:
            return tax
        lower = upper


class PayrollComponent(models.Model):
    _name = 'l10n_id_layes.payroll.component'
    _description = 'Komponen Gaji'
    _order = 'type desc, sequence, id'

    name = fields.Char(string='Nama', required=True)
    code = fields.Char(string='Kode', required=True)
    sequence = fields.Integer(default=10)
    type = fields.Selection([('earning', 'Penghasilan'), ('deduction', 'Potongan')], string='Jenis',
                            required=True, default='earning')
    account_id = fields.Many2one('account.account', string='Akun', required=True,
                                 help='Penghasilan: akun biaya (debit). Potongan: akun yang dikredit, '
                                      'mis. Piutang Karyawan untuk cicilan pinjaman.')
    taxable = fields.Boolean(string='Objek PPh 21', default=True)
    bpjs_base = fields.Boolean(string='Dasar Upah BPJS', help='Gaji pokok + tunjangan tetap.')
    recurring = fields.Boolean(string='Berulang', help='Disalin dari slip bulan lalu saat membuat batch baru.')
    active = fields.Boolean(default=True)

    _code_uniq = models.Constraint('unique(code)', 'Kode komponen harus unik.')

    @api.model
    def _create_defaults(self):
        Account = self.env['account.account'].with_company(self.env.company)
        vals = []
        for seq, (code, name, kind, account_code, bpjs_base, recurring) in enumerate(DEFAULT_COMPONENTS, 1):
            account = Account.search([('code', '=', account_code)], limit=1)
            if account and not self.with_context(active_test=False).search_count([('code', '=', code)]):
                vals.append({'code': code, 'name': name, 'type': kind, 'account_id': account.id, 'sequence': seq,
                             'taxable': kind == 'earning', 'bpjs_base': bpjs_base, 'recurring': recurring})
        return self.create(vals)


class Pph21Ter(models.Model):
    _name = 'l10n_id_layes.pph21.ter'
    _description = 'Tarif Efektif Rata-rata PPh 21 (bulanan)'
    _order = 'category, upper'

    category = fields.Selection([('A', 'A (TK/0, TK/1, K/0)'), ('B', 'B (TK/2, TK/3, K/1, K/2)'), ('C', 'C (K/3)')],
                                string='Kategori', required=True)
    upper = fields.Float(string='Penghasilan Bruto s.d.', digits=(16, 0), help='0 = tidak terbatas (lapisan teratas).')
    rate = fields.Float(string='Tarif (%)', digits=(5, 2), required=True)

    @api.model
    def _rate(self, category, gross):
        rows = self.search([('category', '=', category)]).sorted(lambda r: r.upper or math.inf)
        for row in rows:
            if not row.upper or gross <= row.upper:
                return row.rate
        raise UserError('Tabel TER kategori %s kosong atau tidak punya lapisan teratas (batas 0).' % category)


class PayslipRun(models.Model):
    _name = 'l10n_id_layes.payslip.run'
    _description = 'Batch Gaji Bulanan'
    _order = 'date desc'

    name = fields.Char(compute='_compute_name', store=True)
    company_id = fields.Many2one('res.company', required=True, default=lambda self: self.env.company)
    currency_id = fields.Many2one(related='company_id.currency_id')
    date = fields.Date(string='Periode', required=True, help='Akhir bulan gaji; tanggal jurnal gaji.',
                       default=lambda self: self._month_end(fields.Date.context_today(self)))
    state = fields.Selection([('draft', 'Draft'), ('posted', 'Diposting')], default='draft', required=True,
                             readonly=True, copy=False)
    journal_id = fields.Many2one(
        'account.journal', string='Jurnal', required=True, domain="[('type', '=', 'general')]",
        default=lambda self: self.env['account.journal'].search(
            [('company_id', '=', self.env.company.id), ('type', '=', 'general')], limit=1))
    slip_ids = fields.One2many('l10n_id_layes.payslip', 'run_id', string='Slip Gaji')
    move_id = fields.Many2one('account.move', string='Jurnal Gaji', readonly=True, copy=False)
    total_gross = fields.Monetary(string='Total Penghasilan', compute='_compute_totals')
    total_pph21 = fields.Monetary(string='Total PPh 21', compute='_compute_totals')
    total_net = fields.Monetary(string='Total Gaji Bersih', compute='_compute_totals')

    _date_uniq = models.Constraint('unique(company_id, date)', 'Sudah ada batch gaji untuk periode ini.')

    @staticmethod
    def _month_end(d):
        return d.replace(day=monthrange(d.year, d.month)[1])

    @api.depends('date')
    def _compute_name(self):
        for run in self:
            run.name = 'Gaji %s' % run.date.strftime('%m/%Y') if run.date else 'Gaji'

    @api.depends('slip_ids.gross', 'slip_ids.pph21', 'slip_ids.net')
    def _compute_totals(self):
        for run in self:
            run.total_gross = sum(run.slip_ids.mapped('gross'))
            run.total_pph21 = sum(run.slip_ids.mapped('pph21'))
            run.total_net = sum(run.slip_ids.mapped('net'))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('date'):
                vals['date'] = self._month_end(fields.Date.to_date(vals['date']))
        return super().create(vals_list)

    @api.ondelete(at_uninstall=False)
    def _unlink_only_draft(self):
        if any(run.state != 'draft' for run in self):
            raise UserError('Batch yang sudah diposting harus dikembalikan ke Draft dulu.')

    def action_generate(self):
        """Satu slip per karyawan aktif: Gaji = Wage di data karyawan, komponen berulang disalin dari slip terakhir."""
        Slip = self.env['l10n_id_layes.payslip']
        gaji = self.env['l10n_id_layes.payroll.component'].search([('code', '=', 'GAJI')], limit=1)
        for run in self.filtered(lambda r: r.state == 'draft'):
            employees = self.env['hr.employee'].search([('company_id', '=', run.company_id.id)])
            vals = []
            for employee in employees - run.slip_ids.employee_id:
                last = Slip.search([('employee_id', '=', employee.id), ('date', '<', run.date)],
                                   order='date desc', limit=1)
                lines = [(gaji, employee.wage)] if gaji and employee.wage else []
                lines += [(l.component_id, l.amount) for l in last.line_ids
                          if l.component_id.recurring and l.component_id != gaji]
                vals.append({'run_id': run.id, 'employee_id': employee.id, 'line_ids': [
                    Command.create({'component_id': c.id, 'amount': amount}) for c, amount in lines]})
            Slip.create(vals)
            run.slip_ids._compute_sheet()

    def action_compute(self):
        self.slip_ids._compute_sheet()

    def action_post(self):
        """Sheet p2: Dr biaya per komponen (per cost center) & BPJS perusahaan / Cr potongan, Hutang PPh 21,
        Hutang BPJS, Accrued Gaji (gaji bersih yang akan ditransfer)."""
        for run in self.filtered(lambda r: r.state == 'draft'):
            ref = self.env['account.chart.template'].with_company(run.company_id).ref
            if not run.slip_ids:
                raise UserError('Batch %s belum punya slip gaji.' % run.name)
            run.slip_ids._compute_sheet()
            no_cc = self.env['account.analytic.account']
            amounts = defaultdict(float)  # (akun, cost center) -> debit - kredit
            for slip in run.slip_ids:
                cc = slip.employee_id.l10n_id_cost_center_id
                for line in slip.line_ids:
                    earning = line.component_id.type == 'earning'
                    amounts[line.component_id.account_id, cc if earning else no_cc] += \
                        line.amount if earning else -line.amount
                amounts[ref('id_layes_60070_00'), cc] += slip.bpjs_employer
                amounts[ref('id_layes_22503_00'), no_cc] -= slip.bpjs_employer + slip.bpjs_employee
                amounts[ref('id_layes_22000_00'), no_cc] -= slip.pph21
                amounts[ref('id_layes_22501_00'), no_cc] -= slip.net
            lines = [Command.create({
                'account_id': account.id, 'name': '%s - %s' % (run.name, account.name),
                'debit': max(amount, 0.0), 'credit': max(-amount, 0.0),
                'analytic_distribution': {str(cc.id): 100} if cc else False,
            }) for (account, cc), amount in amounts.items() if not run.currency_id.is_zero(amount)]
            move = self.env['account.move'].create({
                'move_type': 'entry', 'journal_id': run.journal_id.id, 'date': run.date, 'ref': run.name,
                'line_ids': lines})
            move.action_post()
            run.write({'move_id': move.id, 'state': 'posted'})

    def action_draft(self):
        for run in self.filtered(lambda r: r.state == 'posted'):
            run.move_id.button_draft()
            run.move_id.unlink()
            run.state = 'draft'

    def action_print_slips(self):
        return self.env.ref('l10n_id_layes_payroll.action_report_payslip').report_action(self.slip_ids)


class Payslip(models.Model):
    _name = 'l10n_id_layes.payslip'
    _description = 'Slip Gaji'
    _order = 'date desc, employee_id'

    run_id = fields.Many2one('l10n_id_layes.payslip.run', string='Batch', required=True, ondelete='cascade',
                             index=True)
    employee_id = fields.Many2one('hr.employee', string='Karyawan', required=True, index=True)
    date = fields.Date(related='run_id.date', store=True, string='Periode')
    company_id = fields.Many2one(related='run_id.company_id', store=True)
    currency_id = fields.Many2one(related='company_id.currency_id')
    state = fields.Selection(related='run_id.state')
    ptkp_status = fields.Selection(PTKP_STATUS, string='Status PTKP', required=True)
    final = fields.Boolean(string='Masa Pajak Terakhir',
                           help='Desember atau bulan terakhir bekerja: PPh 21 dihitung setahun dengan tarif '
                                'Pasal 17 dikurangi PPh yang sudah dipotong (bisa negatif = dikembalikan).')
    line_ids = fields.One2many('l10n_id_layes.payslip.line', 'slip_id', string='Komponen')
    gross = fields.Monetary(string='Total Penghasilan', readonly=True)
    bpjs_employer = fields.Monetary(string='BPJS Perusahaan', readonly=True)
    bpjs_employee = fields.Monetary(string='BPJS Pegawai', readonly=True)
    pension_employee = fields.Monetary(string='Iuran JHT + JP Pegawai', readonly=True,
                                       help='Pengurang penghasilan bruto pada perhitungan PPh 21 setahun.')
    taxable_gross = fields.Monetary(string='Bruto PPh 21', readonly=True,
                                    help='Penghasilan objek PPh + premi JKK, JKM, BPJS Kesehatan perusahaan.')
    ter_rate = fields.Float(string='Tarif TER (%)', digits=(5, 2), readonly=True)
    pph21 = fields.Monetary(string='PPh 21', readonly=True)
    deduction = fields.Monetary(string='Potongan Lain', readonly=True)
    net = fields.Monetary(string='Gaji Bersih', readonly=True)

    _employee_uniq = models.Constraint('unique(run_id, employee_id)', 'Karyawan sudah punya slip di batch ini.')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals.setdefault('ptkp_status', self.env['hr.employee'].browse(vals['employee_id']).l10n_id_ptkp or 'TK/0')
            vals.setdefault('final', self.env['l10n_id_layes.payslip.run'].browse(vals['run_id']).date.month == 12)
        return super().create(vals_list)

    def _bpjs(self, wage):
        """{program: (perusahaan, pegawai)}"""
        company = self.company_id
        caps = {'kes': BPJS_KES_CAP, 'jp': company.l10n_id_jp_wage_cap}
        rates = dict(BPJS_RATES, jkk=(company.l10n_id_jkk_rate, 0.0))
        return {k: tuple(float_round(min(wage, caps.get(k) or wage) * pct / 100, precision_digits=0) for pct in r)
                for k, r in rates.items()}

    def _pph21_final(self, taxable_gross, pension):
        """Masa terakhir: PPh setahun (Pasal 17) - PPh yang sudah dipotong di masa sebelumnya tahun ini."""
        earlier = self.search([('employee_id', '=', self.employee_id.id), ('id', '!=', self.id),
                               ('date', '>=', date(self.date.year, 1, 1)), ('date', '<', self.date)])
        bruto = sum(earlier.mapped('taxable_gross')) + taxable_gross
        biaya_jabatan = min(bruto * BIAYA_JABATAN_RATE, BIAYA_JABATAN_MONTHLY_MAX * (len(earlier) + 1))
        neto = bruto - biaya_jabatan - sum(earlier.mapped('pension_employee')) - pension
        pkp = max(neto - PTKP[self.ptkp_status], 0.0) // 1000 * 1000
        return math.floor(_pasal_17(pkp)) - sum(earlier.mapped('pph21'))

    def _compute_sheet(self):
        Ter = self.env['l10n_id_layes.pph21.ter']
        for slip in self.sorted('date'):  # masa terakhir memakai hasil bulan-bulan sebelumnya
            earnings = slip.line_ids.filtered(lambda l: l.component_id.type == 'earning')
            wage = sum(l.amount for l in earnings if l.component_id.bpjs_base)
            bpjs = slip._bpjs(wage) if slip.employee_id.l10n_id_bpjs else {}
            er = lambda k: bpjs.get(k, (0.0, 0.0))[0]
            ee = lambda k: bpjs.get(k, (0.0, 0.0))[1]
            taxable = sum(l.amount for l in earnings if l.component_id.taxable) + er('kes') + er('jkk') + er('jkm')
            pension = ee('jht') + ee('jp')
            if slip.final:
                rate, pph = 0.0, slip._pph21_final(taxable, pension)
            else:
                rate = Ter._rate(TER_CATEGORY[slip.ptkp_status], taxable)
                pph = math.floor(taxable * rate / 100)
            gross = sum(earnings.mapped('amount'))
            employee_part = sum(ee(k) for k in bpjs)
            deduction = sum((slip.line_ids - earnings).mapped('amount'))
            slip.write({
                'gross': gross, 'taxable_gross': taxable, 'ter_rate': rate, 'pph21': pph, 'deduction': deduction,
                'bpjs_employer': sum(er(k) for k in bpjs), 'bpjs_employee': employee_part,
                'pension_employee': pension, 'net': gross - pph - employee_part - deduction,
            })


class PayslipLine(models.Model):
    _name = 'l10n_id_layes.payslip.line'
    _description = 'Komponen Slip Gaji'
    _order = 'type desc, sequence, id'

    slip_id = fields.Many2one('l10n_id_layes.payslip', required=True, ondelete='cascade', index=True)
    component_id = fields.Many2one('l10n_id_layes.payroll.component', string='Komponen', required=True)
    type = fields.Selection(related='component_id.type', store=True)
    sequence = fields.Integer(related='component_id.sequence', store=True)
    currency_id = fields.Many2one(related='slip_id.currency_id')
    amount = fields.Monetary(string='Jumlah', required=True)
