"""Phase 3: service-layer permissions, session lockout, documented
reversals, richer audit and the v3 migration."""
from datetime import datetime, timedelta
from pathlib import Path
import re
import sqlite3

import pytest

from daftar_aqsat.core.local_time import local_today
from daftar_aqsat.core.permissions import (
    Actor, PermissionDenied, ROLE_PERMISSIONS, can,
)
from daftar_aqsat.database.connection import (
    backup_application, connect, initialize_database, restore_application,
)
from daftar_aqsat.services.cashbox import CashboxService
from daftar_aqsat.services.contracts import ContractService
from daftar_aqsat.services.customers import CustomerService
from daftar_aqsat.services.documents import DocumentService
from daftar_aqsat.services.finance import FinanceService
from daftar_aqsat.services.payments import PaymentService
from daftar_aqsat.services.products import ProductService
from daftar_aqsat.services.purchases import PurchaseService, SupplierService
from daftar_aqsat.services.reports import ReportService
from daftar_aqsat.services.reversals import ReversalError, ReversalService
from daftar_aqsat.services.sales import SalesService
from daftar_aqsat.services.settings import SettingsService
from daftar_aqsat.services.users import AccountLockedError, UserService

SCHEMA = Path(__file__).parents[1] / "src" / "daftar_aqsat" / "database" / "schema.sql"
TODAY = local_today()
PAST = (TODAY - timedelta(days=30)).isoformat()
FUTURE = (TODAY + timedelta(days=30)).isoformat()
PASSWORD = "long-password-123"


def make_db(tmp_path, name="phase3.sqlite3"):
    db = tmp_path / name
    initialize_database(db, SCHEMA)
    return db


def make_actors(db):
    users = UserService(db)
    owner_id = users.create("owneruser", PASSWORD, "owner")
    owner = Actor(owner_id, "owneruser", "owner")
    actors = {"owner": owner}
    for role in ("manager", "cashier", "viewer"):
        uid = UserService(db, actor=owner).create(f"{role}user", PASSWORD, role)
        actors[role] = Actor(uid, f"{role}user", role)
    return actors


def make_store(tmp_path):
    db = make_db(tmp_path)
    actors = make_actors(db)
    owner = actors["owner"]
    customer = CustomerService(db, actor=owner).create("زبون المرحلة الثالثة")
    product = ProductService(db, actor=owner).create(
        "جهاز", purchase_price_da=50000, cash_price_da=60000,
        installment_price_da=120000, opening_quantity=10)
    CashboxService(db, actor=owner).open_session(100000)
    return db, actors, customer, product


# ------------------------------------------------------------ permissions
def test_permission_matrix_shape():
    assert can(Actor(1, "o", "owner"), "backup.restore")
    assert can(Actor(1, "o", "owner"), "finance.export")
    for role in ("manager", "cashier", "viewer"):
        actor = Actor(2, role, role)
        assert not can(actor, "backup.create")
        assert not can(actor, "backup.restore")
        assert not can(actor, "settings.manage")
        assert not can(actor, "finance.export")
        assert not can(actor, "reports.export")
        assert not can(actor, "users.manage")
        assert not can(actor, "audit.view")
    assert can(Actor(2, "m", "manager"), "reversals.create")
    assert not can(Actor(3, "c", "cashier"), "documents.manage")
    assert not can(Actor(3, "c", "cashier"), "products.manage")
    assert not can(Actor(3, "c", "cashier"), "sales.discount_approve")
    assert ROLE_PERMISSIONS["viewer"]  # view-only, non-empty


