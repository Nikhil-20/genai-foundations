# Kubernetes Networking — Complete Guide
### From Linux Fundamentals to Advanced CNI & Network Policies

---

## Table of Contents

1. [Linux Namespaces](#1-linux-namespaces)
2. [Cgroups](#2-cgroups)
3. [Container Networking Fundamentals](#3-container-networking-fundamentals)
4. [veth Pairs](#4-veth-pairs)
5. [Linux Bridge](#5-linux-bridge)
6. [Pod Network Namespace](#6-pod-network-namespace)
7. [Container-to-Container (Same Pod)](#7-container-to-container-same-pod)
8. [Pod-to-Pod (Same Node)](#8-pod-to-pod-same-node)
9. [Pod-to-Pod (Cross Node)](#9-pod-to-pod-cross-node)
10. [CNI (Container Network Interface)](#10-cni-container-network-interface)
11. [Pod-to-Service](#11-pod-to-service)
12. [Kube-Proxy](#12-kube-proxy)
13. [iptables Rules Processing Flow](#13-iptables-rules-processing-flow)
14. [Pod-to-External](#14-pod-to-external)
15. [External-to-Pod](#15-external-to-pod)
16. [External Traffic Policy](#16-external-traffic-policy)
17. [Network Policies](#17-network-policies)

---

## 1. Linux Namespaces

Namespaces provide **isolation** — each namespace thinks it has its own instance of a global resource.

### Types of Namespaces

| Namespace | What It Isolates | Flag |
|---|---|---|
| **PID** | Process IDs | `CLONE_NEWPID` |
| **NET** | Network stack (interfaces, routes, iptables) | `CLONE_NEWNET` |
| **MNT** | Filesystem mount points | `CLONE_NEWNS` |
| **UTS** | Hostname | `CLONE_NEWUTS` |
| **IPC** | Inter-process communication | `CLONE_NEWIPC` |
| **USER** | User/Group IDs | `CLONE_NEWUSER` |
| **CGROUP** | Cgroup root directory | `CLONE_NEWCGROUP` |

### Network Namespace — The Foundation of Container Networking

Each network namespace has its own:

```
┌─────── Network Namespace ──────┐
│                                 │
│  - Network interfaces (eth0)    │
│  - IP addresses                 │
│  - Routing table                │
│  - iptables rules               │
│  - /proc/net                    │
│  - Ports (0-65535)              │
│  - Socket connections           │
│                                 │
└─────────────────────────────────┘
```

### Hands-On: Creating Network Namespaces

```bash
# Create two network namespaces
ip netns add container1
ip netns add container2

# List namespaces
ip netns list

# Run command inside a namespace
ip netns exec container1 ip addr
# Output: only loopback (lo), no eth0

# Each namespace is isolated
ip netns exec container1 ip link
#   lo: <LOOPBACK> state DOWN

ip netns exec container2 ip link
#   lo: <LOOPBACK> state DOWN

# They cannot see each other's network
# They cannot see the host's network
```

### How Containers See the Network

```
┌─── Host Network Namespace ───────────────────┐
│                                               │
│  eth0: 192.168.1.100                         │
│  docker0: 172.17.0.1                         │
│  Routing table: full internet access          │
│  iptables: host rules                         │
│                                               │
│  ┌─── Container1 Net NS ──┐  ┌─── Container2 Net NS ──┐
│  │                         │  │                         │
│  │  eth0: 172.17.0.2      │  │  eth0: 172.17.0.3      │
│  │  lo: 127.0.0.1         │  │  lo: 127.0.0.1         │
│  │  Route: via 172.17.0.1 │  │  Route: via 172.17.0.1 │
│  │  iptables: empty        │  │  iptables: empty        │
│  │                         │  │                         │
│  │  Cannot see host eth0   │  │  Cannot see host eth0   │
│  │  Cannot see Container2  │  │  Cannot see Container1  │
│  └─────────────────────────┘  └─────────────────────────┘
└───────────────────────────────────────────────┘
```

---

## 2. Cgroups (Control Groups)

While namespaces provide **isolation** (what you can see), cgroups provide **resource limits** (how much you can use).

### What Cgroups Control

```
┌─────── Cgroup for Container ──────┐
│                                    │
│  CPU:     max 500m (0.5 cores)    │
│  Memory:  max 256Mi               │
│  Disk IO: max 100MB/s read        │
│  PIDs:    max 100 processes       │
│  Network: bandwidth limits (rare) │
│                                    │
└────────────────────────────────────┘
```

### How Kubernetes Uses Cgroups

```yaml
# Pod spec → translated to cgroup settings
resources:
  requests:
    cpu: "250m"        # cgroup: cpu.shares = 256
    memory: "128Mi"    # cgroup: memory.soft_limit = 134217728
  limits:
    cpu: "500m"        # cgroup: cpu.cfs_quota_us = 50000
    memory: "256Mi"    # cgroup: memory.limit_in_bytes = 268435456
```

### Cgroup Hierarchy

```
/sys/fs/cgroup/
├── cpu/
│   └── kubepods/
│       ├── burstable/
│       │   └── pod-abc-123/
│       │       ├── container-id-1/
│       │       │   ├── cpu.cfs_quota_us     → 50000 (500m)
│       │       │   └── cpu.cfs_period_us    → 100000
│       │       └── container-id-2/
│       └── guaranteed/
│           └── pod-def-456/
├── memory/
│   └── kubepods/
│       └── burstable/
│           └── pod-abc-123/
│               └── container-id-1/
│                   ├── memory.limit_in_bytes → 268435456 (256Mi)
│                   └── memory.usage_in_bytes → current usage
└── pids/
    └── kubepods/
```

### Namespaces vs Cgroups

| Feature | Namespaces | Cgroups |
|---|---|---|
| Purpose | **Isolation** (what you see) | **Limits** (how much you use) |
| Example | Own network interfaces | Max 256Mi memory |
| Analogy | Walls between rooms | Electricity meter per room |
| Containers | Each container gets own NS | Each container gets own cgroup |

---

## 3. Container Networking Fundamentals

### The Problem

```
Container1 (net namespace 1)          Container2 (net namespace 2)
┌──────────────────────┐              ┌──────────────────────┐
│  eth0: 172.17.0.2    │              │  eth0: 172.17.0.3    │
│                      │              │                      │
│  HOW DO I REACH      │   ??????    │  HOW DO I REACH      │
│  Container2?         │              │  Container1?         │
└──────────────────────┘              └──────────────────────┘

They're in different network namespaces.
They can't see each other.
```

### The Solution: veth + Bridge

```
Container1 NS                Host NS                    Container2 NS
┌────────────┐    ┌──────────────────────────┐    ┌────────────┐
│            │    │                          │    │            │
│  eth0 ─────┼────┼── veth1                 │    │            │
│ 172.17.0.2 │    │     │                   │    │            │
│            │    │     │                   │    │            │
└────────────┘    │  ┌──▼─────────────┐     │    └────────────┘
                  │  │  bridge (cbr0) │     │
                  │  │  172.17.0.1    │     │
                  │  └──┬─────────────┘     │    ┌────────────┐
                  │     │                   │    │            │
                  │  veth2 ─────────────────┼────┼── eth0     │
                  │                         │    │ 172.17.0.3 │
                  │                         │    │            │
                  └──────────────────────────┘    └────────────┘
```

---

## 4. veth Pairs (Virtual Ethernet)

A veth pair is a **virtual cable** connecting two network namespaces.

### How veth Works

```
┌─── Namespace A ───┐         ┌─── Namespace B ───┐
│                    │         │                    │
│   veth-a ──────────┼─────────┼── veth-b           │
│                    │  cable  │                    │
│   Packet in ──►    │ ──────► │    ──► Packet out  │
│                    │         │                    │
└────────────────────┘         └────────────────────┘

Whatever goes INTO veth-a comes OUT of veth-b (and vice versa)
Like a pipe connecting two rooms
```

### Creating veth Pairs

```bash
# Create a veth pair
ip link add veth-host type veth peer name veth-container

# Move one end into container's namespace
ip link set veth-container netns container1

# Configure host side
ip addr add 172.17.0.1/24 dev veth-host
ip link set veth-host up

# Configure container side
ip netns exec container1 ip addr add 172.17.0.2/24 dev veth-container
ip netns exec container1 ip link set veth-container up
ip netns exec container1 ip link set lo up

# Test connectivity
ip netns exec container1 ping 172.17.0.1  # ✅ works!
```

### In a Real Container

```
Container's perspective:                Host's perspective:
────────────────────────                ─────────────────────
$ ip link                               $ ip link
1: lo                                   1: lo
2: eth0@if7  ← veth (container end)     7: vethabc123@if2  ← veth (host end)
                                           master cbr0      ← attached to bridge
```

The `@if7` and `@if2` are **interface index numbers** — they reference each other across namespaces.

---

## 5. Linux Bridge

A bridge is a **virtual Layer 2 switch** inside the Linux kernel.

### How a Bridge Works

```
                    ┌───────────────────────────┐
                    │       Linux Bridge         │
                    │       (cbr0 / docker0)     │
                    │       172.17.0.1/24        │
                    │                            │
                    │  MAC Table:                 │
                    │  aa:bb:cc:11 → port 1      │
                    │  aa:bb:cc:22 → port 2      │
                    │  aa:bb:cc:33 → port 3      │
                    │                            │
                    │  port1  port2  port3       │
                    └───┬──────┬──────┬──────────┘
                        │      │      │
                      veth1  veth2  veth3
                        │      │      │
                   ┌────┴┐ ┌──┴───┐ ┌┴─────┐
                   │Pod 1│ │Pod 2 │ │Pod 3 │
                   │.0.2 │ │.0.3  │ │.0.4  │
                   └─────┘ └──────┘ └──────┘
```

### How Bridge Forwards Packets

```
Pod 1 (172.17.0.2) → ping Pod 2 (172.17.0.3)

Step 1: Pod 1 sends ARP "Who has 172.17.0.3?"
        │
        ▼ (through veth pair)
Step 2: Bridge receives on port 1
        Bridge floods ARP to all ports (2, 3)
        │
        ▼
Step 3: Pod 2 responds "I am 172.17.0.3, MAC=aa:bb:cc:22"
        Bridge learns: aa:bb:cc:22 → port 2
        │
        ▼
Step 4: Pod 1 sends ICMP ping to MAC aa:bb:cc:22
        Bridge looks up MAC table → forward to port 2
        │
        ▼
Step 5: Pod 2 receives ping ✅
```

### Creating a Bridge

```bash
# Create bridge
ip link add cbr0 type bridge
ip addr add 172.17.0.1/24 dev cbr0
ip link set cbr0 up

# Attach veth host-ends to bridge
ip link set veth-host1 master cbr0
ip link set veth-host2 master cbr0

# Now containers can talk to each other through the bridge
```

---

## 6. Pod Network Namespace

### Key Concept: Pause Container

Every pod has a hidden **pause container** (also called **sandbox container**). It creates and holds the network namespace.

```
┌──────────────── Pod ─────────────────────┐
│                                           │
│  ┌─────────────────┐   Infrastructure    │
│  │ pause container  │   container         │
│  │                  │                     │
│  │ - Creates net NS │                     │
│  │ - Holds net NS   │                     │
│  │ - Gets IP addr   │                     │
│  │ - eth0 interface │                     │
│  └────────┬─────────┘                     │
│           │ shares network namespace      │
│     ┌─────┴──────┬──────────────┐         │
│     │            │              │         │
│  ┌──▼─────┐  ┌──▼─────┐  ┌────▼────┐    │
│  │ nginx  │  │ sidecar │  │ logger  │    │
│  │ :80    │  │ :9090   │  │ :3000   │    │
│  └────────┘  └─────────┘  └─────────┘    │
│                                           │
│  All containers share:                    │
│  - Same IP (e.g., 10.244.1.5)           │
│  - Same eth0                             │
│  - Same port space                       │
│  - Same localhost (127.0.0.1)            │
│  - Same routing table                    │
└───────────────────────────────────────────┘
```

### Why Pause Container?

```
Without pause container:
──────────────────────
Container A creates network namespace
Container B joins Container A's namespace
If Container A crashes and restarts → network namespace destroyed
Container B loses network! ❌

With pause container:
────────────────────
Pause container creates network namespace (never crashes)
Container A joins pause's namespace
Container B joins pause's namespace
If Container A crashes → namespace still exists (held by pause)
Container B still has network ✅
```

### Pod Network Namespace Internals

```bash
# Find pause container's PID
docker inspect --format '{{.State.Pid}}' <pause-container-id>
# Output: 12345

# View its network namespace
ls -la /proc/12345/ns/net
# lrwxrwxrwx 1 root root 0 → net:[4026532589]

# App containers share the same namespace
ls -la /proc/<app-container-pid>/ns/net
# lrwxrwxrwx 1 root root 0 → net:[4026532589]  ← SAME!
```

---

## 7. Container-to-Container (Same Pod)

Since all containers in a pod share the **same network namespace**, they communicate via **localhost**.

```
┌──────────── Pod (10.244.1.5) ────────────┐
│                                           │
│  Network Namespace (shared)               │
│  ┌─────────────────────────────────────┐  │
│  │  eth0: 10.244.1.5                   │  │
│  │  lo: 127.0.0.1                      │  │
│  │                                     │  │
│  │  Port space (shared):               │  │
│  │  :80   → nginx                      │  │
│  │  :9090 → sidecar                    │  │
│  │  :3000 → logger                     │  │
│  └─────────────────────────────────────┘  │
│                                           │
│  nginx calls sidecar:                     │
│  curl http://localhost:9090  ✅            │
│                                           │
│  sidecar calls nginx:                     │
│  curl http://localhost:80    ✅            │
│                                           │
│  ⚠️ Port conflict:                        │
│  nginx :80 AND sidecar :80  ❌ FAILS      │
│  (same port space)                        │
└───────────────────────────────────────────┘
```

### Traffic Flow

```
nginx container → localhost:9090
       │
       ▼
   Loopback interface (lo)
   Never leaves the pod
   Never hits the network
   Zero network overhead
       │
       ▼
sidecar container ← receives on :9090
```

---

## 8. Pod-to-Pod (Same Node)

Two pods on the **same node** communicate through the **bridge**.

```
┌──────────────────────── Node 1 ─────────────────────────────┐
│                                                              │
│  ┌─── Pod A NS ───┐                  ┌─── Pod B NS ───┐    │
│  │                 │                  │                 │    │
│  │ eth0            │                  │            eth0 │    │
│  │ 10.244.1.2      │                  │      10.244.1.3 │    │
│  └──────┬──────────┘                  └──────────┬──────┘    │
│         │ veth pair                    veth pair  │          │
│         │                                        │          │
│    veth-pod-a                              veth-pod-b       │
│         │                                        │          │
│    ┌────▼────────────────────────────────────────▼────┐     │
│    │                  cbr0 (bridge)                    │     │
│    │                  10.244.1.1/24                    │     │
│    │                                                   │     │
│    │  MAC: aa:11 → veth-pod-a                         │     │
│    │  MAC: aa:22 → veth-pod-b                         │     │
│    └──────────────────────────────────────────────────┘     │
│                                                              │
│    eth0: 192.168.1.10 (node IP)                             │
└──────────────────────────────────────────────────────────────┘
```

### Packet Flow: Pod A → Pod B (Same Node)

```
Step 1: Pod A (10.244.1.2) sends packet to Pod B (10.244.1.3)
        │
        ▼
Step 2: Pod A checks route table:
        "10.244.1.0/24 dev eth0"
        Destination is in same subnet → use ARP
        │
        ▼
Step 3: ARP request: "Who has 10.244.1.3?"
        Goes through veth pair → reaches bridge
        │
        ▼
Step 4: Bridge floods ARP to all ports
        Pod B receives ARP, responds with its MAC
        │
        ▼
Step 5: Pod A sends packet to Pod B's MAC address
        │
        ▼
Step 6: Bridge receives on veth-pod-a
        Looks up MAC table → forward to veth-pod-b
        │
        ▼
Step 7: Packet arrives at Pod B through veth pair ✅

No NAT. No tunneling. Direct L2 forwarding.
```
---

## Why MAC Address Is Needed for Pod-to-Pod Communication (Same Node)

### The Quick Answer

```
IP address  = WHICH device to reach (logical address)
MAC address = HOW to physically deliver the packet

IP = the NAME of the person you want to talk to
MAC = the EXACT DESK where they are sitting RIGHT NOW

You need BOTH:
- IP tells you WHO
- MAC tells the NETWORK SWITCH/BRIDGE where to SEND it
```

---

### What Is a MAC Address?

```
MAC = Media Access Control address

Format: 02:42:ac:11:00:02  (6 bytes, 48 bits)

Every network interface (NIC) has a MAC address.
In Kubernetes, every pod's eth0 (veth) has one too.

┌─── Pod A ───┐      ┌─── Pod B ───┐
│              │      │              │
│ eth0         │      │ eth0         │
│ IP:  10.244.1.2     │ IP:  10.244.1.3
│ MAC: AA:AA:AA:AA:AA │ MAC: BB:BB:BB:BB:BB
│              │      │              │
└──────────────┘      └──────────────┘


KEY FACTS about MAC:

1. Works at LAYER 2 (Data Link Layer)
2. Used for LOCAL network delivery (same subnet)
3. The bridge/switch uses MAC to forward frames
4. In pods, MACs are VIRTUAL (assigned by kernel)
   not burned into physical hardware
5. MAC is the address the BRIDGE understands
   (bridge doesn't understand IP addresses)
```

---

### Is MAC Permanent? Not Exactly in Kubernetes

```
PHYSICAL machines:
────────────────
MAC is burned into the hardware NIC by manufacturer
It's "permanent" — doesn't change
Example: Your laptop WiFi card has a fixed MAC

PODS / VIRTUAL interfaces (veth):
─────────────────────────────────
MAC is GENERATED by the Linux kernel when veth is created
It's NOT permanent
If pod dies and restarts → NEW veth → NEW MAC
If pod moves to another node → NEW MAC

So WHY use MAC if it's not permanent?

Because MAC is NOT used for its permanence.
MAC is used because the BRIDGE operates at Layer 2
and Layer 2 ONLY understands MAC addresses.
The bridge CANNOT read IP addresses.

It's like a MAIL ROOM:
- The mail room knows DESK NUMBERS (MAC)
- It does NOT know people's names (IP)
- Even if desks change daily, at THIS moment,
  the mail room knows "desk 5 → that direction"
```

---

### Why Can't the Bridge Just Use IP Address?

```
Network layers have DIFFERENT jobs:

┌───────────────────────────────────────────────────┐
│  Layer 7: Application   │ HTTP, gRPC, DNS          │
│  Layer 4: Transport     │ TCP, UDP (ports)         │
│  Layer 3: Network       │ IP addresses ← routing   │
│  Layer 2: Data Link     │ MAC addresses ← delivery │ ⭐
│  Layer 1: Physical      │ electrical signals       │
└───────────────────────────────────────────────────┘

Bridge/Switch = Layer 2 device
Router        = Layer 3 device

Layer 2 (bridge) speaks MAC language ONLY.
It's like a delivery person who only reads ROOM NUMBERS,
not people's names.

"Why not make the bridge understand IP?"
→ That's called a ROUTER (Layer 3).
→ Bridges are simpler, faster, lower overhead.
→ The network stack is LAYERED by design.
→ Each layer has one job and does it well.

An Ethernet FRAME (Layer 2 packet) looks like:

┌─────────────────────────────────────────────────┐
│ Dst MAC │ Src MAC │ Type │  IP Packet  │  CRC   │
│ 6 bytes │ 6 bytes │ 2B   │  (payload)  │ 4 bytes│
└─────────────────────────────────────────────────┘
▲                          ▲
│                          │
Bridge reads               Bridge does NOT read
THIS to decide             inside this. It just
where to send              carries it as cargo.

The IP addresses are INSIDE the payload.
The bridge doesn't open the payload.
It only looks at the MAC header.
```

---

### The Full Pod A → Pod B Journey (Same Node)

```
STEP 1: Pod A wants to send to 10.244.1.3 (Pod B)
══════════════════════════════════════════════

Pod A's route table:
10.244.1.0/24 dev eth0

Kernel checks: "Is 10.244.1.3 in 10.244.1.0/24?"
YES → it's on my LOCAL network → send DIRECTLY
(no gateway needed)

But Pod A has a problem:

"I know Pod B's IP (10.244.1.3).
 But to create an Ethernet FRAME, I need Pod B's MAC.
 I don't know Pod B's MAC!"


STEP 2: ARP — "What is the MAC of 10.244.1.3?"
══════════════════════════════════════════════

ARP = Address Resolution Protocol
Converts: IP address → MAC address

Pod A BROADCASTS an ARP request:
┌───────────────────────────────────────────┐
│  ARP REQUEST (broadcast to everyone):      │
│                                             │
│  "Who has IP 10.244.1.3?                   │
│   Tell 10.244.1.2 (MAC: AA:AA:AA:AA:AA)"  │
└───────────────────────────────────────────┘

This goes to the BRIDGE (cbr0/cni0).
Bridge forwards it to ALL connected pods.

Pod B sees: "That's MY IP!" and replies:
┌───────────────────────────────────────────┐
│  ARP REPLY (unicast back to Pod A):        │
│                                             │
│  "10.244.1.3 is at MAC BB:BB:BB:BB:BB"    │
└───────────────────────────────────────────┘

Pod A saves this in its ARP CACHE:
10.244.1.3 → BB:BB:BB:BB:BB
(next time, no need to ask again)


STEP 3: Pod A creates the Ethernet Frame
═════════════════════════════════════════

Now Pod A has BOTH IP and MAC:

┌───────────────────────────────────────────────┐
│ ETHERNET FRAME:                                │
│                                                 │
│ Dst MAC: BB:BB:BB:BB:BB  (Pod B's MAC)        │ ← Layer 2
│ Src MAC: AA:AA:AA:AA:AA  (Pod A's MAC)        │
│ ┌───────────────────────────────────────────┐  │
│ │ IP PACKET:                                 │  │
│ │ Src IP: 10.244.1.2    (Pod A)             │  │ ← Layer 3
│ │ Dst IP: 10.244.1.3    (Pod B)             │  │
│ │ ┌───────────────────────────────────────┐  │  │
│ │ │ TCP SEGMENT:                           │  │  │
│ │ │ Src Port: 45000                       │  │  │ ← Layer 4
│ │ │ Dst Port: 8080                        │  │  │
│ │ │ Data: "GET / HTTP/1.1"                │  │  │
│ │ └───────────────────────────────────────┘  │  │
│ └───────────────────────────────────────────┘  │
└───────────────────────────────────────────────┘

Like a LETTER inside an ENVELOPE inside a PACKAGE:
- Package label: MAC addresses (bridge reads this)
- Envelope: IP addresses (router reads this)
- Letter: TCP + Data (application reads this)


STEP 4: Bridge Receives the Frame
═════════════════════════════════

Frame arrives at bridge (cbr0/cni0).

Bridge has a MAC ADDRESS TABLE:
┌─────────────────────────────────────────┐
│  MAC Address Table (bridge learns this): │
│                                           │
│  AA:AA:AA → port 1 (veth-pod-a)         │
│  BB:BB:BB → port 2 (veth-pod-b)         │
│  CC:CC:CC → port 3 (veth-pod-c)         │
└─────────────────────────────────────────┘

Bridge reads: "Dst MAC = BB:BB:BB"
Looks up table: "BB:BB:BB is on port 2 (veth-pod-b)"
Forwards frame ONLY to port 2.

WITHOUT MAC, the bridge would have to send the packet
to EVERY pod (flooding) — wasteful and insecure!


STEP 5: Pod B Receives the Frame
════════════════════════════════

Frame arrives at Pod B's eth0.
Pod B's kernel:
1. Strips the Ethernet header (Layer 2 done)
2. Reads the IP packet (Layer 3)
3. Reads the TCP segment (Layer 4)
4. Delivers data to the application (Layer 7)
```

---

### Visual: The Complete Same-Node Flow

```
┌──── Node 1 ──────────────────────────────────────────────────┐
│                                                               │
│  ┌─── Pod A ───────┐           ┌─── Pod B ───────┐          │
│  │ IP: 10.244.1.2  │           │ IP: 10.244.1.3  │          │
│  │ MAC: AA:AA:AA   │           │ MAC: BB:BB:BB   │          │
│  │                  │           │                  │          │
│  │  App: curl       │           │  App: nginx      │          │
│  │    │             │           │    ▲             │          │
│  │    ▼             │           │    │             │          │
│  │  eth0            │           │  eth0            │          │
│  └────┬─────────────┘           └────┬─────────────┘          │
│       │                              │                        │
│       │ veth pair                    │ veth pair              │
│       │                              │                        │
│  ┌────▼──────────────────────────────▼────┐                  │
│  │         Bridge (cbr0 / cni0)           │                  │
│  │                                         │                  │
│  │  MAC table:                             │                  │
│  │  AA:AA:AA → port 1 (veth-pod-a)       │                  │
│  │  BB:BB:BB → port 2 (veth-pod-b)       │                  │
│  │                                         │                  │
│  │  1. Receives frame from port 1          │                  │
│  │  2. Reads Dst MAC: BB:BB:BB            │                  │
│  │  3. Looks up table: port 2             │                  │
│  │  4. Forwards to port 2 ONLY           │                  │
│  └─────────────────────────────────────────┘                  │
│                                                               │
│  The bridge NEVER reads the IP address.                      │
│  It only reads MAC addresses to make forwarding decisions.   │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

### ARP: The Bridge Between IP and MAC

```
ARP = Address Resolution Protocol

PROBLEM:
Pod A knows: "I want to talk to 10.244.1.3"
But Ethernet needs: "Send to MAC BB:BB:BB:BB:BB"

SOLUTION: ARP translates IP → MAC


Pod A                Bridge             Pod B    Pod C
  │                    │                  │        │
  │  ARP Request       │                  │        │
  │  (broadcast)       │                  │        │
  │  "Who has           │                  │        │
  │   10.244.1.3?"     │                  │        │
  │───────────────────▶│                  │        │
  │                    │──────────────────▶│        │
  │                    │──────────────────────────▶│
  │                    │                  │        │
  │                    │                  │  "Not me"
  │                    │                  │        │
  │                    │  ARP Reply       │        │
  │                    │  "10.244.1.3 is  │        │
  │                    │   at BB:BB:BB"   │        │
  │                    │◀─────────────────│        │
  │◀───────────────────│                  │        │
  │                    │                  │        │
  │  Now Pod A knows:  │                  │        │
  │  10.244.1.3 =      │                  │        │
  │  BB:BB:BB:BB:BB    │                  │        │
  │                    │                  │        │
  │  Saves in ARP cache│                  │        │
  │  (for next time)   │                  │        │
```

You can verify ARP and bridge tables on a node:

```bash
# View ARP cache inside a pod
kubectl exec pod-a -- arp -n

# Example output:
# Address         HWtype  HWaddress           Flags  Iface
# 10.244.1.3      ether   BB:BB:BB:BB:BB:BB   C      eth0
# 10.244.1.1      ether   CC:CC:CC:CC:CC:CC   C      eth0

# View bridge MAC address table on the node
bridge fdb show dev cni0

# Example output:
# 02:42:0a:f4:01:02 dev veth1234 master cni0
# 02:42:0a:f4:01:03 dev veth5678 master cni0
```

---

### How Bridge Learns MAC Addresses

```
The bridge learns MAC addresses AUTOMATICALLY.
This is called "MAC learning" or "source learning".

When a frame arrives:

Frame arrives on PORT 1:
┌────────────────────────────┐
│ Src MAC: AA:AA:AA          │
│ Dst MAC: BB:BB:BB          │
└────────────────────────────┘

Bridge says:
"Frame came from port 1 with Src MAC AA:AA:AA"
"So AA:AA:AA must be reachable via port 1"
→ Saves: AA:AA:AA → port 1

For Dst MAC BB:BB:BB:
- If known: forward to that specific port
- If unknown: FLOOD to ALL ports (except source)
  (Pod B will respond, bridge learns BB:BB:BB → port 2)

Over time, bridge builds a complete table:
┌────────────────────────────────┐
│  AA:AA:AA → port 1 (veth-a)   │
│  BB:BB:BB → port 2 (veth-b)   │
│  CC:CC:CC → port 3 (veth-c)   │
└────────────────────────────────┘
```

---

### What Happens If MAC Is Wrong or Missing?

```
Scenario 1: ARP cache is empty (no MAC for Pod B)
───────────────────────────────────────────────
Pod A sends ARP broadcast → Pod B replies → got MAC
Normal flow. Adds ~1ms delay for first packet only.


Scenario 2: Pod B dies, new pod gets same IP
────────────────────────────────────────────
Old MAC: BB:BB:BB → no longer exists
Pod A's ARP cache: 10.244.1.3 → BB:BB:BB (stale!)
Pod A sends frame to BB:BB:BB → bridge can't deliver
Frame DROPPED! ❌

After ARP cache timeout (~30 seconds):
Pod A sends new ARP request
New Pod B replies with NEW MAC: DD:DD:DD
Pod A updates cache → communication restored ✅

This is called "ARP cache staleness" and is one
reason pods can have brief connectivity gaps
after a pod restart.


Scenario 3: Two pods have same MAC (collision)
──────────────────────────────────────────────
Extremely rare with virtual MACs (48-bit space)
If it happens: bridge confused → unpredictable delivery
CNI plugins generate unique MACs to prevent this.
```

---

### Why NOT Permanent — And Why That's OK

```
Common misconception:
"MAC is needed because it's permanent"

WRONG. ❌

MAC is needed because:
1. The bridge (Layer 2) ONLY speaks MAC
2. Ethernet frames REQUIRE a MAC header
3. It identifies the SPECIFIC interface on the local network

Even if the MAC changes (pod restart), the system works:

Old pod dies:
- Old MAC removed from bridge table
- ARP cache times out

New pod starts:
- New veth created → new MAC assigned
- Bridge learns new MAC automatically
- ARP resolves new MAC automatically

The system is SELF-HEALING.
MAC doesn't need to be permanent.
It just needs to be UNIQUE at any given moment.


Think of it like SEAT NUMBERS in a theater:
- People change seats between shows (MAC changes)
- But RIGHT NOW, seat 5 = John (MAC = interface)
- The usher (bridge) delivers food to SEAT 5
- Not to "John" (IP) — usher doesn't know names
- If John moves to seat 8 tomorrow, that's fine
- Usher will learn the new seating arrangement
```

---

### IP vs MAC — Complete Comparison

| Feature | IP Address | MAC Address |
|---|---|---|
| Layer | Layer 3 (Network) | Layer 2 (Data Link) |
| Format | `10.244.1.3` (4 bytes) | `02:42:0a:f4:01:03` (6 bytes) |
| Assigned by | DHCP / CNI plugin / Admin | Kernel (virtual) or Manufacturer (physical) |
| Changes? | Yes — pod restart = new IP possible | Yes for virtual, No for physical |
| Used for | **Routing** across networks | **Delivery** on local network |
| Who reads it | Routers, iptables, IP stack | Bridges, switches |
| Scope | Global (can reach across nodes) | Local (only within one bridge/subnet) |
| Analogy | City + Street + House Number | Specific mailbox at the house |

---

### MAC Address — Summary

| Question | Answer |
|---|---|
| Why is MAC needed? | Bridge operates at Layer 2 and ONLY understands MAC addresses. It cannot read IP. |
| Is MAC permanent? | **No** for pods (virtual). Generated by kernel for each veth pair. Changes on pod restart. |
| Then why use it? | Not for permanence — for **local delivery**. Bridge needs MAC to know which port to forward to. |
| How does Pod A get Pod B's MAC? | **ARP** — broadcasts "who has 10.244.1.3?" and Pod B replies with its MAC. |
| What if MAC changes? | ARP cache times out, new ARP request gets the new MAC. Self-healing. |
| Can we skip MAC entirely? | **No** — Ethernet protocol requires it. Every frame MUST have Src and Dst MAC. |
| Who maintains the MAC table? | The **bridge** learns automatically by watching which MAC appears on which port. |

---

## 9. Pod-to-Pod (Cross Node)

This is where it gets complex. Pods on **different nodes** need to reach each other.

### The Problem

```
Node 1                                    Node 2
┌──────────────────┐                     ┌──────────────────┐
│ Pod A: 10.244.1.2│                     │ Pod C: 10.244.2.2│
│                  │                     │                  │
│ Bridge: cbr0     │                     │ Bridge: cbr0     │
│ 10.244.1.0/24   │     Physical         │ 10.244.2.0/24   │
│                  │     Network          │                  │
│ eth0: 192.168.1.10├───────────────────┤eth0: 192.168.1.11│
└──────────────────┘                     └──────────────────┘

Pod A knows: "Send to 10.244.2.2"
Node 1 thinks: "10.244.2.0/24? I don't know that subnet!"
```

### Solution 1: Overlay Network (VXLAN — Flannel)

```
Node 1                                          Node 2
┌─────────────────────┐                         ┌─────────────────────┐
│ Pod A: 10.244.1.2   │                         │ Pod C: 10.244.2.2   │
│        │             │                         │        ▲             │
│   ┌────▼──────┐      │                         │   ┌────┴──────┐     │
│   │   cbr0    │      │                         │   │   cbr0    │     │
│   └────┬──────┘      │                         │   └────▲──────┘     │
│        │             │                         │        │             │
│   ┌────▼──────┐      │                         │   ┌────┴──────┐     │
│   │ flannel.1 │      │    VXLAN Tunnel         │   │ flannel.1 │     │
│   │ (VTEP)    │      │                         │   │ (VTEP)    │     │
│   └────┬──────┘      │                         │   └────▲──────┘     │
│        │             │                         │        │             │
│   ┌────▼──────┐      │                         │   ┌────┴──────┐     │
│   │   eth0    ├──────┼── UDP:8472 ────────────┼──►│   eth0    │     │
│   │192.168.1.10│     │  Encapsulated packet    │   │192.168.1.11│    │
│   └───────────┘      │                         │   └───────────┘     │
└─────────────────────┘                         └─────────────────────┘
```

### VXLAN Encapsulation

```
Original Packet (from Pod A to Pod C):
┌──────────────────────────────────────────────┐
│ Src IP: 10.244.1.2  │ Dst IP: 10.244.2.2    │
│ Payload: "Hello"                              │
└──────────────────────────────────────────────┘

After VXLAN encapsulation (what travels on physical network):
┌──────────────────────────────────────────────────────────────┐
│ Outer Ethernet Header                                        │
│ Outer IP: Src 192.168.1.10 → Dst 192.168.1.11              │
│ Outer UDP: port 8472                                         │
│ VXLAN Header: VNI=1                                          │
│ ┌──────────────────────────────────────────────┐            │
│ │ Inner: Src 10.244.1.2 → Dst 10.244.2.2      │            │
│ │ Payload: "Hello"                              │            │
│ └──────────────────────────────────────────────┘            │
└──────────────────────────────────────────────────────────────┘

Node 2 decapsulates → forwards inner packet to Pod C
```

### Solution 2: BGP Routing (Calico)

No encapsulation. Uses **BGP** to advertise pod routes to all nodes.

```
Node 1 Route Table:                    Node 2 Route Table:
───────────────────                    ───────────────────
10.244.1.0/24 → cbr0 (local)          10.244.1.0/24 → via 192.168.1.10
10.244.2.0/24 → via 192.168.1.11      10.244.2.0/24 → cbr0 (local)
10.244.3.0/24 → via 192.168.1.12      10.244.3.0/24 → via 192.168.1.12

Each node knows: "To reach 10.244.2.0/24, send to Node 2 (192.168.1.11)"
```

```
Pod A (10.244.1.2) → Packet to 10.244.2.2
     │
     ▼
Node 1 route table: "10.244.2.0/24 via 192.168.1.11"
     │
     ▼
Physical network → Node 2 (192.168.1.11)
     │
     ▼
Node 2 route table: "10.244.2.0/24 dev cbr0"
     │
     ▼
Bridge → Pod C (10.244.2.2) ✅

No encapsulation! No overhead! Pure L3 routing.
```

### Overlay vs BGP Comparison

| Feature | VXLAN (Flannel) | BGP (Calico) |
|---|---|---|
| Encapsulation | Yes (overhead ~50 bytes) | No |
| Performance | Slightly slower | Faster |
| Complexity | Simpler | More complex |
| Works across subnets | Yes | Needs peering or IPIP fallback |
| MTU impact | Reduced (original MTU - 50) | No impact |

---
# Pod-to-Pod Communication Across Nodes Using BGP

## How Calico BGP Routes Traffic Between Pods on Different Nodes

---

## The Quick Answer

```
YES — with BGP, every node has a routing table that says:

"To reach Pod B's subnet (10.244.2.0/24), 
 send the packet to Node 2's IP (192.168.1.11)"

But here's the key difference with BGP (Calico):

┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  WITH BRIDGE (Flannel, kubenet):                              │
│  Pod A → bridge (cbr0) → tunnel/overlay → Node 2 → bridge   │
│                                            → Pod B           │
│                                                               │
│  WITH BGP (Calico):                                           │
│  Pod A → kernel routing → Node 2 → kernel routing → Pod B   │
│                                                               │
│  NO bridge! NO tunnel! NO overlay!                            │
│  Just pure IP routing — like a real router.                  │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## What Is BGP?

```
BGP = Border Gateway Protocol

It's the SAME protocol that runs the ENTIRE INTERNET.
Every internet router uses BGP to share routes.

In Kubernetes (Calico):
- Each NODE acts as a mini ROUTER
- Nodes share pod routes with each other using BGP
- "Hey Node 2, I have pods in 10.244.1.0/24"
- "Hey Node 1, I have pods in 10.244.2.0/24"
- Now both nodes know how to reach ALL pods

BGP is NOT a tunnel.
BGP is NOT an overlay.
BGP is just a PROTOCOL for SHARING ROUTES between routers.
```

---

## The Network Setup

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  Cluster has 3 nodes on the same physical network:           │
│                                                               │
│  Node 1:  192.168.1.10   pods: 10.244.1.0/24                │
│  Node 2:  192.168.1.11   pods: 10.244.2.0/24                │
│  Node 3:  192.168.1.12   pods: 10.244.3.0/24                │
│                                                               │
│  Physical network: 192.168.1.0/24                            │
│  Pod network (CIDR): 10.244.0.0/16                           │
│                                                               │
│  Each node gets a /24 slice of the pod network:              │
│  10.244.1.0/24 → Node 1 (256 pod IPs)                       │
│  10.244.2.0/24 → Node 2 (256 pod IPs)                       │
│  10.244.3.0/24 → Node 3 (256 pod IPs)                       │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## How BGP Shares Routes

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  STEP 1: Calico starts on each node                          │
│  ═══════════════════════════════════                         │
│                                                               │
│  Each node runs a "BIRD" BGP daemon (Calico's BGP agent).   │
│  BIRD = BIRD Internet Routing Daemon                         │
│                                                               │
│  Node 1 (BIRD):                                              │
│  "I am 192.168.1.10. I own pods in 10.244.1.0/24"          │
│                                                               │
│  Node 2 (BIRD):                                              │
│  "I am 192.168.1.11. I own pods in 10.244.2.0/24"          │
│                                                               │
│  Node 3 (BIRD):                                              │
│  "I am 192.168.1.12. I own pods in 10.244.3.0/24"          │
│                                                               │
│                                                               │
│  STEP 2: BGP peers exchange routes                            │
│  ═════════════════════════════════                            │
│                                                               │
│  Node 1 ──BGP──▶ Node 2: "10.244.1.0/24 via 192.168.1.10" │
│  Node 1 ──BGP──▶ Node 3: "10.244.1.0/24 via 192.168.1.10" │
│                                                               │
│  Node 2 ──BGP──▶ Node 1: "10.244.2.0/24 via 192.168.1.11" │
│  Node 2 ──BGP──▶ Node 3: "10.244.2.0/24 via 192.168.1.11" │
│                                                               │
│  Node 3 ──BGP──▶ Node 1: "10.244.3.0/24 via 192.168.1.12" │
│  Node 3 ──BGP──▶ Node 2: "10.244.3.0/24 via 192.168.1.12" │
│                                                               │
│                                                               │
│  STEP 3: Each node now has a COMPLETE routing table          │
│  ════════════════════════════════════════════════             │
│                                                               │
│  All nodes know how to reach ALL pod subnets.                │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## The Routing Tables on Each Node

### Node 1 Routing Table (192.168.1.10)

```
$ ip route  (on Node 1)

# Local pods — directly connected
10.244.1.2 dev cali-pod-a scope link      ← Pod A (local)
10.244.1.3 dev cali-pod-b scope link      ← Pod B (local)
10.244.1.4 dev cali-pod-c scope link      ← Pod C (local)

# Remote pods — learned via BGP
10.244.2.0/24 via 192.168.1.11 dev eth0   ← Node 2's pods
10.244.3.0/24 via 192.168.1.12 dev eth0   ← Node 3's pods

# Default route
default via 192.168.1.1 dev eth0           ← physical network gateway


READING THE TABLE:
──────────────────
10.244.2.0/24 via 192.168.1.11 dev eth0

│               │                  │
│               │                  └── use the physical NIC
│               └── send to Node 2's IP (next hop)
└── any pod IP from 10.244.2.0 to 10.244.2.255
```

### Node 2 Routing Table (192.168.1.11)

```
$ ip route  (on Node 2)

# Local pods
10.244.2.2 dev cali-pod-d scope link      ← Pod D (local)
10.244.2.3 dev cali-pod-e scope link      ← Pod E (local)

# Remote pods — learned via BGP
10.244.1.0/24 via 192.168.1.10 dev eth0   ← Node 1's pods
10.244.3.0/24 via 192.168.1.12 dev eth0   ← Node 3's pods

# Default route
default via 192.168.1.1 dev eth0
```

### Node 3 Routing Table (192.168.1.12)

```
$ ip route  (on Node 3)

# Local pods
10.244.3.2 dev cali-pod-f scope link      ← Pod F (local)

# Remote pods — learned via BGP
10.244.1.0/24 via 192.168.1.10 dev eth0   ← Node 1's pods
10.244.2.0/24 via 192.168.1.11 dev eth0   ← Node 2's pods

# Default route
default via 192.168.1.1 dev eth0
```

---

## Key Difference: Calico BGP Uses NO Bridge

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  FLANNEL / KUBENET (bridge-based):                            │
│  ─────────────────────────────────                           │
│                                                               │
│  ┌─── Pod A ───┐                                             │
│  │  eth0       │                                             │
│  └──┬──────────┘                                             │
│     │ veth                                                    │
│  ┌──▼──────────────┐                                         │
│  │  cbr0 (BRIDGE)  │  ← bridge connects all pods            │
│  └──┬──────────────┘                                         │
│     │                                                        │
│     ▼ node eth0                                              │
│                                                               │
│                                                               │
│  CALICO BGP (routing-based):                                  │
│  ────────────────────────────                                │
│                                                               │
│  ┌─── Pod A ───┐                                             │
│  │  eth0       │                                             │
│  └──┬──────────┘                                             │
│     │ veth (cali-xxx)                                        │
│     │                                                        │
│     │ ← NO BRIDGE! veth goes directly to host routing       │
│     │                                                        │
│     ▼ kernel routing table                                   │
│     │                                                        │
│     ▼ node eth0                                              │
│                                                               │
│                                                               │
│  Calico creates a VETH PAIR for each pod:                    │
│  - One end inside the pod (eth0)                             │
│  - Other end on the HOST (named cali-xxxx)                   │
│  - Host end is NOT attached to any bridge                    │
│  - Instead, a ROUTE is added directly:                       │
│    "10.244.1.2 dev cali-pod-a"                               │
│    meaning: "to reach this pod IP, use this veth"            │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## Full Journey: Pod A (Node 1) → Pod D (Node 2)

```
Pod A: 10.244.1.2 on Node 1 (192.168.1.10)
Pod D: 10.244.2.2 on Node 2 (192.168.1.11)
```

### Step-by-Step

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  STEP 1: Pod A sends packet                                  │
│  ═══════════════════════════                                 │
│                                                               │
│  Pod A's app: curl http://10.244.2.2:8080                    │
│                                                               │
│  Kernel creates packet:                                       │
│  ┌─────────────────────────────────────┐                     │
│  │  Src IP: 10.244.1.2  (Pod A)        │                     │
│  │  Dst IP: 10.244.2.2  (Pod D)        │                     │
│  │  Data:   "GET / HTTP/1.1"           │                     │
│  └─────────────────────────────────────┘                     │
│                                                               │
│  Pod A's route table (inside pod):                            │
│  default via 169.254.1.1 dev eth0                            │
│                  ▲                                           │
│                  │                                           │
│    This is a special "link-local" gateway IP                 │
│    that Calico uses. It points to the HOST side              │
│    of the veth pair.                                         │
│                                                               │
│  Packet goes out through eth0 → arrives on host              │
│  via cali-pod-a veth interface.                              │
│                                                               │
│                                                               │
│  STEP 2: Node 1 kernel routes the packet                     │
│  ════════════════════════════════════════                     │
│                                                               │
│  Packet arrives on cali-pod-a (host side of veth).           │
│                                                               │
│  Kernel checks route table:                                   │
│  "Where does 10.244.2.2 go?"                                │
│                                                               │
│  10.244.1.2 dev cali-pod-a     ← no, that's Pod A itself    │
│  10.244.1.3 dev cali-pod-b     ← no, wrong subnet           │
│  10.244.2.0/24 via 192.168.1.11 dev eth0  ← YES! MATCH! ⭐ │
│                                                               │
│  "10.244.2.2 is in 10.244.2.0/24"                           │
│  "Send via 192.168.1.11 (Node 2) through eth0"              │
│                                                               │
│                                                               │
│  STEP 3: Packet sent to Node 2                                │
│  ══════════════════════════════                               │
│                                                               │
│  Now the kernel needs to send to 192.168.1.11 (Node 2)      │
│  on the physical network.                                     │
│                                                               │
│  This is regular Layer 2 communication:                       │
│  - ARP: "What is MAC of 192.168.1.11?"                       │
│  - Node 2 replies with its MAC                               │
│  - Frame is created:                                          │
│                                                               │
│  ┌─────────────────────────────────────────────┐             │
│  │  ETHERNET FRAME:                             │             │
│  │  Dst MAC: [Node 2's MAC]                    │ ← Layer 2   │
│  │  Src MAC: [Node 1's MAC]                    │             │
│  │  ┌───────────────────────────────────────┐  │             │
│  │  │  IP PACKET:                            │  │             │
│  │  │  Src IP: 10.244.1.2    (Pod A) ⭐      │  │ ← Layer 3  │
│  │  │  Dst IP: 10.244.2.2    (Pod D) ⭐      │  │             │
│  │  │  Data: "GET / HTTP/1.1"                │  │             │
│  │  └───────────────────────────────────────┘  │             │
│  └─────────────────────────────────────────────┘             │
│                                                               │
│  NOTICE:                                                      │
│  - MAC addresses = Node MACs (for physical delivery)         │
│  - IP addresses = Pod IPs (UNCHANGED! not NAT'd!)           │
│  - The original pod IPs travel across the physical network   │
│                                                               │
│  Frame sent out Node 1's eth0 → physical switch → Node 2    │
│                                                               │
│                                                               │
│  STEP 4: Node 2 receives the packet                           │
│  ═══════════════════════════════════                          │
│                                                               │
│  Node 2's eth0 receives the frame.                           │
│  Kernel strips Ethernet header, reads IP packet:             │
│  "Dst IP: 10.244.2.2"                                        │
│                                                               │
│  Kernel checks route table:                                   │
│  "Where does 10.244.2.2 go?"                                │
│                                                               │
│  10.244.2.2 dev cali-pod-d scope link  ← MATCH! ⭐           │
│                                                               │
│  "10.244.2.2 is directly reachable via cali-pod-d"          │
│  Send packet through cali-pod-d veth → Pod D's eth0         │
│                                                               │
│                                                               │
│  STEP 5: Pod D receives the packet                            │
│  ═════════════════════════════════                            │
│                                                               │
│  Pod D's eth0 receives:                                       │
│  Src IP: 10.244.1.2 (Pod A)                                 │
│  Dst IP: 10.244.2.2 (Pod D)                                 │
│  Data: "GET / HTTP/1.1"                                      │
│                                                               │
│  Pod D processes the request and sends response              │
│  back to 10.244.1.2 (same process in reverse).              │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## Visual: The Complete Cross-Node Flow (BGP)

```
┌──── Node 1 (192.168.1.10) ──────────────────────────────────┐
│                                                               │
│  ┌─── Pod A ────────┐                                        │
│  │ IP: 10.244.1.2   │                                        │
│  │                   │                                        │
│  │ "curl 10.244.2.2"│                                        │
│  │     │             │                                        │
│  │     ▼             │                                        │
│  │   eth0            │                                        │
│  └─────┬─────────────┘                                        │
│        │                                                      │
│        │ veth pair (cali-pod-a)                               │
│        │                                                      │
│        ▼                                                      │
│  ┌─────────────────────────────────┐                         │
│  │  KERNEL ROUTING TABLE            │                         │
│  │                                   │                         │
│  │  10.244.1.2 dev cali-pod-a      │  ← local pod           │
│  │  10.244.1.3 dev cali-pod-b      │  ← local pod           │
│  │  10.244.2.0/24 via 192.168.1.11 │  ← BGP learned! ⭐     │
│  │  10.244.3.0/24 via 192.168.1.12 │  ← BGP learned!        │
│  │                                   │                         │
│  │  Match: 10.244.2.2 → via 192.168.1.11 (Node 2)          │
│  └────────────────┬────────────────┘                         │
│                   │                                           │
│                   ▼                                           │
│  ┌─────────────────────────────────┐                         │
│  │  eth0 (physical NIC)            │                         │
│  │  192.168.1.10                    │                         │
│  └────────────────┬────────────────┘                         │
│                   │                                           │
└───────────────────│───────────────────────────────────────────┘
                    │
                    │  PHYSICAL NETWORK (Layer 2)
                    │  Ethernet frame:
                    │  Src MAC: Node 1 MAC
                    │  Dst MAC: Node 2 MAC
                    │  Inside: Src IP 10.244.1.2 → Dst IP 10.244.2.2
                    │
                    │  NO tunnel! NO encapsulation!
                    │  Just regular IP packet with pod IPs!
                    │
┌───────────────────│───────────────────────────────────────────┐
│                   │                                           │
│  ┌────────────────▼────────────────┐                         │
│  │  eth0 (physical NIC)            │                         │
│  │  192.168.1.11                    │                         │
│  └────────────────┬────────────────┘                         │
│                   │                                           │
│  ┌────────────────▼────────────────┐                         │
│  │  KERNEL ROUTING TABLE            │                         │
│  │                                   │                         │
│  │  10.244.2.2 dev cali-pod-d ⭐    │  ← local pod           │
│  │  10.244.2.3 dev cali-pod-e      │  ← local pod           │
│  │  10.244.1.0/24 via 192.168.1.10 │  ← BGP learned!        │
│  │  10.244.3.0/24 via 192.168.1.12 │  ← BGP learned!        │
│  │                                   │                         │
│  │  Match: 10.244.2.2 → dev cali-pod-d (local!)            │
│  └────────────────┬────────────────┘                         │
│                   │                                           │
│                   │ veth pair (cali-pod-d)                    │
│                   │                                           │
│  ┌────────────────▼──────┐                                    │
│  │ IP: 10.244.2.2        │                                    │
│  │                        │                                    │
│  │   eth0                 │                                    │
│  │     │                  │                                    │
│  │     ▼                  │                                    │
│  │   nginx receives       │                                    │
│  │   the request ✅       │                                    │
│  │                        │                                    │
│  └─── Pod D ─────────────┘                                    │
│                                                               │
└──── Node 2 (192.168.1.11) ──────────────────────────────────┘
```

---

## BGP vs Overlay (Flannel VXLAN) — The Difference

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  OVERLAY (Flannel VXLAN):                                     │
│  ════════════════════════                                    │
│                                                               │
│  Pod A → bridge → VXLAN tunnel → Node 2 → bridge → Pod D    │
│                                                               │
│  The original packet is WRAPPED in another packet:           │
│                                                               │
│  ┌─────────────────────────────────────────────────────┐     │
│  │ OUTER Ethernet: Node 1 MAC → Node 2 MAC             │     │
│  │ ┌─────────────────────────────────────────────────┐ │     │
│  │ │ OUTER IP: 192.168.1.10 → 192.168.1.11          │ │     │
│  │ │ ┌───────────────────────────────────────────┐   │ │     │
│  │ │ │ VXLAN Header                               │   │ │     │
│  │ │ │ ┌───────────────────────────────────────┐  │   │ │     │
│  │ │ │ │ INNER Ethernet: Pod A MAC → Pod D MAC │  │   │ │     │
│  │ │ │ │ ┌───────────────────────────────────┐ │  │   │ │     │
│  │ │ │ │ │ INNER IP: 10.244.1.2 → 10.244.2.2│ │  │   │ │     │
│  │ │ │ │ │ Data: "GET / HTTP/1.1"            │ │  │   │ │     │
│  │ │ │ │ └───────────────────────────────────┘ │  │   │ │     │
│  │ │ │ │ INNER = the REAL packet               │  │   │ │     │
│  │ │ │ └───────────────────────────────────────┘  │   │ │     │
│  │ │ └───────────────────────────────────────────┘   │ │     │
│  │ └─────────────────────────────────────────────────┘ │     │
│  └─────────────────────────────────────────────────────┘     │
│                                                               │
│  Overhead: ~50 extra bytes per packet                        │
│  Performance: slower (encap/decap CPU cost)                  │
│                                                               │
│                                                               │
│  BGP (Calico):                                                │
│  ═════════════                                               │
│                                                               │
│  Pod A → host routing → Node 2 → host routing → Pod D       │
│                                                               │
│  The packet is sent AS-IS:                                    │
│                                                               │
│  ┌─────────────────────────────────────────────────────┐     │
│  │ Ethernet: Node 1 MAC → Node 2 MAC                   │     │
│  │ ┌─────────────────────────────────────────────────┐ │     │
│  │ │ IP: 10.244.1.2 → 10.244.2.2                    │ │     │
│  │ │ Data: "GET / HTTP/1.1"                          │ │     │
│  │ └─────────────────────────────────────────────────┘ │     │
│  └─────────────────────────────────────────────────────┘     │
│                                                               │
│  No wrapping. No tunnel. No overhead.                        │
│  Just a regular IP packet.                                   │
│                                                               │
│  Overhead: 0 extra bytes                                     │
│  Performance: FASTER (no encap/decap)                        │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## How BGP Peers Are Established

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  Calico runs a BIRD daemon on each node.                     │
│  BIRD = BGP routing daemon.                                  │
│                                                               │
│  Two modes:                                                   │
│                                                               │
│  1. FULL MESH (default, small clusters)                      │
│  ═══════════════════════════════════════                     │
│                                                               │
│  Every node peers with EVERY other node:                     │
│                                                               │
│  Node 1 ◄──BGP──► Node 2                                    │
│  Node 1 ◄──BGP──► Node 3                                    │
│  Node 2 ◄──BGP──► Node 3                                    │
│                                                               │
│  3 nodes = 3 connections                                     │
│  10 nodes = 45 connections                                   │
│  100 nodes = 4,950 connections ← too many!                   │
│                                                               │
│  Formula: n*(n-1)/2 connections                               │
│                                                               │
│                                                               │
│  2. ROUTE REFLECTOR (large clusters)                         │
│  ════════════════════════════════════                        │
│                                                               │
│  Dedicated nodes act as "route servers":                     │
│                                                               │
│  Node 1 ──BGP──► Route Reflector ◄──BGP── Node 2            │
│  Node 3 ──BGP──► Route Reflector ◄──BGP── Node 4            │
│  Node 5 ──BGP──► Route Reflector                             │
│                                                               │
│  Route Reflector collects ALL routes                         │
│  and distributes them to ALL nodes.                          │
│                                                               │
│  100 nodes = 100 connections (to reflector)                  │
│  Much more scalable!                                         │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## When a New Pod Is Created

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  1. kubectl creates Pod E on Node 2                          │
│     Pod E gets IP: 10.244.2.5                                │
│                                                               │
│  2. Calico CNI plugin on Node 2:                              │
│     a. Creates veth pair (cali-pod-e ↔ pod's eth0)          │
│     b. Assigns IP 10.244.2.5 to pod's eth0                  │
│     c. Adds LOCAL route on Node 2:                           │
│        "10.244.2.5 dev cali-pod-e scope link"               │
│                                                               │
│  3. BIRD daemon on Node 2 notices the new route              │
│     and ANNOUNCES it via BGP to all peers:                   │
│                                                               │
│     Node 2 → Node 1: "10.244.2.5 via 192.168.1.11"         │
│     Node 2 → Node 3: "10.244.2.5 via 192.168.1.11"         │
│                                                               │
│  4. Node 1 and Node 3 add the route:                         │
│     "10.244.2.5 via 192.168.1.11 dev eth0"                  │
│                                                               │
│  5. Any pod on any node can now reach Pod E!                 │
│                                                               │
│                                                               │
│  When Pod E is DELETED:                                       │
│                                                               │
│  1. Calico removes local route for 10.244.2.5               │
│  2. BIRD sends BGP WITHDRAWAL:                               │
│     "10.244.2.5 is no longer reachable via me"              │
│  3. Other nodes REMOVE the route                             │
│  4. Traffic to 10.244.2.5 is now dropped (no route)         │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## Calico BGP vs Flannel vs Calico VXLAN

```
┌─────────────────────────────────────────────────────────────────────────┐
│                                                                         │
│  Feature          │ Calico BGP      │ Flannel VXLAN   │ Calico VXLAN  │
│  ─────────────────│─────────────────│─────────────────│───────────────│
│  Bridge?          │ NO              │ YES (cni0)      │ NO            │
│  Tunnel?          │ NO              │ YES (VXLAN)     │ YES (VXLAN)   │
│  Encapsulation?   │ NO              │ YES             │ YES           │
│  Extra overhead?  │ NONE            │ ~50 bytes       │ ~50 bytes     │
│  Performance      │ FASTEST ⭐      │ Slower          │ Slower        │
│  Network policy?  │ YES ⭐          │ NO              │ YES           │
│  Requirement      │ L2 adjacency    │ Any network     │ Any network   │
│                   │ OR BGP-capable  │                 │               │
│                   │ routers         │                 │               │
│  Complexity       │ Higher          │ Simple          │ Medium        │
│  Cloud support    │ Limited ⚠️      │ Works everywhere│ Works everywhere│
│                                                                         │
│  "L2 adjacency" means nodes can reach each other directly              │
│  at Layer 2 (same physical network/VLAN). Most on-prem                 │
│  and some cloud setups support this.                                    │
│                                                                         │
│  In CLOUD (AWS, GCP, Azure):                                           │
│  BGP may not work because cloud networking doesn't                     │
│  allow custom MAC/IP traffic. Use VXLAN or IPIP instead.              │
│                                                                         │
└─────────────────────────────────────────────────────────────────────────┘
```

---

## Checking BGP on a Real Cluster

```bash
# Check Calico node status
kubectl get pods -n kube-system -l k8s-app=calico-node

# Check BGP peer status
kubectl exec -n kube-system calico-node-xxxxx -- birdcl show protocols

# Example output:
# BIRD 2.0.8 ready.
# Name       Proto      Table      State  Info
# node_192_168_1_11  BGP  ---  up     Established
# node_192_168_1_12  BGP  ---  up     Established
#                                ▲
#                         BGP sessions are UP

# Check BGP learned routes
kubectl exec -n kube-system calico-node-xxxxx -- birdcl show route

# Example output:
# 10.244.2.0/24    via 192.168.1.11 on eth0 [node_192_168_1_11]
# 10.244.3.0/24    via 192.168.1.12 on eth0 [node_192_168_1_12]

# Check routes on the node itself
ip route | grep "via"

# Example:
# 10.244.2.0/24 via 192.168.1.11 dev eth0 proto bird
# 10.244.3.0/24 via 192.168.1.12 dev eth0 proto bird
#                                          ▲
#                                    "proto bird" means
#                                    this route was added
#                                    by the BIRD BGP daemon

# Check local pod routes (per-pod routes)
ip route | grep "cali"

# Example:
# 10.244.1.2 dev califabcd1234 scope link
# 10.244.1.3 dev cali5678efgh scope link
```

---

## Your Original Question Answered

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  Q: "Each node will have a routing table having the          │
│      node IP → pod IP mapping?"                              │
│                                                               │
│  A: YES. Exactly right.                                      │
│                                                               │
│     Node 1's route table:                                    │
│     10.244.2.0/24 via 192.168.1.11  ← "Node 2 has these pods"│
│     10.244.3.0/24 via 192.168.1.12  ← "Node 3 has these pods"│
│                                                               │
│     These routes are LEARNED via BGP automatically.          │
│                                                               │
│                                                               │
│  Q: "Pod A identifies Node IP of Pod B then uses             │
│      bridge to communicate?"                                 │
│                                                               │
│  A: ALMOST right, but with a correction:                     │
│                                                               │
│     ✅ Pod A's packet goes to the kernel routing table        │
│     ✅ Kernel finds: "10.244.2.2 → via Node 2 (192.168.1.11)"│
│     ✅ Kernel sends packet to Node 2 via physical network    │
│     ❌ NO bridge is used in Calico BGP!                       │
│     ✅ Instead, kernel uses DIRECT ROUTES (veth interfaces)  │
│                                                               │
│     The journey:                                              │
│     Pod A → veth → kernel routing → eth0 → physical network │
│     → Node 2 eth0 → kernel routing → veth → Pod D           │
│                                                               │
│     No cbr0, no cni0, no bridge anywhere.                    │
│     Pure Layer 3 routing.                                    │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## Summary

| Question | Answer |
|---|---|
| Does each node have a routing table? | **Yes** — with entries mapping pod subnets to node IPs |
| Who populates the routing table? | **BGP (BIRD daemon)** — nodes share routes automatically |
| Is a bridge (cbr0) used? | **No** — Calico BGP uses direct veth + kernel routing, no bridge |
| Is there a tunnel? | **No** — packets travel as regular IP packets, no encapsulation |
| How does Node 1 know about Node 2's pods? | **BGP announcement**: "10.244.2.0/24 is reachable via 192.168.1.11" |
| What happens when a new pod is created? | Calico adds local route + BGP announces it to all nodes |
| What happens when a pod is deleted? | Calico removes route + BGP sends withdrawal to all nodes |
| Does the pod IP change in transit? | **No** — Src and Dst IP stay as pod IPs the entire journey |
| What changes in transit? | Only the **MAC addresses** change (Node MACs for physical delivery) |
| When should I use BGP vs VXLAN? | BGP for on-prem (faster). VXLAN for cloud (more compatible). |

---
# What Does `/24` Mean in `10.244.1.0/24`?

---

## Short Answer

```
/24 means the first 24 bits (out of 32) are the NETWORK part.
The remaining 8 bits are for HOST (pod) addresses.

2^8 = 256 total IPs (254 usable for pods)

/24 is called CIDR notation (Classless Inter-Domain Routing)
```

---

## How an IP Address Works

```
An IP address (IPv4) has 32 bits total.

Example: 10.244.1.0

In decimal:  10  .  244  .  1  .  0

In binary:   00001010 . 11110100 . 00000001 . 00000000
             ────────   ────────   ────────   ────────
             8 bits     8 bits     8 bits     8 bits
             └──────────────────────────────────────┘
                        32 bits total
```

---

## What `/24` Does — Splitting Network and Host

```
/24 means: "First 24 bits = NETWORK, Last 8 bits = HOST"

10.244.1.0/24

00001010 . 11110100 . 00000001 . 00000000
├────────────────────────────────┤├────────┤
         NETWORK (24 bits)        HOST (8 bits)
         FIXED / LOCKED           FREE / CHANGES


NETWORK part (10.244.1) = identifies WHICH network
HOST part    (.0 to .255) = identifies WHICH device (pod)


ANALOGY:
────────
Network = STREET NAME      (10.244.1)
Host    = HOUSE NUMBER     (.0 to .255)

/24 means: "The street name takes 24 bits.
            House numbers use the remaining 8 bits."
```

---

## The Range of IPs in `10.244.1.0/24`

```
Network: 10.244.1 (FIXED — cannot change)
Host:    last octet (0 to 255)

┌──────────────────────────────────────────────┐
│  IP Address        │  Binary (last 8 bits)   │  Usage     │
├────────────────────┼─────────────────────────┼────────────│
│  10.244.1.0        │  00000000               │  Network ID│
│  10.244.1.1        │  00000001               │  Gateway   │
│  10.244.1.2        │  00000010               │  Pod A ✅  │
│  10.244.1.3        │  00000011               │  Pod B ✅  │
│  10.244.1.4        │  00000100               │  Pod C ✅  │
│  ...               │  ...                    │  ...       │
│  10.244.1.100      │  01100100               │  Pod X ✅  │
│  ...               │  ...                    │  ...       │
│  10.244.1.254      │  11111110               │  Pod Z ✅  │
│  10.244.1.255      │  11111111               │  Broadcast │
└──────────────────────────────────────────────┘

Total IPs:    256  (2^8 = 256)
Reserved:       2  (.0 = network, .255 = broadcast)
Gateway:        1  (.1 = usually the bridge/gateway)
Usable:       253  (for pods)
```

---

## Different CIDR Sizes Compared

```
CIDR    │ Network Bits │ Host Bits │ Total IPs │ Usable
────────│──────────────│───────────│───────────│───────────
/8      │ 8            │ 24        │ 16,777,216│ 16,777,214
/16     │ 16           │ 16        │ 65,536    │ 65,534
/24     │ 24           │ 8         │ 256       │ 254        ⭐
/25     │ 25           │ 7         │ 128       │ 126
/26     │ 26           │ 6         │ 64        │ 62
/27     │ 27           │ 5         │ 32        │ 30
/28     │ 28           │ 4         │ 16        │ 14
/30     │ 30           │ 2         │ 4         │ 2
/32     │ 32           │ 0         │ 1         │ 1


FORMULA:
────────
Host bits = 32 - CIDR number
Total IPs = 2^(host bits)

/24 → host bits = 32 - 24 = 8
    → total IPs = 2^8 = 256

/16 → host bits = 32 - 16 = 16
    → total IPs = 2^16 = 65,536

/32 → host bits = 32 - 32 = 0
    → total IPs = 2^0 = 1 (a single host!)
```

---

## Visual: How `/24` Splits the Bits

```
/24:
NNNNNNNN.NNNNNNNN.NNNNNNNN.HHHHHHHH
├──────── 24 bits ─────────┤├─ 8 ──┤
NETWORK (fixed)             HOST (varies)
10.244.1                    .0 to .255


/16:
NNNNNNNN.NNNNNNNN.HHHHHHHH.HHHHHHHH
├──── 16 bits ────┤├──── 16 bits ───┤
NETWORK             HOST
10.244              .0.0 to .255.255
                    (65,536 IPs!)


/32:
NNNNNNNN.NNNNNNNN.NNNNNNNN.NNNNNNNN
├──────────── 32 bits ──────────────┤
ALL NETWORK (no host bits)
10.244.1.5 (EXACTLY one IP)
Used in route tables for single pods


/8:
NNNNNNNN.HHHHHHHH.HHHHHHHH.HHHHHHHH
├─ 8 ──┤├──────── 24 bits ──────────┤
NETWORK  HOST
10       .0.0.0 to .255.255.255
         (16 million IPs!)
```

---

## Subnet Mask — Another Way to Write `/24`

```
/24 is equivalent to subnet mask: 255.255.255.0

Subnet mask in binary:
11111111.11111111.11111111.00000000
├──────── 24 ones ────────┤├─ 8 ──┤
                            zeros

1's = network bits (locked)
0's = host bits (free)


CIDR        │  Subnet Mask      │  Meaning
────────────│───────────────────│──────────────────────────
/8          │  255.0.0.0        │  1st octet = network
/16         │  255.255.0.0      │  1st 2 octets = network
/24         │  255.255.255.0    │  1st 3 octets = network  ⭐
/25         │  255.255.255.128  │  3.5 octets = network
/32         │  255.255.255.255  │  all = network (1 host)


BOTH mean the same thing:
10.244.1.0/24
10.244.1.0  mask 255.255.255.0

/24 (CIDR notation) is the modern, shorter way.
```

---

## In Kubernetes Context

```
Cluster Pod CIDR: 10.244.0.0/16
───────────────────────────────
Network: 10.244 (16 bits fixed)
Hosts: .0.0 to .255.255 (65,536 total pod IPs)


This /16 is SPLIT into /24 blocks per node:

┌──────────────────────────────────────────────────┐
│                                                    │
│  10.244.0.0/16  (entire pod network — 65,536 IPs) │
│  ┌──────────────────────────────────────────────┐ │
│  │                                                │ │
│  │  Node 1: 10.244.1.0/24  (256 IPs for pods)   │ │
│  │  Range: 10.244.1.0 — 10.244.1.255            │ │
│  │                                                │ │
│  ├────────────────────────────────────────────────│ │
│  │                                                │ │
│  │  Node 2: 10.244.2.0/24  (256 IPs for pods)   │ │
│  │  Range: 10.244.2.0 — 10.244.2.255            │ │
│  │                                                │ │
│  ├────────────────────────────────────────────────│ │
│  │                                                │ │
│  │  Node 3: 10.244.3.0/24  (256 IPs for pods)   │ │
│  │  Range: 10.244.3.0 — 10.244.3.255            │ │
│  │                                                │ │
│  ├────────────────────────────────────────────────│ │
│  │                                                │ │
│  │  ... up to Node 255: 10.244.255.0/24          │ │
│  │                                                │ │
│  └────────────────────────────────────────────────┘ │
│                                                    │
│  Max nodes with /24 per node: 255                  │
│  Max pods per node: ~254                           │
│  Total pods in cluster: ~65,000                    │
│                                                    │
└──────────────────────────────────────────────────┘


This is configured in:
--cluster-cidr=10.244.0.0/16      (whole cluster)
--node-cidr-mask-size=24           (per node)
```

---

## How the Kernel Uses `/24` to Make Decisions

```
Pod A (10.244.1.2) wants to send to 10.244.2.5

Kernel checks: "Is 10.244.2.5 in my network (10.244.1.0/24)?"

HOW IT CHECKS:

10.244.2.5   = 00001010.11110100.00000010.00000101
10.244.1.0   = 00001010.11110100.00000001.00000000
Mask (/24)   = 11111111.11111111.11111111.00000000

Apply mask (AND operation):

10.244.2.5 AND mask = 10.244.2.0
10.244.1.0 AND mask = 10.244.1.0

10.244.2.0 ≠ 10.244.1.0

NOT in my network! → look for a route to another node.

Route table says:
10.244.2.0/24 via 192.168.1.11 → send to Node 2


If destination were 10.244.1.5:

10.244.1.5 AND mask = 10.244.1.0
10.244.1.0 AND mask = 10.244.1.0

10.244.1.0 = 10.244.1.0

SAME network! → deliver LOCALLY (via veth/bridge).
```

---

## Summary

| Question | Answer |
|---|---|
| What does `/24` mean? | First 24 bits are the network, last 8 bits are for hosts |
| How many IPs in `/24`? | 256 total (2^8), ~254 usable |
| What is `/24` also called? | Subnet mask `255.255.255.0` |
| Why `/24` per node? | Gives each node up to ~254 pod IPs, which is enough |
| What is the cluster CIDR? | Typically `/16` (65,536 IPs), split into `/24` per node |
| Why does the kernel need `/24`? | To decide: "Is this IP on MY network, or do I need to route it elsewhere?" |
| What does `/32` mean? | A single IP address (used in routes for individual pods) |

---

## 10. CNI (Container Network Interface)

### What Is CNI?

CNI is a **specification** — it defines how container runtimes set up networking. It's a **plugin-based** architecture.

```
┌────────────┐         ┌──────────────┐         ┌──────────────┐
│  kubelet    │  calls  │  CNI Plugin   │ creates │  Pod Network │
│             ├────────►│  (binary)     ├────────►│  Setup       │
│ "Set up     │         │              │         │              │
│  network    │         │  - Flannel   │         │  - veth pair │
│  for this   │         │  - Calico    │         │  - IP addr   │
│  pod"       │         │  - Cilium    │         │  - Routes    │
│             │         │  - Weave     │         │  - iptables  │
└────────────┘         └──────────────┘         └──────────────┘
```

### CNI Plugin Execution Flow

```
kubelet: "New pod scheduled on this node"
     │
     ▼
Step 1: kubelet creates pod sandbox (pause container)
        Creates network namespace
     │
     ▼
Step 2: kubelet calls CNI plugin:
        /opt/cni/bin/calico ADD
        
        Stdin: {
          "cniVersion": "1.0.0",
          "name": "k8s-pod-network",
          "type": "calico",
          "containerID": "abc123",
          "netns": "/var/run/netns/pod-abc",
          "ifName": "eth0"
        }
     │
     ▼
Step 3: CNI plugin does:
        ├── Create veth pair
        ├── Move one end into pod namespace
        ├── Assign IP from IPAM
        ├── Set up routes
        ├── Attach host end to bridge/router
        └── Return result
     │
     ▼
Step 4: CNI returns:
        {
          "cniVersion": "1.0.0",
          "ips": [{"address": "10.244.1.5/24"}],
          "routes": [{"dst": "0.0.0.0/0", "gw": "10.244.1.1"}]
        }
     │
     ▼
Step 5: Pod is networked ✅
```

### CNI Configuration

```bash
# CNI config location
ls /etc/cni/net.d/
# 10-calico.conflist

cat /etc/cni/net.d/10-calico.conflist
```

```json
{
  "name": "k8s-pod-network",
  "cniVersion": "1.0.0",
  "plugins": [
    {
      "type": "calico",
      "ipam": {
        "type": "calico-ipam",
        "assign_ipv4": "true"
      },
      "policy": {
        "type": "k8s"
      }
    },
    {
      "type": "bandwidth",
      "capabilities": {"bandwidth": true}
    },
    {
      "type": "portmap",
      "capabilities": {"portMappings": true}
    }
  ]
}
```

### Popular CNI Plugins

| Plugin | Networking Mode | Key Feature |
|---|---|---|
| **Flannel** | VXLAN overlay | Simple, easy setup |
| **Calico** | BGP / VXLAN / IPIP | Network policies, performance |
| **Cilium** | eBPF (no iptables) | Advanced observability, security |
| **Weave** | Mesh overlay | Encryption built-in |
| **AWS VPC CNI** | Native VPC IPs | Pods get real VPC IPs |
| **Azure CNI** | Native VNET IPs | Pods get real VNET IPs |

### Pod CIDR Allocation

```
Cluster CIDR: 10.244.0.0/16 (65,536 IPs)
     │
     ├── Node 1: 10.244.1.0/24 (256 IPs for pods)
     │    ├── Pod A: 10.244.1.2
     │    ├── Pod B: 10.244.1.3
     │    └── Pod C: 10.244.1.4
     │
     ├── Node 2: 10.244.2.0/24 (256 IPs for pods)
     │    ├── Pod D: 10.244.2.2
     │    └── Pod E: 10.244.2.3
     │
     └── Node 3: 10.244.3.0/24 (256 IPs for pods)
          └── Pod F: 10.244.3.2
```

---

## 11. Pod-to-Service

### The Problem

```
Pod IPs are ephemeral — they change on restart.

Before restart:  nginx-pod → 10.244.1.5
After restart:   nginx-pod → 10.244.2.8  ← DIFFERENT!

How does another pod consistently reach nginx?
```

### The Solution: Kubernetes Service

```yaml
apiVersion: v1
kind: Service
metadata:
  name: nginx-service
spec:
  selector:
    app: nginx
  ports:
  - port: 80
    targetPort: 8080
  type: ClusterIP
```

```
Service: nginx-service
ClusterIP: 10.96.0.50:80       ← Virtual IP (stable, never changes)
         │
         ▼  kube-proxy creates iptables/IPVS rules
         │
    ┌────┴────────┬──────────────┐
    ▼             ▼              ▼
Pod 1          Pod 2          Pod 3
10.244.1.5:8080  10.244.2.3:8080  10.244.3.7:8080
```

### How Service Discovery Works

```
Pod A wants to call nginx-service:

Option 1: DNS (preferred)
───────────────────────
curl http://nginx-service:80
     │
     ▼
CoreDNS resolves:
  nginx-service.default.svc.cluster.local → 10.96.0.50
     │
     ▼
Packet: Src=10.244.1.2, Dst=10.96.0.50:80

Option 2: Environment Variables
───────────────────────────────
NGINX_SERVICE_SERVICE_HOST=10.96.0.50
NGINX_SERVICE_SERVICE_PORT=80
```

### DNS Resolution Flow

```
Pod A                     CoreDNS                    API Server
  │                         │                           │
  │ DNS: nginx-service      │                           │
  ├────────────────────────►│                           │
  │                         │ Watch Endpoints           │
  │                         │◄──────────────────────────│
  │                         │                           │
  │ A: 10.96.0.50           │                           │
  │◄────────────────────────│                           │
  │                         │                           │
  │ Packet to 10.96.0.50   │                           │
  ├──────── iptables/IPVS DNAT ──────────────────►  Pod B
```

---

## 12. Kube-Proxy

kube-proxy runs on **every node** and maintains network rules for Services.

### Three Modes

```
┌────────────────────────────────────────────────────────────┐
│                      kube-proxy modes                       │
│                                                             │
│  ┌──────────────┐  ┌──────────────┐  ┌──────────────┐     │
│  │  iptables    │  │    IPVS      │  │  userspace   │     │
│  │  (default)   │  │  (advanced)  │  │  (legacy)    │     │
│  │              │  │              │  │              │     │
│  │ O(n) rules   │  │ O(1) lookup  │  │ Slow         │     │
│  │ Good for     │  │ Best for     │  │ Don't use    │     │
│  │ <1000 svc    │  │ 1000+ svc    │  │              │     │
│  └──────────────┘  └──────────────┘  └──────────────┘     │
└────────────────────────────────────────────────────────────┘
```

### How kube-proxy Works

```
API Server                          kube-proxy (on each node)
    │                                     │
    │ Watch Services & Endpoints          │
    ├────────────────────────────────────►│
    │                                     │
    │ Service: nginx-svc                  │
    │ ClusterIP: 10.96.0.50              │
    │ Endpoints:                          │
    │   - 10.244.1.5:8080                │
    │   - 10.244.2.3:8080                │
    │   - 10.244.3.7:8080                │
    │                                     │
    │                                     ▼
    │                              Creates iptables rules:
    │                              
    │                              10.96.0.50:80 → DNAT to:
    │                                probability 0.33 → 10.244.1.5:8080
    │                                probability 0.50 → 10.244.2.3:8080
    │                                probability 1.00 → 10.244.3.7:8080
```

### iptables Mode (Default) — Rules Created by kube-proxy

```bash
# View actual iptables rules
iptables -t nat -L KUBE-SERVICES -n

# Chain KUBE-SERVICES
-A KUBE-SERVICES -d 10.96.0.50/32 -p tcp --dport 80 \
   -j KUBE-SVC-XXXXXX

# Chain KUBE-SVC-XXXXXX (load balancing)
-A KUBE-SVC-XXXXXX -m statistic --mode random --probability 0.33333 \
   -j KUBE-SEP-AAAAAA
-A KUBE-SVC-XXXXXX -m statistic --mode random --probability 0.50000 \
   -j KUBE-SEP-BBBBBB
-A KUBE-SVC-XXXXXX \
   -j KUBE-SEP-CCCCCC

# Chain KUBE-SEP-AAAAAA (endpoint 1)
-A KUBE-SEP-AAAAAA -p tcp -j DNAT --to-destination 10.244.1.5:8080

# Chain KUBE-SEP-BBBBBB (endpoint 2)
-A KUBE-SEP-BBBBBB -p tcp -j DNAT --to-destination 10.244.2.3:8080

# Chain KUBE-SEP-CCCCCC (endpoint 3)
-A KUBE-SEP-CCCCCC -p tcp -j DNAT --to-destination 10.244.3.7:8080
```

### IPVS Mode — Virtual Server

```bash
# View IPVS rules
ipvsadm -Ln

# IP Virtual Server
# Prot LocalAddress:Port Scheduler Flags
# TCP  10.96.0.50:80     rr           ← Round Robin
#   -> 10.244.1.5:8080   Masq  1  0  0
#   -> 10.244.2.3:8080   Masq  1  0  0
#   -> 10.244.3.7:8080   Masq  1  0  0
```

### iptables vs IPVS

| Feature | iptables | IPVS |
|---|---|---|
| Lookup | O(n) — sequential rule matching | O(1) — hash table |
| Performance | Degrades with >1000 services | Stable at scale |
| Load balancing | Random probability | Round Robin, Least Conn, etc. |
| Rule updates | Full replace | Incremental |
| Default | ✅ Yes | No (opt-in) |

---
# API Server to Kube-Proxy Communication

## Is It Only for Service Discovery to Fetch Service Details from iptables?

---

## Short Answer

```
NO — it's the OPPOSITE direction.

API Server does NOT fetch from iptables.
Kube-Proxy does NOT fetch from iptables.

The flow is:

API Server ──PUSHES service/endpoint changes──▶ Kube-Proxy
Kube-Proxy ──WRITES iptables rules──▶ iptables (on the node)

Kube-Proxy WATCHES the API Server for changes.
Then Kube-Proxy PROGRAMS iptables on the node.

API Server is the SOURCE OF TRUTH.
iptables is the DESTINATION (output).
```

---

## The Correct Flow

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  1. User creates a Service:                                  │
│     kubectl create service clusterip my-svc --tcp=80:8080    │
│                                                               │
│  2. API Server stores it in etcd:                             │
│     Service: my-svc                                           │
│     ClusterIP: 10.96.0.100                                   │
│     Port: 80 → TargetPort: 8080                              │
│                                                               │
│  3. Endpoint Controller (in controller-manager) watches pods │
│     and creates Endpoints/EndpointSlice:                     │
│     Endpoints for my-svc:                                     │
│     - 10.244.1.2:8080 (Pod A)                                │
│     - 10.244.2.3:8080 (Pod B)                                │
│     - 10.244.3.4:8080 (Pod C)                                │
│                                                               │
│  4. Kube-Proxy on EVERY node is WATCHING the API Server      │
│     for Service and Endpoint changes.                        │
│                                                               │
│  5. Kube-Proxy receives the update and WRITES iptables       │
│     rules on its node.                                       │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## What Kube-Proxy WATCHES from API Server

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  Kube-Proxy watches THREE types of resources:                │
│                                                               │
│                                                               │
│  1. SERVICES                                                  │
│  ════════════                                                │
│  "What services exist? What are their ClusterIPs and ports?" │
│                                                               │
│  Example event from API Server:                               │
│  {                                                            │
│    "type": "ADDED",                                          │
│    "object": {                                               │
│      "kind": "Service",                                      │
│      "name": "my-svc",                                       │
│      "clusterIP": "10.96.0.100",                             │
│      "ports": [{ "port": 80, "targetPort": 8080 }]          │
│    }                                                         │
│  }                                                            │
│                                                               │
│                                                               │
│  2. ENDPOINTS / ENDPOINTSLICES                                │
│  ══════════════════════════════                               │
│  "Which pod IPs are behind each service?"                    │
│                                                               │
│  Example event from API Server:                               │
│  {                                                            │
│    "type": "MODIFIED",                                       │
│    "object": {                                               │
│      "kind": "EndpointSlice",                                │
│      "service": "my-svc",                                    │
│      "endpoints": [                                          │
│        { "ip": "10.244.1.2", "port": 8080 },                │
│        { "ip": "10.244.2.3", "port": 8080 },                │
│        { "ip": "10.244.3.4", "port": 8080 }                 │
│      ]                                                       │
│    }                                                         │
│  }                                                            │
│                                                               │
│                                                               │
│  3. NODES                                                     │
│  ══════════                                                  │
│  "Which nodes exist? (for NodePort and topology routing)"    │
│                                                               │
│                                                               │
│  Kube-Proxy uses the Kubernetes WATCH mechanism:             │
│                                                               │
│  GET /api/v1/services?watch=true                              │
│  GET /api/v1/endpointslices?watch=true                       │
│                                                               │
│  This is a LONG-LIVED connection.                            │
│  API Server PUSHES changes as they happen.                   │
│  Kube-Proxy does NOT poll repeatedly.                        │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## What Kube-Proxy DOES with That Information

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  After receiving Service + Endpoint info from API Server,    │
│  Kube-Proxy PROGRAMS the node's networking rules.            │
│                                                               │
│  It does NOT just "discover" services.                       │
│  It IMPLEMENTS the service networking on each node.          │
│                                                               │
│                                                               │
│  Kube-Proxy can operate in 3 modes:                          │
│                                                               │
│  ┌────────────────────────────────────────────────────┐      │
│  │  Mode          │  What It Programs  │  Performance │      │
│  ├────────────────┼────────────────────┼──────────────│      │
│  │  iptables      │  iptables rules    │  Good        │      │
│  │  (default)     │                    │              │      │
│  ├────────────────┼────────────────────┼──────────────│      │
│  │  IPVS          │  IPVS rules        │  Better ⭐   │      │
│  │                │  (IP Virtual       │  (for large  │      │
│  │                │   Server)          │   clusters)  │      │
│  ├────────────────┼────────────────────┼──────────────│      │
│  │  nftables      │  nftables rules    │  Newest      │      │
│  │  (k8s 1.29+)  │                    │              │      │
│  └────────────────────────────────────────────────────┘      │
│                                                               │
│                                                               │
│  In iptables mode, Kube-Proxy creates rules like:            │
│                                                               │
│  "If packet destination is 10.96.0.100:80 (ClusterIP),      │
│   randomly DNAT to one of:                                   │
│   - 10.244.1.2:8080 (Pod A) — 33% chance                    │
│   - 10.244.2.3:8080 (Pod B) — 33% chance                    │
│   - 10.244.3.4:8080 (Pod C) — 33% chance"                   │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## The iptables Rules Kube-Proxy Creates

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  For Service: my-svc (ClusterIP: 10.96.0.100, Port: 80)     │
│  With 3 endpoints (pods)                                     │
│                                                               │
│  Kube-Proxy creates these iptables rules on EVERY node:     │
│                                                               │
│                                                               │
│  CHAIN: KUBE-SERVICES                                         │
│  ─────────────────────                                       │
│  -A KUBE-SERVICES                                             │
│     -d 10.96.0.100/32                                        │
│     -p tcp --dport 80                                        │
│     -j KUBE-SVC-XXXXX                                        │
│                                                               │
│  "If destination is 10.96.0.100:80,                          │
│   jump to chain KUBE-SVC-XXXXX"                              │
│                                                               │
│                                                               │
│  CHAIN: KUBE-SVC-XXXXX (load balancing)                      │
│  ──────────────────────────────────────                      │
│  -A KUBE-SVC-XXXXX                                            │
│     -m statistic --mode random --probability 0.333           │
│     -j KUBE-SEP-AAAA                                         │
│                                                               │
│  -A KUBE-SVC-XXXXX                                            │
│     -m statistic --mode random --probability 0.500           │
│     -j KUBE-SEP-BBBB                                         │
│                                                               │
│  -A KUBE-SVC-XXXXX                                            │
│     -j KUBE-SEP-CCCC                                         │
│                                                               │
│  "Randomly pick one of the 3 endpoints"                      │
│  (33% → Pod A, 33% → Pod B, 33% → Pod C)                    │
│                                                               │
│                                                               │
│  CHAIN: KUBE-SEP-AAAA (endpoint — Pod A)                     │
│  ───────────────────────────────────────                     │
│  -A KUBE-SEP-AAAA                                             │
│     -p tcp                                                    │
│     -j DNAT --to-destination 10.244.1.2:8080                 │
│                                                               │
│  "Change the destination IP from 10.96.0.100:80              │
│   to 10.244.1.2:8080 (Pod A's actual IP)"                    │
│                                                               │
│                                                               │
│  CHAIN: KUBE-SEP-BBBB (endpoint — Pod B)                     │
│  ───────────────────────────────────────                     │
│  -A KUBE-SEP-BBBB                                             │
│     -p tcp                                                    │
│     -j DNAT --to-destination 10.244.2.3:8080                 │
│                                                               │
│                                                               │
│  CHAIN: KUBE-SEP-CCCC (endpoint — Pod C)                     │
│  ───────────────────────────────────────                     │
│  -A KUBE-SEP-CCCC                                             │
│     -p tcp                                                    │
│     -j DNAT --to-destination 10.244.3.4:8080                 │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## The Complete Picture: Who Does What

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  COMPONENT           │  ROLE                                 │
│  ════════════════════│════════════════════════════════════════│
│                      │                                       │
│  API Server          │  Stores Services + Endpoints in etcd  │
│                      │  Pushes changes to watchers            │
│                      │  Does NOT touch iptables              │
│                      │  Does NOT do networking                │
│                      │                                       │
│  ────────────────────│───────────────────────────────────────│
│                      │                                       │
│  Endpoint Controller │  Watches pods with matching labels    │
│  (controller-manager)│  Creates/updates EndpointSlices       │
│                      │  "These pods are behind this service" │
│                      │                                       │
│  ────────────────────│───────────────────────────────────────│
│                      │                                       │
│  Kube-Proxy          │  Watches API Server for Service +     │
│  (on every node)     │  Endpoint changes                     │
│                      │  WRITES iptables/IPVS rules           │
│                      │  Implements load balancing             │
│                      │  Implements ClusterIP, NodePort,      │
│                      │  LoadBalancer, ExternalIP              │
│                      │                                       │
│  ────────────────────│───────────────────────────────────────│
│                      │                                       │
│  iptables            │  The Linux kernel firewall/NAT engine │
│  (on every node)     │  Executes the rules kube-proxy wrote  │
│                      │  Does DNAT (destination NAT)          │
│                      │  Does the actual packet rewriting     │
│                      │  Runs in KERNEL SPACE (very fast)     │
│                      │                                       │
│  ────────────────────│───────────────────────────────────────│
│                      │                                       │
│  CoreDNS             │  Resolves service NAME to ClusterIP   │
│                      │  "my-svc" → 10.96.0.100              │
│                      │  This is the actual "service discovery"│
│                      │                                       │
└──────────────────────────────────────────────────────────────┘
```

---

## The Full Flow: Pod X Calls Service "my-svc"

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  SETUP (happens BEFORE any traffic):                          │
│  ═══════════════════════════════════                         │
│                                                               │
│  ① User creates Service + Deployment                         │
│     kubectl apply -f my-app.yaml                              │
│                                                               │
│  ② API Server stores Service (ClusterIP: 10.96.0.100)       │
│     and Pods in etcd                                          │
│                                                               │
│  ③ Endpoint Controller creates EndpointSlice:                │
│     my-svc → [10.244.1.2, 10.244.2.3, 10.244.3.4]          │
│                                                               │
│  ④ Kube-Proxy (on every node) WATCHES and receives:         │
│     "Service my-svc: 10.96.0.100:80"                        │
│     "Endpoints: [10.244.1.2:8080, 10.244.2.3:8080, ...]"   │
│                                                               │
│  ⑤ Kube-Proxy WRITES iptables rules on each node:           │
│     "10.96.0.100:80 → DNAT to one of the 3 pod IPs"        │
│                                                               │
│  SETUP IS DONE. Rules are in place.                          │
│  Kube-Proxy's job is FINISHED (until next change).           │
│  Now iptables handles all traffic in kernel space.           │
│                                                               │
│                                                               │
│  TRAFFIC (happens when a pod calls the service):              │
│  ═══════════════════════════════════════════════              │
│                                                               │
│  ⑥ Pod X's app: curl http://my-svc:80                        │
│                                                               │
│  ⑦ DNS resolution (CoreDNS):                                 │
│     "my-svc" → 10.96.0.100                                  │
│                                                               │
│  ⑧ Pod X sends packet:                                       │
│     Src: 10.244.1.5 (Pod X)                                 │
│     Dst: 10.96.0.100:80 (ClusterIP)                         │
│                                                               │
│  ⑨ Packet hits iptables on the node (kernel space):          │
│     KUBE-SERVICES chain matches 10.96.0.100:80              │
│     → jumps to KUBE-SVC-XXXXX                                │
│     → random selection: picks Pod B (33% chance)             │
│     → jumps to KUBE-SEP-BBBB                                │
│     → DNAT: changes destination to 10.244.2.3:8080          │
│                                                               │
│  ⑩ Packet is now:                                             │
│     Src: 10.244.1.5 (Pod X)                                 │
│     Dst: 10.244.2.3:8080 (Pod B)  ← rewritten by iptables  │
│                                                               │
│  ⑪ Normal pod-to-pod routing delivers packet to Pod B       │
│     (via bridge or BGP, depending on CNI)                    │
│                                                               │
│  ⑫ Pod B responds to Pod X                                   │
│     (conntrack remembers the NAT and reverses it)            │
│                                                               │
│                                                               │
│  NOTICE:                                                      │
│  - API Server is NOT involved in actual traffic! ⭐           │
│  - Kube-Proxy is NOT involved in actual traffic! ⭐           │
│  - Only iptables (kernel) handles the packets                │
│  - API Server + Kube-Proxy only do SETUP                     │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## Visual: The Communication Patterns

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  CONTROL PLANE COMMUNICATION (setup/config):                  │
│  ═══════════════════════════════════════════                  │
│                                                               │
│  ┌───────────┐    watch     ┌─────────────┐                  │
│  │           │◄─────────────│             │                  │
│  │   API     │  Service +   │  Kube-Proxy │                  │
│  │  Server   │  Endpoint    │  (per node) │                  │
│  │           │  changes     │             │                  │
│  └─────┬─────┘              └──────┬──────┘                  │
│        │                           │                          │
│        │ stores                    │ writes                   │
│        ▼                           ▼                          │
│  ┌───────────┐              ┌─────────────┐                  │
│  │   etcd    │              │  iptables   │                  │
│  │  (source  │              │  (on node)  │                  │
│  │  of truth)│              │             │                  │
│  └───────────┘              └─────────────┘                  │
│                                                               │
│                                                               │
│  DATA PLANE COMMUNICATION (actual traffic):                   │
│  ═════════════════════════════════════════                    │
│                                                               │
│  ┌─────────┐  packet   ┌─────────────┐  packet  ┌─────────┐│
│  │         │──────────▶│             │─────────▶│         ││
│  │  Pod X  │           │  iptables   │          │  Pod B  ││
│  │         │◀──────────│  (DNAT)     │◀─────────│         ││
│  └─────────┘  response │             │ response └─────────┘│
│                        └─────────────┘                      │
│                                                               │
│  NO API Server involved! ⭐                                   │
│  NO Kube-Proxy involved! ⭐                                   │
│  Pure kernel-level packet processing.                        │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## What If API Server Goes Down?

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  Q: If API Server crashes, does service traffic stop?        │
│                                                               │
│  A: NO! Existing traffic continues to work! ✅                │
│                                                               │
│  WHY:                                                         │
│  - iptables rules are ALREADY written on each node           │
│  - They live in the Linux kernel                             │
│  - They don't need API Server to function                    │
│  - Packets continue to be DNAT'd correctly                   │
│                                                               │
│  WHAT BREAKS:                                                 │
│  - NEW services cannot be created                            │
│  - Existing services cannot be UPDATED                       │
│  - Pod changes are NOT reflected                             │
│    (if Pod B dies, iptables still sends traffic to it)       │
│  - Kube-Proxy can't get updates (watch connection broken)    │
│                                                               │
│                                                               │
│  TIMELINE:                                                     │
│                                                               │
│  API Server UP:                                               │
│  ──────────────                                              │
│  Pod created → Endpoint updated → Kube-Proxy notified →     │
│  iptables updated → traffic flows ✅                          │
│                                                               │
│  API Server DOWN:                                             │
│  ────────────────                                            │
│  Existing iptables rules continue working ✅                  │
│  But stale rules remain (dead pods still in rules) ⚠️        │
│  No new services can be configured ❌                         │
│                                                               │
│  API Server RECOVERED:                                        │
│  ─────────────────────                                       │
│  Kube-Proxy reconnects → gets latest state →                 │
│  iptables refreshed → everything back to normal ✅            │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## What If Kube-Proxy Goes Down?

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  Q: If Kube-Proxy crashes on a node, does traffic stop?      │
│                                                               │
│  A: NO! Existing traffic on THAT node continues! ✅           │
│                                                               │
│  WHY:                                                         │
│  - iptables rules are in the KERNEL                          │
│  - Kube-Proxy is a USER-SPACE process                        │
│  - Kernel doesn't need Kube-Proxy to execute rules           │
│  - Rules persist even after Kube-Proxy dies                  │
│                                                               │
│  WHAT BREAKS:                                                 │
│  - iptables rules on THAT node become stale                  │
│  - New service changes are NOT reflected on that node        │
│  - Other nodes are NOT affected (their kube-proxy is fine)   │
│                                                               │
│                                                               │
│  Think of it like:                                            │
│  ─────────────────                                           │
│  Kube-Proxy = the PERSON who writes rules on a whiteboard   │
│  iptables   = the WHITEBOARD with rules                      │
│  Kernel     = the EMPLOYEE who follows the whiteboard        │
│                                                               │
│  If the person leaves (kube-proxy dies):                     │
│  - The whiteboard still has rules ✅                          │
│  - The employee still follows them ✅                         │
│  - But nobody updates the whiteboard ⚠️                      │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## Correcting the Original Question

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  ORIGINAL UNDERSTANDING:                                      │
│  "API Server to Kube-Proxy communication is for only         │
│   service discovery to fetch service details from iptables"  │
│                                                               │
│                                                               │
│  CORRECTIONS:                                                 │
│                                                               │
│  ❌ "fetch service details FROM iptables"                     │
│  ✅ Kube-Proxy writes TO iptables, not reads from it         │
│                                                               │
│  ❌ "only service discovery"                                  │
│  ✅ It's more than discovery — it's service IMPLEMENTATION   │
│     Kube-Proxy programs the actual networking rules          │
│     that make services work                                   │
│                                                               │
│  ❌ "API Server to Kube-Proxy" (implies API Server initiates)│
│  ✅ Kube-Proxy WATCHES API Server (Kube-Proxy initiates      │
│     the connection, API Server pushes events)                │
│                                                               │
│  ❌ Service discovery is done by Kube-Proxy                   │
│  ✅ Service DISCOVERY is done by CoreDNS                      │
│     (resolving service name → ClusterIP)                     │
│     Kube-Proxy does service IMPLEMENTATION                   │
│     (programming iptables to make ClusterIP work)            │
│                                                               │
│                                                               │
│  CORRECT STATEMENT:                                           │
│  ─────────────────                                           │
│  "Kube-Proxy watches the API Server for Service and          │
│   Endpoint changes, then programs iptables/IPVS rules        │
│   on each node to implement load balancing and NAT           │
│   for Kubernetes Services."                                  │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## Summary

| Misconception | Reality |
|---|---|
| API Server fetches from iptables | **No** — API Server never touches iptables |
| Kube-Proxy reads from iptables | **No** — Kube-Proxy WRITES to iptables |
| It's only for service discovery | **No** — Service discovery is done by CoreDNS. Kube-Proxy does service **implementation** (NAT rules) |
| API Server initiates communication | **No** — Kube-Proxy initiates a WATCH connection to API Server |
| Kube-Proxy handles traffic | **No** — Kube-Proxy only sets up rules. iptables (kernel) handles actual traffic |
| Traffic needs API Server | **No** — Once iptables rules are written, traffic works without API Server |
| Traffic needs Kube-Proxy | **No** — Once rules are in kernel, Kube-Proxy can crash and traffic still works |
| Kube-Proxy is a proxy | **Misleading name** — In iptables/IPVS mode, it's a rule programmer, not an actual proxy |

---

## 13. iptables Rules Processing Flow

### iptables Tables and Chains

```
Packet arrives
     │
     ▼
┌─────────────────────────────────────────────────────────────┐
│                     PREROUTING                               │
│  ┌──────────┐  ┌──────────┐                                 │
│  │ raw table │→│ nat table │  (DNAT happens here)           │
│  └──────────┘  └──────────┘                                 │
│  conntrack      Service ClusterIP → Pod IP                   │
└────────────────────────┬────────────────────────────────────┘
                         │
                  Routing Decision
                  ┌──────┴──────┐
                  │             │
            For this node?   Forward to another?
                  │             │
                  ▼             ▼
            ┌──────────┐  ┌──────────┐
            │  INPUT    │  │ FORWARD  │
            │  chain    │  │ chain    │
            └────┬─────┘  └────┬─────┘
                 │              │
                 ▼              ▼
            Local process   ┌──────────────┐
            (kube-proxy,    │ POSTROUTING  │
             kubelet)       │ nat table    │
                            │ (SNAT/MASQ)  │
                            └──────┬───────┘
                                   │
                                   ▼
                              Out to network
```

### Complete Packet Flow: Pod → Service → Pod

```
Pod A (10.244.1.2) → curl nginx-service (10.96.0.50:80)

Step 1: PREROUTING chain (nat table)
─────────────────────────────────────
Packet: Src=10.244.1.2, Dst=10.96.0.50:80
     │
     ▼
KUBE-SERVICES chain:
  Match: dst=10.96.0.50, port=80
  Jump to: KUBE-SVC-NGINX
     │
     ▼
KUBE-SVC-NGINX chain (load balancing):
  33% → KUBE-SEP-A (Pod 1)
  50% → KUBE-SEP-B (Pod 2)  ← selected
  100% → KUBE-SEP-C (Pod 3)
     │
     ▼
KUBE-SEP-B chain:
  DNAT: change Dst from 10.96.0.50:80 → 10.244.2.3:8080
     │
     ▼
Packet now: Src=10.244.1.2, Dst=10.244.2.3:8080

Step 2: Routing Decision
────────────────────────
Is 10.244.2.3 local? 
  If same node → FORWARD to bridge → Pod
  If different node → FORWARD to eth0 → other node

Step 3: FORWARD chain (filter table)
─────────────────────────────────────
Network policies evaluated here
ALLOW/DENY decision

Step 4: POSTROUTING chain (nat table)
──────────────────────────────────────
KUBE-POSTROUTING:
  If needed, SNAT/MASQUERADE
  (replace source IP for external traffic)

Step 5: Packet reaches Pod B (10.244.2.3:8080) ✅

Step 6: Response packet
───────────────────────
Pod B replies: Src=10.244.2.3:8080, Dst=10.244.1.2
conntrack remembers: reverse the DNAT
Response arrives at Pod A as: Src=10.96.0.50:80, Dst=10.244.1.2
Pod A thinks it talked to 10.96.0.50 the whole time ✅
```

### Full iptables Chain Walkthrough

```bash
# 1. Packet enters PREROUTING
iptables -t nat -L PREROUTING
  -A PREROUTING -j KUBE-SERVICES      ← jump to K8s rules

# 2. KUBE-SERVICES matches Service ClusterIP
iptables -t nat -L KUBE-SERVICES
  -A KUBE-SERVICES -d 10.96.0.50 -p tcp --dport 80 \
     -j KUBE-SVC-XXXX                 ← jump to service chain

# 3. KUBE-SVC selects endpoint (load balance)
iptables -t nat -L KUBE-SVC-XXXX
  -A KUBE-SVC-XXXX -m statistic --probability 0.333 -j KUBE-SEP-AAAA
  -A KUBE-SVC-XXXX -m statistic --probability 0.500 -j KUBE-SEP-BBBB
  -A KUBE-SVC-XXXX -j KUBE-SEP-CCCC

# 4. KUBE-SEP does DNAT
iptables -t nat -L KUBE-SEP-BBBB
  -A KUBE-SEP-BBBB -p tcp -j DNAT --to-destination 10.244.2.3:8080

# 5. POSTROUTING handles SNAT if needed
iptables -t nat -L KUBE-POSTROUTING
  -A KUBE-POSTROUTING -j MASQUERADE    ← for external traffic
```

---

## 14. Pod-to-External

When a pod calls an external service (e.g., `api.github.com`).

```
Pod A (10.244.1.2) → curl https://api.github.com

Step 1: Pod sends packet
        Src: 10.244.1.2, Dst: 140.82.121.6 (github)
     │
     ▼
Step 2: Routing — not a pod IP, not a service IP
        Forward to node's default gateway
     │
     ▼
Step 3: POSTROUTING — SNAT/MASQUERADE
        Src: 10.244.1.2 → 192.168.1.10 (Node IP)
        (Pod IP is private, not routable on internet)
     │
     ▼
Step 4: Packet leaves node
        Src: 192.168.1.10, Dst: 140.82.121.6
     │
     ▼
Step 5: GitHub responds
        Src: 140.82.121.6, Dst: 192.168.1.10
     │
     ▼
Step 6: Node receives, conntrack reverses SNAT
        Dst: 192.168.1.10 → 10.244.1.2
     │
     ▼
Step 7: Pod receives response ✅
```

### iptables Rule for SNAT

```bash
# POSTROUTING chain
iptables -t nat -L POSTROUTING
  -A POSTROUTING -s 10.244.0.0/16 ! -d 10.244.0.0/16 \
     -j MASQUERADE
  # Translation: 
  # If source is a pod (10.244.x.x)
  # AND destination is NOT a pod
  # → Replace source IP with node IP
```

### Visual

```
┌─── Pod ────┐     ┌──── Node ─────┐     ┌─── Internet ───┐
│ 10.244.1.2 │     │ 192.168.1.10  │     │                 │
│            │     │               │     │                 │
│ Src:pod IP ├────►│ SNAT→node IP  ├────►│  api.github.com │
│            │     │               │     │                 │
│ Dst:pod IP │◄────┤ reverse SNAT  │◄────┤  Response       │
│  (conntrack)│    │ (conntrack)    │     │                 │
└────────────┘     └───────────────┘     └─────────────────┘
```

---

## 15. External-to-Pod

How external traffic reaches pods inside the cluster.

### Method 1: NodePort

```yaml
apiVersion: v1
kind: Service
metadata:
  name: nginx-service
spec:
  type: NodePort
  selector:
    app: nginx
  ports:
  - port: 80
    targetPort: 8080
    nodePort: 30080      # exposed on every node
```

```
External Client (Browser)
     │
     │ http://192.168.1.10:30080
     │ (any node IP + NodePort)
     ▼
┌─── Node 1 (192.168.1.10) ──────────────────────────┐
│                                                      │
│  iptables PREROUTING:                                │
│    dst-port=30080 → KUBE-SVC-NGINX                  │
│                                                      │
│  KUBE-SVC-NGINX:                                     │
│    33% → DNAT to 10.244.1.5:8080 (Pod on Node 1)   │
│    33% → DNAT to 10.244.2.3:8080 (Pod on Node 2) ──┼──► hop to Node 2
│    33% → DNAT to 10.244.3.7:8080 (Pod on Node 3) ──┼──► hop to Node 3
│                                                      │
└──────────────────────────────────────────────────────┘
```

### Method 2: LoadBalancer

```
                   ┌──────────────┐
                   │  Cloud Load  │
 Client ──────────►│  Balancer    │
                   │  (AWS ELB)   │
                   │  203.0.113.5 │
                   └──────┬───────┘
                          │
              ┌───────────┼───────────┐
              ▼           ▼           ▼
         Node 1:30080  Node 2:30080  Node 3:30080
              │           │           │
              ▼           ▼           ▼
           Pod A        Pod B       Pod C
```

### Method 3: Ingress

```
                    ┌─────────────────────────┐
Client ────────────►│    Ingress Controller    │
                    │    (nginx / traefik)     │
                    │                          │
                    │  Rules:                  │
                    │  api.example.com/v1 ──►Service A
                    │  api.example.com/v2 ──►Service B
                    │  web.example.com    ──►Service C
                    └─────────────────────────┘
```

```yaml
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: my-ingress
spec:
  rules:
  - host: api.example.com
    http:
      paths:
      - path: /v1
        pathType: Prefix
        backend:
          service:
            name: service-a
            port:
              number: 80
      - path: /v2
        pathType: Prefix
        backend:
          service:
            name: service-b
            port:
              number: 80
```

---

## 16. External Traffic Policy

Controls whether traffic is routed to pods on **any node** or **only the local node**.

### `externalTrafficPolicy: Cluster` (Default)

```yaml
spec:
  type: NodePort
  externalTrafficPolicy: Cluster    # default
```

```
Client: 203.0.113.50 → Node 1:30080
     │
     ▼
Node 1 (no local pod):
  DNAT to Pod on Node 2 (10.244.2.3:8080)
  SNAT: change Src from 203.0.113.50 → 192.168.1.10 (Node 1 IP)
     │                                    ▲
     │                                    │ Source IP is LOST!
     │                                    │ Pod sees request from Node 1
     │                                    │ not from original client
     ▼
Node 2:
  Pod receives: Src=192.168.1.10, Dst=10.244.2.3:8080
  Pod cannot see real client IP ❌
```

```
Pros: ✅ Even load distribution across all pods
Cons: ❌ Extra network hop (Node 1 → Node 2)
      ❌ Client source IP is lost (SNAT)
```

### `externalTrafficPolicy: Local`

```yaml
spec:
  type: NodePort
  externalTrafficPolicy: Local
```

```
Client: 203.0.113.50 → Node 1:30080
     │
     ▼
Node 1 (has local pod):
  DNAT to local Pod only (10.244.1.5:8080)
  NO SNAT needed (stays on same node)
     │
     ▼
Pod receives: Src=203.0.113.50 (real client IP ✅)

─────────────────────────────

Client: 203.0.113.50 → Node 3:30080
     │
     ▼
Node 3 (NO local pod):
  ❌ DROPS the packet! (no local endpoint)
  Load balancer health check fails
  LB stops sending to Node 3
```

```
Pros: ✅ Preserves client source IP
      ✅ No extra network hop
Cons: ❌ Uneven load distribution
      ❌ Nodes without pods reject traffic
```

### Comparison

```
externalTrafficPolicy: Cluster          externalTrafficPolicy: Local
──────────────────────────────          ─────────────────────────────
                                        
Client → Node 1 ─── hop ──► Node 2     Client → Node 1 → Local Pod only
         (SNAT: lose client IP)                  (No SNAT: keep client IP)
                                        
Client → Node 2 → Local Pod            Client → Node 2 → Local Pod
         (SNAT: lose client IP)                  (No SNAT: keep client IP)
                                        
Client → Node 3 ─── hop ──► Node 1     Client → Node 3 → ❌ DROPPED
         (SNAT: lose client IP)                  (no local pod)
                                        
Load: Even across all pods              Load: Uneven (depends on pod placement)
Hops: Extra hops possible               Hops: Zero extra hops
Source IP: Lost                         Source IP: Preserved
```

---

## 17. Network Policies

Network Policies are **firewall rules for pods** — they control which pods can talk to which pods.

### Default Behavior (No Network Policy)

```
┌─── Namespace: default ────────────────────────┐
│                                                │
│  Pod A ◄──────► Pod B ◄──────► Pod C          │
│    ▲               ▲               ▲           │
│    │               │               │           │
│    ▼               ▼               ▼           │
│  ALL traffic ALLOWED by default               │
│  (every pod can talk to every pod)            │
│                                                │
└────────────────────────────────────────────────┘
```

### How Network Policies Work

```
┌──────────────────────────────────────────────┐
│  NetworkPolicy                                │
│                                               │
│  podSelector:    WHO does this apply to?      │
│  policyTypes:    Ingress? Egress? Both?       │
│  ingress:        WHO can send TO these pods?  │
│  egress:         WHERE can these pods send?   │
└──────────────────────────────────────────────┘
```

### Example 1: Deny All Ingress to a Pod

```yaml
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: deny-all-ingress
  namespace: production
spec:
  podSelector:
    matchLabels:
      app: database           # applies to pods with label app=database
  policyTypes:
  - Ingress                   # controls incoming traffic
  # no ingress rules = deny ALL incoming
```

```
Before Policy:
  Pod A ────► database ✅
  Pod B ────► database ✅
  Pod C ────► database ✅

After Policy:
  Pod A ────► database ❌ DENIED
  Pod B ────► database ❌ DENIED
  Pod C ────► database ❌ DENIED
```

### Example 2: Allow Only Backend to Access Database

```yaml
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: allow-backend-to-db
  namespace: production
spec:
  podSelector:
    matchLabels:
      app: database            # applies to database pods
  policyTypes:
  - Ingress
  ingress:
  - from:
    - podSelector:
        matchLabels:
          app: backend         # only backend pods can connect
    ports:
    - protocol: TCP
      port: 5432               # only on PostgreSQL port
```

```
After Policy:
  backend  ──TCP:5432──► database ✅ ALLOWED
  backend  ──TCP:8080──► database ❌ DENIED (wrong port)
  frontend ──TCP:5432──► database ❌ DENIED (wrong pod)
  other    ──TCP:5432──► database ❌ DENIED (wrong pod)
```

### Example 3: Namespace Isolation

```yaml
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: allow-same-namespace
  namespace: production
spec:
  podSelector: {}              # applies to ALL pods in production
  policyTypes:
  - Ingress
  ingress:
  - from:
    - namespaceSelector:
        matchLabels:
          name: production     # only from production namespace
```

```
production/pod-a ────► production/pod-b  ✅ ALLOWED (same NS)
staging/pod-x    ────► production/pod-b  ❌ DENIED (different NS)
default/pod-y    ────► production/pod-b  ❌ DENIED (different NS)
```

### Example 4: Egress — Restrict Outbound Traffic

```yaml
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: restrict-egress
  namespace: production
spec:
  podSelector:
    matchLabels:
      app: backend
  policyTypes:
  - Egress
  egress:
  - to:
    - podSelector:
        matchLabels:
          app: database
    ports:
    - protocol: TCP
      port: 5432
  - to:                        # allow DNS
    - namespaceSelector: {}
    ports:
    - protocol: UDP
      port: 53
```

```
backend ──TCP:5432──► database    ✅ ALLOWED
backend ──UDP:53────► CoreDNS     ✅ ALLOWED (DNS)
backend ──TCP:443───► api.github  ❌ DENIED (external)
backend ──TCP:80────► frontend    ❌ DENIED (wrong pod)
```

### Example 5: Complex Policy — Full Application

```yaml
# Frontend: allow from internet, only to backend
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: frontend-policy
  namespace: production
spec:
  podSelector:
    matchLabels:
      tier: frontend
  policyTypes:
  - Ingress
  - Egress
  ingress:
  - from: []                   # allow from anywhere (internet)
    ports:
    - port: 443
  egress:
  - to:
    - podSelector:
        matchLabels:
          tier: backend
    ports:
    - port: 8080
  - to:                        # DNS
    - namespaceSelector: {}
    ports:
    - port: 53
      protocol: UDP

---
# Backend: only from frontend, only to database
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: backend-policy
  namespace: production
spec:
  podSelector:
    matchLabels:
      tier: backend
  policyTypes:
  - Ingress
  - Egress
  ingress:
  - from:
    - podSelector:
        matchLabels:
          tier: frontend
    ports:
    - port: 8080
  egress:
  - to:
    - podSelector:
        matchLabels:
          tier: database
    ports:
    - port: 5432
  - to:                        # DNS
    - namespaceSelector: {}
    ports:
    - port: 53
      protocol: UDP

---
# Database: only from backend
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: database-policy
  namespace: production
spec:
  podSelector:
    matchLabels:
      tier: database
  policyTypes:
  - Ingress
  ingress:
  - from:
    - podSelector:
        matchLabels:
          tier: backend
    ports:
    - port: 5432
```

### Result: Three-Tier Application Isolation

```
Internet ──443──► Frontend ──8080──► Backend ──5432──► Database
   ✅                ✅                 ✅                ✅

Internet ──443──► Backend    ❌ DENIED
Internet ──443──► Database   ❌ DENIED
Frontend ──5432─► Database   ❌ DENIED (must go through backend)
Database ──ANY──► Internet   ❌ DENIED (no egress)
```

### How Network Policies Are Enforced

```
NetworkPolicy (YAML)
     │
     ▼
API Server → stores in etcd
     │
     ▼
CNI Plugin watches NetworkPolicy objects
     │
     ├── Calico:  programs iptables rules on each node
     ├── Cilium:  programs eBPF rules (faster, no iptables)
     ├── Weave:   programs iptables rules
     └── Flannel: ❌ DOES NOT support NetworkPolicy!
     
Note: kube-proxy does NOT enforce NetworkPolicy
      It's the CNI plugin's responsibility
```

### Network Policy Key Rules

| Rule | Behavior |
|---|---|
| No NetworkPolicy exists | All traffic allowed (default open) |
| NetworkPolicy with `podSelector` | Only affects matched pods |
| PolicyType `Ingress` with no rules | Deny ALL incoming |
| PolicyType `Egress` with no rules | Deny ALL outgoing |
| Multiple policies on same pod | **Union** (OR) — if ANY policy allows, traffic flows |
| `podSelector: {}` | Matches ALL pods in namespace |
| `namespaceSelector: {}` | Matches ALL namespaces |
| `from: []` or `to: []` | Allow from/to anywhere |

---

## Complete Networking Flow Summary

```
┌─────────────────────────────────────────────────────────────────┐
│                    Kubernetes Networking Stack                    │
│                                                                  │
│  Layer 1: Linux Primitives                                       │
│  ├── Network Namespaces (isolation)                              │
│  ├── veth pairs (virtual cables)                                 │
│  ├── Bridge (virtual switch)                                     │
│  ├── iptables (packet filtering & NAT)                           │
│  └── Cgroups (resource limits)                                   │
│                                                                  │
│  Layer 2: Container Runtime                                      │
│  ├── Creates network namespace per pod (via pause container)     │
│  ├── Calls CNI plugin to set up networking                       │
│  └── Container-to-container via localhost                        │
│                                                                  │
│  Layer 3: CNI Plugin                                             │
│  ├── Creates veth pairs                                          │
│  ├── Assigns IP addresses (IPAM)                                 │
│  ├── Sets up routes                                              │
│  ├── Cross-node: Overlay (VXLAN) or BGP routing                 │
│  └── Enforces Network Policies                                   │
│                                                                  │
│  Layer 4: kube-proxy                                             │
│  ├── Service → Pod mapping                                       │
│  ├── iptables or IPVS rules                                      │
│  ├── ClusterIP, NodePort, LoadBalancer                           │
│  └── Load balancing                                              │
│                                                                  │
│  Layer 5: DNS (CoreDNS)                                          │
│  ├── Service discovery                                           │
│  ├── service.namespace.svc.cluster.local                         │
│  └── Pod DNS: pod-ip.namespace.pod.cluster.local                 │
│                                                                  │
│  Layer 6: Ingress Controller                                     │
│  ├── L7 routing (HTTP/HTTPS)                                     │
│  ├── TLS termination                                             │
│  ├── Path-based and host-based routing                           │
│  └── nginx / traefik / istio gateway                             │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

### Quick Reference: Traffic Types

| Traffic Type | Path | Key Component |
|---|---|---|
| Container ↔ Container (same pod) | localhost | Shared network namespace |
| Pod ↔ Pod (same node) | veth → bridge → veth | CNI, bridge |
| Pod ↔ Pod (cross node) | veth → bridge → overlay/BGP → bridge → veth | CNI (Calico/Flannel) |
| Pod → Service | iptables DNAT (ClusterIP → Pod IP) | kube-proxy |
| Pod → External | SNAT (Pod IP → Node IP) | iptables MASQUERADE |
| External → Pod (NodePort) | Node:30080 → iptables DNAT → Pod | kube-proxy |
| External → Pod (LoadBalancer) | Cloud LB → NodePort → Pod | Cloud provider + kube-proxy |
| External → Pod (Ingress) | Ingress Controller → Service → Pod | Ingress controller |

---
# NAT and DNAT — How It Works

---

## What Is NAT?

```
NAT = Network Address Translation

It CHANGES the IP address (and sometimes port) of a packet
as it passes through a device (router, firewall, Linux kernel).

WHY?
- To allow private IPs to access the internet
- To redirect traffic to different destinations
- To hide internal network structure
- To share one public IP among many devices

ANALOGY:
────────
NAT is like a RECEPTIONIST at an office:

- Outside world calls the OFFICE NUMBER (public IP)
- Receptionist REDIRECTS the call to the RIGHT PERSON (private IP)
- The caller never knows the person's direct number
- The person never knows the caller dialed the office number
```

---

## Types of NAT

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  NAT has TWO main types:                                     │
│                                                               │
│  1. SNAT (Source NAT)                                         │
│     Changes the SOURCE IP of the packet                      │
│     "Change WHERE the packet is coming FROM"                 │
│                                                               │
│  2. DNAT (Destination NAT)                                    │
│     Changes the DESTINATION IP of the packet                 │
│     "Change WHERE the packet is going TO"                    │
│                                                               │
│                                                               │
│  ┌───────────────────────────────────────────────────┐       │
│  │                                                     │       │
│  │  Original Packet:                                   │       │
│  │  ┌─────────────────────────────────────────┐       │       │
│  │  │  Src IP: 10.0.0.5    Dst IP: 8.8.8.8   │       │       │
│  │  └─────────────────────────────────────────┘       │       │
│  │       ▲                          ▲                  │       │
│  │       │                          │                  │       │
│  │    SNAT changes              DNAT changes           │       │
│  │    THIS                      THIS                   │       │
│  │                                                     │       │
│  └───────────────────────────────────────────────────┘       │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## SNAT — Source NAT (Quick Overview)

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  SNAT = Change the SOURCE IP                                 │
│                                                               │
│  MOST COMMON USE: Home internet / office internet            │
│                                                               │
│  Your laptop (192.168.1.5) wants to visit google.com         │
│                                                               │
│  PROBLEM:                                                     │
│  192.168.1.5 is a PRIVATE IP                                 │
│  Google can't send a reply back to 192.168.1.5               │
│  because private IPs don't exist on the internet             │
│                                                               │
│  SOLUTION: Your router does SNAT                              │
│                                                               │
│                                                               │
│  ┌──────────┐         ┌──────────┐         ┌──────────┐     │
│  │  Laptop  │         │  Router  │         │  Google  │     │
│  │ 192.168  │         │  (NAT)   │         │  8.8.8.8 │     │
│  │  .1.5    │         │          │         │          │     │
│  └────┬─────┘         └────┬─────┘         └────┬─────┘     │
│       │                    │                     │           │
│       │  Src: 192.168.1.5  │                     │           │
│       │  Dst: 8.8.8.8      │                     │           │
│       │───────────────────▶│                     │           │
│       │                    │                     │           │
│       │              SNAT: Change Src            │           │
│       │              192.168.1.5 → 203.0.113.1   │           │
│       │              (router's public IP)        │           │
│       │                    │                     │           │
│       │                    │  Src: 203.0.113.1   │           │
│       │                    │  Dst: 8.8.8.8       │           │
│       │                    │────────────────────▶│           │
│       │                    │                     │           │
│       │                    │  Reply:              │           │
│       │                    │  Src: 8.8.8.8       │           │
│       │                    │  Dst: 203.0.113.1   │           │
│       │                    │◀────────────────────│           │
│       │                    │                     │           │
│       │              Reverse SNAT:               │           │
│       │              203.0.113.1 → 192.168.1.5   │           │
│       │                    │                     │           │
│       │  Src: 8.8.8.8      │                     │           │
│       │  Dst: 192.168.1.5  │                     │           │
│       │◀───────────────────│                     │           │
│       │                    │                     │           │
│                                                               │
│  Google never sees 192.168.1.5                               │
│  Google only sees 203.0.113.1 (router's public IP)           │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## DNAT — Destination NAT (The Main Focus)

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  DNAT = Change the DESTINATION IP of a packet                │
│                                                               │
│  "Redirect the packet to a DIFFERENT destination             │
│   than what the sender originally intended"                  │
│                                                               │
│                                                               │
│  ANALOGY:                                                     │
│  ────────                                                    │
│  You call the MAIN OFFICE NUMBER: 1-800-COMPANY              │
│  The receptionist REDIRECTS your call to:                    │
│  - Sales department (ext 101) — if you pressed 1             │
│  - Support department (ext 201) — if you pressed 2           │
│                                                               │
│  You dialed ONE number (1-800-COMPANY)                       │
│  But your call was REDIRECTED to a different number           │
│  You don't know the actual extension                          │
│  That's DNAT!                                                │
│                                                               │
│                                                               │
│  In networking:                                               │
│  Packet sent to: 10.96.0.100:80     (virtual IP)            │
│  DNAT changes to: 10.244.1.2:8080   (actual pod IP)         │
│                                                               │
│  The sender doesn't know the real destination.               │
│  DNAT redirects it transparently.                            │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## DNAT — Step by Step

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  BEFORE DNAT:                                                 │
│  ─────────────                                               │
│  ┌──────────────────────────────────────────────┐            │
│  │  PACKET:                                      │            │
│  │  Src IP:   10.244.3.5    (Pod X — sender)    │            │
│  │  Src Port: 45000                              │            │
│  │  Dst IP:   10.96.0.100   (ClusterIP — fake!) │ ← original│
│  │  Dst Port: 80                                 │            │
│  │  Data:     "GET / HTTP/1.1"                   │            │
│  └──────────────────────────────────────────────┘            │
│                                                               │
│                                                               │
│  DNAT HAPPENS (iptables rewrites the packet):                │
│  ─────────────────────────────────────────────               │
│                                                               │
│  Rule: -j DNAT --to-destination 10.244.1.2:8080             │
│                                                               │
│  "Change the destination from 10.96.0.100:80                │
│   to 10.244.1.2:8080"                                        │
│                                                               │
│                                                               │
│  AFTER DNAT:                                                  │
│  ────────────                                                │
│  ┌──────────────────────────────────────────────┐            │
│  │  PACKET:                                      │            │
│  │  Src IP:   10.244.3.5    (Pod X — unchanged) │            │
│  │  Src Port: 45000          (unchanged)         │            │
│  │  Dst IP:   10.244.1.2    (Pod A — CHANGED!)  │ ← rewritten│
│  │  Dst Port: 8080           (CHANGED!)          │            │
│  │  Data:     "GET / HTTP/1.1" (unchanged)       │            │
│  └──────────────────────────────────────────────┘            │
│                                                               │
│                                                               │
│  WHAT CHANGED:                                                │
│  ──────────────                                              │
│  Dst IP:   10.96.0.100 → 10.244.1.2   (ClusterIP → Pod IP) │
│  Dst Port: 80           → 8080         (Service port → Pod port)│
│                                                               │
│  WHAT STAYED SAME:                                            │
│  ─────────────────                                           │
│  Src IP:   10.244.3.5  (Pod X — sender is unchanged)        │
│  Src Port: 45000                                              │
│  Data:     "GET / HTTP/1.1"                                  │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## But How Does the Reply Get Back? — Conntrack

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  PROBLEM:                                                     │
│  ─────────                                                   │
│  Pod A (10.244.1.2) sends a reply back to Pod X              │
│                                                               │
│  Reply packet:                                                │
│  Src: 10.244.1.2:8080   (Pod A)                              │
│  Dst: 10.244.3.5:45000  (Pod X)                              │
│                                                               │
│  But Pod X sent its request to 10.96.0.100:80!              │
│  Pod X is EXPECTING a reply from 10.96.0.100:80             │
│  NOT from 10.244.1.2:8080                                    │
│                                                               │
│  If Pod X receives a packet from 10.244.1.2:8080,           │
│  it will say: "I never talked to this IP! DROP!" ❌          │
│                                                               │
│                                                               │
│  SOLUTION: CONNTRACK (Connection Tracking)                    │
│  ═════════════════════════════════════════                    │
│                                                               │
│  When DNAT happens, the Linux kernel REMEMBERS:              │
│                                                               │
│  ┌────────────────────────────────────────────────┐          │
│  │  CONNTRACK TABLE ENTRY:                         │          │
│  │                                                  │          │
│  │  Original:  10.244.3.5:45000 → 10.96.0.100:80  │          │
│  │  DNATed to: 10.244.3.5:45000 → 10.244.1.2:8080 │          │
│  │  State:     ESTABLISHED                          │          │
│  └────────────────────────────────────────────────┘          │
│                                                               │
│  When the REPLY comes back:                                   │
│                                                               │
│  Reply arrives:                                               │
│  Src: 10.244.1.2:8080                                        │
│  Dst: 10.244.3.5:45000                                       │
│                                                               │
│  Kernel checks conntrack: "I remember this connection!"      │
│  Kernel does REVERSE DNAT automatically:                     │
│                                                               │
│  Src: 10.244.1.2:8080  → Src: 10.96.0.100:80               │
│  Dst: 10.244.3.5:45000 → Dst: 10.244.3.5:45000 (unchanged) │
│                                                               │
│  Pod X receives:                                              │
│  Src: 10.96.0.100:80    ← looks like it came from ClusterIP!│
│  Dst: 10.244.3.5:45000  ← that's me!                        │
│                                                               │
│  Pod X is happy: "Reply from 10.96.0.100:80, as expected!" ✅│
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## Visual: The Complete DNAT Round Trip

```
┌──── Node 1 ──────────────────────────────────────────────────┐
│                                                               │
│  ┌─── Pod X ────────┐                                        │
│  │ 10.244.3.5       │                                        │
│  │                   │                                        │
│  │ curl 10.96.0.100 │                                        │
│  └───────┬───────────┘                                        │
│          │                                                    │
│          │ ① Packet: Src 10.244.3.5 → Dst 10.96.0.100:80    │
│          ▼                                                    │
│  ┌───────────────────────────────────────────────────┐       │
│  │  iptables (PREROUTING chain)                       │       │
│  │                                                     │       │
│  │  ② Match: Dst = 10.96.0.100:80                    │       │
│  │     Action: DNAT to 10.244.1.2:8080               │       │
│  │                                                     │       │
│  │  ③ Conntrack saves:                                │       │
│  │     10.244.3.5:45000 → 10.96.0.100:80             │       │
│  │     mapped to                                      │       │
│  │     10.244.3.5:45000 → 10.244.1.2:8080            │       │
│  │                                                     │       │
│  │  ④ Packet rewritten:                               │       │
│  │     Src 10.244.3.5 → Dst 10.244.1.2:8080         │       │
│  └───────────────────────┬───────────────────────────┘       │
│                          │                                    │
│                          │ ⑤ Routed to Pod A                 │
│                          ▼                                    │
│  ┌─── Pod A ────────┐                                        │
│  │ 10.244.1.2       │                                        │
│  │                   │                                        │
│  │ nginx receives:   │                                        │
│  │ Src: 10.244.3.5  │                                        │
│  │ Dst: 10.244.1.2  │                                        │
│  │                   │                                        │
│  │ ⑥ Sends reply:    │                                        │
│  │ Src: 10.244.1.2  │                                        │
│  │ Dst: 10.244.3.5  │                                        │
│  └───────┬───────────┘                                        │
│          │                                                    │
│          │ ⑦ Reply packet                                     │
│          ▼                                                    │
│  ┌───────────────────────────────────────────────────┐       │
│  │  iptables (conntrack — REVERSE DNAT)               │       │
│  │                                                     │       │
│  │  ⑧ Conntrack lookup: "I know this connection!"    │       │
│  │     Reverse the DNAT:                              │       │
│  │     Src: 10.244.1.2:8080 → Src: 10.96.0.100:80   │       │
│  │     Dst: 10.244.3.5:45000 (unchanged)             │       │
│  │                                                     │       │
│  └───────────────────────┬───────────────────────────┘       │
│                          │                                    │
│                          │ ⑨ Reply delivered to Pod X         │
│                          ▼                                    │
│  ┌─── Pod X ────────┐                                        │
│  │ 10.244.3.5       │                                        │
│  │                   │                                        │
│  │ Receives reply:   │                                        │
│  │ Src: 10.96.0.100 │ ← looks like ClusterIP replied! ✅    │
│  │ Dst: 10.244.3.5  │                                        │
│  │                   │                                        │
│  │ Pod X never knew  │                                        │
│  │ about Pod A!      │                                        │
│  └───────────────────┘                                        │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## DNAT in Kubernetes — How iptables Chains Work

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  Packet enters the node                                       │
│  │                                                           │
│  ▼                                                           │
│  PREROUTING chain (nat table)                                │
│  │                                                           │
│  ├──▶ KUBE-SERVICES chain                                    │
│  │    │                                                      │
│  │    ├── Match: dst 10.96.0.100:80 → KUBE-SVC-XXXXX       │
│  │    ├── Match: dst 10.96.0.200:443 → KUBE-SVC-YYYYY      │
│  │    ├── Match: dst 10.96.0.300:3306 → KUBE-SVC-ZZZZZ     │
│  │    │   (one entry per service)                            │
│  │    │                                                      │
│  │    ▼                                                      │
│  │    KUBE-SVC-XXXXX chain (for my-svc)                     │
│  │    │                                                      │
│  │    ├── 33% chance → KUBE-SEP-AAAA                        │
│  │    ├── 33% chance → KUBE-SEP-BBBB                        │
│  │    └── 34% chance → KUBE-SEP-CCCC                        │
│  │         │                                                 │
│  │         ▼                                                 │
│  │         KUBE-SEP-AAAA chain                              │
│  │         │                                                 │
│  │         └── DNAT to 10.244.1.2:8080                      │
│  │             (packet destination is REWRITTEN)             │
│  │                                                           │
│  ▼                                                           │
│  ROUTING DECISION                                            │
│  │                                                           │
│  │  "Where does 10.244.1.2 go?"                             │
│  │  Route table: 10.244.1.2 → local pod or remote node     │
│  │                                                           │
│  ▼                                                           │
│  FORWARD chain (if going to another pod/node)                │
│  │                                                           │
│  ▼                                                           │
│  POSTROUTING chain (nat table)                               │
│  │                                                           │
│  │  Sometimes SNAT/MASQUERADE happens here                  │
│  │  (for NodePort or external traffic)                      │
│  │                                                           │
│  ▼                                                           │
│  Packet leaves to destination                                │
│                                                               │
└──────────────────────────────────────────────────────────────┘


CHAIN NAMING:
─────────────
KUBE-SERVICES   = list of all services
KUBE-SVC-XXXXX  = one specific service (load balancing)
KUBE-SEP-AAAA   = one specific endpoint/pod (DNAT rule)

SVC = Service
SEP = Service Endpoint
```

---

## DNAT with Multiple Endpoints — Load Balancing

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  Service: my-svc (10.96.0.100:80)                            │
│  Endpoints: 3 pods                                            │
│                                                               │
│  HOW IPTABLES DOES RANDOM LOAD BALANCING:                    │
│                                                               │
│                                                               │
│  Rule 1: --probability 0.333 → DNAT to Pod A                │
│  Rule 2: --probability 0.500 → DNAT to Pod B                │
│  Rule 3: (default)           → DNAT to Pod C                │
│                                                               │
│                                                               │
│  WHY 0.333, 0.500, then default?                             │
│  ─────────────────────────────────                           │
│                                                               │
│  Packet arrives:                                              │
│                                                               │
│  Rule 1: 33.3% chance of matching                            │
│          If YES → Pod A. DONE.                               │
│          If NO  → continue (66.7% remaining)                 │
│                                                               │
│  Rule 2: 50% of REMAINING 66.7% = 33.3% of total            │
│          If YES → Pod B. DONE.                               │
│          If NO  → continue (33.3% remaining)                 │
│                                                               │
│  Rule 3: Everything else → Pod C = 33.3% of total           │
│                                                               │
│                                                               │
│  RESULT: Each pod gets ~33.3% of traffic ✅                  │
│                                                               │
│                                                               │
│  MATH:                                                        │
│  ─────                                                       │
│  Pod A: 1/3                    = 33.3%                       │
│  Pod B: 2/3 × 1/2             = 33.3%                       │
│  Pod C: 2/3 × 1/2 × 1        = 33.3%                       │
│                                                               │
│  For 4 pods:                                                  │
│  Rule 1: probability 0.25  (1/4)                             │
│  Rule 2: probability 0.333 (1/3 of remaining)               │
│  Rule 3: probability 0.50  (1/2 of remaining)               │
│  Rule 4: default           (everything else)                 │
│                                                               │
│  General formula for N pods, rule i:                         │
│  probability = 1/(N - i + 1)                                │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## DNAT for Different Service Types

### ClusterIP (Internal)

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  Service: my-svc                                              │
│  Type: ClusterIP                                              │
│  ClusterIP: 10.96.0.100                                      │
│  Port: 80                                                     │
│                                                               │
│  DNAT Rule:                                                   │
│  If dst = 10.96.0.100:80                                     │
│  → DNAT to 10.244.X.X:8080 (one of the pods)                │
│                                                               │
│  ┌─────────┐     ┌──────────┐     ┌─────────┐               │
│  │  Pod X  │────▶│ iptables │────▶│  Pod A  │               │
│  │         │     │  DNAT    │     │         │               │
│  └─────────┘     └──────────┘     └─────────┘               │
│                                                               │
│  Dst: 10.96.0.100:80 → 10.244.1.2:8080                      │
│                                                               │
│  Only accessible from INSIDE the cluster.                    │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

### NodePort (External Access)

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  Service: my-svc                                              │
│  Type: NodePort                                               │
│  ClusterIP: 10.96.0.100                                      │
│  NodePort: 30080                                              │
│  Port: 80                                                     │
│                                                               │
│  TWO DNAT Rules:                                              │
│                                                               │
│  Rule 1 (ClusterIP):                                          │
│  If dst = 10.96.0.100:80                                     │
│  → DNAT to pod IP                                            │
│                                                               │
│  Rule 2 (NodePort):                                           │
│  If dst = <ANY-NODE-IP>:30080                                │
│  → DNAT to pod IP                                            │
│                                                               │
│                                                               │
│  External user:                                               │
│  ┌──────────┐     ┌───────────┐     ┌──────────┐            │
│  │ Browser  │────▶│  Node IP  │────▶│ iptables │            │
│  │          │     │  :30080   │     │  DNAT    │            │
│  └──────────┘     └───────────┘     └────┬─────┘            │
│                                          │                   │
│                                          ▼                   │
│                                    ┌─────────┐              │
│                                    │  Pod A  │              │
│                                    │  :8080  │              │
│                                    └─────────┘              │
│                                                               │
│  Dst: 192.168.1.10:30080 → 10.244.1.2:8080                  │
│                                                               │
│  PLUS SNAT (MASQUERADE) on the reply:                        │
│  So Pod A's reply goes BACK through the same node            │
│  (not directly to the external user)                         │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

### LoadBalancer (Cloud)

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  Service: my-svc                                              │
│  Type: LoadBalancer                                           │
│  External IP: 34.120.50.100  (cloud assigns this)           │
│  ClusterIP: 10.96.0.100                                      │
│  NodePort: 30080                                              │
│  Port: 80                                                     │
│                                                               │
│                                                               │
│  THREE layers of DNAT:                                        │
│                                                               │
│  ┌──────────┐                                                │
│  │ Browser  │                                                │
│  │          │                                                │
│  └────┬─────┘                                                │
│       │  Dst: 34.120.50.100:80                               │
│       ▼                                                      │
│  ┌────────────────────┐                                      │
│  │  Cloud Load        │  DNAT #1:                            │
│  │  Balancer          │  34.120.50.100:80                    │
│  │  (AWS ALB/NLB,     │  → Node-IP:30080                    │
│  │   GCP LB, etc.)    │                                      │
│  └────────┬───────────┘                                      │
│           │  Dst: 192.168.1.10:30080                         │
│           ▼                                                  │
│  ┌────────────────────┐                                      │
│  │  Node iptables     │  DNAT #2:                            │
│  │  (NodePort rule)   │  192.168.1.10:30080                  │
│  │                    │  → 10.244.1.2:8080                   │
│  └────────┬───────────┘                                      │
│           │  Dst: 10.244.1.2:8080                            │
│           ▼                                                  │
│  ┌────────────────────┐                                      │
│  │  Pod A             │                                      │
│  │  10.244.1.2:8080   │                                      │
│  └────────────────────┘                                      │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## Conntrack — The Memory of NAT

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  Conntrack = Connection Tracking                              │
│                                                               │
│  Every NAT'd connection is REMEMBERED in the conntrack table.│
│  This is how the kernel knows how to REVERSE the NAT         │
│  for reply packets.                                          │
│                                                               │
│                                                               │
│  You can view the conntrack table:                           │
│                                                               │
│  $ conntrack -L                                               │
│                                                               │
│  tcp  6  117  TIME_WAIT                                       │
│    src=10.244.3.5  dst=10.96.0.100  sport=45000  dport=80   │
│    src=10.244.1.2  dst=10.244.3.5   sport=8080   dport=45000│
│    [ASSURED] mark=0 use=1                                    │
│                                                               │
│  ▲ LINE 1: Original direction (what Pod X sent)              │
│    src=10.244.3.5   → dst=10.96.0.100:80                    │
│                                                               │
│  ▲ LINE 2: Reply direction (what kernel expects back)        │
│    src=10.244.1.2   → dst=10.244.3.5                         │
│                                                               │
│  The kernel uses this to:                                     │
│  1. Match reply packets to the original connection           │
│  2. Reverse the DNAT on reply packets                        │
│  3. Track connection state (NEW, ESTABLISHED, etc.)          │
│                                                               │
│                                                               │
│  CONNTRACK TABLE STATES:                                      │
│  ─────────────────────                                       │
│  NEW         — first packet of a connection (SYN)            │
│  ESTABLISHED — connection is active                          │
│  RELATED     — related to an existing connection             │
│  TIME_WAIT   — connection closed, waiting for cleanup        │
│                                                               │
│                                                               │
│  CONNTRACK TABLE SIZE:                                        │
│  ─────────────────────                                       │
│  Default max: 65,536 entries                                 │
│  In busy clusters: may need to increase                      │
│                                                               │
│  $ sysctl net.netfilter.nf_conntrack_max                     │
│  net.netfilter.nf_conntrack_max = 131072                     │
│                                                               │
│  If table is FULL → new connections DROPPED! ⚠️              │
│  This is a common production issue in busy clusters.         │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## NAT Without Kubernetes — Real World Example

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  YOUR HOME NETWORK:                                           │
│                                                               │
│  ┌───────────┐  ┌───────────┐  ┌───────────┐               │
│  │  Laptop   │  │  Phone    │  │  TV       │               │
│  │ 192.168   │  │ 192.168   │  │ 192.168   │               │
│  │  .1.100   │  │  .1.101   │  │  .1.102   │               │
│  └─────┬─────┘  └─────┬─────┘  └─────┬─────┘               │
│        │               │               │                     │
│        └───────────────┼───────────────┘                     │
│                        │                                     │
│                   ┌────▼────┐                                │
│                   │ Router  │                                │
│                   │ Private:│                                │
│                   │ 192.168 │                                │
│                   │ .1.1    │                                │
│                   │         │                                │
│                   │ Public: │                                │
│                   │ 203.0   │                                │
│                   │ .113.50 │                                │
│                   └────┬────┘                                │
│                        │                                     │
│                   INTERNET                                   │
│                                                               │
│                                                               │
│  Laptop visits google.com:                                   │
│                                                               │
│  OUTGOING (SNAT):                                             │
│  Before router: Src=192.168.1.100  Dst=142.250.80.46        │
│  After router:  Src=203.0.113.50   Dst=142.250.80.46        │
│                     ▲                                        │
│                     SNAT changed source to public IP         │
│                                                               │
│  INCOMING (Reverse SNAT via conntrack):                      │
│  Before router: Src=142.250.80.46  Dst=203.0.113.50         │
│  After router:  Src=142.250.80.46  Dst=192.168.1.100        │
│                                         ▲                    │
│                                 Reverse SNAT back to laptop  │
│                                                               │
│                                                               │
│  Port Forwarding (DNAT):                                      │
│  ─────────────────────                                       │
│  You host a game server on your laptop.                      │
│  Router config: "Forward port 25565 to 192.168.1.100"       │
│                                                               │
│  Friend connects to 203.0.113.50:25565                       │
│  Router DNATs: Dst 203.0.113.50:25565 → 192.168.1.100:25565│
│                                                               │
│  This is EXACTLY what Kubernetes does with NodePort!         │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## SNAT vs DNAT — Side by Side

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  Feature        │  SNAT                │  DNAT               │
│  ═══════════════│══════════════════════│═════════════════════│
│  Changes        │  SOURCE IP           │  DESTINATION IP     │
│  Direction      │  Outgoing traffic    │  Incoming traffic   │
│  Purpose        │  Hide internal IPs   │  Redirect to real   │
│                 │  Share one public IP │  backend server     │
│  iptables chain │  POSTROUTING         │  PREROUTING         │
│  Common use     │  Internet access     │  Load balancing     │
│                 │  (home router)       │  Port forwarding    │
│  Kubernetes use │  Pod → external      │  ClusterIP → Pod    │
│                 │  (MASQUERADE)        │  NodePort → Pod     │
│                                                               │
│                                                               │
│  WHEN EACH HAPPENS IN PACKET FLOW:                           │
│  ──────────────────────────────────                          │
│                                                               │
│  Packet arrives at node                                       │
│       │                                                      │
│       ▼                                                      │
│  ┌─────────────┐                                             │
│  │ PREROUTING  │ ← DNAT happens HERE (before routing)       │
│  └──────┬──────┘                                             │
│         │                                                    │
│         ▼                                                    │
│  ┌─────────────┐                                             │
│  │  ROUTING    │ ← kernel decides where to send             │
│  │  DECISION   │                                             │
│  └──────┬──────┘                                             │
│         │                                                    │
│         ▼                                                    │
│  ┌─────────────┐                                             │
│  │  FORWARD    │ ← packet passes through                    │
│  └──────┬──────┘                                             │
│         │                                                    │
│         ▼                                                    │
│  ┌──────────────┐                                            │
│  │ POSTROUTING  │ ← SNAT happens HERE (after routing)       │
│  └──────┬───────┘                                            │
│         │                                                    │
│         ▼                                                    │
│  Packet leaves the node                                      │
│                                                               │
│                                                               │
│  WHY THIS ORDER?                                              │
│  ────────────────                                            │
│  DNAT must happen BEFORE routing decision                    │
│  because the routing decision needs the NEW destination      │
│  to know where to send the packet.                           │
│                                                               │
│  SNAT happens AFTER routing decision                         │
│  because routing needs the ORIGINAL source                   │
│  to make correct forwarding decisions.                       │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## MASQUERADE — A Special Type of SNAT

```
┌──────────────────────────────────────────────────────────────┐
│                                                               │
│  MASQUERADE = SNAT but automatically uses the                │
│  outgoing interface's IP address.                            │
│                                                               │
│                                                               │
│  Regular SNAT:                                                │
│  -j SNAT --to-source 203.0.113.50                            │
│  (you hardcode the IP)                                       │
│                                                               │
│  MASQUERADE:                                                  │
│  -j MASQUERADE                                                │
│  (automatically uses whatever IP is on the outgoing NIC)     │
│                                                               │
│                                                               │
│  In Kubernetes:                                               │
│  MASQUERADE is used when pods access external services:      │
│                                                               │
│  Pod (10.244.1.2) → external API (8.8.8.8)                   │
│                                                               │
│  iptables MASQUERADE:                                         │
│  Src: 10.244.1.2 → Src: 192.168.1.10 (node's IP)           │
│                                                               │
│  External API sees traffic from node IP, not pod IP.         │
│  Because pod IPs are not routable on the internet.           │
│                                                               │
└──────────────────────────────────────────────────────────────┘
```

---

## Practical Commands to See NAT in Action

```bash
# View all NAT rules (on a Kubernetes node)
sudo iptables -t nat -L -n -v

# View only KUBE-SERVICES chain (all service rules)
sudo iptables -t nat -L KUBE-SERVICES -n -v

# View a specific service chain
sudo iptables -t nat -L KUBE-SVC-XXXXX -n -v

# View endpoint/DNAT rules
sudo iptables -t nat -L KUBE-SEP-AAAA -n -v

# View conntrack table (active connections)
sudo conntrack -L

# Count conntrack entries
sudo conntrack -C

# View conntrack table size limit
sysctl net.netfilter.nf_conntrack_max

# Watch conntrack events in real-time
sudo conntrack -E

# Example output:
# [NEW] tcp  6 120 SYN_SENT 
#   src=10.244.3.5 dst=10.96.0.100 sport=45000 dport=80 
#   [UNREPLIED] 
#   src=10.244.1.2 dst=10.244.3.5 sport=8080 dport=45000

# [UPDATE] tcp  6 60 TIME_WAIT 
#   src=10.244.3.5 dst=10.96.0.100 sport=45000 dport=80 
#   src=10.244.1.2 dst=10.244.3.5 sport=8080 dport=45000 
#   [ASSURED]
```

---

## Summary

| Concept | What It Does |
|---|---|
| **NAT** | Changes IP addresses in packets as they pass through |
| **SNAT** | Changes the **source** IP (used for outgoing traffic, internet access) |
| **DNAT** | Changes the **destination** IP (used for load balancing, port forwarding) |
| **Conntrack** | Remembers NAT mappings so reply packets are correctly reversed |
| **MASQUERADE** | Special SNAT that auto-uses the outgoing interface's IP |
| **DNAT in K8s** | Rewrites ClusterIP → Pod IP (how services work) |
| **SNAT in K8s** | Rewrites Pod IP → Node IP (for external traffic) |
| **Who does DNAT?** | iptables rules written by kube-proxy, executed by Linux kernel |
| **When does DNAT happen?** | PREROUTING chain — before the routing decision |
| **When does SNAT happen?** | POSTROUTING chain — after the routing decision |
| **Conntrack full?** | New connections get **dropped** — common production issue |

---

## Pod-to-Pod Communication via Service — Complete Step-by-Step Flow

### Setup — What Exists Before the Request

```
┌─────────────────────────────────────────────────────────────────────────┐
│                                                                          │
│  Pod B is running with label: app=backend                                │
│  Pod B IP: 10.0.2.3 (assigned by CNI)                                   │
│                                                                          │
│  Service created:                                                        │
│    apiVersion: v1                                                        │
│    kind: Service                                                         │
│    metadata:                                                             │
│      name: backend-svc                                                   │
│      namespace: default                                                  │
│    spec:                                                                 │
│      selector:                                                           │
│        app: backend          ← matches Pod B                             │
│      ports:                                                              │
│        - port: 80                                                        │
│          targetPort: 8080                                                │
│      clusterIP: 10.96.0.100  ← virtual IP (assigned by API server)      │
│                                                                          │
│  Endpoints object (auto-created by endpoint controller):                 │
│    backend-svc → [10.0.2.3:8080]  (Pod B's actual IP:port)              │
│                                                                          │
└─────────────────────────────────────────────────────────────────────────┘
```

### Step 1: Pod A Makes a Request

```go
// Code inside Pod A
resp, err := http.Get("http://backend-svc/api/data")
// or
resp, err := http.Get("http://backend-svc.default.svc.cluster.local/api/data")
```

Pod A uses the **service name** as hostname. Now it needs to resolve this to an IP.

### Step 2: DNS Resolution — `/etc/resolv.conf`

```
┌─────────────────────────────────────────────────────────────────────────┐
│  Pod A's /etc/resolv.conf (injected by kubelet at pod creation):         │
│                                                                          │
│  nameserver 10.96.0.10          ← CoreDNS ClusterIP                     │
│  search default.svc.cluster.local svc.cluster.local cluster.local       │
│  options ndots:5                                                         │
│                                                                          │
└─────────────────────────────────────────────────────────────────────────┘

When Pod A calls "backend-svc":
  - OS checks: does "backend-svc" have fewer than 5 dots? YES (0 dots < 5)
  - Because ndots:5, it tries the SEARCH domains first (not absolute lookup)
  
  DNS queries attempted (in order):
    1. backend-svc.default.svc.cluster.local  ← FOUND! stops here
    2. backend-svc.svc.cluster.local          (would try if #1 fails)
    3. backend-svc.cluster.local              (would try if #2 fails)
    4. backend-svc                            (absolute, last resort)
```

### Step 3: CoreDNS Resolves the Service Name

```
┌─────────────────────────────────────────────────────────────────────────┐
│                                                                          │
│  Pod A → DNS query → 10.96.0.10 (CoreDNS pod)                          │
│                                                                          │
│  Query: "A record for backend-svc.default.svc.cluster.local"            │
│                                                                          │
│  CoreDNS:                                                                │
│    1. Receives UDP packet on port 53                                     │
│    2. Kubernetes plugin kicks in                                         │
│    3. Calls K8s API (or uses cached watch) to find Service               │
│    4. Finds: Service "backend-svc" in namespace "default"                │
│    5. Returns: ClusterIP 10.96.0.100                                     │
│                                                                          │
│  DNS Response → Pod A:                                                   │
│    backend-svc.default.svc.cluster.local → A 10.96.0.100                │
│                                                                          │
│  ⚠️ NOTE: CoreDNS returns the SERVICE ClusterIP,                        │
│     NOT Pod B's actual IP. The ClusterIP is virtual!                     │
│                                                                          │
└─────────────────────────────────────────────────────────────────────────┘
```

### Step 4: Pod A Sends Packet to ClusterIP

```
┌─────────────────────────────────────────────────────────────────────────┐
│                                                                          │
│  Pod A now has: destination = 10.96.0.100:80                             │
│                                                                          │
│  Pod A creates TCP SYN packet:                                           │
│    src: 10.0.1.5:45231 (Pod A IP:random port)                           │
│    dst: 10.96.0.100:80 (ClusterIP:service port)                         │
│                                                                          │
│  Packet leaves Pod A via veth → enters node's network namespace          │
│                                                                          │
│  ⚠️ 10.96.0.100 is VIRTUAL — no interface has this IP!                  │
│     It only exists in iptables/eBPF rules.                               │
│                                                                          │
└─────────────────────────────────────────────────────────────────────────┘
```

### Step 5: kube-proxy — The NAT Magic

```
┌─────────────────────────────────────────────────────────────────────────┐
│                      kube-proxy's role                                    │
│                                                                          │
│  kube-proxy runs on EVERY node as a DaemonSet.                           │
│  It watches the K8s API for Service and Endpoint changes.                │
│  It programs rules so ClusterIP → actual Pod IP translation happens.     │
│                                                                          │
│  kube-proxy does NOT proxy traffic itself (despite the name!)            │
│  It just PROGRAMS the rules. The kernel does the actual NAT.             │
│                                                                          │
│  Three modes:                                                            │
│  ┌──────────────┬──────────────────────────────────────────────────┐    │
│  │ iptables     │ Programs iptables DNAT rules (default)            │    │
│  │ (default)    │ Kernel netfilter does the NAT                     │    │
│  │              │ Random backend selection                          │    │
│  ├──────────────┼──────────────────────────────────────────────────┤    │
│  │ IPVS         │ Programs IPVS virtual server rules                │    │
│  │              │ Better for large clusters (O(1) vs O(n))          │    │
│  │              │ Supports round-robin, least-conn, etc.            │    │
│  ├──────────────┼──────────────────────────────────────────────────┤    │
│  │ eBPF         │ Cilium replaces kube-proxy entirely               │    │
│  │ (Cilium)     │ eBPF map lookup (O(1), fastest)                   │    │
│  └──────────────┴──────────────────────────────────────────────────┘    │
│                                                                          │
└─────────────────────────────────────────────────────────────────────────┘
```

#### kube-proxy iptables Mode (Most Common)

```
What kube-proxy programmed on Node 1 (where Pod A runs):

Chain KUBE-SERVICES:
  -d 10.96.0.100/32 -p tcp --dport 80 → jump KUBE-SVC-XXXXX

Chain KUBE-SVC-XXXXX (Service: backend-svc):
  -m statistic --mode random --probability 0.5 → jump KUBE-SEP-AAAA
  -m statistic --mode random --probability 1.0 → jump KUBE-SEP-BBBB
  (if 2 backend pods, 50/50 random selection)

Chain KUBE-SEP-AAAA (Endpoint: Pod B):
  -p tcp → DNAT to 10.0.2.3:8080

Chain KUBE-SEP-BBBB (Endpoint: Pod C):
  -p tcp → DNAT to 10.0.3.7:8080
```

### Step 6: DNAT — Packet Rewrite

```
┌─────────────────────────────────────────────────────────────────────────┐
│                                                                          │
│  BEFORE DNAT (entering iptables):                                        │
│    src: 10.0.1.5:45231                                                   │
│    dst: 10.96.0.100:80    ← ClusterIP (virtual)                         │
│                                                                          │
│  iptables DNAT rule fires:                                               │
│    Randomly selects backend: Pod B (10.0.2.3:8080)                       │
│    Rewrites destination                                                  │
│                                                                          │
│  AFTER DNAT:                                                             │
│    src: 10.0.1.5:45231                                                   │
│    dst: 10.0.2.3:8080     ← Pod B actual IP:port                        │
│                                                                          │
│  conntrack entry created:                                                │
│    (10.0.1.5:45231 → 10.96.0.100:80) maps to (10.0.1.5:45231 → 10.0.2.3:8080)
│    This ensures return packets get reverse-NAT'd correctly               │
│                                                                          │
└─────────────────────────────────────────────────────────────────────────┘
```

### Step 7: Routing to Pod B

```
┌─────────────────────────────────────────────────────────────────────────┐
│                                                                          │
│  Packet now has dst: 10.0.2.3 (Pod B's real IP)                          │
│                                                                          │
│  Case 1: Pod B on SAME node as Pod A                                    │
│    → Kernel routes via bridge/veth directly to Pod B                     │
│    → No physical network traversal                                       │
│                                                                          │
│  Case 2: Pod B on DIFFERENT node (Node 2)                                │
│    → CNI routes packet to Node 2:                                        │
│      - Overlay (VXLAN/Geneve): encapsulate, send to Node 2, decap       │
│      - BGP (Calico): kernel route says 10.0.2.0/24 → via Node 2 IP     │
│      - Native (AWS VPC): route table has 10.0.2.0/24 → Node 2 ENI      │
│    → Node 2 delivers to Pod B via veth                                   │
│                                                                          │
└─────────────────────────────────────────────────────────────────────────┘
```

### Step 8: Pod B Receives, Responds

```
┌─────────────────────────────────────────────────────────────────────────┐
│                                                                          │
│  Pod B receives on :8080:                                                │
│    src: 10.0.1.5:45231  (Pod A)                                         │
│    dst: 10.0.2.3:8080   (itself)                                        │
│                                                                          │
│  Pod B processes request, sends response:                                │
│    src: 10.0.2.3:8080                                                    │
│    dst: 10.0.1.5:45231  (back to Pod A)                                 │
│                                                                          │
└─────────────────────────────────────────────────────────────────────────┘
```

### Step 9: Return Path — Reverse NAT (conntrack)

```
┌─────────────────────────────────────────────────────────────────────────┐
│                                                                          │
│  Response packet arrives at Node 1 (Pod A's node):                       │
│    src: 10.0.2.3:8080                                                    │
│    dst: 10.0.1.5:45231                                                   │
│                                                                          │
│  conntrack table lookup:                                                 │
│    Finds the original DNAT mapping                                       │
│    Reverse-NATs the source:                                              │
│                                                                          │
│  AFTER reverse NAT:                                                      │
│    src: 10.96.0.100:80    ← looks like it came from ClusterIP!          │
│    dst: 10.0.1.5:45231                                                   │
│                                                                          │
│  Pod A receives response:                                                │
│    Thinks it talked to 10.96.0.100:80 the whole time                    │
│    Never knows Pod B's real IP!                                          │
│                                                                          │
└─────────────────────────────────────────────────────────────────────────┘
```

### Complete Flow — Summary Diagram

```
┌────────────────────────────────────────────────────────────────────────────┐
│                                                                             │
│  Pod A                                                                      │
│  http.Get("http://backend-svc/api/data")                                   │
│       │                                                                     │
│       │ ① Check /etc/resolv.conf → nameserver 10.96.0.10, ndots:5          │
│       │                                                                     │
│       ▼                                                                     │
│  ② DNS query: "backend-svc.default.svc.cluster.local"                      │
│       │       → sent to 10.96.0.10 (CoreDNS)                               │
│       │                                                                     │
│       ▼                                                                     │
│  ③ CoreDNS: looks up Service → returns A record: 10.96.0.100              │
│       │                                                                     │
│       ▼                                                                     │
│  ④ Pod A sends TCP SYN to 10.96.0.100:80 (ClusterIP)                      │
│       │                                                                     │
│       ▼                                                                     │
│  ⑤ iptables (programmed by kube-proxy):                                    │
│       DNAT: 10.96.0.100:80 → 10.0.2.3:8080 (Pod B)                        │
│       conntrack entry saved                                                 │
│       │                                                                     │
│       ▼                                                                     │
│  ⑥ CNI routes packet to Pod B (same node: bridge, cross-node: overlay/BGP)│
│       │                                                                     │
│       ▼                                                                     │
│  ⑦ Pod B receives request on :8080, processes, sends response              │
│       │                                                                     │
│       ▼                                                                     │
│  ⑧ Response returns: conntrack reverse-NATs src back to 10.96.0.100:80    │
│       │                                                                     │
│       ▼                                                                     │
│  ⑨ Pod A receives response (thinks it came from ClusterIP)                 │
│                                                                             │
└────────────────────────────────────────────────────────────────────────────┘
```

### Component Responsibility Summary

```
┌─────────────────┬──────────────────────────────────────────────────────────┐
│ Component       │ What it does in this flow                                 │
├─────────────────┼──────────────────────────────────────────────────────────┤
│ kubelet         │ Injects /etc/resolv.conf into Pod A at creation           │
│ /etc/resolv.conf│ Tells Pod's DNS resolver where CoreDNS is + search path  │
│ CoreDNS         │ Resolves service name → ClusterIP (watches K8s API)      │
│ kube-proxy      │ Programs iptables/IPVS rules for ClusterIP → Pod NAT     │
│ iptables/IPVS   │ Performs actual DNAT at kernel level (packet rewrite)    │
│ conntrack       │ Tracks connections for reverse NAT on return path         │
│ CNI plugin      │ Routes packet between nodes (overlay or BGP)             │
│ Endpoint controller│ Maintains Endpoints list (which pods back a service) │
└─────────────────┴──────────────────────────────────────────────────────────┘
```

### Key Insight: What Each Component Does NOT Do

```
- CoreDNS does NOT route traffic — it only resolves names to IPs
- kube-proxy does NOT proxy traffic — it only programs NAT rules
- ClusterIP does NOT exist on any interface — it's purely virtual (in iptables)
- The Service does NOT forward packets — it's just a K8s object that triggers rule creation
```

---

## Endpoints Resource — What, When, and How It's Used

### What iptables Maintains

```
iptables does NOT know service names. It only works with IPs.

It maintains:
  ClusterIP:Port → Pod IP:TargetPort   (DNAT rules)

Example:
  10.96.0.100:80 → 10.0.2.3:8080  (Pod B replica 1)
  10.96.0.100:80 → 10.0.3.7:8080  (Pod B replica 2)
  10.96.0.100:80 → 10.0.4.9:8080  (Pod B replica 3)

iptables is a KERNEL-LEVEL packet filtering/NAT framework.
It operates at Layer 3/4 (IP + port). It has no concept of 
"service name" — that's DNS's job.
```

### What is iptables?

```
┌─────────────────────────────────────────────────────────────────────────┐
│                                                                          │
│  iptables = Linux kernel's firewall & NAT engine                         │
│                                                                          │
│  It's a set of RULES organized in CHAINS that the kernel evaluates       │
│  for every packet passing through the network stack:                     │
│                                                                          │
│  Packet arrives → PREROUTING chain → routing decision → FORWARD/INPUT   │
│                        │                                                 │
│                        ▼                                                 │
│              NAT rules live here!                                         │
│              "If dst=10.96.0.100:80, rewrite dst to 10.0.2.3:8080"      │
│                                                                          │
│  Think of iptables as:                                                   │
│    IF packet matches condition THEN do action (DROP, ACCEPT, DNAT...)   │
│                                                                          │
└─────────────────────────────────────────────────────────────────────────┘
```

### When is Endpoints Created?

```
┌─────────────────────────────────────────────────────────────────────────┐
│                                                                          │
│  1. You create a Service with selector: {app: backend}                   │
│                                                                          │
│  2. Endpoint Controller (in kube-controller-manager) watches:            │
│     - Services (to know which selectors to track)                        │
│     - Pods (to find matching pods)                                       │
│                                                                          │
│  3. It finds all RUNNING + READY pods matching the selector              │
│                                                                          │
│  4. Creates/updates an Endpoints resource:                               │
│                                                                          │
│     apiVersion: v1                                                       │
│     kind: Endpoints                                                      │
│     metadata:                                                            │
│       name: backend-svc    ← SAME name as the Service                   │
│       namespace: default                                                 │
│     subsets:                                                             │
│     - addresses:                                                         │
│       - ip: 10.0.2.3       ← Pod B replica 1                           │
│         targetRef: {kind: Pod, name: backend-xyz-1}                      │
│       - ip: 10.0.3.7       ← Pod B replica 2                           │
│         targetRef: {kind: Pod, name: backend-xyz-2}                      │
│       - ip: 10.0.4.9       ← Pod B replica 3                           │
│         targetRef: {kind: Pod, name: backend-xyz-3}                      │
│       ports:                                                             │
│       - port: 8080                                                       │
│         protocol: TCP                                                    │
│                                                                          │
└─────────────────────────────────────────────────────────────────────────┘
```

### When Endpoints Update

```
Pod added (new replica)    → Endpoint Controller adds its IP to Endpoints
Pod deleted (scale down)   → Endpoint Controller removes its IP
Pod fails readiness probe  → Endpoint Controller removes its IP
Pod passes readiness again → Endpoint Controller adds it back
```

### The Control Plane Chain — How Endpoints Feeds iptables

```
┌─────────────────────────────────────────────────────────────────────────┐
│                                                                          │
│  CONTROL PLANE FLOW (happens BEFORE any traffic):                        │
│                                                                          │
│  ┌──────────────┐     watches      ┌────────────────────┐              │
│  │ Endpoint     │────────────────►  │ Endpoints resource │              │
│  │ Controller   │  creates/updates  │ (in etcd)          │              │
│  └──────────────┘                   └─────────┬──────────┘              │
│                                               │                          │
│                                      watches  │                          │
│                                               ▼                          │
│                                     ┌─────────────────┐                  │
│                                     │   kube-proxy    │                  │
│                                     │ (on every node) │                  │
│                                     └────────┬────────┘                  │
│                                              │                           │
│                                    programs  │                           │
│                                              ▼                           │
│                                     ┌─────────────────┐                  │
│                                     │    iptables     │                  │
│                                     │  (kernel rules) │                  │
│                                     └─────────────────┘                  │
│                                                                          │
│  Summary:                                                                │
│  Endpoint Controller → Endpoints resource → kube-proxy → iptables rules │
│                                                                          │
└─────────────────────────────────────────────────────────────────────────┘
```

### The Complete Mapping at Each Layer

```
┌──────────────────────────────────────────────────────────────────────────┐
│                                                                           │
│  Layer 1: DNS (CoreDNS)                                                   │
│    serviceName → ClusterIP                                                │
│    "backend-svc.default.svc.cluster.local" → 10.96.0.100                 │
│                                                                           │
│  Layer 2: Endpoints Resource (etcd)                                       │
│    Service → list of Pod IPs                                              │
│    "backend-svc" → [10.0.2.3:8080, 10.0.3.7:8080, 10.0.4.9:8080]       │
│                                                                           │
│  Layer 3: iptables (kernel, programmed by kube-proxy)                     │
│    ClusterIP:Port → Pod IP:TargetPort (DNAT)                             │
│    10.96.0.100:80 → randomly pick one of:                                │
│      10.0.2.3:8080                                                        │
│      10.0.3.7:8080                                                        │
│      10.0.4.9:8080                                                        │
│                                                                           │
└──────────────────────────────────────────────────────────────────────────┘
```

### When Exactly is Endpoints Used?

```
┌─────────────────────────────────────────────────────────────────────────┐
│                                                                          │
│  Endpoints is used in the CONTROL PLANE, not in the DATA PLANE.          │
│                                                                          │
│  It's used BEFORE traffic flows — during rule programming:               │
│                                                                          │
│  Timeline:                                                               │
│  ─────────                                                               │
│  T=0  Pod B created, gets IP 10.0.2.3                                   │
│  T=1  Pod B passes readiness probe                                       │
│  T=2  Endpoint Controller adds 10.0.2.3 to Endpoints "backend-svc"     │
│  T=3  kube-proxy sees Endpoints change (via watch)                       │
│  T=4  kube-proxy updates iptables: add DNAT rule for 10.0.2.3:8080     │
│  ─── rules are now ready ───                                             │
│  T=100 Pod A makes request → DNS → ClusterIP → iptables → Pod B        │
│                                                                          │
│  During the actual request (T=100), the Endpoints resource is NOT        │
│  consulted. The iptables rules already have the Pod IPs baked in.        │
│                                                                          │
│  Endpoints → kube-proxy → iptables (beforehand)                          │
│  Packet → iptables rules (at request time)                               │
│                                                                          │
└─────────────────────────────────────────────────────────────────────────┘
```

### What Happens When a Pod Dies?

```
T=0  Pod B replica 2 (10.0.3.7) crashes
T=1  kubelet detects failure, marks pod NotReady
T=2  Endpoint Controller removes 10.0.3.7 from Endpoints
T=3  kube-proxy sees Endpoints update
T=4  kube-proxy removes iptables rule for 10.0.3.7:8080

Now only these backends remain:
  10.96.0.100:80 → 10.0.2.3:8080 (50%)
  10.96.0.100:80 → 10.0.4.9:8080 (50%)

⚠️ Between T=0 and T=4 (a few seconds), requests might still
   hit 10.0.3.7 and fail! This is why readiness probes and 
   connection retries matter.
```

### Component Knowledge Summary

```
┌──────────────┬────────────────────────┬──────────────────────────────────┐
│ Component    │ Knows about            │ Role                              │
├──────────────┼────────────────────────┼──────────────────────────────────┤
│ CoreDNS      │ Service name → ClustIP │ Name resolution only             │
│ Endpoints    │ Service → [Pod IPs]    │ Source of truth for backends     │
│ kube-proxy   │ Endpoints (watches)    │ Programs iptables from Endpoints │
│ iptables     │ ClusterIP → Pod IPs    │ Actual packet DNAT at runtime    │
│ conntrack    │ Connection state       │ Reverse NAT for return packets   │
│ CNI          │ Pod IP → which node    │ Routes between nodes             │
└──────────────┴────────────────────────┴──────────────────────────────────┘
```

---

## eBPF vs iptables — Where eBPF Replaces iptables in This Flow

### iptables Path (Traditional)

```
Packet (dst: 10.96.0.100:80) enters kernel
    │
    ▼
PREROUTING chain (evaluate rules top-to-bottom)
    │
    ├── Rule 1: does dst match 10.96.0.1:443?   NO → next
    ├── Rule 2: does dst match 10.96.0.10:53?   NO → next
    ├── Rule 3: does dst match 10.96.0.50:80?   NO → next
    ├── ...
    ├── Rule 847: does dst match 10.96.0.100:80? YES!
    │       → jump to KUBE-SVC-XXXXX chain
    │           → statistic random → pick backend
    │           → DNAT to 10.0.2.3:8080
    ▼
Packet rewritten, continue routing

⚠️ Problem: LINEAR SCAN of ALL rules for EVERY packet
   1,000 services = ~10,000 iptables rules
   Each packet traverses rules until match
   O(n) per packet
```

### eBPF Path (Cilium)

```
Packet (dst: 10.96.0.100:80) enters kernel
    │
    ▼
TC hook (eBPF program attached to veth)
    │
    ├── Hash lookup in BPF map: key=10.96.0.100:80
    │   → O(1) instant! Returns: backends=[10.0.2.3, 10.0.3.7, 10.0.4.9]
    │
    ├── Select backend (Maglev hash / round-robin)
    │   → picked: 10.0.2.3:8080
    │
    ├── Rewrite packet dst: 10.0.2.3:8080
    │
    ├── Store in CT map (connection tracking)
    │
    ▼
Packet rewritten, continue routing

✅ O(1) hash map lookup regardless of number of services
   1,000 services or 100,000 services → same speed
```

### Side-by-Side Comparison

```
┌────────────────────────┬──────────────────────────┬─────────────────────────┐
│ Aspect                 │ iptables                 │ eBPF (Cilium)           │
├────────────────────────┼──────────────────────────┼─────────────────────────┤
│ Lookup complexity      │ O(n) linear scan         │ O(1) hash map           │
│ 100 services latency   │ ~1ms                     │ ~0.1ms                  │
│ 10,000 services latency│ ~30ms                    │ ~0.1ms (same!)          │
│ Rule update            │ Rewrite ALL rules        │ Update single map entry │
│                        │ (takes seconds at scale) │ (microseconds)          │
│ CPU per packet         │ High (rule traversal)    │ Low (one lookup)        │
│ conntrack              │ Kernel conntrack module  │ eBPF CT map (own impl)  │
│ NAT                    │ Netfilter DNAT           │ Direct packet rewrite   │
│ Visibility             │ iptables -L (unreadable) │ bpftool, Hubble UI      │
│ Update disruption      │ Brief packet loss during │ Atomic map update       │
│                        │ rule reload              │ (zero disruption)       │
└────────────────────────┴──────────────────────────┴─────────────────────────┘
```

### Why iptables Struggles at Scale

```
┌─────────────────────────────────────────────────────────────────────────┐
│                                                                          │
│  Problem 1: O(n) per packet                                              │
│    5,000 services × 2 rules each = 10,000 rules                         │
│    Every packet walks through rules until match                          │
│    At line speed (10Gbps) → CPU bottleneck                               │
│                                                                          │
│  Problem 2: Full rule reload on any change                               │
│    One pod scales up → kube-proxy rewrites ALL iptables rules            │
│    10,000 rules rewritten atomically → lock kernel for 50-100ms          │
│    During reload: packets may be dropped                                 │
│                                                                          │
│  Problem 3: No incremental updates                                       │
│    Can't add/remove single rule efficiently                              │
│    Must dump all, modify, reload all                                     │
│                                                                          │
│  Problem 4: conntrack table exhaustion                                   │
│    Kernel conntrack has fixed table size                                  │
│    High-traffic cluster fills it → new connections DROPPED               │
│                                                                          │
└─────────────────────────────────────────────────────────────────────────┘
```

### How eBPF Solves Each Problem

```
┌─────────────────────────────────────────────────────────────────────────┐
│                                                                          │
│  Solution 1: Hash map lookup = O(1)                                      │
│    BPF_MAP_TYPE_HASH: key={ClusterIP, port} → value={backends[]}        │
│    Constant time regardless of cluster size                              │
│                                                                          │
│  Solution 2: Atomic single-entry map update                              │
│    Pod added? → bpf_map_update_elem(key, new_backends)                  │
│    Only that one service entry changes. No reload.                       │
│    Zero packet loss during update.                                       │
│                                                                          │
│  Solution 3: Incremental by nature                                       │
│    Maps are key-value stores — update/delete individual entries          │
│    No concept of "reload all"                                            │
│                                                                          │
│  Solution 4: eBPF manages its own CT                                     │
│    Dedicated per-CPU LRU maps for connection tracking                    │
│    Size configurable. No kernel conntrack contention.                    │
│                                                                          │
└─────────────────────────────────────────────────────────────────────────┘
```

### Extra eBPF Wins (Beyond NAT)

```
┌─────────────────────────────────────────────────────────────────────────┐
│                                                                          │
│  1. Socket-level interception (cgroup/connect4):                         │
│     Pod calls connect(ClusterIP) → eBPF intercepts at SOCKET level      │
│     Rewrites dst BEFORE packet is even created!                          │
│     → Packet is born with correct Pod IP (no NAT needed at all!)        │
│                                                                          │
│  2. Sockmap (same-node shortcut):                                        │
│     Pod A → Pod B on same node:                                          │
│     iptables: packet goes through full network stack twice               │
│     eBPF sockmap: socket-to-socket redirect (skips entire stack!)        │
│     → 2-3x throughput, 50% less latency                                 │
│                                                                          │
│  3. XDP (DDoS at NIC):                                                   │
│     Drop bad traffic BEFORE it enters the kernel stack                   │
│     26M packets/sec drop rate vs 3M with iptables                        │
│                                                                          │
│  4. Network Policy:                                                      │
│     iptables: add more rules to scan per packet (compounds O(n))        │
│     eBPF: separate policy map lookup, still O(1)                         │
│                                                                          │
│  5. Observability:                                                       │
│     iptables: blind — can't tell why packet was dropped                  │
│     eBPF: Hubble — records every flow, drop reason, latency             │
│                                                                          │
└─────────────────────────────────────────────────────────────────────────┘
```

### Visual: The Same Request, Two Paths

```
                    iptables                          eBPF (Cilium)
                    ────────                          ─────────────
Pod A sends to                              Pod A calls connect(ClusterIP)
10.96.0.100:80                                        │
      │                                               ▼
      ▼                                    cgroup hook: rewrite dst
  NIC → kernel                             to 10.0.2.3:8080 immediately
      │                                    (NO ClusterIP packet ever created!)
      ▼                                               │
  PREROUTING chain                                    ▼
  scan 10,000 rules...                     Packet born with correct dst
  ...                                      TC hook: policy check (O(1) map)
  rule 847: match!                                    │
  DNAT → 10.0.2.3:8080                               ▼
      │                                    Route to Pod B
      ▼                                    
  Route to Pod B                           Same result, fewer steps,
                                           constant time
```

### When to Keep iptables vs Switch to eBPF

```
┌─────────────────────────────┬──────────────────────────────────────────┐
│ Keep iptables               │ Switch to eBPF                           │
├─────────────────────────────┼──────────────────────────────────────────┤
│ < 100 services              │ > 500 services                           │
│ Old kernel (< 4.19)         │ Kernel 5.4+ (ideally 5.10+)             │
│ Simple cluster, low traffic │ High throughput, latency-sensitive       │
│ Team knows iptables well    │ Need observability (Hubble)              │
│ Regulatory (proven tech)    │ Network policy at scale                  │
└─────────────────────────────┴──────────────────────────────────────────┘
```

---

## eBPF Map Structure & Who Updates It

### eBPF Map Key/Value Format

```
Not comma-separated — it's a proper struct-based map:

Key:   {ClusterIP, Port, Protocol}     → e.g., {10.96.0.100, 80, TCP}
Value: {backend_count, backends[]}     → e.g., {3, [{10.0.2.3, 8080}, {10.0.3.7, 8080}, {10.0.4.9, 8080}]}
```

### Who Updates the eBPF Map? (Not kube-proxy!)

```
┌─────────────────────────────────────────────────────────────────────────┐
│                                                                          │
│  With iptables:                                                          │
│    Endpoints resource → kube-proxy → iptables rules                     │
│                                                                          │
│  With eBPF (Cilium):                                                     │
│    Endpoints resource → Cilium Agent → eBPF maps                        │
│                                                                          │
│  Cilium Agent (Go binary, runs as DaemonSet on every node):              │
│    - Watches K8s API: Services, Endpoints, Pods, NetworkPolicy           │
│    - On any change → updates eBPF maps directly                          │
│    - No kube-proxy involved at all                                       │
│                                                                          │
└─────────────────────────────────────────────────────────────────────────┘
```

### When Does the Map Get Updated?

```
┌────────────────────────────────┬──────────────────────────────────────────────┐
│ Event                          │ What Cilium Agent does                        │
├────────────────────────────────┼──────────────────────────────────────────────┤
│ New Service created            │ Insert new key {ClusterIP, port} into LB map │
│ Pod added to Endpoints         │ Append pod IP to backends[] for that key     │
│ Pod removed from Endpoints     │ Remove pod IP from backends[] for that key   │
│ Service deleted                │ Delete key from map                          │
│ ClusterIP changes (rare)       │ Delete old key, insert new key              │
└────────────────────────────────┴──────────────────────────────────────────────┘
```

### Does ClusterIP Change?

```
Almost never. ClusterIP is IMMUTABLE once a Service is created.

The only way it changes:
  - Delete and recreate the Service
  - Cilium Agent deletes old map entry, inserts new one

What changes FREQUENTLY is the backends list (pods scaling up/down)
  → That's just an in-place value update in the map
  → Atomic, O(1), zero disruption
```

### What Happens When a Pod Restarts? (New IP)

```
Pod restart sequence:
─────────────────────
1. Pod dies (old IP: 10.0.2.3)
2. Endpoint Controller removes 10.0.2.3 from Endpoints
3. Cilium Agent / kube-proxy removes old IP from map/iptables
4. Kubelet restarts pod → CNI assigns NEW IP (e.g., 10.0.2.9)
5. Pod passes readiness probe
6. Endpoint Controller adds 10.0.2.9 to Endpoints
7. Cilium Agent / kube-proxy adds new IP to map/iptables

Key point:
  - ClusterIP stays the SAME — clients never notice
  - Only the backend Pod IP changes
  - That's the whole purpose of Services: stable address over changing backends

Exception:
  - If pod restarts on the same node and no other pod grabbed that IP,
    it might get the same IP — but NEVER depend on this
```