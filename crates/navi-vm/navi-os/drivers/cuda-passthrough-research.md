# Native Guest CUDA and Direct PCI Device Assignment Research

**Status:** Research & capability-gating specification. **Neither native guest CUDA nor direct GPU passthrough is verified or advertised in Navi OS 0.1.0.**

## Reference System Constraints (Windows 11 Home x64)

- **Host**: Windows 11 Home (build 26200), 24 GiB RAM, 6 cores / 12 threads, integrated AMD Radeon + dedicated NVIDIA RTX 4050 Laptop GPU (6 GiB VRAM).
- **Windows Hypervisor Platform (WHPX)**: QEMU's WHPX backend does **not** expose PCIe VFIO passthrough or DDA (Discrete Device Assignment). DDA requires Windows Server / Hyper-V enterprise configurations and IOMMU isolation not available on Windows 11 Home.
- **Guest CUDA over VirGL/ANGLE**: VirGL translates OpenGL/GLES calls through QEMU + ANGLE on Windows; it does **not** expose CUDA driver APIs (`libcuda.so`) inside the Linux guest.
- **WSL2 vs QEMU**: WSL2 supports Microsoft `/dev/dxg` CUDA paravirtualization (`libcuda.so` via host WDDM), whereas QEMU/WHPX guests do not have `/dev/dxg` paravirtualization.

## Linux KVM / VFIO Assessment

- On native Linux KVM with IOMMU (`amd_iommu=on` / `intel_iommu=on`) and a discrete secondary GPU bound to `vfio-pci`, PCI passthrough and native guest CUDA are technically possible, **provided**:
  1. The secondary GPU sits in an isolated IOMMU group without breaking the host display.
  2. The host releases the GPU cleanly (`vfio-pci` binding) and restores it after VM shutdown.
  3. End-to-end validation proves guest `nvidia-smi`, CUDA kernel execution, clean VM shutdown without host GPU hang, and recovery after forced VM kill.

## Mandatory Gating Rule

Navi OS and Station Settings **must keep** `guest_cuda_verified = false` and `pci_passthrough_verified = false` until a backend-specific hardware qualification receipt passes all validation gates above. Until then, GPU compute workloads use the authenticated **Host GPU Compute Service** (`gpu-compute-spec.md`), and guest graphics use **VirtIO GPU + VirGL + ANGLE** (with Mesa software fallback).
