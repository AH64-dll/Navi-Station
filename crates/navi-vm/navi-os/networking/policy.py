"""Network isolation policies, nftables generator, per-assignment grants, and offline update delivery (Phase 10)."""

from __future__ import annotations

import ipaddress
import re
import time
from dataclasses import dataclass, field
from typing import Any

POLICIES = {
    "isolated": {
        "nic_attached": False,
        "outbound": "none",
        "inbound": "none",
        "description": "No network adapter by default",
    },
    "restricted": {
        "nic_attached": True,
        "outbound": "allowlist-gateway",
        "inbound": "none",
        "description": "Approved destinations through a controlled gateway",
    },
    "internet": {
        "nic_attached": True,
        "outbound": "public-only",
        "inbound": "none",
        "description": "Authorized outbound internet access (LAN/private subnets blocked)",
    },
    "development": {
        "nic_attached": True,
        "outbound": "development-allowlist",
        "inbound": "none",
        "description": "Explicit development connectivity (git, package registries, docs)",
    },
    "maintenance": {
        "nic_attached": False,
        "outbound": "host-delivered-offline-or-controlled-updates",
        "inbound": "none",
        "description": "Controlled update access (preserves isolation for host-delivered bundles)",
    },
}

DEFAULT_DEV_DESTINATIONS = (
    "github.com",
    "api.github.com",
    "crates.io",
    "index.crates.io",
    "registry.npmjs.org",
    "pypi.org",
    "files.pythonhosted.org",
)

DEFAULT_MAINTENANCE_DESTINATIONS = (
    "security.ubuntu.com",
    "archive.ubuntu.com",
    "github.com",
    "api.github.com",
)

HOST_RE = re.compile(r"\A(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]*\Z")


def validate_hostnames(hosts: list[str]) -> list[str]:
    clean: list[str] = []
    for h in hosts:
        item = h.strip().lower()
        if not item or len(item) > 253 or not HOST_RE.match(item):
            raise ValueError(f"Invalid destination hostname: {h!r}")
        # Reject literal private/loopback IP forms disguised or invalid
        try:
            ipaddress.ip_address(item)
            raise ValueError(f"Raw IP destination rejected; supply public hostname: {h!r}")
        except ValueError as exc:
            if "Raw IP" in str(exc):
                raise
        if item not in clean:
            clean.append(item)
    return clean


@dataclass
class NetworkGrant:
    policy: str
    scope: str  # "environment" or "assignment:<id>"
    allowed_hosts: list[str] = field(default_factory=list)
    offline_update_only: bool = True
    expires_at: int | None = None

    def validate(self, now: int | None = None) -> None:
        if self.policy not in POLICIES:
            raise ValueError(f"Unknown network policy: {self.policy}")
        if self.policy == "isolated" and self.allowed_hosts:
            raise ValueError("Isolated policy does not permit host allowlists")
        if self.policy == "restricted" and not self.allowed_hosts:
            raise ValueError("Restricted policy requires at least one approved destination")
        if self.allowed_hosts:
            self.allowed_hosts = validate_hostnames(self.allowed_hosts)
        ts = int(time.time()) if now is None else now
        if self.expires_at is not None and ts >= self.expires_at:
            raise PermissionError("Network grant has expired")


def qemu_network_args(grant: NetworkGrant, *, now: int | None = None) -> list[str]:
    grant.validate(now=now)
    if grant.policy == "isolated":
        return ["-nic", "none"]
    if grant.policy == "maintenance" and grant.offline_update_only:
        # Preserve complete isolation during host-delivered updates.
        return ["-nic", "none"]
    restrict = "on" if grant.policy in ("restricted", "maintenance") else "off"
    return [
        "-netdev",
        f"user,id=net0,restrict={restrict}",
        "-device",
        "virtio-net-pci,netdev=net0",
    ]


def render_nftables(policy: str, *, allowed_ips: list[str] | None = None) -> str:
    """Render deterministic guest nftables firewall enforcing the chosen network policy."""
    if policy not in POLICIES:
        raise ValueError(f"Unknown network policy: {policy}")
    if policy == "isolated":
        return (
            "#!/usr/sbin/nft -f\n"
            "destroy table inet navi_net\n"
            "table inet navi_net {\n"
            "  chain input { type filter hook input priority 0; policy drop; iifname \"lo\" accept; }\n"
            "  chain output { type filter hook output priority 0; policy drop; oifname \"lo\" accept; }\n"
            "  chain forward { type filter hook forward priority 0; policy drop; }\n"
            "}\n"
        )
    # Validate any explicitly approved destination IPs (never allow RFC1918/link-local/loopback egress)
    validated_v4: list[str] = []
    for raw in allowed_ips or []:
        ip = ipaddress.ip_address(raw)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved:
            raise ValueError(f"Private/local IP disallowed in guest egress allowlist: {raw}")
        if ip.version == 4:
            validated_v4.append(str(ip))

    if policy in ("restricted", "development", "maintenance"):
        allow_rule = (
            f"    ip daddr {{ {', '.join(validated_v4)} }} tcp dport {{ 80, 443 }} accept\n"
            if validated_v4
            else "    # No approved egress IPs populated yet; default drop.\n"
        )
        return (
            "#!/usr/sbin/nft -f\n"
            "destroy table inet navi_net\n"
            "table inet navi_net {\n"
            "  chain input {\n"
            "    type filter hook input priority 0; policy drop;\n"
            "    iifname \"lo\" accept\n"
            "    ct state established,related accept\n"
            "  }\n"
            "  chain output {\n"
            "    type filter hook output priority 0; policy drop;\n"
            "    oifname \"lo\" accept\n"
            "    ct state established,related accept\n"
            "    udp dport 53 accept\n"
            f"{allow_rule}"
            "  }\n"
            "  chain forward { type filter hook forward priority 0; policy drop; }\n"
            "}\n"
        )
    # internet policy: outbound public internet allowed, private/LAN subnets strictly blocked
    return (
        "#!/usr/sbin/nft -f\n"
        "destroy table inet navi_net\n"
        "table inet navi_net {\n"
        "  set blocked_lan4 { type ipv4_addr; flags interval; elements = { 10.0.0.0/8, 127.0.0.0/8, 169.254.0.0/16, 172.16.0.0/12, 192.168.0.0/16 } }\n"
        "  set blocked_lan6 { type ipv6_addr; flags interval; elements = { ::1, fc00::/7, fe80::/10 } }\n"
        "  chain input {\n"
        "    type filter hook input priority 0; policy drop;\n"
        "    iifname \"lo\" accept\n"
        "    ct state established,related accept\n"
        "  }\n"
        "  chain output {\n"
        "    type filter hook output priority 0; policy accept;\n"
        "    oifname \"lo\" accept\n"
        "    ip daddr @blocked_lan4 drop\n"
        "    ip6 daddr @blocked_lan6 drop\n"
        "  }\n"
        "  chain forward { type filter hook forward priority 0; policy drop; }\n"
        "}\n"
    )
