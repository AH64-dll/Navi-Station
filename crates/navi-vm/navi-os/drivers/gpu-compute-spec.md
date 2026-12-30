# Navi OS Host GPU Compute & Inference Service Specification

## Purpose

Allows isolated Navi OS guests to invoke approved local GPU inference (Vulkan / `llama-completion` on AMD Radeon or NVIDIA RTX 4050) without exposing raw PCI devices, host filesystems, or unauthenticated network listeners.

## Security Model

1. **Per-generation ephemeral grant**: The host mints a single-session bearer token tied to the active VM generation UUID, an explicit allowlist of GGUF model names, a VRAM cap, a host GPU preference (`Auto`, `AMD`, `NVIDIA`), and an expiration deadline.
2. **Authenticated transport only**: Requests travel over the existing mutual-TLS `virtio-serial` (Windows) or `virtio-vsock` (Linux) channel — never over an open TCP port.
3. **Host-side admission**: Before launching `llama-completion`, the host checks pause state, VRAM headroom (`tuning.choose_gpu`), host RAM reserve (`>= 4096 MiB`), and exclusive GPU lock (`mini-gpu.lock`).
4. **Redacted audit log**: `gpu-audit.jsonl` records grant lifecycle, model names, VRAM requests, and allow/deny decisions without ever recording prompts, outputs, or tokens.
5. **Revocation on shutdown**: Stopping or resetting the VM immediately invalidates the generation's grants.