def test_service_layer_rejects_roles_without_permission(tmp_path):
    db, actors, customer, product = make_store(tmp_path)
    cashier, viewer, manager = actors["cashier"], actors["viewer"], actors["manager"]

    # Cashier: no documents, prices/stock, contracts, purchasing, export.
    with pytest.raises(PermissionDenied):
        DocumentService(db, tmp_path, actor=cashier).list_for_customer(customer.id)
    with pytest.raises(PermissionDenied):
        ProductService(db, actor=cashier).create("جديد")
    with pytest.raises(PermissionDenied):
        ProductService(db, actor=cashier).adjust_stock(product, 1, "x")
    with pytest.raises(PermissionDenied):
        ContractService(db, actor=cashier).create(
            customer.id, product, 1, 0, 3, FUTURE, PAST)
    with pytest.raises(PermissionDenied):
        SupplierService(db, actor=cashier).create("مورد")
    with pytest.raises(PermissionDenied):
        FinanceService(db, actor=cashier).export_excel(
            tmp_path / "x.xlsx", PAST, TODAY.isoformat())
    with pytest.raises(PermissionDenied):
        SettingsService(db, actor=manager).set_many({"shop_name": "x"})
    with pytest.raises(PermissionDenied):
        backup_application(db, tmp_path, tmp_path / "b.zip", actor=manager)
    with pytest.raises(PermissionDenied):
        ReportService(db, actor=manager).inventory(tmp_path / "i.xlsx")
    with pytest.raises(PermissionDenied):
        UserService(db, actor=manager).list()
    with pytest.raises(PermissionDenied):
        UserService(db, actor=manager).audit_events()
    with pytest.raises(PermissionDenied):
        ReversalService(db, actor=cashier).reverse_expense(1, "سبب")

    # Viewer: look only.
    assert ProductService(db, actor=viewer).list()
    assert FinanceService(db, actor=viewer).summary(PAST, TODAY.isoformat())
    with pytest.raises(PermissionDenied):
        CashboxService(db, actor=viewer).add_expense(100, "كهرباء")
    with pytest.raises(PermissionDenied):
        SalesService(db, actor=viewer).create_sale(
            customer.id, [{"product_id": product, "quantity": 1,
                           "unit_price_da": 60000}])
    with pytest.raises(PermissionDenied):
        CustomerService(db, actor=viewer).create("زبون آخر")

    # Cashier can do the daily job; manager can run the shop.
    sale_id = SalesService(db, actor=cashier).create_sale(
        customer.id, [{"product_id": product, "quantity": 1,
                       "unit_price_da": 60000}])
    assert sale_id
    # ...but cannot approve their own below-cost discount.
    with pytest.raises(PermissionDenied):
        SalesService(db, actor=cashier).create_sale(
            customer.id, [{"product_id": product, "quantity": 1,
                           "unit_price_da": 1000}],
            discount_approved=True, discount_reason="عرض")
    contract_id = ContractService(db, actor=manager).create(
        customer.id, product, 1, 0, 3, FUTURE, PAST)
    installment = ContractService(db, actor=manager).installments(contract_id)[0]
    assert PaymentService(db, actor=cashier).collect(installment["id"], 10000)


# ------------------------------------------------------------ login/session
def test_login_lockout_and_password_change(tmp_path):
    db = make_db(tmp_path)
    users = UserService(db)
    uid = users.create("lockuser", PASSWORD, "cashier")
    now = datetime(2026, 12, 11, 10, 0, 0)
    for _ in range(4):
        assert users.authenticate("lockuser", "wrong-password", now=now) is None
    with pytest.raises(AccountLockedError):
        users.authenticate("lockuser", "wrong-password", now=now)
    # Even the right password is refused while locked.
    with pytest.raises(AccountLockedError):
        users.authenticate("lockuser", PASSWORD,
                           now=now + timedelta(minutes=5))
    # After the lock expires, login works and resets the counter.
    user = users.authenticate("lockuser", PASSWORD,
                              now=now + timedelta(minutes=16))
    assert user["id"] == uid
    with connect(db) as conn:
        row = conn.execute(
            "SELECT failed_login_count, locked_until FROM users WHERE id=?",
            (uid,)).fetchone()
        assert row[0] == 0 and row[1] is None
        actions = [r[0] for r in conn.execute(
            "SELECT action FROM audit_log WHERE entity_type='user'")]
        assert actions.count("login_failed") == 5
        assert "login_locked" in actions
        details = " ".join(r[0] or "" for r in conn.execute(
            "SELECT details FROM audit_log"))
        assert "wrong-password" not in details

    actor = Actor(uid, "lockuser", "cashier")
    with pytest.raises(ValueError):
        UserService(db, actor=actor).change_password(
            uid, "not-the-password", "new-long-password-1")
    UserService(db, actor=actor).change_password(
        uid, PASSWORD, "new-long-password-1")
    assert users.authenticate("lockuser", PASSWORD) is None
    assert users.authenticate("lockuser", "new-long-password-1")["id"] == uid


