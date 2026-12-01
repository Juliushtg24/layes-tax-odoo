# Re-apply the id_layes chart template to companies that already use it (after a module upgrade that
# changed company defaults, accounts, taxes or the _post_load_data hook). Updates, never duplicates.
#   docker compose run -T --rm odoo odoo -d <db> -u l10n_id_layes --stop-after-init
#   docker compose run -T --rm odoo odoo shell -d <db> --no-http < scripts/reload_chart.py
for company in env['res.company'].search([('chart_template', '=', 'id_layes')]):
    # force_create=True: akun/pajak baru di template ikut dibuat; record yang ada dicocokkan lewat xmlid (tidak
    # digandakan). Record template yang pernah dihapus manual akan dibuat lagi.
    env['account.chart.template'].try_loading('id_layes', company, force_create=True)
    print('RELOADED', company.name, company.inventory_valuation, company.cost_method,
          company.account_stock_valuation_id.code)
env.cr.commit()
