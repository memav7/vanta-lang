"""Offline RC4 demo: python3 -m examples.rc4_secure_stream.
Install the optional cryptography provider for the authenticated-stream example.
No production credentials, network requests or security verdicts are used.
"""
import secrets

from vanta.secure_stream import AEADWireStream
from vanta.security import CredentialBroker, NetworkPolicy, ServiceRule


def main():
    context = b"offline:session-1:client-to-server"
    sender = AEADWireStream(secrets.token_bytes(32), max_chunk_bytes=7)
    # A real receiver obtains a shared session key through an authenticated host
    # key-management mechanism. For this offline example the same instance is used.
    payloads = [b"first record", b"second record"]
    wire = sender.encode(payloads, context=context)
    with sender.open_verified(wire, context=context) as records:
        print("Complete authenticated stream:", list(records) == payloads)

    policy = NetworkPolicy({"demo": ServiceRule("api.example.com")})
    with CredentialBroker(policy) as broker:
        # Synthetic ephemeral token provider; not a real service token.
        handle = broker.register_provider(
            "demo", lambda: secrets.token_urlsafe(24), ttl_seconds=30
        )
        broker.revoke(handle)
    print("Synthetic credential lease revoked; no request was sent.")


if __name__ == "__main__":
    main()
