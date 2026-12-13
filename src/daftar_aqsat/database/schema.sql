PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS customers (
  id INTEGER PRIMARY KEY,
  customer_code TEXT NOT NULL UNIQUE,
  full_name TEXT NOT NULL,
  national_id TEXT,
  phone TEXT,
  ccp_account TEXT,
  address TEXT,
  employment TEXT,
  employer TEXT,
  monthly_income_da INTEGER CHECK(monthly_income_da IS NULL OR monthly_income_da >= 0),
  notes TEXT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'))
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
  sha256_digest TEXT,
  size_bytes INTEGER,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'))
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
  image_path TEXT,
  supplier_id INTEGER REFERENCES suppliers(id),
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
  down_payment_method TEXT NOT NULL DEFAULT 'cash' CHECK(down_payment_method IN ('cash','bank_transfer','cheque','other','postal_deduction')),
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
  opened_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour')),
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
  payment_date TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour')),
  amount_da INTEGER NOT NULL CHECK(amount_da <> 0),
  payment_method TEXT NOT NULL CHECK(payment_method IN ('cash','bank_transfer','cheque','other','postal_deduction')),
  notes TEXT,
  external_reference TEXT,
  reversal_of_id INTEGER REFERENCES payments(id),
  is_reversal INTEGER NOT NULL DEFAULT 0 CHECK(is_reversal IN (0,1))
);

CREATE TABLE IF NOT EXISTS expenses (
  id INTEGER PRIMARY KEY,
  cash_session_id INTEGER REFERENCES cash_sessions(id),
  expense_date TEXT NOT NULL,
  category TEXT NOT NULL,
  description TEXT,
  amount_da INTEGER NOT NULL CHECK(amount_da <> 0),
  reversal_of_id INTEGER REFERENCES expenses(id),
  is_reversal INTEGER NOT NULL DEFAULT 0 CHECK(is_reversal IN (0,1))
);

CREATE TABLE IF NOT EXISTS stock_movements (
  id INTEGER PRIMARY KEY,
  product_id INTEGER NOT NULL REFERENCES products(id),
  movement_date TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour')),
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
  failed_login_count INTEGER NOT NULL DEFAULT 0 CHECK(failed_login_count >= 0),
  locked_until TEXT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'))
);

CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY,
  user_id INTEGER REFERENCES users(id),
  action TEXT NOT NULL,
  entity_type TEXT NOT NULL,
  entity_id INTEGER,
  details TEXT,
  before_value TEXT,
  after_value TEXT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'))
);

CREATE TABLE IF NOT EXISTS app_settings (
  setting_key TEXT PRIMARY KEY,
  setting_value TEXT NOT NULL
);

-- Application identity used to reject foreign databases during restore.
CREATE TABLE IF NOT EXISTS app_metadata (
  metadata_key TEXT PRIMARY KEY,
  metadata_value TEXT NOT NULL
);
INSERT OR IGNORE INTO app_metadata(metadata_key, metadata_value)
VALUES ('app_id', 'daftar-al-aqsat');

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
  payment_date TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour')),
  amount_da INTEGER NOT NULL CHECK(amount_da <> 0),
  payment_method TEXT NOT NULL CHECK(payment_method IN ('cash','bank_transfer','cheque','other')),
  receipt_number TEXT NOT NULL UNIQUE,
  notes TEXT,
  reversal_of_id INTEGER REFERENCES supplier_payments(id),
  is_reversal INTEGER NOT NULL DEFAULT 0 CHECK(is_reversal IN (0,1))
);
CREATE INDEX IF NOT EXISTS idx_supplier_payments_supplier ON supplier_payments(supplier_id, payment_date);
CREATE INDEX IF NOT EXISTS idx_purchases_supplier_date ON purchases(supplier_id, purchase_date);

