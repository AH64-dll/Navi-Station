"""Keep Navi OS on the internet and away from this PC and the local network.

QEMU's built-in network lets a guest open connections to the host's own
localhost and to everything the host can reach. Agents are administrators in the
guest, so the limit has to be on this side. QEMU hands every packet the guest
sends to this filter and only delivers what comes back.
"""
import ipaddress
import socket
import struct
import threading

HOST = ipaddress.ip_address("10.0.2.2")
DNS = ipaddress.ip_address("10.0.2.3")
EVERYONE = ipaddress.ip_address("255.255.255.255")
CARRIER = ipaddress.ip_network("100.64.0.0/10")


def permitted(frame):
    """Decide about one Ethernet frame sent by the guest."""
    if len(frame) < 34:
        return frame[12:14] == b"\x08\x06"  # ARP stays inside QEMU.
    kind = frame[12:14]
    if kind == b"\x08\x06":
        return True
    if kind != b"\x08\x00" or frame[14] >> 4 != 4:
        return False
    header = (frame[14] & 15) * 4
    if header < 20 or len(frame) < 14 + header:
        return False
    target = ipaddress.ip_address(frame[30:34])
    if target in (HOST, DNS, EVERYONE):
        # Only name lookups and address assignment. QEMU would pass other ports
        # on to this PC or to its real name server, which is often the router.
        fragment = struct.unpack(">H", frame[20:22])[0] & 0x3FFF
        if fragment or len(frame) < 14 + header + 4:
            return False
        protocol = frame[23]
        port = struct.unpack(">H", frame[14 + header + 2:14 + header + 4])[0]
        if target == DNS:
            return port == 53 and protocol in (6, 17)
        return port == 67 and protocol == 17
    return target.is_global and not target.is_multicast and target not in CARRIER


class Guard:
    def __init__(self):
        self.listeners = [socket.create_server(("127.0.0.1", 0), backlog=1) for _ in range(2)]
        self.sockets = []
        self.local = set()
        self.blocked = 0
        threading.Thread(target=self.serve, daemon=True).start()

    def arguments(self):
        ports = [item.getsockname()[1] for item in self.listeners]
        return [
            "-chardev", f"socket,id=guardout,host=127.0.0.1,port={ports[0]},nodelay=on",
            "-chardev", f"socket,id=guardin,host=127.0.0.1,port={ports[1]},nodelay=on",
            "-object", "filter-redirector,id=guard,netdev=net0,queue=rx,outdev=guardout,indev=guardin",
        ]

    def serve(self):
        try:
            for listener in self.listeners:
                listener.settimeout(60)
                self.sockets.append(listener.accept()[0])
                listener.close()
            source, sink = self.sockets
            for item in self.sockets:
                item.settimeout(None)
                item.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.local = {ipaddress.ip_address(a[4][0]) for a in
                          socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
            self.pump(source, sink)
        except OSError:
            pass
        finally:
            self.close()

    def pump(self, source, sink):
        """Pass on permitted frames until QEMU ends."""
        try:
            pending = bytearray()
            while chunk := source.recv(262144):
                pending += chunk
                start = 0
                out = bytearray()
                while len(pending) - start >= 4:
                    size = struct.unpack_from(">I", pending, start)[0]
                    if size > 70000:
                        return
                    if len(pending) - start - 4 < size:
                        break
                    frame = bytes(pending[start + 4:start + 4 + size])
                    if self.check(frame):
                        out += pending[start:start + 4 + size]
                    else:
                        self.blocked += 1
                    start += 4 + size
                del pending[:start]
                if out:
                    sink.sendall(out)
        except OSError:
            pass  # QEMU ended. Without this filter no packet leaves the guest.
        finally:
            self.close()

    def check(self, frame):
        if not permitted(frame):
            return False
        # The PC can also have a public address of its own.
        return frame[12:14] != b"\x08\x00" or ipaddress.ip_address(frame[30:34]) not in self.local

    def close(self):
        for item in [*self.listeners, *self.sockets]:
            item.close()