def test_audit_identity_cleared_on_initialize_and_restore(tmp_path):
    db, actors, _customer, _product = make_store(tmp_path)
    users = UserService(db, actor=actors["owner"])
    users.set_current_actor(actors["owner"].id)
    archive = tmp_path / "backup.zip"
    backup_application(db, tmp_path, archive, actor=actors["owner"], password="backup-password-1")
    with connect(db) as conn:
        assert "backup_created" in [r[0] for r in conn.execute(
            "SELECT action FROM audit_log WHERE entity_type='backup'")]
    restore_application(archive, db, tmp_path, actor=actors["owner"], password="backup-password-1")
    initialize_database(db, SCHEMA)
    with connect(db) as conn:
        assert conn.execute(
            "SELECT user_id FROM audit_context WHERE id=1").fetchone()[0] is None
        actions = [r[0] for r in conn.execute(
            "SELECT action FROM audit_log WHERE entity_type='backup'")]
        # The restored snapshot predates its own creation audit row;
        # the restore itself is audited into the restored database.
        assert "backup_restored" in actions


# --------------------------------------------------------------- reversals
def test_reverse_payment_restores_balance_and_cash(tmp_path):
    db, actors, customer, product = make_store(tmp_path)
    owner, manager = actors["owner"], actors["manager"]
    contract_id = ContractService(db, actor=owner).create(
        customer.id, product, 1, 20000, 2, FUTURE, PAST)
    installment = ContractService(db, actor=owner).installments(contract_id)[0]
    payment_id = PaymentService(db, actor=owner).collect(
        installment["id"], 50000)
    cash_before = CashboxService(db, actor=owner).summary()["expected_balance_da"]

    comp = ReversalService(db, actor=manager).reverse_payment(
        payment_id, "تحصيل مكرر بالخطأ")
    assert comp != payment_id
    inst = ContractService(db, actor=owner).installments(contract_id)[0]
    assert inst["paid_da"] == 0 and inst["status"] == "pending"
    cash_after = CashboxService(db, actor=owner).summary()["expected_balance_da"]
    assert cash_before - cash_after == 50000
    # Original row kept, compensating row linked.
    with connect(db) as conn:
        rows = conn.execute(
            "SELECT amount_da, is_reversal, reversal_of_id FROM payments "
            "WHERE installment_id=? ORDER BY id", (installment["id"],)).fetchall()
        assert [(r[0], r[1]) for r in rows] == [(50000, 0), (-50000, 1)]
        assert rows[1][2] == payment_id
    with pytest.raises(ReversalError):
        ReversalService(db, actor=manager).reverse_payment(
            payment_id, "مرة ثانية")
    with pytest.raises(ReversalError):
        ReversalService(db, actor=manager).reverse_payment(comp, "عكس العكس")
    with pytest.raises(ReversalError):
        ReversalService(db, actor=manager).reverse_payment(payment_id, "")


def test_reverse_expense_and_supplier_payment(tmp_path):
    db, actors, customer, product = make_store(tmp_path)
    owner = actors["owner"]
    expense_id = CashboxService(db, actor=owner).add_expense(
        3000, "كهرباء", "فاتورة")
    supplier = SupplierService(db, actor=owner).create("مورد")
    purchase = PurchaseService(db, actor=owner).create(
        supplier, [{"product_id": product, "quantity": 1,
                    "unit_cost_da": 40000}], paid_da=10000)
    payment_id = PurchaseService(db, actor=owner).pay(purchase, 15000)
    assert SupplierService(db, actor=owner).list()[0]["balance_da"] == 15000

    reversals = ReversalService(db, actor=owner)
    reversals.reverse_expense(expense_id, "مصروف مسجل مرتين")
    reversals.reverse_supplier_payment(payment_id, "تسديد لفاتورة خاطئة")
    summary = CashboxService(db, actor=owner).summary()
    assert summary["expenses_da"] == 0
    assert SupplierService(db, actor=owner).list()[0]["balance_da"] == 30000
    with connect(db) as conn:
        assert conn.execute(
            "SELECT paid_da FROM purchases WHERE id=?",
            (purchase,)).fetchone()[0] == 10000


