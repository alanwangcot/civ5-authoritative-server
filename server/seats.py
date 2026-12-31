# Copyright (c) 2026 Alan Wang
"""Invitations. Each one opens a single seat of a single match, over TLS.

The invitation file holds a random ticket and the fingerprint of the match's
own certificate. Whoever has the file can take the seat, so send it privately.
"""
import asyncio
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import ssl
import subprocess

JOIN_SECONDS = 180  # Time to load Civ V and join before an idle connection gives up its seat
LINE = 1 << 20  # Bytes. A player with many units and cities reports them all in one line.
LIFETIME = 365  # Days


def endpoint(value):
    """A host name or an IP address that players can connect to."""
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        label = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
        value = value.lower()
        if (len(value) > 253 or not re.search("[a-z]", value)
                or not all(re.fullmatch(label, part) for part in value.split("."))):
            raise ValueError(f"{value!r} is not a host name or an IP address") from None
        return value, "DNS"
    if address.version == 6 and address.ipv4_mapped:
        address = address.ipv4_mapped
    if address.is_unspecified or address.is_multicast or str(address) == "255.255.255.255" or "%" in value:
        raise ValueError("Players need the address of one computer")
    return str(address), "IP"


def certificate(folder, host, kind):
    """Make the match's own certificate and return its fingerprint."""
    openssl = shutil.which("openssl")
    if not openssl and os.name == "nt" and (git := shutil.which("git")):
        openssl = Path(git).parents[1] / "usr/bin/openssl.exe"
    subprocess.run([openssl or "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256",
                    "-days", str(LIFETIME), "-subj", "/CN=" + (host if len(host) <= 64 else "Civ V match"),
                    "-addext", f"subjectAltName={kind}:{host}", "-out", folder / "match.crt", "-keyout", folder / "match.key"],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    der = ssl.PEM_cert_to_DER_cert((folder / "match.crt").read_text(encoding="ascii"))
    return hashlib.sha256(der).hexdigest()


def invite(folder, settings, build):
    """Write the invitations of a new match and return their paths, first the first player's."""
    host, kind = endpoint(settings["address"])
    fingerprint = certificate(folder, host, kind)
    paths, tickets = [], []
    (folder / "invitations").mkdir()
    for number, player in enumerate(settings["players"], 1):
        ticket = secrets.token_hex(32)
        name = re.sub(r"[^\w-]", "", player["name"])
        path = folder / "invitations" / f"{number}-{name}.civ5join"
        data = dict(host=host, port=settings["port"], certificate=fingerprint, ticket=ticket, build=build)
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="ascii") as file:
            json.dump(data, file, separators=(",", ":"))
        paths.append(path)
        tickets.append(ticket)
    with os.fdopen(os.open(folder / "tickets.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
        json.dump(tickets, file)
    return paths


async def authenticate(reader, tickets):
    """The seat of a connection's ticket, or None."""
    # Limit only the introduction. Later reports need the normal stream
    # buffer, and a request that has already arrived must remain in it.
    line = bytearray()
    for _ in range(128):
        byte = await reader.readexactly(1)
        if byte == b"\n":
            request = json.loads(line.decode("ascii"))
            if isinstance(request, dict) and request.keys() == {"ticket"}:
                value = request["ticket"]
                if isinstance(value, str) and value.isascii():
                    for seat, ticket in enumerate(tickets):
                        if secrets.compare_digest(ticket, value):
                            return seat
            return None
        line.extend(byte)
    return None


async def listen(match, folder, settings):
    """Admit the players. The files from invite() stay the same for the whole match."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(folder / "match.crt", folder / "match.key")
    tickets = json.loads((folder / "tickets.json").read_text(encoding="ascii"))

    async def admit(reader, writer):
        try:
            seat = await asyncio.wait_for(authenticate(reader, tickets), 5)
        except (ValueError, asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError):
            seat = None
        if seat is None:
            writer.write(b'{"denied":true}\n')
        elif seat in match.clients:
            writer.write(b'{"busy":true}\n')
        else:
            writer.write(b'{"seat":%d}\n' % seat)
            # Presence checks start when Civ V joins. If a PC is lost at the
            # menu, this computer may never see it close. Release that seat. A
            # helper that is still running reconnects when its player joins.
            release = asyncio.get_running_loop().call_later(
                JOIN_SECONDS, lambda: seat in match.joined or writer.transport.abort())
            try:
                # Match.connect reserves the seat before its first await.
                await match.connect(seat, reader, writer)
            finally:
                release.cancel()
            return
        writer.close()

    return await asyncio.start_server(admit, settings["listen"], settings["port"], ssl=context,
                                      ssl_handshake_timeout=5, limit=LINE)
