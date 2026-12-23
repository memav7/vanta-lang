"""Offline integration demo: trusted host registers narrow Vanta capabilities.
Run from the project root: python3 -m examples.host_demo
No real network request, production credential, or malware verdict is used.
"""
import secrets
import sqlite3
import tempfile
from pathlib import Path
from vanta.lang import Native, run
from vanta.security import CSRFProtection, NetworkPolicy, ServiceRule, SecurityError, SecureUploads, UploadPolicy
from vanta.compute import AEADStream, SafeDatabase, PersistentVector, batches


def main():
    policy = NetworkPolicy({"credit": ServiceRule("api.example.com", paths=("/v1/score",))})
    natives = {
        "approveScore": Native(("UntrustedString",), "ApprovedEndpoint",
            lambda value: policy.approve("credit", value.value)),
        "isApproved": Native(("ApprovedEndpoint",), "Bool",
            lambda endpoint: policy._rule(endpoint).host == "api.example.com")
    }
    run('fn main() { let route = untrusted("/v1/score"); let approved = approveScore(route); print(isApproved(approved)); }', natives=natives)
    csrf = CSRFProtection(secrets.token_bytes(32), "https://portal.example.com")
    token = csrf.issue("demo-session")
    csrf.verify("POST", "demo-session", token, {"Origin":"https://portal.example.com", "Sec-Fetch-Site":"same-origin"})
    print("CSRF: accepted verified same-origin request")
    try:
        SecureUploads(UploadPolicy(), secrets.token_bytes(32), None).process("demo.json", "application/json", b'{}')
    except SecurityError:
        print("Upload: rejected without trusted scanner")
    previous = PersistentVector.from_iterable(range(100))
    updated = previous.set(10, 500)
    print("Immutable vector:", previous[10], "->", updated[10])
    print("Batches:", list(batches(range(5), 2)))
    try:
        encryption = AEADStream(secrets.token_bytes(32))
        frames = list(encryption.encrypt([b"event1", b"event2"], context=b"demo-topic"))
        print("Encrypted stream integrity:", list(encryption.decrypt(frames, context=b"demo-topic")) == [b"event1", b"event2"])
    except RuntimeError as error:
        print("Optional AEAD provider unavailable:", type(error).__name__)
    with tempfile.TemporaryDirectory() as temp:
        path = str(Path(temp) / "demo.db")
        with sqlite3.connect(path) as conn:
            conn.execute("create table payments (id integer primary key, amount integer not null)")
        with SafeDatabase(path) as db:
            db.register_write("add", "INSERT INTO payments VALUES (?, ?)", (int, int))
            db.register_read("find", "SELECT amount FROM payments WHERE id = ?", (int,), (("amount", int),))
            db.execute_once("demo-transaction", "add", (1, 250))
            db.execute_once("demo-transaction", "add", (1, 250))
            print("Idempotent SQLite payment:", db.read("find", (1,))[0]["amount"])

if __name__ == "__main__":
    main()
