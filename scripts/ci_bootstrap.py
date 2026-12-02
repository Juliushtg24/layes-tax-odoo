# Siapkan database CI kosong seperti database kerja: company utama = Indonesia, IDR, bagan akun Layes (id_layes).
# Tes modul memakai env.company dan mengharapkan akun Layes (22103-00, 13604-00, ...), sedangkan database baru
# memuat bagan akun generik. Dipakai .github/workflows/ci.yml:
#   odoo -d ci -i l10n_id_layes_consultant,l10n_id_layes_payroll --stop-after-init
#   odoo shell -d ci --no-http < scripts/ci_bootstrap.py
#   odoo -d ci --test-enable --test-tags /l10n_id_layes_consultant --stop-after-init
company = env.ref('base.main_company')
# NPWP valid (checksum dicek Odoo): e-Faktur dan e-Bupot menolak company tanpa NPWP.
company.write({'country_id': env.ref('base.id').id, 'vat': '0915432876012000'})
env.ref('base.IDR').active = True
env['account.chart.template'].try_loading('id_layes', company, install_demo=False)
# post_init_hook payroll mencari akun Layes; saat modul dipasang bagan akunnya belum id_layes, jadi ulangi di sini.
components = env['l10n_id_layes.payroll.component']._create_defaults()
env.cr.commit()
assert company.chart_template == 'id_layes', company.chart_template
assert company.currency_id == env.ref('base.IDR'), company.currency_id.name
assert env['l10n_id_layes.payroll.component'].search_count([]), 'komponen gaji tidak terbuat'
print('CI_BOOTSTRAP_OK', company.name, company.chart_template, company.currency_id.name,
      len(components), 'komponen gaji')
