"""Local ledger for user-entered exposure observations; no bookmaker account sync."""
from __future__ import annotations
import json,sqlite3,uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any,Iterator

class RiskLedger:
    def __init__(self,database_path:str|Path)->None:
        self.database_path=str(database_path)
        if self.database_path!=":memory:":Path(self.database_path).expanduser().parent.mkdir(parents=True,exist_ok=True)
        with self._connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS risk_entries(
              entry_id TEXT PRIMARY KEY,user_id TEXT NOT NULL,occurred_at TEXT NOT NULL,
              stake REAL NOT NULL,net_result REAL,status TEXT NOT NULL,metadata_json TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS idx_risk_entries_user_time ON risk_entries(user_id,occurred_at)")
    @contextmanager
    def _connection(self)->Iterator[sqlite3.Connection]:
        db=self._connect()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
    def _connect(self):
        db=sqlite3.connect(self.database_path,timeout=30);db.row_factory=sqlite3.Row
        db.execute("PRAGMA busy_timeout=30000");return db
    def record(self,user_id:str,occurred_at:str,stake:float,status:str,
               net_result:float|None=None,metadata:dict[str,Any]|None=None)->dict[str,Any]:
        if not user_id.strip() or not occurred_at.strip() or stake<0:raise ValueError("valid user, timestamp and non-negative stake are required")
        eid=str(uuid.uuid4())
        with self._connection() as db:
            db.execute("INSERT INTO risk_entries VALUES(?,?,?,?,?,?,?)",
              (eid,user_id,occurred_at,stake,net_result,status,json.dumps(metadata or {},ensure_ascii=False,default=str)))
        return {"entry_id":eid,"user_id":user_id,"occurred_at":occurred_at,"stake":stake,"net_result":net_result,"status":status}
    def summary(self,user_id:str,since:str)->dict[str,Any]:
        with self._connection() as db:
            row=db.execute("""SELECT COUNT(*) entries,COALESCE(SUM(stake),0) stakes,
              COALESCE(SUM(CASE WHEN net_result<0 THEN -net_result ELSE 0 END),0) losses,
              COALESCE(SUM(CASE WHEN status IN ('open','pending') THEN stake ELSE 0 END),0) exposure
              FROM risk_entries WHERE user_id=? AND occurred_at>=?""",(user_id,since)).fetchone()
        return {"user_id":user_id,"since":since,"entries":row["entries"],"stakes":row["stakes"],
          "net_losses":row["losses"],"open_exposure":row["exposure"],"source":"user_entered_records",
          "coverage_warning":"This ledger is not connected to bookmaker accounts and may be incomplete."}
    def export_user_data(self, user_id: str) -> list[dict[str, Any]]:
        """Export all self-entered ledger records for one account."""
        if not isinstance(user_id, str) or not user_id.strip():
            raise ValueError("user_id is required")
        with self._connection() as db:
            rows = db.execute(
                """SELECT entry_id,occurred_at,stake,net_result,status,metadata_json
                   FROM risk_entries WHERE user_id=?
                   ORDER BY occurred_at DESC,entry_id DESC""",
                (user_id.strip(),),
            ).fetchall()
        return [
            {
                "entry_id": row["entry_id"],
                "occurred_at": row["occurred_at"],
                "stake": row["stake"],
                "net_result": row["net_result"],
                "status": row["status"],
                "metadata": json.loads(row["metadata_json"]),
            }
            for row in rows
        ]

