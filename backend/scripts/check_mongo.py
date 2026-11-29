"""Diagnose the MongoDB connection. Never prints the connection string or password.

Run from the backend folder (with the virtual environment active):

    python scripts/check_mongo.py
"""

import socket
import sys
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import certifi  # noqa: E402
from pymongo import MongoClient  # noqa: E402
from pymongo.errors import OperationFailure, PyMongoError  # noqa: E402

from app.core.config import get_config  # noqa: E402
from app.core.errors import mongo_operation_message  # noqa: E402

TIMEOUT_MS = 10000


def host_of(uri: str) -> str:
    """Host part only: everything after '@', so credentials are never shown."""
    return urlsplit(uri).netloc.rsplit("@", 1)[-1]


def check_uri_format(uri: str) -> None:
    if "<" in uri or ">" in uri:
        print("[WARN] MONGODB_URI still contains < or >. Remove the angle brackets around the password.")
    if uri != uri.strip() or uri[:1] in ("'", '"'):
        print("[WARN] MONGODB_URI has quotes or spaces around it in backend/.env. Remove them.")


def check_network(host: str) -> bool:
    """For mongodb+srv:// URIs: DNS SRV lookup, then a TCP connection to the first servers."""
    try:
        import dns.resolver

        answers = dns.resolver.resolve(f"_mongodb._tcp.{host}", "SRV", lifetime=10)
    except Exception as exc:
        print(f"[FAIL] DNS lookup failed: {type(exc).__name__}: {exc}")
        print("       Your network or DNS may be blocking SRV records. Try a mobile hotspot, set your DNS to")
        print("       8.8.8.8, or use the non-SRV connection string from Atlas (Connect > Drivers > older version).")
        return False

    targets = [str(a.target).rstrip(".") for a in answers]
    print(f"[OK]   DNS lookup found {len(targets)} Atlas servers")

    reachable = 0
    for target in targets[:3]:
        try:
            socket.create_connection((target, 27017), timeout=6).close()
            print(f"[OK]   TCP connection to {target}:27017")
            reachable += 1
        except OSError as exc:
            print(f"[FAIL] TCP connection to {target}:27017 -> {exc}")
    if reachable == 0:
        print("       Port 27017 is unreachable. A firewall, antivirus or VPN may be blocking it, or this")
        print("       computer's IP address is not in Atlas > Network Access (add it, wait a minute, retry).")
        return False
    return True


def main() -> None:
    config = get_config()
    uri = config.mongodb_uri
    scheme = uri.split(":", 1)[0]
    host = host_of(uri)
    print(f"Scheme: {scheme}    Host: {host}    Database: {config.mongodb_db}\n")
    check_uri_format(uri)

    if scheme == "mongodb+srv" and not check_network(host):
        return

    attempts = [("default TLS settings", {}), ("the certifi CA bundle", {"tlsCAFile": certifi.where()})]
    for label, extra in attempts:
        client = MongoClient(uri, serverSelectionTimeoutMS=TIMEOUT_MS, **extra)
        try:
            client.admin.command("ping")
            print(f"[OK]   Connected and logged in using {label}.")
            names = client[config.mongodb_db].list_collection_names()
            print(f"[OK]   Database '{config.mongodb_db}' is reachable ({len(names)} collections).")
            if extra:
                print("\n=> The default TLS settings failed but certifi works.")
                print("   Add MONGODB_USE_CERTIFI=true to backend/.env and restart the backend.")
            else:
                print("\n=> The connection works. Restart the backend (Ctrl+C, then uvicorn again).")
            return
        except OperationFailure as exc:
            message = mongo_operation_message(exc)
            print(f"[FAIL] {label}: {message or exc}")
            if message:  # a login/permission problem is not fixed by changing TLS settings
                return
        except PyMongoError as exc:
            print(f"[FAIL] {label}: {type(exc).__name__}: {str(exc)[:400]}")
        finally:
            client.close()

    print("\nNone of the attempts worked. The [FAIL] lines above contain no password; paste them when asking for help.")


if __name__ == "__main__":
    main()
