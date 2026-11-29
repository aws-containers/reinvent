#!/usr/bin/env python3
"""Show the PCIe topology between the GPUs and EFA devices allocated to this container.

Only allocated devices are considered:
  GPUs: nvidia-smi (or /proc/driver/nvidia/gpus filtered by /dev/nvidiaN as a fallback)
  EFA:  /dev/infiniband/uverbsN nodes mounted by the EFA device plugin

Relation legend (same meaning as `nvidia-smi topo -m`):
  PIX  = path crosses at most one PCIe switch
  PXB  = path crosses several PCIe bridges, but not the host bridge
  PHB  = path crosses a PCIe host bridge (same root complex)
  NODE = different root complexes, same NUMA node
  SYS  = different NUMA nodes
"""
import argparse
import glob
import json
import os
import re
import subprocess
import sys

SYS_PCI = "/sys/bus/pci/devices"
RANK = {"PIX": 0, "PXB": 1, "PHB": 2, "NODE": 3, "SYS": 4}
LOCAL = ("PIX", "PXB")


def natural(s):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


def read(path, default=None):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return default


def norm_bdf(s):
    s = s.strip().lower()
    m = re.match(r"^(?:([0-9a-f]+):)?([0-9a-f]{2}):([0-9a-f]{2})\.([0-7])$", s)
    if not m:
        raise ValueError(f"not a PCI address: {s!r}")
    return f"{int(m.group(1) or '0', 16):04x}:{m.group(2)}:{m.group(3)}.{m.group(4)}"


def pci_info(bdf):
    """PCI chain from the host bridge to the device, e.g. ['pci0000:44', '0000:44:01.0', ..., bdf]."""
    parts = os.path.realpath(os.path.join(SYS_PCI, bdf)).split("/")
    idx = next((i for i, p in enumerate(parts) if p.startswith("pci")), None)
    path = parts[idx:] if idx is not None else [bdf]
    numa = read(os.path.join(SYS_PCI, bdf, "numa_node"))
    return {"path": path, "numa": int(numa) if numa not in (None, "") else None}


def gpus_from_nvidia_smi():
    cmd = ["nvidia-smi", "--query-gpu=index,pci.bus_id,uuid,name", "--format=csv,noheader"]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    gpus = []
    for line in out.splitlines():
        if not line.strip():
            continue
        idx, bus, uuid, name = [x.strip() for x in line.split(",", 3)]
        gpus.append({"id": f"GPU{idx}", "bdf": norm_bdf(bus), "uuid": uuid, "model": name})
    return gpus


def gpus_from_procfs():
    minors = {int(m.group(1)) for d in glob.glob("/dev/nvidia*")
              if (m := re.fullmatch(r"/dev/nvidia(\d+)", d))}
    gpus = []
    for d in sorted(glob.glob("/proc/driver/nvidia/gpus/*")):
        info = read(os.path.join(d, "information"), "")
        m = re.search(r"Device Minor:\s*(\d+)", info)
        minor = int(m.group(1)) if m else None
        if minors and minor not in minors:
            continue
        model = re.search(r"Model:\s*(.+)", info)
        gpus.append({"id": f"GPU(minor {minor})", "bdf": norm_bdf(os.path.basename(d)),
                     "uuid": None, "model": model.group(1).strip() if model else "?"})
    return gpus


def efa_devices(all_host):
    """Return EFA devices: those with a /dev/infiniband/uverbsN node, or every host device with --all-efa."""
    entries = []  # (ibdev name, sysfs device link, uverbs name)
    if not all_host:
        for node in sorted(glob.glob("/dev/infiniband/uverbs*"), key=natural):
            uv = os.path.basename(node)
            base = f"/sys/class/infiniband_verbs/{uv}"
            name = read(f"{base}/ibdev")
            if name:
                entries.append((name, f"{base}/device", uv))
    else:
        for d in sorted(glob.glob("/sys/class/infiniband/*"), key=natural):
            entries.append((os.path.basename(d), f"{d}/device", None))

    devs = []
    for name, devlink, uv in entries:
        if os.path.basename(os.path.realpath(f"{devlink}/driver")) != "efa":
            continue
        state = read(f"/sys/class/infiniband/{name}/ports/1/state", "?")
        devs.append({"id": name, "bdf": norm_bdf(os.path.basename(os.path.realpath(devlink))),
                     "uverbs": uv, "port_state": state})
    return devs


