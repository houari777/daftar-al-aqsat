PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS customers (
  id INTEGER PRIMARY KEY,
  customer_code TEXT NOT NULL UNIQUE,
  full_name TEXT NOT NULL,
  national_id TEXT,
  phone TEXT,
  address TEXT,
  employment TEXT,
  notes TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS customer_documents (
  id INTEGER PRIMARY KEY,
  customer_id INTEGER NOT NULL REFERENCES customers(id),
  document_type TEXT NOT NULL CHECK(document_type IN ('national_id','residence_certificate','crossed_cheque','salary_slip','other')),
  relative_path TEXT NOT NULL,
  original_name TEXT,
  issue_date TEXT,
  expiry_date TEXT,
  ocr_status TEXT NOT NULL DEFAULT 'pending' CHECK(ocr_status IN ('pending','reviewed','failed','not_required')),
  ocr_text TEXT,
  verified_by INTEGER,
  verified_at TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS salary_slips (
  id INTEGER PRIMARY KEY,
  customer_id INTEGER NOT NULL REFERENCES customers(id),
  document_id INTEGER REFERENCES customer_documents(id),
  salary_month TEXT NOT NULL,
  net_salary_da INTEGER NOT NULL DEFAULT 0 CHECK(net_salary_da >= 0),
  total_deductions_da INTEGER NOT NULL DEFAULT 0 CHECK(total_deductions_da >= 0),
  confirmed INTEGER NOT NULL DEFAULT 0 CHECK(confirmed IN (0,1)),
  reviewed_at TEXT,
  UNIQUE(customer_id, salary_month)
);

CREATE TABLE IF NOT EXISTS salary_deductions (
  id INTEGER PRIMARY KEY,
  salary_slip_id INTEGER NOT NULL REFERENCES salary_slips(id) ON DELETE CASCADE,
  description TEXT NOT NULL,
  amount_da INTEGER NOT NULL CHECK(amount_da >= 0),
  is_monthly_commitment INTEGER NOT NULL DEFAULT 1 CHECK(is_monthly_commitment IN (0,1)),
  confirmed INTEGER NOT NULL DEFAULT 0 CHECK(confirmed IN (0,1))
);

CREATE TABLE IF NOT EXISTS products (
  id INTEGER PRIMARY KEY,
  sku TEXT UNIQUE,
  name TEXT NOT NULL,
  category TEXT,
  purchase_price_da INTEGER NOT NULL DEFAULT 0 CHECK(purchase_price_da >= 0),
  cash_price_da INTEGER NOT NULL DEFAULT 0 CHECK(cash_price_da >= 0),
  installment_price_da INTEGER NOT NULL DEFAULT 0 CHECK(installment_price_da >= 0),
  quantity_on_hand INTEGER NOT NULL DEFAULT 0,
  reorder_level INTEGER NOT NULL DEFAULT 0,
  active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1))
);

CREATE TABLE IF NOT EXISTS suppliers (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  phone TEXT,
  address TEXT,
  notes TEXT
);

CREATE TABLE IF NOT EXISTS purchases (
  id INTEGER PRIMARY KEY,
  supplier_id INTEGER REFERENCES suppliers(id),
  invoice_number TEXT,
  purchase_date TEXT NOT NULL,
  total_da INTEGER NOT NULL CHECK(total_da >= 0),
  paid_da INTEGER NOT NULL DEFAULT 0 CHECK(paid_da >= 0),
  notes TEXT,
  CHECK(paid_da <= total_da)
);

CREATE TABLE IF NOT EXISTS purchase_items (
  id INTEGER PRIMARY KEY,
  purchase_id INTEGER NOT NULL REFERENCES purchases(id) ON DELETE CASCADE,
  product_id INTEGER NOT NULL REFERENCES products(id),
  quantity INTEGER NOT NULL CHECK(quantity > 0),
  unit_cost_da INTEGER NOT NULL CHECK(unit_cost_da >= 0)
);