def test_reverse_sale_and_return_restore_stock_and_money(tmp_path):
    db, actors, customer, product = make_store(tmp_path)
    owner = actors["owner"]
    sales = SalesService(db, actor=owner)
    sale_id = sales.create_sale(
        customer.id, [{"product_id": product, "quantity": 2,
                       "unit_price_da": 60000}])
    item = sales.sale_items(sale_id)[0]
    return_id = sales.return_item(item["id"], 1, "cash")
    assert ProductService(db, actor=owner).list()[0]["quantity_on_hand"] == 9

    reversals = ReversalService(db, actor=owner)
    # Sale cannot be reversed while a return stands.
    with pytest.raises(ReversalError):
        reversals.reverse_cash_sale(sale_id, "بيع خاطئ")
    reversals.reverse_cash_sale_return(return_id, "إرجاع مسجل بالخطأ")
    assert ProductService(db, actor=owner).list()[0]["quantity_on_hand"] == 8
    assert sales.list_sales()[0]["status"] == "paid"
    assert sales.list_sales()[0]["refunded_da"] == 0

    reversals.reverse_cash_sale(sale_id, "بيع لزبون آخر بالخطأ")
    assert ProductService(db, actor=owner).list()[0]["quantity_on_hand"] == 10
    sale = sales.list_sales()[0]
    assert sale["status"] == "cancelled"
    summary = FinanceService(db, actor=owner).summary(PAST, TODAY.isoformat())
    assert summary["pos_collections_da"] == 0
    assert summary["sales_net_da"] == 0
    with pytest.raises(ReversalError):
        reversals.reverse_cash_sale(sale_id, "مرة ثانية")


def test_contract_cancel_default_and_waive(tmp_path):
    db, actors, customer, product = make_store(tmp_path)
    owner, manager = actors["owner"], actors["manager"]
    contracts = ContractService(db, actor=owner)
    reversals = ReversalService(db, actor=manager)

    # Waive one installment; contract completes when the rest is paid.
    contract_id = contracts.create(customer.id, product, 1, 0, 2, FUTURE, PAST)
    first, second = contracts.installments(contract_id)
    reversals.waive_installment(first["id"], "إعفاء موثق من الإدارة")
    with pytest.raises(ReversalError):
        reversals.waive_installment(first["id"], "مرة ثانية")
    PaymentService(db, actor=owner).collect(second["id"], second["amount_due_da"])
    assert contracts.list()[0]["status"] == "completed"

    # Defaulted transition is controlled both ways.
    other = contracts.create(customer.id, product, 1, 0, 2, FUTURE, PAST)
    reversals.set_contract_defaulted(other, "توقف عن السداد")
    with pytest.raises(ReversalError):
        reversals.set_contract_defaulted(other, "مرة ثانية")
    reversals.set_contract_defaulted(other, "استأنف السداد", defaulted=False)

    # Cancel needs zero net receipts; stock comes back.
    stock_before = ProductService(db, actor=owner).list()[0]["quantity_on_hand"]
    reversals.cancel_contract(other, "إلغاء بطلب الزبون قبل التسليم")
    assert ProductService(db, actor=owner).list()[0]["quantity_on_hand"] == stock_before + 1
    row = next(c for c in contracts.list() if c["id"] == other)
    assert row["status"] == "cancelled"

    # A contract with a standing receipt cannot be cancelled directly.
    third = contracts.create(customer.id, product, 1, 10000, 2, FUTURE, PAST)
    with pytest.raises(ReversalError):
        reversals.cancel_contract(third, "إلغاء مباشر")


