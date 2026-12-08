"""Persistent shop preferences stored in the local SQLite database."""
from pathlib import Path
from daftar_aqsat.database.connection import connect


class SettingsService:
    def __init__(self,database_path):self.database_path=Path(database_path)

    def get(self,key,default=""):
        with connect(self.database_path) as db:
            row=db.execute("SELECT setting_value FROM app_settings WHERE setting_key=?",(key,)).fetchone()
        return row["setting_value"] if row else default

    def all(self):
        with connect(self.database_path) as db:
            return {x["setting_key"]:x["setting_value"] for x in db.execute("SELECT setting_key,setting_value FROM app_settings")}

    def set_many(self,values:dict):
        with connect(self.database_path) as db:
            for key,value in values.items():
                db.execute("INSERT INTO app_settings(setting_key,setting_value) VALUES(?,?) ON CONFLICT(setting_key) DO UPDATE SET setting_value=excluded.setting_value",
                    (str(key),str(value)))