def relation(a, b):
    pa, pb = a["path"], b["path"]
    if pa[0] != pb[0]:
        same_numa = a["numa"] is not None and a["numa"] == b["numa"]
        return ("NODE" if same_numa else "SYS"), None
    c = 0
    while c < min(len(pa), len(pb)) and pa[c] == pb[c]:
        c += 1
    common = pa[c - 1]
    if c == 1:  # only the root bus is shared: different root ports
        return "PHB", common
    # hops below the common bridge, counting the endpoint itself
    hops = max(len(pa) - c, len(pb) - c)
    return ("PIX" if hops <= 2 else "PXB"), common


def chain(path):
    return " > ".join(path)


PORT_TYPES = {0: "endpoint", 1: "legacy endpoint", 4: "root port", 5: "switch upstream port",
              6: "switch downstream port", 7: "PCIe-to-PCI bridge", 8: "PCI-to-PCIe bridge",
              9: "RC integrated endpoint"}


def port_type(bdf):
    """PCIe port type from the PCI Express capability, or None if config space is not readable.

    Without CAP_SYS_ADMIN, sysfs returns only the first 64 bytes of config space,
    which usually does not include the capability."""
    try:
        with open(os.path.join(SYS_PCI, bdf, "config"), "rb") as f:
            cfg = f.read(256)
    except OSError:
        return None
    if len(cfg) < 0x40 or not cfg[0x06] & 0x10:  # no capability list
        return None
    ptr, seen = cfg[0x34] & 0xFC, set()
    while ptr and ptr + 3 < len(cfg) and ptr not in seen:
        seen.add(ptr)
        if cfg[ptr] == 0x10:  # PCI Express capability
            return PORT_TYPES.get((cfg[ptr + 2] >> 4) & 0xF, "unknown port")
        ptr = cfg[ptr + 1] & 0xFC
    return None


def guess_port(index, is_leaf):
    """Fallback label by position in the sysfs path: host > root port > (upstream > downstream)*."""
    if index == 1:
        return "root port?"
    return "switch upstream port?" if index % 2 == 0 else "switch downstream port?"


def ids(bdf):
    v = read(os.path.join(SYS_PCI, bdf, "vendor"), "")
    d = read(os.path.join(SYS_PCI, bdf, "device"), "")
    return f"[{v[2:]}:{d[2:]}]" if v and d else ""


def print_tree(gpu, efas, matrix):
    """Print the PCIe tree that joins one GPU and its EFA devices."""
    leaves = {gpu["path"][-1]: f"{gpu['id']} ({gpu['model']})"}
    commons = set()
    for e in efas:
        m = matrix[(gpu["id"], e["id"])]
        leaves[e["path"][-1]] = f"EFA {e['id']} [{m['relation']}]"
        if m["common_bridge"]:
            commons.add(m["common_bridge"])

    tree = {}
    for dev in [gpu] + efas:
        node = tree
        for p in dev["path"]:
            node = node.setdefault(p, {})

    guessed = False

    def label(name, index, is_leaf):
        nonlocal guessed
        if index == 0:
            return f"{name} (host bridge / root complex)"
        if is_leaf and name in leaves:
            text = f"{name} {leaves[name]}"
        else:
            kind = port_type(name)
            if kind is None:
                kind, guessed = guess_port(index, is_leaf), True
            text = f"{name} {kind} {ids(name)}".rstrip()
        if name in commons:
            text += "   <- common bridge"
        return text

    def walk(node, prefix, index):
        items = sorted(node.items(), key=lambda kv: natural(kv[0]))
        for i, (name, child) in enumerate(items):
            last = i == len(items) - 1
            print(f"{prefix}{'└─ ' if last else '├─ '}{label(name, index, not child)}")
            walk(child, prefix + ("   " if last else "│  "), index + 1)

    for name, child in sorted(tree.items(), key=lambda kv: natural(kv[0])):
        print(f"  {label(name, 0, False)}")
        walk(child, "   ", 1)
    return guessed


