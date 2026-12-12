"""Warranty registration and after-sales service."""
from datetime import date
from pathlib import Path
from daftar_aqsat.core.permissions import Actor, require
from daftar_aqsat.core.local_time import local_today
from daftar_aqsat.database.connection import connect


class WarrantyService:
    def __init__(self, database_path, actor=None):
        self.database_path = Path(database_path)
        self.actor = actor

    def create(self,contract_item_id:int,start_date:str,end_date:str,provider:str=""):
        require(self.actor, "warranties.manage")
        try:
            start=date.fromisoformat(start_date); end=date.fromisoformat(end_date)
        except ValueError as exc: raise ValueError("تاريخ الضمان غير صالح.") from exc
        if end<start: raise ValueError("تاريخ نهاية الضمان يسبق بدايته.")
        with connect(self.database_path) as db:
            if db.execute("SELECT id FROM contract_items WHERE id=?",(contract_item_id,)).fetchone() is None:
                raise ValueError("عنصر العقد غير موجود.")
            cur=db.execute("INSERT INTO warranties(contract_item_id,start_date,end_date,provider,status) VALUES(?,?,?,?,?)",
                (contract_item_id,start.isoformat(),end.isoformat(),provider.strip(),"active" if end>=local_today() else "expired"))
            return int(cur.lastrowid)

    def list(self,search:str=""):
        require(self.actor, "warranties.view")
        term=f"%{search.strip()}%"
        with connect(self.database_path) as db:
            rows=db.execute("""SELECT w.*,ci.description,ci.quantity,c.contract_number,cu.full_name,
                CASE WHEN w.status IN ('claimed','resolved') THEN w.status
                     WHEN w.end_date<? THEN 'expired' ELSE 'active' END AS current_status
                FROM warranties w JOIN contract_items ci ON ci.id=w.contract_item_id
                JOIN contracts c ON c.id=ci.contract_id JOIN customers cu ON cu.id=c.customer_id
                WHERE cu.full_name LIKE ? OR c.contract_number LIKE ? OR ci.description LIKE ?
                ORDER BY w.end_date DESC""",(term,term,term,local_today().isoformat())).fetchall()
        return [dict(x) for x in rows]

    def update_status(self,warranty_id:int,status:str):
        require(self.actor, "warranties.manage")
        if status not in {"active","expired","claimed","resolved"}: raise ValueError("حالة الضمان غير صالحة.")
        with connect(self.database_path) as db:
            cur=db.execute("UPDATE warranties SET status=? WHERE id=?",(status,warranty_id))
            if cur.rowcount==0: raise LookupError("سجل الضمان غير موجود.")