CREATE TABLE IF NOT EXISTS cash_sales (
  id INTEGER PRIMARY KEY,
  sale_number TEXT NOT NULL UNIQUE,
  customer_id INTEGER NOT NULL REFERENCES customers(id),
  sale_date TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour')),
  total_da INTEGER NOT NULL CHECK(total_da >= 0),
  discount_approved INTEGER NOT NULL DEFAULT 0 CHECK(discount_approved IN (0,1)),
  discount_reason TEXT,
  status TEXT NOT NULL DEFAULT 'paid' CHECK(status IN ('paid','partially_returned','returned','cancelled')),
  reversal_reason TEXT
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
  payment_date TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour')),
  amount_da INTEGER NOT NULL CHECK(amount_da <> 0),
  payment_method TEXT NOT NULL CHECK(payment_method IN ('cash','bank_transfer','cheque','other')),
  receipt_number TEXT NOT NULL UNIQUE,
  reversal_of_id INTEGER REFERENCES cash_sale_payments(id),
  is_reversal INTEGER NOT NULL DEFAULT 0 CHECK(is_reversal IN (0,1))
);
CREATE TABLE IF NOT EXISTS cash_sale_returns (
  id INTEGER PRIMARY KEY,
  sale_id INTEGER NOT NULL REFERENCES cash_sales(id),
  cash_session_id INTEGER REFERENCES cash_sessions(id),
  return_date TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour')),
  refund_amount_da INTEGER NOT NULL CHECK(refund_amount_da <> 0 OR is_reversal = 0),
  refund_method TEXT NOT NULL CHECK(refund_method IN ('cash','bank_transfer','cheque','other')),
  refund_override_reason TEXT,
  notes TEXT,
  reversal_of_id INTEGER REFERENCES cash_sale_returns(id),
  is_reversal INTEGER NOT NULL DEFAULT 0 CHECK(is_reversal IN (0,1))
);
CREATE TABLE IF NOT EXISTS cash_sale_return_items (
  id INTEGER PRIMARY KEY,
  return_id INTEGER NOT NULL REFERENCES cash_sale_returns(id) ON DELETE CASCADE,
  sale_item_id INTEGER NOT NULL REFERENCES cash_sale_items(id),
  quantity INTEGER NOT NULL CHECK(quantity <> 0),
  amount_da INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cash_sales_date ON cash_sales(sale_date);
CREATE INDEX IF NOT EXISTS idx_cash_sale_payments_session ON cash_sale_payments(cash_session_id);

-- Monotonic document numbering; values are never reused after deletions.
CREATE TABLE IF NOT EXISTS document_sequences (
  name TEXT PRIMARY KEY,
  next_value INTEGER NOT NULL CHECK(next_value > 0)
);

-- One documented reversal per original financial operation.  The
-- compensating ledger row (negative amount) carries the money effect;
-- this table carries who reversed what, when, and why.
CREATE TABLE IF NOT EXISTS financial_reversals (
  id INTEGER PRIMARY KEY,
  entity_type TEXT NOT NULL CHECK(entity_type IN
    ('payment','expense','supplier_payment','cash_sale','cash_sale_return',
     'contract','installment')),
  entity_id INTEGER NOT NULL,
  compensating_id INTEGER,
  amount_da INTEGER NOT NULL DEFAULT 0,
  reason TEXT NOT NULL,
  actor_id INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour')),
  UNIQUE(entity_type, entity_id)
);
CREATE INDEX IF NOT EXISTS idx_financial_reversals_entity
  ON financial_reversals(entity_type, entity_id);

-- Active desktop session identity used by SQLite audit triggers.
CREATE TABLE IF NOT EXISTS audit_context (
  id INTEGER PRIMARY KEY CHECK(id = 1),
  user_id INTEGER REFERENCES users(id)
);
INSERT OR IGNORE INTO audit_context(id, user_id) VALUES(1, NULL);

-- Automatic audit coverage for operational records. Password hashes and document contents are never copied into the audit log.

DROP TRIGGER IF EXISTS audit_customers_insert;
CREATE TRIGGER audit_customers_insert AFTER INSERT ON customers
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','customers',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_customers_update;
CREATE TRIGGER audit_customers_update AFTER UPDATE ON customers
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','customers',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_customers_delete;
CREATE TRIGGER audit_customers_delete AFTER DELETE ON customers
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','customers',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_customer_documents_insert;
CREATE TRIGGER audit_customer_documents_insert AFTER INSERT ON customer_documents
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','customer_documents',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_customer_documents_update;
CREATE TRIGGER audit_customer_documents_update AFTER UPDATE ON customer_documents
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','customer_documents',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_customer_documents_delete;
CREATE TRIGGER audit_customer_documents_delete AFTER DELETE ON customer_documents
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','customer_documents',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_salary_slips_insert;
CREATE TRIGGER audit_salary_slips_insert AFTER INSERT ON salary_slips
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','salary_slips',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_salary_slips_update;
CREATE TRIGGER audit_salary_slips_update AFTER UPDATE ON salary_slips
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','salary_slips',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_salary_slips_delete;
CREATE TRIGGER audit_salary_slips_delete AFTER DELETE ON salary_slips
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','salary_slips',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_salary_deductions_insert;
CREATE TRIGGER audit_salary_deductions_insert AFTER INSERT ON salary_deductions
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','salary_deductions',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_salary_deductions_update;
CREATE TRIGGER audit_salary_deductions_update AFTER UPDATE ON salary_deductions
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','salary_deductions',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_salary_deductions_delete;
CREATE TRIGGER audit_salary_deductions_delete AFTER DELETE ON salary_deductions
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','salary_deductions',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_products_insert;
CREATE TRIGGER audit_products_insert AFTER INSERT ON products
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','products',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_products_update;
CREATE TRIGGER audit_products_update AFTER UPDATE ON products
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','products',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_products_delete;
CREATE TRIGGER audit_products_delete AFTER DELETE ON products
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','products',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_suppliers_insert;
CREATE TRIGGER audit_suppliers_insert AFTER INSERT ON suppliers
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','suppliers',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_suppliers_update;
CREATE TRIGGER audit_suppliers_update AFTER UPDATE ON suppliers
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','suppliers',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_suppliers_delete;
CREATE TRIGGER audit_suppliers_delete AFTER DELETE ON suppliers
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','suppliers',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_purchases_insert;
CREATE TRIGGER audit_purchases_insert AFTER INSERT ON purchases
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','purchases',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_purchases_update;
CREATE TRIGGER audit_purchases_update AFTER UPDATE ON purchases
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','purchases',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_purchases_delete;
CREATE TRIGGER audit_purchases_delete AFTER DELETE ON purchases
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','purchases',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_purchase_items_insert;
CREATE TRIGGER audit_purchase_items_insert AFTER INSERT ON purchase_items
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','purchase_items',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_purchase_items_update;
CREATE TRIGGER audit_purchase_items_update AFTER UPDATE ON purchase_items
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','purchase_items',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_purchase_items_delete;
CREATE TRIGGER audit_purchase_items_delete AFTER DELETE ON purchase_items
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','purchase_items',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_contracts_insert;
CREATE TRIGGER audit_contracts_insert AFTER INSERT ON contracts
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','contracts',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_contracts_update;
CREATE TRIGGER audit_contracts_update AFTER UPDATE ON contracts
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','contracts',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_contracts_delete;
CREATE TRIGGER audit_contracts_delete AFTER DELETE ON contracts
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','contracts',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_contract_items_insert;
CREATE TRIGGER audit_contract_items_insert AFTER INSERT ON contract_items
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','contract_items',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_contract_items_update;
CREATE TRIGGER audit_contract_items_update AFTER UPDATE ON contract_items
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','contract_items',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_contract_items_delete;
CREATE TRIGGER audit_contract_items_delete AFTER DELETE ON contract_items
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','contract_items',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_installments_insert;
CREATE TRIGGER audit_installments_insert AFTER INSERT ON installments
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','installments',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_installments_update;
CREATE TRIGGER audit_installments_update AFTER UPDATE ON installments
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','installments',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_installments_delete;
CREATE TRIGGER audit_installments_delete AFTER DELETE ON installments
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','installments',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_cash_sessions_insert;
CREATE TRIGGER audit_cash_sessions_insert AFTER INSERT ON cash_sessions
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','cash_sessions',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_cash_sessions_update;
CREATE TRIGGER audit_cash_sessions_update AFTER UPDATE ON cash_sessions
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','cash_sessions',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_cash_sessions_delete;
CREATE TRIGGER audit_cash_sessions_delete AFTER DELETE ON cash_sessions
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','cash_sessions',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_payments_insert;
CREATE TRIGGER audit_payments_insert AFTER INSERT ON payments
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','payments',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_payments_update;
CREATE TRIGGER audit_payments_update AFTER UPDATE ON payments
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','payments',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_payments_delete;
CREATE TRIGGER audit_payments_delete AFTER DELETE ON payments
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','payments',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_expenses_insert;
CREATE TRIGGER audit_expenses_insert AFTER INSERT ON expenses
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','expenses',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_expenses_update;
CREATE TRIGGER audit_expenses_update AFTER UPDATE ON expenses
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','expenses',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_expenses_delete;
CREATE TRIGGER audit_expenses_delete AFTER DELETE ON expenses
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','expenses',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_stock_movements_insert;
CREATE TRIGGER audit_stock_movements_insert AFTER INSERT ON stock_movements
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','stock_movements',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_stock_movements_update;
CREATE TRIGGER audit_stock_movements_update AFTER UPDATE ON stock_movements
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','stock_movements',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_stock_movements_delete;
CREATE TRIGGER audit_stock_movements_delete AFTER DELETE ON stock_movements
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','stock_movements',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_warranties_insert;
CREATE TRIGGER audit_warranties_insert AFTER INSERT ON warranties
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','warranties',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_warranties_update;
CREATE TRIGGER audit_warranties_update AFTER UPDATE ON warranties
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','warranties',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_warranties_delete;
CREATE TRIGGER audit_warranties_delete AFTER DELETE ON warranties
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','warranties',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_users_insert;
CREATE TRIGGER audit_users_insert AFTER INSERT ON users
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','users',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_users_update;
CREATE TRIGGER audit_users_update AFTER UPDATE ON users
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','users',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_users_delete;
CREATE TRIGGER audit_users_delete AFTER DELETE ON users
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','users',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_supplier_payments_insert;
CREATE TRIGGER audit_supplier_payments_insert AFTER INSERT ON supplier_payments
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','supplier_payments',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_supplier_payments_update;
CREATE TRIGGER audit_supplier_payments_update AFTER UPDATE ON supplier_payments
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','supplier_payments',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_supplier_payments_delete;
CREATE TRIGGER audit_supplier_payments_delete AFTER DELETE ON supplier_payments
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','supplier_payments',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_cash_sales_insert;
CREATE TRIGGER audit_cash_sales_insert AFTER INSERT ON cash_sales
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','cash_sales',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_cash_sales_update;
CREATE TRIGGER audit_cash_sales_update AFTER UPDATE ON cash_sales
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','cash_sales',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_cash_sales_delete;
CREATE TRIGGER audit_cash_sales_delete AFTER DELETE ON cash_sales
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','cash_sales',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_cash_sale_items_insert;
CREATE TRIGGER audit_cash_sale_items_insert AFTER INSERT ON cash_sale_items
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','cash_sale_items',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_cash_sale_items_update;
CREATE TRIGGER audit_cash_sale_items_update AFTER UPDATE ON cash_sale_items
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','cash_sale_items',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_cash_sale_items_delete;
CREATE TRIGGER audit_cash_sale_items_delete AFTER DELETE ON cash_sale_items
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','cash_sale_items',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_cash_sale_payments_insert;
CREATE TRIGGER audit_cash_sale_payments_insert AFTER INSERT ON cash_sale_payments
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','cash_sale_payments',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_cash_sale_payments_update;
CREATE TRIGGER audit_cash_sale_payments_update AFTER UPDATE ON cash_sale_payments
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','cash_sale_payments',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_cash_sale_payments_delete;
CREATE TRIGGER audit_cash_sale_payments_delete AFTER DELETE ON cash_sale_payments
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','cash_sale_payments',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_cash_sale_returns_insert;
CREATE TRIGGER audit_cash_sale_returns_insert AFTER INSERT ON cash_sale_returns
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','cash_sale_returns',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_cash_sale_returns_update;
CREATE TRIGGER audit_cash_sale_returns_update AFTER UPDATE ON cash_sale_returns
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','cash_sale_returns',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_cash_sale_returns_delete;
CREATE TRIGGER audit_cash_sale_returns_delete AFTER DELETE ON cash_sale_returns
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','cash_sale_returns',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_cash_sale_return_items_insert;
CREATE TRIGGER audit_cash_sale_return_items_insert AFTER INSERT ON cash_sale_return_items
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','cash_sale_return_items',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_cash_sale_return_items_update;
CREATE TRIGGER audit_cash_sale_return_items_update AFTER UPDATE ON cash_sale_return_items
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','cash_sale_return_items',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
DROP TRIGGER IF EXISTS audit_cash_sale_return_items_delete;
CREATE TRIGGER audit_cash_sale_return_items_delete AFTER DELETE ON cash_sale_return_items
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','cash_sale_return_items',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;


-- Schema v5: prompt-gap completion (references, serials, stock counts,
-- rescheduling, exchanges, purchase returns, maintenance).
CREATE TABLE IF NOT EXISTS customer_references (
  id INTEGER PRIMARY KEY,
  customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
  full_name TEXT NOT NULL,
  relationship TEXT,
  phone TEXT,
  notes TEXT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'))
);
CREATE INDEX IF NOT EXISTS idx_customer_references_customer ON customer_references(customer_id);
CREATE TABLE IF NOT EXISTS product_categories (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1))
);
CREATE TABLE IF NOT EXISTS product_serials (
  id INTEGER PRIMARY KEY,
  product_id INTEGER NOT NULL REFERENCES products(id),
  serial_number TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL DEFAULT 'in_stock' CHECK(status IN ('in_stock','sold','returned','maintenance','damaged')),
  contract_item_id INTEGER REFERENCES contract_items(id),
  sale_item_id INTEGER REFERENCES cash_sale_items(id),
  notes TEXT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'))
);
CREATE INDEX IF NOT EXISTS idx_product_serials_product ON product_serials(product_id,status);
CREATE TABLE IF NOT EXISTS stock_counts (
  id INTEGER PRIMARY KEY,
  count_date TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','approved','cancelled')),
  notes TEXT,
  created_by INTEGER REFERENCES users(id),
  approved_by INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour')),
  approved_at TEXT
);
CREATE TABLE IF NOT EXISTS stock_count_items (
  id INTEGER PRIMARY KEY,
  stock_count_id INTEGER NOT NULL REFERENCES stock_counts(id) ON DELETE CASCADE,
  product_id INTEGER NOT NULL REFERENCES products(id),
  expected_quantity INTEGER NOT NULL,
  counted_quantity INTEGER NOT NULL CHECK(counted_quantity >= 0),
  difference_quantity INTEGER NOT NULL,
  notes TEXT,
  UNIQUE(stock_count_id, product_id)
);
CREATE TABLE IF NOT EXISTS contract_reschedules (
  id INTEGER PRIMARY KEY,
  contract_id INTEGER NOT NULL REFERENCES contracts(id),
  reason TEXT NOT NULL,
  previous_schedule TEXT NOT NULL,
  new_schedule TEXT NOT NULL,
  actor_id INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'))
);
CREATE INDEX IF NOT EXISTS idx_contract_reschedules_contract ON contract_reschedules(contract_id);
CREATE TABLE IF NOT EXISTS product_exchanges (
  id INTEGER PRIMARY KEY,
  sale_id INTEGER REFERENCES cash_sales(id),
  contract_id INTEGER REFERENCES contracts(id),
  customer_id INTEGER NOT NULL REFERENCES customers(id),
  cash_session_id INTEGER REFERENCES cash_sessions(id),
  exchange_date TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour')),
  returned_product_id INTEGER NOT NULL REFERENCES products(id),
  returned_quantity INTEGER NOT NULL CHECK(returned_quantity > 0),
  returned_value_da INTEGER NOT NULL CHECK(returned_value_da >= 0),
  replacement_product_id INTEGER NOT NULL REFERENCES products(id),
  replacement_quantity INTEGER NOT NULL CHECK(replacement_quantity > 0),
  replacement_value_da INTEGER NOT NULL CHECK(replacement_value_da >= 0),
  price_difference_da INTEGER NOT NULL,
  settlement_method TEXT NOT NULL CHECK(settlement_method IN ('cash','bank_transfer','cheque','other')),
  receipt_number TEXT NOT NULL UNIQUE,
  notes TEXT,
  actor_id INTEGER REFERENCES users(id)
);
CREATE INDEX IF NOT EXISTS idx_product_exchanges_customer ON product_exchanges(customer_id,exchange_date);
CREATE TABLE IF NOT EXISTS purchase_returns (
  id INTEGER PRIMARY KEY,
  purchase_id INTEGER NOT NULL REFERENCES purchases(id),
  supplier_id INTEGER NOT NULL REFERENCES suppliers(id),
  cash_session_id INTEGER REFERENCES cash_sessions(id),
  return_date TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour')),
  total_da INTEGER NOT NULL CHECK(total_da > 0),
  settlement_method TEXT NOT NULL CHECK(settlement_method IN ('cash','bank_transfer','cheque','credit','other')),
  receipt_number TEXT NOT NULL UNIQUE,
  notes TEXT,
  actor_id INTEGER REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS purchase_return_items (
  id INTEGER PRIMARY KEY,
  purchase_return_id INTEGER NOT NULL REFERENCES purchase_returns(id) ON DELETE CASCADE,
  purchase_item_id INTEGER NOT NULL REFERENCES purchase_items(id),
  product_id INTEGER NOT NULL REFERENCES products(id),
  quantity INTEGER NOT NULL CHECK(quantity > 0),
  unit_cost_da INTEGER NOT NULL CHECK(unit_cost_da >= 0)
);
CREATE INDEX IF NOT EXISTS idx_purchase_returns_supplier ON purchase_returns(supplier_id,return_date);
CREATE TABLE IF NOT EXISTS maintenance_orders (
  id INTEGER PRIMARY KEY,
  order_number TEXT NOT NULL UNIQUE,
  warranty_id INTEGER REFERENCES warranties(id),
  customer_id INTEGER NOT NULL REFERENCES customers(id),
  product_id INTEGER REFERENCES products(id),
  serial_number TEXT,
  fault_description TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'received' CHECK(status IN ('received','diagnosing','waiting_parts','repairing','ready','delivered','cancelled')),
  received_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%S','now','+1 hour')),
  promised_at TEXT,
  delivered_at TEXT,
  labor_cost_da INTEGER NOT NULL DEFAULT 0 CHECK(labor_cost_da >= 0),
  parts_cost_da INTEGER NOT NULL DEFAULT 0 CHECK(parts_cost_da >= 0),
  charged_da INTEGER NOT NULL DEFAULT 0 CHECK(charged_da >= 0),
  covered_by_warranty INTEGER NOT NULL DEFAULT 0 CHECK(covered_by_warranty IN (0,1)),
  notes TEXT,
  actor_id INTEGER REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS maintenance_parts (
  id INTEGER PRIMARY KEY,
  maintenance_order_id INTEGER NOT NULL REFERENCES maintenance_orders(id) ON DELETE CASCADE,
  product_id INTEGER REFERENCES products(id),
  description TEXT NOT NULL,
  quantity INTEGER NOT NULL CHECK(quantity > 0),
  unit_cost_da INTEGER NOT NULL CHECK(unit_cost_da >= 0)
);
CREATE INDEX IF NOT EXISTS idx_maintenance_orders_status ON maintenance_orders(status,received_at);
CREATE INDEX IF NOT EXISTS idx_maintenance_orders_customer ON maintenance_orders(customer_id,received_at);

DROP TRIGGER IF EXISTS audit_customer_references_insert;
CREATE TRIGGER audit_customer_references_insert AFTER INSERT ON customer_references
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','customer_references',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_customer_references_update;
CREATE TRIGGER audit_customer_references_update AFTER UPDATE ON customer_references
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','customer_references',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_customer_references_delete;
CREATE TRIGGER audit_customer_references_delete AFTER DELETE ON customer_references
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','customer_references',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_product_categories_insert;
CREATE TRIGGER audit_product_categories_insert AFTER INSERT ON product_categories
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','product_categories',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_product_categories_update;
CREATE TRIGGER audit_product_categories_update AFTER UPDATE ON product_categories
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','product_categories',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_product_categories_delete;
CREATE TRIGGER audit_product_categories_delete AFTER DELETE ON product_categories
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','product_categories',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_product_serials_insert;
CREATE TRIGGER audit_product_serials_insert AFTER INSERT ON product_serials
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','product_serials',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_product_serials_update;
CREATE TRIGGER audit_product_serials_update AFTER UPDATE ON product_serials
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','product_serials',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_product_serials_delete;
CREATE TRIGGER audit_product_serials_delete AFTER DELETE ON product_serials
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','product_serials',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_stock_counts_insert;
CREATE TRIGGER audit_stock_counts_insert AFTER INSERT ON stock_counts
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','stock_counts',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_stock_counts_update;
CREATE TRIGGER audit_stock_counts_update AFTER UPDATE ON stock_counts
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','stock_counts',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_stock_counts_delete;
CREATE TRIGGER audit_stock_counts_delete AFTER DELETE ON stock_counts
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','stock_counts',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_stock_count_items_insert;
CREATE TRIGGER audit_stock_count_items_insert AFTER INSERT ON stock_count_items
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','stock_count_items',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_stock_count_items_update;
CREATE TRIGGER audit_stock_count_items_update AFTER UPDATE ON stock_count_items
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','stock_count_items',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_stock_count_items_delete;
CREATE TRIGGER audit_stock_count_items_delete AFTER DELETE ON stock_count_items
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','stock_count_items',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_contract_reschedules_insert;
CREATE TRIGGER audit_contract_reschedules_insert AFTER INSERT ON contract_reschedules
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','contract_reschedules',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_contract_reschedules_update;
CREATE TRIGGER audit_contract_reschedules_update AFTER UPDATE ON contract_reschedules
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','contract_reschedules',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_contract_reschedules_delete;
CREATE TRIGGER audit_contract_reschedules_delete AFTER DELETE ON contract_reschedules
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','contract_reschedules',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_product_exchanges_insert;
CREATE TRIGGER audit_product_exchanges_insert AFTER INSERT ON product_exchanges
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','product_exchanges',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_product_exchanges_update;
CREATE TRIGGER audit_product_exchanges_update AFTER UPDATE ON product_exchanges
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','product_exchanges',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_product_exchanges_delete;
CREATE TRIGGER audit_product_exchanges_delete AFTER DELETE ON product_exchanges
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','product_exchanges',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_purchase_returns_insert;
CREATE TRIGGER audit_purchase_returns_insert AFTER INSERT ON purchase_returns
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','purchase_returns',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_purchase_returns_update;
CREATE TRIGGER audit_purchase_returns_update AFTER UPDATE ON purchase_returns
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','purchase_returns',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_purchase_returns_delete;
CREATE TRIGGER audit_purchase_returns_delete AFTER DELETE ON purchase_returns
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','purchase_returns',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_purchase_return_items_insert;
CREATE TRIGGER audit_purchase_return_items_insert AFTER INSERT ON purchase_return_items
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','purchase_return_items',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_purchase_return_items_update;
CREATE TRIGGER audit_purchase_return_items_update AFTER UPDATE ON purchase_return_items
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','purchase_return_items',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_purchase_return_items_delete;
CREATE TRIGGER audit_purchase_return_items_delete AFTER DELETE ON purchase_return_items
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','purchase_return_items',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_maintenance_orders_insert;
CREATE TRIGGER audit_maintenance_orders_insert AFTER INSERT ON maintenance_orders
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','maintenance_orders',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_maintenance_orders_update;
CREATE TRIGGER audit_maintenance_orders_update AFTER UPDATE ON maintenance_orders
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','maintenance_orders',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_maintenance_orders_delete;
CREATE TRIGGER audit_maintenance_orders_delete AFTER DELETE ON maintenance_orders
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','maintenance_orders',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_maintenance_parts_insert;
CREATE TRIGGER audit_maintenance_parts_insert AFTER INSERT ON maintenance_parts
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'insert','maintenance_parts',NEW.id,'إنشاء سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_maintenance_parts_update;
CREATE TRIGGER audit_maintenance_parts_update AFTER UPDATE ON maintenance_parts
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'update','maintenance_parts',NEW.id,'تعديل سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;

DROP TRIGGER IF EXISTS audit_maintenance_parts_delete;
CREATE TRIGGER audit_maintenance_parts_delete AFTER DELETE ON maintenance_parts
BEGIN
  INSERT INTO audit_log(user_id,action,entity_type,entity_id,details,created_at)
  VALUES((SELECT user_id FROM audit_context WHERE id=1),'delete','maintenance_parts',OLD.id,'حذف سجل',strftime('%Y-%m-%d %H:%M:%S','now','+1 hour'));
END;