CREATE TABLE IF NOT EXISTS contracts (
  id INTEGER PRIMARY KEY,
  contract_number TEXT NOT NULL UNIQUE,
  customer_id INTEGER NOT NULL REFERENCES customers(id),
  contract_date TEXT NOT NULL,
  total_price_da INTEGER NOT NULL CHECK(total_price_da >= 0),
  down_payment_da INTEGER NOT NULL DEFAULT 0 CHECK(down_payment_da >= 0),
  financed_amount_da INTEGER NOT NULL CHECK(financed_amount_da >= 0),
  installment_count INTEGER NOT NULL CHECK(installment_count > 0),
  monthly_installment_da INTEGER NOT NULL CHECK(monthly_installment_da >= 0),
  status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('draft','active','completed','cancelled','defaulted')),
  notes TEXT,
  CHECK(down_payment_da + financed_amount_da = total_price_da)
);

CREATE TABLE IF NOT EXISTS contract_items (
  id INTEGER PRIMARY KEY,
  contract_id INTEGER NOT NULL REFERENCES contracts(id) ON DELETE CASCADE,
  product_id INTEGER REFERENCES products(id),
  description TEXT NOT NULL,
  quantity INTEGER NOT NULL CHECK(quantity > 0),
  unit_price_da INTEGER NOT NULL CHECK(unit_price_da >= 0),
  unit_cost_da INTEGER NOT NULL DEFAULT 0 CHECK(unit_cost_da >= 0)
);

CREATE TABLE IF NOT EXISTS installments (
  id INTEGER PRIMARY KEY,
  contract_id INTEGER NOT NULL REFERENCES contracts(id),
  installment_no INTEGER NOT NULL,
  due_date TEXT NOT NULL,
  amount_due_da INTEGER NOT NULL CHECK(amount_due_da >= 0),
  status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','partial','paid','late','waived')),
  UNIQUE(contract_id, installment_no)
);

CREATE TABLE IF NOT EXISTS cash_sessions (
  id INTEGER PRIMARY KEY,
  opened_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  closed_at TEXT,
  opening_balance_da INTEGER NOT NULL DEFAULT 0,
  expected_balance_da INTEGER,
  actual_balance_da INTEGER,
  difference_da INTEGER,
  status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','closed')),
  opened_by INTEGER,
  closed_by INTEGER
);

CREATE TABLE IF NOT EXISTS payments (
  id INTEGER PRIMARY KEY,
  contract_id INTEGER REFERENCES contracts(id),
  installment_id INTEGER REFERENCES installments(id),
  customer_id INTEGER NOT NULL REFERENCES customers(id),
  cash_session_id INTEGER REFERENCES cash_sessions(id),
  receipt_number TEXT NOT NULL UNIQUE,
  payment_date TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  amount_da INTEGER NOT NULL CHECK(amount_da > 0),
  payment_method TEXT NOT NULL CHECK(payment_method IN ('cash','bank_transfer','cheque','other')),
  notes TEXT
);

CREATE TABLE IF NOT EXISTS expenses (
  id INTEGER PRIMARY KEY,
  cash_session_id INTEGER REFERENCES cash_sessions(id),
  expense_date TEXT NOT NULL,
  category TEXT NOT NULL,
  description TEXT,
  amount_da INTEGER NOT NULL CHECK(amount_da > 0)
);

CREATE TABLE IF NOT EXISTS stock_movements (
  id INTEGER PRIMARY KEY,
  product_id INTEGER NOT NULL REFERENCES products(id),
  movement_date TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  movement_type TEXT NOT NULL CHECK(movement_type IN ('purchase','sale','return','adjustment','damage')),
  quantity_change INTEGER NOT NULL CHECK(quantity_change <> 0),
  reference_type TEXT,
  reference_id INTEGER,
  notes TEXT
);

CREATE TABLE IF NOT EXISTS warranties (
  id INTEGER PRIMARY KEY,
  contract_item_id INTEGER NOT NULL REFERENCES contract_items(id),
  start_date TEXT NOT NULL,
  end_date TEXT NOT NULL,
  provider TEXT,
  status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','expired','claimed','resolved'))
);

CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  username TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('owner','manager','cashier','viewer')),
  active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY,
  user_id INTEGER REFERENCES users(id),
  action TEXT NOT NULL,
  entity_type TEXT NOT NULL,
  entity_id INTEGER,
  details TEXT,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS app_settings (
  setting_key TEXT PRIMARY KEY,
  setting_value TEXT NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_customers_national_id_unique
  ON customers(national_id)
  WHERE national_id IS NOT NULL AND trim(national_id) <> '';

CREATE INDEX IF NOT EXISTS idx_customers_name ON customers(full_name);
CREATE INDEX IF NOT EXISTS idx_documents_customer ON customer_documents(customer_id);
CREATE INDEX IF NOT EXISTS idx_slips_customer_month ON salary_slips(customer_id, salary_month);
CREATE INDEX IF NOT EXISTS idx_contracts_customer ON contracts(customer_id);
CREATE INDEX IF NOT EXISTS idx_installments_due ON installments(due_date, status);
CREATE INDEX IF NOT EXISTS idx_payments_date ON payments(payment_date);
CREATE INDEX IF NOT EXISTS idx_stock_product_date ON stock_movements(product_id, movement_date);

CREATE TABLE IF NOT EXISTS supplier_payments (
  id INTEGER PRIMARY KEY,
  purchase_id INTEGER NOT NULL REFERENCES purchases(id),
  supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
  cash_session_id INTEGER REFERENCES cash_sessions(id),
  payment_date TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  amount_da INTEGER NOT NULL CHECK(amount_da > 0),
  payment_method TEXT NOT NULL CHECK(payment_method IN ('cash','bank_transfer','cheque','other')),
  receipt_number TEXT NOT NULL UNIQUE,
  notes TEXT
);
CREATE INDEX IF NOT EXISTS idx_supplier_payments_supplier ON supplier_payments(supplier_id, payment_date);
CREATE INDEX IF NOT EXISTS idx_purchases_supplier_date ON purchases(supplier_id, purchase_date);

CREATE TABLE IF NOT EXISTS cash_sales (
  id INTEGER PRIMARY KEY,
  sale_number TEXT NOT NULL UNIQUE,
  customer_id INTEGER NOT NULL REFERENCES customers(id),
  sale_date TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  total_da INTEGER NOT NULL CHECK(total_da > 0),
  status TEXT NOT NULL DEFAULT 'paid' CHECK(status IN ('paid','partially_returned','returned'))
);
CREATE TABLE IF NOT EXISTS cash_sale_items (
  id INTEGER PRIMARY KEY,
  sale_id INTEGER NOT NULL REFERENCES cash_sales(id) ON DELETE CASCADE,
  product_id INTEGER NOT NULL REFERENCES products(id),
  description TEXT NOT NULL,
  quantity INTEGER NOT NULL CHECK(quantity > 0),
  unit_price_da INTEGER NOT NULL CHECK(unit_price_da >= 0),
  unit_cost_da INTEGER NOT NULL CHECK(unit_cost_da >= 0)
);
CREATE TABLE IF NOT EXISTS cash_sale_payments (
  id INTEGER PRIMARY KEY,
  sale_id INTEGER NOT NULL REFERENCES cash_sales(id),
  customer_id INTEGER NOT NULL REFERENCES customers(id),
  cash_session_id INTEGER REFERENCES cash_sessions(id),
  payment_date TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  amount_da INTEGER NOT NULL CHECK(amount_da > 0),
  payment_method TEXT NOT NULL CHECK(payment_method IN ('cash','bank_transfer','cheque','other')),
  receipt_number TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS cash_sale_returns (
  id INTEGER PRIMARY KEY,
  sale_id INTEGER NOT NULL REFERENCES cash_sales(id),
  cash_session_id INTEGER REFERENCES cash_sessions(id),
  return_date TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  refund_amount_da INTEGER NOT NULL CHECK(refund_amount_da > 0),
  refund_method TEXT NOT NULL CHECK(refund_method IN ('cash','bank_transfer','cheque','other')),
  notes TEXT
);
CREATE TABLE IF NOT EXISTS cash_sale_return_items (
  id INTEGER PRIMARY KEY,
  return_id INTEGER NOT NULL REFERENCES cash_sale_returns(id) ON DELETE CASCADE,
  sale_item_id INTEGER NOT NULL REFERENCES cash_sale_items(id),
  quantity INTEGER NOT NULL CHECK(quantity > 0),
  amount_da INTEGER NOT NULL CHECK(amount_da > 0)
);
CREATE INDEX IF NOT EXISTS idx_cash_sales_date ON cash_sales(sale_date);
CREATE INDEX IF NOT EXISTS idx_cash_sale_payments_session ON cash_sale_payments(cash_session_id);
