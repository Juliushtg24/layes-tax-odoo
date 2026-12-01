income = env['account.account'].search([('code', '=', '410100'), ('company_ids', 'in', 1)])
expense = env['account.account'].search([('code', '=', '510100'), ('company_ids', 'in', 1)])
categs = env['product.category'].search([])
for c in categs:
    c.property_account_income_categ_id = income
    c.property_account_expense_categ_id = expense
print("FIXED categories:", len(categs), "->", income.code, "/", expense.code)

# Jurnal penjualan & pembelian default account
sale_journal = env['account.journal'].search([('type', '=', 'sale'), ('company_id', '=', 1)])
sale_journal.default_account_id = income
purchase_journal = env['account.journal'].search([('type', '=', 'purchase'), ('company_id', '=', 1)])
purchase_journal.default_account_id = expense
print("JOURNALS:", sale_journal.name, "->", income.code, "|", purchase_journal.name, "->", expense.code)
env.cr.commit()
print("FIX_DONE")
