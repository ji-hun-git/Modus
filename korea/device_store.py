"""Atomic, opaque workspaces on loopback. Sessions are scoped to a single profile."""
from contextlib import closing
import base64
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets
import sqlite3
from threading import Lock
import time


class DeviceError(Exception):
    def __init__(self, status):
        self.status = status


class DeviceStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.sessions = {}
        self.lock = Lock()
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE TABLE IF NOT EXISTS profiles (name TEXT PRIMARY KEY, salt BLOB NOT NULL, verifier BLOB NOT NULL, revision INTEGER NOT NULL, blob TEXT NOT NULL, previous TEXT)")
            db.commit()

    def owner(self, token):
        with self.lock:
            owner, expires = self.sessions.get(token, (None, 0))
            if expires <= time.monotonic():
                self.sessions.pop(token, None)
                raise DeviceError(401)
            return owner

    @staticmethod
    def envelope(blob):
        try:
            v = json.loads(blob)
            if set(v) != {"format", "salt", "iv", "data"} or v["format"] != "modus-private-v1":
                raise ValueError()
            for k, size in [("salt",16),("iv",12),("data",None)]:
                data = base64.b64decode(v[k], validate=True)
                if (size and len(data) != size) or (not size and len(data) < 17):
                    raise ValueError()
        except (ValueError, TypeError, KeyError):
            raise DeviceError(400) from None
        return blob

    def perform(self, action, body, token):
        if not isinstance(body,dict):
            raise DeviceError(400)
        with closing(sqlite3.connect(self.path,timeout=10)) as db, db:
            if action in ("create","unlock"):
                name, proof = body.get("name"), body.get("proof")
                if not isinstance(name,str) or not re.fullmatch(r"[\w-]{1,48}",name) or not isinstance(proof,str) or not re.fullmatch(r"[0-9a-f]{64}",proof):
                    raise DeviceError(400)
                if action == "create":
                    blob = self.envelope(body.get("blob"))
                    salt = secrets.token_bytes(16)
                    verifier = hashlib.scrypt(proof.encode(),salt=salt,n=2**14,r=8,p=1)
                    try:
                        db.execute("INSERT INTO profiles VALUES(?,?,?,1,?,NULL)",(name,salt,verifier,blob))
                    except sqlite3.IntegrityError:
                        raise DeviceError(409) from None
                row = db.execute("SELECT salt,verifier,revision,blob,previous FROM profiles WHERE name=?",(name,)).fetchone()
                if not row or not hmac.compare_digest(row[1],hashlib.scrypt(proof.encode(),salt=row[0],n=2**14,r=8,p=1)):
                    raise DeviceError(401)
                issued = secrets.token_urlsafe(32)
                with self.lock:
                    self.sessions = {k:v for k,v in self.sessions.items() if v[1]>time.monotonic()}
                    self.sessions[issued] = (name,time.monotonic()+8*3600)
                return dict(token=issued,revision=row[2],blob=row[3],recoverable=row[4] is not None)
            name = self.owner(token)
            if action == "lock":
                with self.lock:
                    self.sessions.pop(token,None)
                return {"locked":True}
            if action == "previous":
                row = db.execute("SELECT previous,revision FROM profiles WHERE name=?",(name,)).fetchone()
                if not row[0]:
                    raise DeviceError(404)
                return {"blob":row[0],"revision":row[1]}
            if action != "save":
                raise DeviceError(404)
            blob, revision = self.envelope(body.get("blob")), body.get("revision")
            if type(revision) is not int or revision < 1:
                raise DeviceError(400)
            updated = db.execute("UPDATE profiles SET previous=blob, blob=?,revision=revision+1 WHERE name=? AND revision=?", (blob,name,revision))
            if updated.rowcount != 1:
                raise DeviceError(409)
            return {"revision":revision+1}