def test_reversal_and_export_audit_trail(tmp_path):
    db, actors, customer, product = make_store(tmp_path)
    owner = actors["owner"]
    expense_id = CashboxService(db, actor=owner).add_expense(1000, "نقل")
    ReversalService(db, actor=owner).reverse_expense(expense_id, "خطأ إدخال")
    FinanceService(db, actor=owner).export_excel(
        tmp_path / "fin.xlsx", PAST, TODAY.isoformat())
    ReportService(db, actor=owner).inventory(tmp_path / "inv.xlsx")
    SettingsService(db, actor=owner).set_many({"shop_name": "محل الاختبار"})
    events = UserService(db, actor=owner).audit_events()
    by_action = {}
    for event in events:
        by_action.setdefault(event["action"], []).append(event)
    assert by_action["reversal"][0]["before_value"]
    assert by_action["reversal"][0]["after_value"]
    assert "خطأ إدخال" in by_action["reversal"][0]["details"]
    assert by_action["finance_exported"]
    assert by_action["report_exported"]
    assert by_action["settings_changed"]


# ---------------------------------------------------------------- migration
def test_migration_upgrades_phase2_database(tmp_path):
    db = tmp_path / "legacy3.sqlite3"
    legacy = SCHEMA.read_text(encoding="utf-8")
    legacy = legacy.replace(
        "refund_amount_da <> 0 OR is_reversal = 0", "refund_amount_da >= 0")
    # Strip phase-3 additions to recreate a phase-2 shape.
    legacy = "\n".join(
        line for line in legacy.splitlines()
        if "failed_login_count" not in line
        and "locked_until" not in line
        and "before_value" not in line
        and "after_value" not in line
        and "reversal_of_id" not in line
        and "is_reversal" not in line
        and "reversal_reason" not in line)
    legacy = re.sub(r"-- One documented reversal.*?idx_financial_reversals_entity\n"
                    r"\s+ON financial_reversals\(entity_type, entity_id\);\n",
                    "", legacy, flags=re.S)
    legacy = legacy.replace("amount_da <> 0", "amount_da > 0")
    legacy = legacy.replace("quantity <> 0", "quantity > 0")
    legacy = re.sub(r",\n\);", "\n);", legacy)
    legacy = legacy.replace(
        "status IN ('paid','partially_returned','returned','cancelled')",
        "status IN ('paid','partially_returned','returned')")
    conn = sqlite3.connect(db)
    conn.executescript(legacy)
    conn.executescript(
        """
        INSERT INTO customers(id,customer_code,full_name) VALUES(1,'C-1','قديم');
        INSERT INTO products(id,name,purchase_price_da,cash_price_da,
          installment_price_da,quantity_on_hand) VALUES(1,'جهاز',50000,60000,120000,5);
        INSERT INTO users(id,username,password_hash,role)
          VALUES(1,'oldowner','hash','owner');
        INSERT INTO cash_sessions(id,opening_balance_da,status) VALUES(1,0,'open');
        INSERT INTO expenses(id,cash_session_id,expense_date,category,amount_da)
          VALUES(1,1,'2026-01-01','كهرباء',2000);
        INSERT INTO audit_context(id,user_id) VALUES(1,1)
          ON CONFLICT(id) DO UPDATE SET user_id=1;
        """)
    conn.commit()
    conn.close()

    initialize_database(db, SCHEMA)
    initialize_database(db, SCHEMA)  # idempotent

    with connect(db) as check:
        assert check.execute("PRAGMA user_version").fetchone()[0] == 4
        user_cols = {r[1] for r in check.execute("PRAGMA table_info(users)")}
        assert {"failed_login_count", "locked_until"} <= user_cols
        assert check.execute(
            "SELECT user_id FROM audit_context WHERE id=1").fetchone()[0] is None
        assert check.execute(
            "SELECT COUNT(*) FROM financial_reversals").fetchone()[0] == 0
        # Negative compensating rows are now allowed; old data preserved.
        check.execute(
            "INSERT INTO expenses(cash_session_id,expense_date,category,"
            "amount_da,reversal_of_id,is_reversal) "
            "VALUES(1,'2026-01-02','كهرباء',-2000,1,1)")
        assert check.execute(
            "SELECT COALESCE(SUM(amount_da),0) FROM expenses").fetchone()[0] == 0
        triggers = {r[0] for r in check.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger'")}
        assert "audit_expenses_insert" in triggers