def nvidia_smi_gpu_links(gpus):
    """GPU-to-GPU cells (e.g. NV18, PIX, SYS) from `nvidia-smi topo -m`, keyed by our GPU ids.

    Returns {} when nvidia-smi is unavailable, so callers fall back to the PCIe relation."""
    try:
        out = subprocess.run(["nvidia-smi", "topo", "-m"], capture_output=True, text=True,
                             check=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    ansi = re.compile(r"\x1b\[[0-9;]*m")
    lines = [ansi.sub("", l) for l in out.splitlines()]
    header = next((l.split() for l in lines if re.match(r"^\s+GPU\d+\s", l)), None)
    if not header:
        return {}
    cols = [h for h in header if re.fullmatch(r"GPU\d+", h)]
    ids = {g["id"] for g in gpus}
    links = {}
    for l in lines:
        f = l.split()
        if f and re.fullmatch(r"GPU\d+", f[0]) and len(f) > len(cols):
            for col, cell in zip(cols, f[1:len(cols) + 1]):
                if f[0] in ids and col in ids:
                    links[(f[0], col)] = cell
    return links


def print_smi_topo(gpus, efas, matrix):
    """Print a matrix laid out like `nvidia-smi topo -m`, with EFA devices as the NICs."""
    nics = {e["id"]: f"NIC{i}" for i, e in enumerate(efas)}
    gpu_links = nvidia_smi_gpu_links(gpus)

    def cell(a, b, a_gpu, b_gpu):
        if a is b:
            return "X"
        if a_gpu and b_gpu:
            return gpu_links.get((a["id"], b["id"])) or relation(a, b)[0]
        if a_gpu:
            return matrix[(a["id"], b["id"])]["relation"]
        if b_gpu:
            return matrix[(b["id"], a["id"])]["relation"]
        return relation(a, b)[0]

    def cpus(d):
        return read(os.path.join(SYS_PCI, d["bdf"], "local_cpulist"), "N/A")

    rows = [(g, f"GPU{g['id'][3:]}" if g["id"].startswith("GPU") else g["id"], True) for g in gpus]
    rows += [(e, nics[e["id"]], False) for e in efas]
    names = [r[1] for r in rows]
    w = max(8, max(len(n) for n in names) + 2)

    def fmt(cells):
        return "".join(f"{c:<{w}}" for c in cells)

    print(" " * w + fmt(names) + f"{'CPU Affinity':<16}{'NUMA Affinity':<16}GPU NUMA ID")
    for d, name, is_gpu in rows:
        line = f"{name:<{w}}" + fmt(cell(d, o, is_gpu, o_gpu) if d is not o else " X"
                                    for o, _, o_gpu in rows)
        if is_gpu:
            numa = d["numa"] if d["numa"] is not None and d["numa"] >= 0 else "N/A"
            line += f"{cpus(d):<16}{str(numa):<16}N/A"
        print(line.rstrip())

    print("""
Legend:

  X    = Self
  SYS  = Connection traversing PCIe as well as the SMP interconnect between NUMA nodes (e.g., QPI/UPI)
  NODE = Connection traversing PCIe as well as the interconnect between PCIe Host Bridges within a NUMA node
  PHB  = Connection traversing PCIe as well as a PCIe Host Bridge (typically the CPU)
  PXB  = Connection traversing multiple PCIe bridges (without traversing the PCIe Host Bridge)
  PIX  = Connection traversing at most a single PCIe bridge
  NV#  = Connection traversing a bonded set of # NVLinks""")
    if efas:
        print("\nNIC Legend:\n")
        for e in efas:
            print(f"  {nics[e['id']]}: {e['id']}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--expect-per-gpu", type=int, metavar="N",
                    help="fail unless every GPU has exactly N EFA devices at PIX/PXB distance")
    ap.add_argument("--strict", action="store_true",
                    help="fail if any EFA device is not PIX/PXB-local to an allocated GPU")
    ap.add_argument("--all-efa", action="store_true",
                    help="use every EFA device in /sys/class/infiniband, not only /dev/infiniband ones")
    ap.add_argument("--json", action="store_true", help="print JSON instead of tables")
    ap.add_argument("-v", "--verbose", action="store_true", help="print the full PCIe chain per device")
    ap.add_argument("--detailed", action="store_true",
                    help="also print the PCIe tree joining each GPU and its local EFA devices")
    ap.add_argument("--smi-topo", action="store_true",
                    help="print only a matrix in the `nvidia-smi topo -m` layout, with EFA devices as NICs")
    args = ap.parse_args()

    gpus = gpus_from_nvidia_smi()
    gpu_src = "nvidia-smi"
    if gpus is None:
        gpus, gpu_src = gpus_from_procfs(), "/proc/driver/nvidia/gpus"
    efas = efa_devices(args.all_efa)
    for d in gpus + efas:
        d.update(pci_info(d["bdf"]))

    matrix = {}
    for g in gpus:
        for e in efas:
            rel, common = relation(g, e)
            matrix[(g["id"], e["id"])] = {"relation": rel, "common_bridge": common}

    # nearest GPU(s) for each EFA device
    problems = []
    for e in efas:
        best = min((RANK[matrix[(g["id"], e["id"])]["relation"]] for g in gpus), default=None)
        e["nearest_gpus"] = [g["id"] for g in gpus
                             if best is not None and RANK[matrix[(g["id"], e["id"])]["relation"]] == best]
        if best is None or best > RANK["PXB"]:
            problems.append(f"{e['id']} ({e['bdf']}) is not PCIe-local to any allocated GPU")
    for g in gpus:
        g["local_efa"] = [e["id"] for e in efas if matrix[(g["id"], e["id"])]["relation"] in LOCAL]
        if args.expect_per_gpu is not None and len(g["local_efa"]) != args.expect_per_gpu:
            problems.append(f"{g['id']} has {len(g['local_efa'])} local EFA devices, expected {args.expect_per_gpu}")

    failed = bool(problems) and (args.strict or args.expect_per_gpu is not None)

    if args.json:
        print(json.dumps({
            "gpus": gpus, "efa": efas,
            "matrix": [{"gpu": k[0], "efa": k[1], **v} for k, v in matrix.items()],
            "problems": problems, "ok": not failed,
        }, indent=2))
        return 1 if failed else 0

    if args.smi_topo:
        print_smi_topo(gpus, efas, matrix)
        for p in problems:
            print(f"WARNING: {p}", file=sys.stderr)
        return 1 if failed else 0

    print(f"GPUs ({len(gpus)}, from {gpu_src}):")
    for g in gpus:
        print(f"  {g['id']:<8} {g['bdf']}  numa={g['numa']}  {g['model']}")
        if args.verbose:
            print(f"           {chain(g['path'])}")
    src = "/sys/class/infiniband (all host devices)" if args.all_efa else "/dev/infiniband"
    print(f"\nEFA devices ({len(efas)}, from {src}):")
    for e in efas:
        print(f"  {e['id']:<12} {e['bdf']}  numa={e['numa']}  {e['uverbs'] or '-':<9} {e['port_state']}")
        if args.verbose:
            print(f"               {chain(e['path'])}")

    if gpus and efas:
        w = max(len(e["id"]) for e in efas) + 1
        gw = max(len(g["id"]) for g in gpus) + 1
        print("\nTopology (PIX < PXB < PHB < NODE < SYS):")
        print(" " * gw + "".join(f"{e['id']:>{w}}" for e in efas))
        for g in gpus:
            print(f"{g['id']:<{gw}}" + "".join(f"{matrix[(g['id'], e['id'])]['relation']:>{w}}" for e in efas))

        print("\nPer GPU:")
        for g in gpus:
            locs = []
            for eid in g["local_efa"]:
                m = matrix[(g["id"], eid)]
                locs.append(f"{eid}[{m['relation']} via {m['common_bridge']}]")
            print(f"  {g['id']:<8} {len(g['local_efa'])} local: {', '.join(locs) or 'none'}")

    if gpus and efas and args.detailed:
        print("\nPer GPU PCIe tree:")
        guessed = False
        for g in gpus:
            local = [e for e in efas if e["id"] in g["local_efa"]]
            print(f"\n{g['id']} ({g['bdf']}): {len(local)} local EFA device(s)")
            if not local:
                # show the EFA devices that are nearest to this GPU, so the tree explains why
                local = [e for e in efas if g["id"] in e["nearest_gpus"]]
                if local:
                    print("  (no PIX/PXB EFA device; showing the nearest ones)")
            guessed |= print_tree(g, local, matrix)
        if guessed:
            print("\n  '?' = port type guessed from position; config space was not readable "
                  "(needs CAP_SYS_ADMIN)")

    if gpus and efas:
        print("\nLegend:\n")
        print("  SYS  = Connection traversing PCIe as well as the SMP interconnect between NUMA nodes")
        print("  NODE = Connection traversing PCIe as well as the interconnect between PCIe Host Bridges "
              "within a NUMA node")
        print("  PHB  = Connection traversing PCIe as well as a PCIe Host Bridge (typically the CPU)")
        print("  PXB  = Connection traversing multiple PCIe bridges (without traversing the PCIe Host Bridge)")
        print("  PIX  = Connection traversing at most a single PCIe bridge")
        print("  Local = PIX or PXB (counted by --expect-per-gpu and --strict)")

    if not gpus:
        problems.append("no GPUs found")
    if not efas:
        problems.append("no EFA devices found (is /dev/infiniband mounted? try --all-efa)")
    if problems:
        print("\nProblems:")
        for p in problems:
            print(f"  - {p}")
    print("\nRESULT:", "FAIL" if failed else ("WARN" if problems else "OK"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
