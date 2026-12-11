# Kubernetes Networking at the CNI Level — Basic to Advanced

> Packet flows, eBPF internals, BGP routing, Calico/Cilium deep dive, and writing eBPF programs in Go.

---

## Table of Contents

**Part I — Foundations: How Kubernetes Networking Works**
1. [The Kubernetes Networking Model](#1-the-kubernetes-networking-model)
2. [Linux Network Namespaces & veth Pairs](#2-linux-network-namespaces--veth-pairs)
3. [What Is CNI?](#3-what-is-cni)
4. [CNI Plugin Lifecycle (ADD/DEL/CHECK)](#4-cni-plugin-lifecycle)

**Part II — Packet Flows End-to-End**
5. [Pod-to-Pod on the Same Node](#5-pod-to-pod-same-node)
6. [Pod-to-Pod Across Nodes (Overlay: VXLAN)](#6-pod-to-pod-across-nodes-overlay)
7. [Pod-to-Pod Across Nodes (Native Routing / BGP)](#7-pod-to-pod-across-nodes-native-routing)
8. [Pod-to-Service (ClusterIP) Packet Flow](#8-pod-to-service-clusterip)
9. [External-to-Pod via NodePort / LoadBalancer](#9-nodeport--loadbalancer)
10. [External-to-Pod via Ingress](#10-ingress-packet-flow)
11. [Pod-to-External (Egress / SNAT)](#11-pod-to-external-egress)

**Part III — Routing Tables vs eBPF**
12. [Traditional Linux Networking Stack](#12-traditional-linux-networking-stack)
13. [iptables / netfilter — How kube-proxy Works](#13-iptables--netfilter)
14. [IPVS Mode](#14-ipvs-mode)
15. [What Is eBPF? (From Zero)](#15-what-is-ebpf)
16. [eBPF Architecture Deep Dive](#16-ebpf-architecture)
17. [eBPF Program Types for Networking](#17-ebpf-program-types)
18. [eBPF Maps (Data Structures)](#18-ebpf-maps)
19. [eBPF vs iptables — Detailed Comparison](#19-ebpf-vs-iptables)
20. [How Calico Implements Networking](#20-calico-implementation)
21. [How Cilium Implements Networking with eBPF](#21-cilium-implementation)

**Part IV — BGP (Border Gateway Protocol)**
22. [What Is BGP? (From Zero)](#22-what-is-bgp)
23. [BGP Fundamentals: AS, Peers, Prefixes](#23-bgp-fundamentals)
24. [iBGP vs eBGP](#24-ibgp-vs-ebgp)
25. [BGP Route Selection Algorithm](#25-bgp-route-selection)
26. [BGP in Kubernetes (Calico + MetalLB)](#26-bgp-in-kubernetes)
27. [Calico BGP Peering Configuration](#27-calico-bgp-peering)
28. [Full BGP Mesh vs Route Reflectors](#28-full-mesh-vs-route-reflectors)

**Part V — Writing eBPF Programs in Go**
29. [eBPF Development Ecosystem](#29-ebpf-development-ecosystem)
30. [Go eBPF Libraries (cilium/ebpf)](#30-go-ebpf-libraries)
31. [Hello World: First eBPF Program in Go](#31-hello-world-ebpf)
32. [XDP Packet Filter in Go](#32-xdp-packet-filter)
33. [TC (Traffic Control) Program in Go](#33-tc-program)
34. [Socket-Level Load Balancer in Go](#34-socket-level-lb)
35. [Building a Mini CNI Plugin with eBPF in Go](#35-mini-cni-plugin)
36. [eBPF Observability: Tracing Network Events](#36-ebpf-observability)
37. [Production Patterns & Debugging eBPF](#37-production-patterns)

---

# Part I — Foundations: How Kubernetes Networking Works

---

## 1. The Kubernetes Networking Model

```
THREE FUNDAMENTAL RULES (non-negotiable):
═════════════════════════════════════════

  1. Every Pod gets its OWN IP address
     (no NAT between pods — pod IP is routable within the cluster)

  2. Any Pod can communicate with any other Pod
     WITHOUT NAT (flat network — pod A sees pod B's real IP)

  3. Agents on a node (kubelet, kube-proxy) can communicate
     with all Pods on that node

Kubernetes does NOT implement networking itself.
It DELEGATES to a CNI plugin.

  ┌────────────────────────────────────────────────────────────┐
  │                    KUBERNETES                               │
  │                                                             │
  │   kubelet: "I need a network for this new pod"             │
  │      │                                                      │
  │      ├──── CNI ADD ────→  CNI Plugin (Calico/Cilium/etc)   │
  │      │                       │                              │
  │      │                       ├── create veth pair           │
  │      │                       ├── assign IP (IPAM)           │
  │      │                       ├── set up routes              │
  │      │                       └── return IP to kubelet       │
  │      │                                                      │
  │   kubelet: "Pod IP is 10.244.1.5, ready!"                  │
  │                                                             │
  └────────────────────────────────────────────────────────────┘
```

```
THE FOUR NETWORKING PROBLEMS CNI SOLVES:

  1. CONTAINER-TO-CONTAINER   → localhost (shared network namespace in a Pod)
  2. POD-TO-POD               → CNI sets up routes (same node or cross-node)
  3. POD-TO-SERVICE           → kube-proxy or eBPF (DNAT to pod endpoint)
  4. EXTERNAL-TO-SERVICE      → NodePort / LoadBalancer / Ingress
```

---

## 2. Linux Network Namespaces & veth Pairs

```
Every Pod runs in its own NETWORK NAMESPACE.
A network namespace is an isolated network stack:
  - own interfaces
  - own routing table
  - own iptables rules
  - own /proc/net

The HOST (node) has the ROOT network namespace.

┌──────────────────────────────────────────────────────────────┐
│  NODE (root network namespace)                                │
│                                                               │
│  ┌─────────┐    veth pair     ┌──────────────────────┐       │
│  │ eth0    │    ┌──────┐      │ Pod A (netns)         │       │
│  │ (node)  │    │ vethA│◄────►│  eth0: 10.244.1.5    │       │
│  │10.0.1.10│    └──────┘      └──────────────────────┘       │
│  │         │                                                  │
│  │         │    ┌──────┐      ┌──────────────────────┐       │
│  │         │    │ vethB│◄────►│ Pod B (netns)         │       │
│  │         │    └──────┘      │  eth0: 10.244.1.6    │       │
│  └─────────┘                  └──────────────────────┘       │
│                                                               │
│  Bridge or routing table connects veth to physical network    │
│                                                               │
└──────────────────────────────────────────────────────────────┘

VETH PAIR = virtual ethernet cable with two ends:
  - One end inside the Pod (appears as "eth0")
  - Other end on the host (appears as "caliXXX" or "vethXXX" or "lxcXXX")
  
  Whatever enters one end exits the other. Like a pipe.

CREATION (what CNI does internally):
  ip netns add pod-a                          # create namespace
  ip link add eth0 type veth peer name vethA  # create veth pair
  ip link set eth0 netns pod-a                # move one end into pod
  ip netns exec pod-a ip addr add 10.244.1.5/32 dev eth0
  ip netns exec pod-a ip link set eth0 up
  ip link set vethA up
  ip route add 10.244.1.5 dev vethA           # route on host
```

---

## 3. What Is CNI?

```
CNI = Container Network Interface
A SPECIFICATION that defines:
  1. How container runtimes ask for network setup
  2. How plugins respond
  3. The JSON config format
  4. The binary interface

CNI IS SIMPLE:
  • It's just an executable binary in /opt/cni/bin/
  • Runtime calls it with environment variables + JSON config via stdin
  • Plugin does the work and returns result via stdout

ENVIRONMENT VARIABLES:
  CNI_COMMAND=ADD          (or DEL, CHECK, VERSION)
  CNI_CONTAINERID=abc123   (container/pod ID)
  CNI_NETNS=/var/run/netns/xxx  (path to network namespace)
  CNI_IFNAME=eth0          (interface name to create)
  CNI_PATH=/opt/cni/bin    (where to find plugin binaries)

CONFIG (passed via stdin):
  {
    "cniVersion": "1.0.0",
    "name": "my-network",
    "type": "calico",          ← binary name in /opt/cni/bin/
    "ipam": {
      "type": "calico-ipam"    ← IPAM plugin
    }
  }
```

---

## 4. CNI Plugin Lifecycle

```
WHEN A POD IS CREATED:
══════════════════════

  kubelet
    │
    ├─ Creates sandbox (pause container with new network namespace)
    │
    ├─ Reads /etc/cni/net.d/10-calico.conflist
    │
    ├─ Calls: /opt/cni/bin/calico
    │    env: CNI_COMMAND=ADD
    │    env: CNI_NETNS=/proc/<pid>/ns/net
    │    stdin: { config JSON }
    │
    │  Inside the CNI plugin:
    │    1. Create veth pair
    │    2. Move one end into pod netns
    │    3. Assign IP (call IPAM plugin)
    │    4. Set up routes (pod default route → host)
    │    5. Set up host routes (host → pod via veth)
    │    6. Apply network policy rules
    │    7. Return result JSON to stdout
    │
    ├─ kubelet gets pod IP → updates Pod status
    │
    └─ Pod is RUNNING with networking


WHEN A POD IS DELETED:
══════════════════════

  kubelet calls: /opt/cni/bin/calico
    env: CNI_COMMAND=DEL
    
  Plugin:
    1. Remove routes
    2. Release IP back to IPAM pool
    3. Delete veth pair (automatic when namespace deleted)
    4. Clean up iptables/eBPF rules


CONFLIST (chain multiple plugins):
══════════════════════════════════
{
  "cniVersion": "1.0.0",
  "name": "k8s-pod-network",
  "plugins": [
    {
      "type": "calico",         ← main networking
      "ipam": { "type": "calico-ipam" }
    },
    {
      "type": "bandwidth",      ← traffic shaping
      "ingressRate": 1000000
    },
    {
      "type": "portmap",        ← port forwarding (hostPort)
      "capabilities": {"portMappings": true}
    }
  ]
}
```

---

# Part II — Packet Flows End-to-End

---

## 5. Pod-to-Pod Same Node

```
SCENARIO: Pod A (10.244.1.5) → Pod B (10.244.1.6) on the SAME node.

═══════════════════════════════════════════════════════════════════
  CALICO (routed mode — no bridge):
═══════════════════════════════════════════════════════════════════

  ┌──────────────┐                              ┌──────────────┐
  │ Pod A         │                              │ Pod B         │
  │ 10.244.1.5   │                              │ 10.244.1.6   │
  │ eth0──────────┤                              ├──────────eth0 │
  └──────┬───────┘                              └───────┬──────┘
         │ veth                                    veth │
    caliA│                                              │caliB
         │                                              │
  ═══════╪══════════ HOST ROUTING TABLE ════════════════╪═══════
         │                                              │
         │  ip route:                                   │
         │  10.244.1.5 dev caliA scope link             │
         │  10.244.1.6 dev caliB scope link             │
         └──────────────────────────────────────────────┘

  PACKET PATH:
  ─────────────
  1. Pod A sends packet: src=10.244.1.5, dst=10.244.1.6
  2. Pod A's routing table: default via 169.254.1.1 dev eth0
     (proxy ARP trick — host answers ARP for any IP)
  3. Packet exits via veth into host namespace (caliA interface)
  4. Host kernel routes: 10.244.1.6 → dev caliB
  5. Packet enters caliB → appears on Pod B's eth0
  6. Pod B receives packet

  NO BRIDGE, NO ENCAPSULATION, NO NAT.
  Pure L3 routing through the host kernel.

  Network policy check happens at step 3 (ingress on caliB)
  via iptables rules or eBPF programs attached to the veth.

═══════════════════════════════════════════════════════════════════
  FLANNEL / BRIDGE-BASED CNI:
═══════════════════════════════════════════════════════════════════

  ┌──────────────┐                              ┌──────────────┐
  │ Pod A         │                              │ Pod B         │
  │ 10.244.1.5   │                              │ 10.244.1.6   │
  │ eth0──────────┤                              ├──────────eth0 │
  └──────┬───────┘                              └───────┬──────┘
         │ veth                                    veth │
    vethA│          ┌────────────────┐              │vethB
         └──────────┤  cni0 (bridge) ├──────────────┘
                    │ 10.244.1.1     │
                    └────────────────┘

  Packet path: Pod A → vethA → bridge → vethB → Pod B
  Bridge does L2 forwarding (MAC address lookup).
```

---

## 6. Pod-to-Pod Across Nodes (Overlay)

```
SCENARIO: Pod A on Node 1 → Pod C on Node 2.
METHOD:   VXLAN overlay (used by Flannel, Calico VXLAN mode, Cilium VXLAN)

  Node 1 (10.0.1.10)                    Node 2 (10.0.1.20)
  ┌─────────────────────┐              ┌─────────────────────┐
  │ Pod A: 10.244.1.5   │              │ Pod C: 10.244.2.3   │
  │       │              │              │       ▲              │
  │    caliA / vethA     │              │    caliC / vethC     │
  │       │              │              │       │              │
  │  Host routing table  │              │  Host routing table  │
  │       │              │              │       ▲              │
  │  10.244.2.0/24 via   │              │  VXLAN decap         │
  │  VXLAN device        │              │       │              │
  │       │              │              │       │              │
  │  ┌────▼────┐         │              │  ┌────┴────┐         │
  │  │ vxlan.  │         │              │  │ vxlan.  │         │
  │  │ calico  │         │              │  │ calico  │         │
  │  └────┬────┘         │              │  └────▲────┘         │
  │       │ ENCAPSULATE  │              │       │ DECAPSULATE  │
  │  ┌────▼────┐         │              │  ┌────┴────┐         │
  │  │  eth0   │         │              │  │  eth0   │         │
  │  │10.0.1.10│─────────┼──── WIRE ────┼──│10.0.1.20│         │
  │  └─────────┘         │              │  └─────────┘         │
  └─────────────────────┘              └─────────────────────┘


VXLAN ENCAPSULATION:
════════════════════

  Original packet:
  ┌──────────────────────────────────┐
  │ IP: src=10.244.1.5 dst=10.244.2.3│
  │ DATA: "hello"                     │
  └──────────────────────────────────┘

  After VXLAN encapsulation (new outer headers added):
  ┌─────────────────────────────────────────────────────────────┐
  │ Outer Ethernet: src=MAC(node1) dst=MAC(node2)               │
  │ Outer IP:       src=10.0.1.10   dst=10.0.1.20               │
  │ Outer UDP:      src=random      dst=4789 (VXLAN port)       │
  │ VXLAN Header:   VNI=4096                                     │
  │ ┌──────────────────────────────────────────────────────┐    │
  │ │ Inner IP: src=10.244.1.5 dst=10.244.2.3              │    │
  │ │ DATA: "hello"                                         │    │
  │ └──────────────────────────────────────────────────────┘    │
  └─────────────────────────────────────────────────────────────┘

  On Node 2: VXLAN device strips outer headers → delivers inner packet.

OVERHEAD: ~50 bytes per packet (outer headers).
MTU must be reduced: 1500 - 50 = 1450 for inner packets.


STEP-BY-STEP PACKET FLOW:
══════════════════════════
  1. Pod A (10.244.1.5) sends to 10.244.2.3
  2. Pod A default route → via 169.254.1.1 → exits veth to host
  3. Host routing: 10.244.2.0/24 via vxlan.calico → onlink
  4. Kernel looks up FDB (forwarding database):
     10.244.2.3 → VTEP on Node 2 (10.0.1.20)
  5. Kernel encapsulates: original packet inside UDP:4789
     Outer IP: src=10.0.1.10, dst=10.0.1.20
  6. Packet travels over physical network (just regular UDP traffic)
  7. Node 2 eth0 receives → UDP:4789 → kernel sends to vxlan device
  8. VXLAN device decapsulates → inner packet: dst=10.244.2.3
  9. Host routing: 10.244.2.3 → dev caliC
  10. Packet enters Pod C via veth
```

---

## 7. Pod-to-Pod Across Nodes (Native Routing)

```
SCENARIO: Same as above, but using BGP / native routing (NO encapsulation).
METHOD:   Calico BGP mode, or Cilium native routing.

  The PHYSICAL NETWORK knows about pod CIDRs.
  Each node advertises its pod CIDR via BGP to the ToR switches / routers.

  Node 1 (10.0.1.10)                    Node 2 (10.0.1.20)
  pod CIDR: 10.244.1.0/24               pod CIDR: 10.244.2.0/24
  ┌─────────────────────┐              ┌─────────────────────┐
  │ Pod A: 10.244.1.5   │              │ Pod C: 10.244.2.3   │
  │       │              │              │       ▲              │
  │    caliA             │              │    caliC             │
  │       │              │              │       │              │
  │  Host routing:       │              │  Host routing:       │
  │  10.244.2.0/24 via   │              │  10.244.2.3 dev caliC│
  │    10.0.1.20         │              │                      │
  │       │              │              │       ▲              │
  │  ┌────▼────┐         │              │  ┌────┴────┐         │
  │  │  eth0   │─────────┼──── WIRE ────┼──│  eth0   │         │
  │  │10.0.1.10│         │              │  │10.0.1.20│         │
  │  └─────────┘         │              │  └─────────┘         │
  └─────────────────────┘              └─────────────────────┘

  PACKET ON THE WIRE (no encapsulation!):
  ┌──────────────────────────────────┐
  │ IP: src=10.244.1.5 dst=10.244.2.3│
  │ DATA: "hello"                     │
  └──────────────────────────────────┘

  The PHYSICAL ROUTER between nodes knows:
    10.244.1.0/24 → next-hop 10.0.1.10  (learned via BGP from Node 1)
    10.244.2.0/24 → next-hop 10.0.1.20  (learned via BGP from Node 2)


ADVANTAGES over VXLAN:
  ✓ No encapsulation overhead (full 1500 MTU)
  ✓ Lower latency (fewer copies, no encap/decap)
  ✓ Visible to network tools (real source/dest IPs on wire)
  ✓ Hardware offloading works naturally

REQUIREMENTS:
  ✗ Network infrastructure must support BGP
  ✗ Pod CIDRs must be routable (no IP conflicts)
  ✗ More complex to set up with physical switches
```

---

## 8. Pod-to-Service (ClusterIP)

```
SCENARIO: Pod A → Service "my-svc" (ClusterIP: 10.96.0.100, port 80)
          Service has endpoints: Pod X (10.244.1.5:8080), Pod Y (10.244.2.3:8080)

═══════════════════════════════════════════════════════════════════
  WITH IPTABLES (kube-proxy iptables mode):
═══════════════════════════════════════════════════════════════════

  Pod A sends: dst=10.96.0.100:80

  1. Packet exits Pod A via veth → enters host namespace
  2. PREROUTING chain → KUBE-SERVICES chain
  3. iptables matches: 10.96.0.100:80 → KUBE-SVC-XXXX chain
  4. KUBE-SVC-XXXX has probabilistic rules:
     - 50% → KUBE-SEP-AAAA (Pod X endpoint)
     - 50% → KUBE-SEP-BBBB (Pod Y endpoint)
  5. Selected KUBE-SEP rule does DNAT:
     dst 10.96.0.100:80 → 10.244.2.3:8080  (rewritten!)
  6. Packet continues through routing with NEW destination
  7. Normal pod-to-pod routing takes over (VXLAN or BGP)

  ┌────────┐    dst=10.96.0.100:80     ┌──────────────┐
  │ Pod A   │─────────────────────────→│ iptables      │
  └────────┘                           │ DNAT to       │
                                       │ 10.244.2.3:80 │
                                       └──────┬───────┘
                                              │
                                    dst=10.244.2.3:8080
                                              │
                                       ┌──────▼───────┐
                                       │ Pod Y         │
                                       │ 10.244.2.3   │
                                       └──────────────┘

  Return path: Pod Y → Pod A
  SNAT/conntrack ensures reply goes back correctly.


═══════════════════════════════════════════════════════════════════
  WITH eBPF (Cilium — replaces kube-proxy entirely):
═══════════════════════════════════════════════════════════════════

  1. Packet exits Pod A via veth
  2. eBPF program attached to veth (TC or socket level) intercepts
  3. Looks up service 10.96.0.100:80 in eBPF map
  4. Finds endpoints: [10.244.1.5:8080, 10.244.2.3:8080]
  5. Selects one (Maglev consistent hashing / random)
  6. Rewrites packet headers IN-PLACE (DNAT)
  7. If same node → short-circuit directly to destination veth
     If different node → forward to tunnel/native route
  8. No iptables traversal at all!

  eBPF advantage: O(1) map lookup vs O(n) iptables chain walk.
  At 10,000 services, iptables has ~50,000 rules → SLOW.
  eBPF: still O(1) regardless of service count.
```

---

## 9. NodePort / LoadBalancer

```
═══════════════════════════════════════════════════════════════════
  NODEPORT (Service type: NodePort)
═══════════════════════════════════════════════════════════════════

  External client → Node 1:30080

  1. Packet arrives at Node 1's eth0, dst port = 30080
  2. iptables PREROUTING → KUBE-NODEPORTS chain
  3. DNAT: 10.0.1.10:30080 → 10.244.2.3:8080 (selected pod)
  4. If pod is on ANOTHER node:
     - SNAT: change source to node 1's IP (so return path comes back here)
     - Forward to Node 2 via normal routing
     - Node 2 delivers to pod
     - Reply goes back to Node 1 → Node 1 undoes SNAT → reply to client

  Client ──→ Node1:30080 ──DNAT──→ Pod on Node2
    ▲                                    │
    └────────────── SNAT ────────────────┘
                  (return path)

  externalTrafficPolicy: Local
    → Skip SNAT, only route to pods on THIS node
    → Preserves client source IP
    → But uneven load distribution


═══════════════════════════════════════════════════════════════════
  LOADBALANCER (cloud or MetalLB)
═══════════════════════════════════════════════════════════════════

  External IP (e.g., 203.0.113.50) → cloud LB → NodePort → Pod

  Cloud LB distributes across nodes → each node does DNAT to pod.
  MetalLB: announces external IP via ARP (L2) or BGP (L3).
```

---

## 10. Ingress Packet Flow

```
  Client → DNS → 203.0.113.50 (LoadBalancer IP)
    │
    ▼
  Cloud Load Balancer (or MetalLB)
    │
    ├──→ Node 1:443 (NodePort)
    │       │
    │       ▼
    │    iptables DNAT → Ingress Controller Pod (e.g., nginx 10.244.1.10:443)
    │       │
    │       ▼
    │    Ingress Controller reads:
    │      Host: api.example.com
    │      Path: /users
    │    Matches Ingress rule → backend Service: user-svc:80
    │       │
    │       ▼
    │    Ingress Controller makes NEW request to user-svc ClusterIP
    │    (or directly to pod endpoint IPs)
    │       │
    │       ▼
    │    Pod (10.244.2.5:8080) responds
    │       │
    │       ▼
    │    Ingress Controller sends response back to client
    │
    ▼
  Client receives response

  KEY: Ingress Controller is ITSELF a pod.
  It's a reverse proxy (nginx/envoy/traefik) running inside the cluster.
  Traffic hits it via NodePort/LoadBalancer,
  then it proxies internally to backend services.
  
  With Istio: Envoy sidecars handle this — mesh routing, not Ingress rules.
```

---

## 11. Pod-to-External (Egress)

```
  Pod (10.244.1.5) → 8.8.8.8 (external DNS server)

  1. Pod sends: src=10.244.1.5, dst=8.8.8.8
  2. Packet exits veth → host namespace
  3. Host routing: 8.8.8.8 → via default gateway → eth0
  4. iptables POSTROUTING chain:
     MASQUERADE rule: if src=10.244.0.0/16 and outgoing iface=eth0
     → SNAT: rewrite src from 10.244.1.5 to 10.0.1.10 (node IP)
  5. Packet leaves node with src=10.0.1.10, dst=8.8.8.8
  6. External server replies to 10.0.1.10
  7. Node receives reply → conntrack matches → reverse SNAT
     → rewrite dst from 10.0.1.10 to 10.244.1.5
  8. Route to Pod A via veth

  WHY SNAT?
  External networks don't know about 10.244.x.x pod CIDRs.
  They can only route back to node IPs (10.0.1.x).
  Without SNAT, the reply packet would be unroutable.

  iptables rule (installed by most CNIs):
  -A POSTROUTING -s 10.244.0.0/16 ! -d 10.244.0.0/16 -j MASQUERADE
```

---

# Part III — Routing Tables vs eBPF

---

## 12. Traditional Linux Networking Stack

```
  PACKET INGRESS (receiving):
  ═══════════════════════════

  NIC receives packet
    │
    ▼
  Driver → ring buffer → NAPI poll
    │
    ▼
  sk_buff allocated (socket buffer — THE core data structure)
    │
    ▼
  ┌──────────────────────────────────────────────┐
  │              NETFILTER HOOKS                  │
  │                                               │
  │  NF_INET_PRE_ROUTING    ← PREROUTING chain   │
  │         │                                     │
  │    Routing decision                           │
  │    ┌────┴────┐                                │
  │    │         │                                │
  │  LOCAL?    FORWARD?                           │
  │    │         │                                │
  │  NF_INET_   NF_INET_FORWARD  ← FORWARD chain │
  │  LOCAL_IN       │                             │
  │    │        NF_INET_POST_ROUTING              │
  │    ▼            │                             │
  │  Transport      ▼                             │
  │  (TCP/UDP)   Send out                         │
  │                                               │
  └──────────────────────────────────────────────┘

  Each hook point = chain of rules to evaluate.
  More rules = more latency per packet.

  PACKET EGRESS (sending):
  ═════════════════════════

  Application → socket → Transport (TCP/UDP)
    │
    ▼
  NF_INET_LOCAL_OUT    ← OUTPUT chain
    │
    ▼
  Routing decision
    │
    ▼
  NF_INET_POST_ROUTING ← POSTROUTING chain (NAT/MASQUERADE)
    │
    ▼
  Device queue → NIC driver → wire
```

---

## 13. iptables / netfilter

```
kube-proxy (iptables mode) programs these chains:

  PREROUTING
    └─ KUBE-SERVICES
         ├─ match 10.96.0.100:80 → KUBE-SVC-XXXX
         │    ├─ 33% → KUBE-SEP-AAA (DNAT → 10.244.1.5:8080)
         │    ├─ 33% → KUBE-SEP-BBB (DNAT → 10.244.2.3:8080)
         │    └─ 34% → KUBE-SEP-CCC (DNAT → 10.244.3.7:8080)
         │
         ├─ match 10.96.0.200:443 → KUBE-SVC-YYYY
         │    └─ ...
         └─ ...

  FOR 10,000 SERVICES × 3 ENDPOINTS EACH:
  ═══════════════════════════════════════════
  ~30,000 KUBE-SEP rules
  ~10,000 KUBE-SVC rules
  ~10,000 KUBE-SERVICES match rules
  = ~50,000+ iptables rules

  EVERY PACKET walks these chains linearly (O(n)).
  Rule update = full table rewrite (atomic swap, but slow to build).

  PROBLEMS AT SCALE:
  ┌────────────────────────────────────────────────────────────┐
  │ • 50,000 rules → each packet walks hundreds of rules       │
  │ • Rule programming: O(n) to rebuild, can take 5-10 seconds │
  │ • CPU overhead: significant with high packet rates         │
  │ • conntrack table: can overflow under high connection rates │
  │ • Hard to debug: iptables -L output is unreadable          │
  └────────────────────────────────────────────────────────────┘
```

---

## 14. IPVS Mode

```
kube-proxy IPVS mode: uses Linux IPVS (IP Virtual Server) kernel module.

IPVS is a DEDICATED L4 load balancer in the kernel.
Uses hash tables internally → O(1) lookup regardless of service count.

  PREROUTING
    └─ KUBE-SERVICES (minimal iptables — just marks traffic)
         └─ Traffic hits IPVS virtual server
              └─ Hash lookup → select real server
              └─ DNAT in kernel space

  IPVS ALGORITHMS:
  ┌──────────────────────────────────────────────┐
  │ rr    — Round Robin                           │
  │ lc    — Least Connections                     │
  │ dh    — Destination Hashing                   │
  │ sh    — Source Hashing (session affinity)      │
  │ sed   — Shortest Expected Delay               │
  │ nq    — Never Queue                           │
  └──────────────────────────────────────────────┘

  BETTER THAN IPTABLES:
  ✓ O(1) lookup
  ✓ Multiple LB algorithms
  ✓ Handles 100k+ services efficiently
  ✗ Still needs some iptables rules for SNAT/masquerade
  ✗ Less flexible than eBPF
```

---

## 15. What Is eBPF? (From Zero)

```
eBPF = extended Berkeley Packet Filter

WHAT IS IT?
═══════════
  A technology that lets you run SANDBOXED PROGRAMS inside the LINUX KERNEL
  without modifying kernel source code or loading kernel modules.

  Think of it as: "JavaScript for the Linux kernel"
  Just as JavaScript lets you extend a browser without modifying the browser
  source code, eBPF lets you extend the kernel without recompiling it.

HISTORY:
════════
  1992: BPF created (Berkeley Packet Filter) — for tcpdump packet filtering
  2014: eBPF introduced in Linux 3.18 — "extended" BPF
        Not just filtering anymore — programmable kernel hooks
  2016: XDP added — fastest possible packet processing
  2018: Cilium 1.0 — first CNI to use eBPF for Kubernetes networking
  2020: eBPF Foundation formed (Linux Foundation)
  Today: Used by Cilium, Calico eBPF, Falco, Pixie, Tetragon, Katran

HOW IT WORKS (simplified):
══════════════════════════

  ┌─────────────────────────────────────────────────────────────┐
  │  USER SPACE                                                  │
  │                                                              │
  │  1. Write eBPF program (C code, or generated)               │
  │  2. Compile to eBPF bytecode (LLVM/clang)                   │
  │  3. Load into kernel via bpf() syscall                       │
  │                                                              │
  │     ┌────────────┐     bpf() syscall     ┌────────────────┐ │
  │     │ Go/C user  │────────────────────────│ KERNEL         │ │
  │     │ program    │                        │                │ │
  │     └────────────┘                        │  ┌──────────┐ │ │
  │                                           │  │ VERIFIER │ │ │
  │                                           │  │ checks:  │ │ │
  │                                           │  │ • safety │ │ │
  │                                           │  │ • bounds │ │ │
  │                                           │  │ • no inf │ │ │
  │                                           │  │   loops  │ │ │
  │                                           │  └────┬─────┘ │ │
  │                                           │       │ OK    │ │
  │                                           │  ┌────▼─────┐ │ │
  │                                           │  │ JIT      │ │ │
  │                                           │  │ compiler │ │ │
  │                                           │  │ → native │ │ │
  │                                           │  │   x86    │ │ │
  │                                           │  └────┬─────┘ │ │
  │                                           │       │       │ │
  │                                           │  ┌────▼─────┐ │ │
  │                                           │  │ ATTACH   │ │ │
  │                                           │  │ to hook: │ │ │
  │                                           │  │ • XDP    │ │ │
  │                                           │  │ • TC     │ │ │
  │                                           │  │ • socket │ │ │
  │                                           │  │ • kprobe │ │ │
  │                                           │  └──────────┘ │ │
  │                                           └────────────────┘ │
  └─────────────────────────────────────────────────────────────┘

  SAFETY GUARANTEES:
  ══════════════════
  The VERIFIER ensures every eBPF program:
  • Terminates (no infinite loops — bounded loop count)
  • Never accesses invalid memory
  • Never dereferences null pointers
  • Uses only allowed kernel helper functions
  • Has bounded stack usage (512 bytes)
  • Has limited instruction count (1M verified instructions)

  If verification FAILS → program is REJECTED, never runs.
  This is why eBPF is safe to run in production kernels.
```

---

## 16. eBPF Architecture Deep Dive

```
eBPF VIRTUAL MACHINE:
═════════════════════
  11 registers: r0-r10
  r0  = return value
  r1  = first argument (context pointer)
  r2-r5 = function arguments
  r6-r9 = callee-saved
  r10 = read-only frame pointer (stack)

  64-bit registers, 512-byte stack.
  Instructions: load, store, arithmetic, jump, call.

  After verification → JIT-compiled to native x86/ARM instructions.
  Runs at NATIVE SPEED (not interpreted).


eBPF HOOK POINTS IN THE KERNEL:
═══════════════════════════════

  ┌─────────────────────────────────────────────────────────────┐
  │                                                              │
  │  NIC                                                         │
  │   │                                                          │
  │   ▼                                                          │
  │  ┌─────┐   Earliest possible hook. Runs BEFORE sk_buff      │
  │  │ XDP │   allocation. Can DROP/PASS/REDIRECT/TX.            │
  │  └──┬──┘   Used for: DDoS mitigation, load balancing.       │
  │     │                                                        │
  │     ▼                                                        │
  │  sk_buff created                                             │
  │     │                                                        │
  │  ┌──▼──┐   Traffic Control hook. Full sk_buff access.        │
  │  │ TC  │   Can modify headers, redirect, drop.               │
  │  │ingrs│   Used for: CNI packet processing, policy.          │
  │  └──┬──┘                                                     │
  │     │                                                        │
  │  netfilter / routing                                         │
  │     │                                                        │
  │  ┌──▼──┐                                                     │
  │  │ TC  │   Egress TC hook.                                   │
  │  │ egrs│   Used for: NAT, encapsulation, marking.            │
  │  └──┬──┘                                                     │
  │     │                                                        │
  │     ▼                                                        │
  │  NIC TX                                                      │
  │                                                              │
  │  ALSO:                                                       │
  │  cgroup/connect   — intercept connect() syscall              │
  │  cgroup/bind      — intercept bind() syscall                 │
  │  cgroup/sendmsg   — intercept UDP sendmsg                    │
  │  sk_msg           — intercept socket-level messages          │
  │  kprobe/kretprobe — trace any kernel function                │
  │  tracepoint       — static kernel trace points               │
  │  socket_filter    — classic packet filtering                 │
  │                                                              │
  └─────────────────────────────────────────────────────────────┘
```

---

## 17. eBPF Program Types for Networking

```
┌──────────────────┬──────────────────────────────────────────────────────────┐
│ Type              │ Use Case                                                 │
├──────────────────┼──────────────────────────────────────────────────────────┤
│ BPF_PROG_TYPE_XDP│ Fastest path. Runs at driver level.                      │
│                   │ Actions: XDP_DROP, XDP_PASS, XDP_TX, XDP_REDIRECT       │
│                   │ Use: DDoS filter, L4 load balancer (Facebook Katran)    │
│                   │ No sk_buff — works with raw xdp_md (packet pointer)     │
├──────────────────┼──────────────────────────────────────────────────────────┤
│ BPF_PROG_TYPE_   │ Traffic Control. Has full sk_buff.                       │
│ SCHED_CLS        │ Can modify packet, redirect between interfaces.          │
│                   │ Actions: TC_ACT_OK, TC_ACT_SHOT, TC_ACT_REDIRECT       │
│                   │ Use: Cilium CNI datapath, service DNAT, policy          │
├──────────────────┼──────────────────────────────────────────────────────────┤
│ BPF_PROG_TYPE_   │ Intercept connect()/sendmsg() at SOCKET level.          │
│ CGROUP_SOCK_ADDR │ Can rewrite destination before packet is even created!   │
│                   │ Use: Cilium service handling — rewrite ClusterIP to     │
│                   │ pod IP at socket level → no DNAT needed, no conntrack! │
├──────────────────┼──────────────────────────────────────────────────────────┤
│ BPF_PROG_TYPE_   │ Intercept messages between sockets.                     │
│ SK_MSG           │ Can redirect between sockets directly (kernel bypass).  │
│                   │ Use: pod-to-pod on same node without touching network   │
│                   │ stack at all (socket-level short-circuit).              │
├──────────────────┼──────────────────────────────────────────────────────────┤
│ BPF_PROG_TYPE_   │ Socket lookup helper — find which socket owns traffic.  │
│ SK_LOOKUP        │ Use: NodePort handling without iptables.                 │
└──────────────────┴──────────────────────────────────────────────────────────┘
```

---

## 18. eBPF Maps

```
eBPF MAPS = shared data structures between:
  • eBPF programs (kernel space)
  • User-space programs (Go/C that loaded the eBPF)
  • Multiple eBPF programs

TYPES:
┌────────────────────┬──────────────────────────────────────────────────┐
│ Map Type            │ Use Case                                         │
├────────────────────┼──────────────────────────────────────────────────┤
│ BPF_MAP_TYPE_HASH  │ Key-value hash table. O(1) lookup.               │
│                     │ Use: service → endpoints mapping                 │
│                     │      conntrack table                             │
│                     │      policy rules                                │
├────────────────────┼──────────────────────────────────────────────────┤
│ BPF_MAP_TYPE_ARRAY │ Fixed-size array. Index-based O(1) access.       │
│                     │ Use: per-CPU counters, configuration             │
├────────────────────┼──────────────────────────────────────────────────┤
│ BPF_MAP_TYPE_LRU   │ LRU hash — auto-evicts old entries.              │
│                     │ Use: connection tracking (bounded memory)        │
├────────────────────┼──────────────────────────────────────────────────┤
│ BPF_MAP_TYPE_      │ Longest-prefix match trie.                       │
│ LPM_TRIE           │ Use: CIDR-based routing / policy lookup          │
│                     │      10.244.0.0/16 → action                     │
├────────────────────┼──────────────────────────────────────────────────┤
│ BPF_MAP_TYPE_      │ Redirect target map.                             │
│ DEVMAP / CPUMAP    │ Use: XDP redirect to another NIC or CPU          │
├────────────────────┼──────────────────────────────────────────────────┤
│ BPF_MAP_TYPE_      │ Ring buffer for events.                          │
│ RINGBUF            │ Use: send events to user-space (observability)   │
├────────────────────┼──────────────────────────────────────────────────┤
│ BPF_MAP_TYPE_      │ Socket map.                                      │
│ SOCKMAP / SOCKHASH │ Use: socket-level redirect (sk_msg programs)     │
└────────────────────┴──────────────────────────────────────────────────┘

EXAMPLE: Cilium's service map

  Map: cilium_lb4_services_v2
  Key:   { ip: 10.96.0.100, port: 80, proto: TCP }
  Value: { count: 3, backend_slot: ... }

  Map: cilium_lb4_backends_v2
  Key:   { backend_id: 1 }
  Value: { ip: 10.244.1.5, port: 8080 }

  O(1) lookup → no chain walking like iptables!
```

---

## 19. eBPF vs iptables

```
┌────────────────────────┬───────────────────────┬──────────────────────────┐
│ Aspect                  │ iptables               │ eBPF                     │
├────────────────────────┼───────────────────────┼──────────────────────────┤
│ Lookup complexity       │ O(n) linear chains     │ O(1) hash map            │
│ 10k services latency    │ ~5ms per packet        │ ~50μs per packet         │
│ Rule update             │ Rebuild all rules      │ Update single map entry  │
│ Update time (10k svcs)  │ 5-30 seconds           │ Microseconds             │
│ Conntrack              │ Required (nf_conntrack)│ Optional (custom CT)     │
│ Packet path            │ Full netfilter stack   │ Short-circuit possible   │
│ Socket-level service   │ Not possible           │ Rewrite at connect()     │
│ Same-node pod shortcut │ Bridge/route           │ Socket redirect (no NIC) │
│ Observability          │ iptables -L (painful)  │ bpftool, Hubble         │
│ Debugging              │ Hard                   │ bpf_trace_printk, maps  │
│ Kernel version needed  │ Any                    │ 4.19+ (5.10+ ideal)      │
│ CPU overhead at scale  │ HIGH                   │ LOW                      │
│ Maturity               │ 25+ years              │ ~10 years               │
└────────────────────────┴───────────────────────┴──────────────────────────┘
```

---

## 20. Calico Implementation

```
CALICO NETWORKING — TWO MODES:
══════════════════════════════

MODE 1: iptables dataplane (default)
  • veth pairs per pod (no bridge — L3 routed)
  • Proxy ARP: host answers ARP for 169.254.1.1
  • Per-pod routing: ip route add <pod-ip> dev caliXXX
  • Cross-node: BGP (BIRD daemon) or VXLAN
  • Network policy: iptables rules on caliXXX interfaces
  • kube-proxy: iptables or IPVS (standard)

MODE 2: eBPF dataplane (Calico 3.13+)
  • Same veth setup
  • Replaces kube-proxy entirely
  • TC eBPF programs on veth interfaces
  • Service load balancing via eBPF maps
  • Network policy via eBPF instead of iptables
  • conntrack via eBPF maps (not nf_conntrack)
  • Preserves source IP for NodePort (no SNAT needed)

CALICO COMPONENTS:
┌──────────────────┬──────────────────────────────────────────┐
│ calico-node       │ DaemonSet on every node. Contains:       │
│                   │  • Felix: programs routes + iptables/eBPF│
│                   │  • BIRD: BGP daemon (route advertisement)│
│                   │  • confd: config watcher                 │
├──────────────────┼──────────────────────────────────────────┤
│ calico-kube-      │ Deployment. Handles:                     │
│ controllers       │  • Kubernetes → Calico datastore sync    │
│                   │  • NetworkPolicy → Calico policy sync    │
├──────────────────┼──────────────────────────────────────────┤
│ calico-apiserver  │ Optional. Calico-specific CRDs.          │
├──────────────────┼──────────────────────────────────────────┤
│ calico-typha      │ Optional. Caches datastore watches.      │
│                   │ Reduces etcd/API server load at scale.   │
└──────────────────┴──────────────────────────────────────────┘

CALICO IPAM:
  Allocates IPs from configured IP pools.
  Each node gets a /26 (64 IPs) block by default.
  Block affinity: tries to keep a node's pods in one CIDR block
  → fewer routes advertised via BGP.
```

---

## 21. Cilium Implementation

```
CILIUM = eBPF-NATIVE CNI (designed from ground up for eBPF).

  ┌─────────────────────────────────────────────────────────────────┐
  │                     CILIUM ARCHITECTURE                          │
  │                                                                  │
  │  ┌──────────┐      ┌──────────┐      ┌──────────┐              │
  │  │  Pod A    │      │  Pod B    │      │  Pod C    │              │
  │  │  eth0     │      │  eth0     │      │  eth0     │              │
  │  └────┬─────┘      └────┬─────┘      └────┬─────┘              │
  │       │ veth             │ veth             │ veth               │
  │  lxcA │            lxcB │            lxcC │                     │
  │   ┌───▼───┐         ┌───▼───┐         ┌───▼───┐                │
  │   │TC eBPF│         │TC eBPF│         │TC eBPF│                │
  │   │ingress│         │ingress│         │ingress│                │
  │   └───┬───┘         └───┬───┘         └───┬───┘                │
  │       │                  │                  │                    │
  │  ┌────▼──────────────────▼──────────────────▼────┐              │
  │  │              cilium_host                       │              │
  │  │         (virtual interface)                    │              │
  │  │    ┌─────────────────────────────────┐         │              │
  │  │    │  eBPF programs + maps:          │         │              │
  │  │    │  • Service LB (replaces kproxy) │         │              │
  │  │    │  • Network Policy enforcement   │         │              │
  │  │    │  • Conntrack (eBPF-based)       │         │              │
  │  │    │  • NAT table                    │         │              │
  │  │    │  • Identity-based security      │         │              │
  │  │    └─────────────────────────────────┘         │              │
  │  └───────────────────┬───────────────────────────┘              │
  │                      │                                           │
  │               ┌──────▼──────┐                                    │
  │               │   eth0      │                                    │
  │               │  (+ XDP)    │  ← XDP for NodePort fast path    │
  │               └─────────────┘                                    │
  └─────────────────────────────────────────────────────────────────┘

CILIUM SERVICE HANDLING (replacing kube-proxy):
═══════════════════════════════════════════════

  SOCKET LEVEL (connect4/connect6):
  When a pod calls connect() to ClusterIP 10.96.0.100:80:
  1. cgroup/connect4 eBPF program intercepts the syscall
  2. Looks up service in BPF map → finds backend 10.244.2.3:8080
  3. Rewrites destination address at SOCKET level
  4. The actual packet is created with dst=10.244.2.3:8080
  5. No DNAT needed! No conntrack entry needed!
  6. Pod thinks it's talking to the ClusterIP, but packets go directly

  This is THE most efficient service handling possible:
  • No per-packet rewriting
  • No conntrack entries
  • Decision made ONCE at connect time, not per-packet

  SAME-NODE OPTIMIZATION (socket-level redirect):
  Pod A → Pod B (both on same node):
  1. Pod A sends via socket
  2. sk_msg eBPF program intercepts
  3. Looks up destination in sockmap
  4. Redirects message directly to Pod B's socket
  5. ZERO network stack traversal! Kernel-level memcpy.


CILIUM IDENTITY-BASED POLICY:
══════════════════════════════
  Traditional CNI: policy based on IP addresses.
  Cilium: policy based on IDENTITY (label-based).

  Each unique set of Kubernetes labels → numeric identity.
  Identities stored in eBPF map.
  Policy: "identity 42 can talk to identity 99 on port 80"
  No IP tracking needed → works across pod restarts.

CILIUM COMPONENTS:
┌──────────────────┬──────────────────────────────────────────┐
│ cilium-agent      │ DaemonSet. Programs eBPF, manages IPs.  │
│ cilium-operator   │ Deployment. CRD management, IPAM.       │
│ Hubble            │ Observability. Network flow visibility.  │
│ Hubble Relay      │ Aggregates Hubble data across nodes.     │
│ Hubble UI         │ Web UI for network visualization.        │
└──────────────────┴──────────────────────────────────────────┘
```

---

# Part IV — BGP (Border Gateway Protocol)

---

## 22. What Is BGP?

```
BGP = Border Gateway Protocol
THE routing protocol of the INTERNET.
Every time you visit a website, BGP made it possible.

ANALOGY:
════════
  Imagine the internet as a world map.
  Each country = an AUTONOMOUS SYSTEM (AS).
  BGP = the postal agreement between countries about how to route mail.

  "If you want to reach Japan (AS 2914), send your packets to me,
   I know the way. It'll take 3 hops through these countries."

  Each country (AS) tells its neighbors:
  "I can reach these address ranges (prefixes). Here's the path."

BGP BASICS:
═══════════
  • BGP is a PATH-VECTOR protocol (unlike OSPF which is link-state)
  • Runs over TCP port 179
  • Exchanges PREFIXES (IP ranges) between PEERS (neighbors)
  • Each route includes the AS-PATH (sequence of ASes to traverse)
  • The LONGEST PREFIX match wins for routing decisions
  • Used for both internet routing AND data center routing
  
  In Kubernetes:
  BGP advertises POD CIDRs to the physical network,
  so the network knows how to reach pods WITHOUT overlays.
```

---

## 23. BGP Fundamentals

```
AUTONOMOUS SYSTEM (AS):
═══════════════════════
  A network under one administrative domain.
  Each AS has a unique AS Number (ASN): 1-65535 (16-bit) or up to 4B (32-bit).
  Private ASNs: 64512-65534 (used in Kubernetes/data center).

  Examples:
  AS 15169 = Google
  AS 16509 = Amazon
  AS 64512 = your Kubernetes node (private)

PREFIX:
═══════
  An IP range that an AS can reach.
  10.244.1.0/24 = "I can reach all IPs from 10.244.1.0 to 10.244.1.255"

PEER:
═════
  Two BGP speakers (routers) that exchange routing information.
  Peering requires EXPLICIT configuration on both sides.

  Node 1 (AS 64512) ←── BGP session ──→ ToR Switch (AS 64500)

BGP UPDATE MESSAGE:
═══════════════════
  "I (AS 64512) can reach 10.244.1.0/24 via next-hop 10.0.1.10"

  Fields:
  • NLRI (Network Layer Reachability Info): the prefix (10.244.1.0/24)
  • AS-PATH: [64512] (just me) or [64512, 64500, 64501] (multi-hop)
  • NEXT-HOP: 10.0.1.10 (where to send packets)
  • LOCAL-PREF: preference value (higher = preferred)
  • MED: metric from neighbor (lower = preferred)
  • COMMUNITY: tags for policy (e.g., "no-export")

BGP FINITE STATE MACHINE:
══════════════════════════
  Idle → Connect → OpenSent → OpenConfirm → Established
  
  Idle:        Not started
  Connect:     TCP connection attempt to port 179
  OpenSent:    OPEN message sent
  OpenConfirm: OPEN received, parameters agreed
  Established: Routes being exchanged ← the goal!
```

---

## 24. iBGP vs eBGP

```
eBGP (External BGP):
════════════════════
  Between DIFFERENT Autonomous Systems.
  AS 64512 (Node) ← eBGP → AS 64500 (ToR Switch)

  • TTL = 1 (directly connected by default)
  • AS-PATH is prepended with local ASN
  • Routes learned via eBGP preferred over iBGP

iBGP (Internal BGP):
════════════════════
  Between routers in the SAME Autonomous System.
  Node 1 (AS 64512) ← iBGP → Node 2 (AS 64512)

  • TTL = 255 (multi-hop allowed within same AS)
  • AS-PATH NOT modified (same AS)
  • SPLIT HORIZON RULE: routes learned from iBGP peer
    are NOT re-advertised to other iBGP peers!
    → Requires FULL MESH or ROUTE REFLECTOR.

  ┌──────────────────────────────────────────────────────┐
  │  FULL MESH (3 nodes = 3 peering sessions):           │
  │                                                       │
  │  Node1 ←──── iBGP ────→ Node2                        │
  │    │                       │                          │
  │    └──── iBGP ──── Node3 ──┘                          │
  │                                                       │
  │  For N nodes: N*(N-1)/2 sessions                      │
  │  100 nodes = 4,950 sessions → doesn't scale!         │
  └──────────────────────────────────────────────────────┘

  ┌──────────────────────────────────────────────────────┐
  │  ROUTE REFLECTOR (scales better):                    │
  │                                                       │
  │            ┌─────────────────┐                        │
  │  Node1 ───→│ Route Reflector │←─── Node3              │
  │  Node2 ───→│ (reflects to   │←─── Node4              │
  │  Node5 ───→│  all clients)  │←─── Node6              │
  │            └─────────────────┘                        │
  │                                                       │
  │  For N nodes: N sessions (to the RR)                  │
  │  100 nodes = 100 sessions → scales!                   │
  └──────────────────────────────────────────────────────┘

IN KUBERNETES:
  Calico nodes = iBGP peers (same AS)
  Calico + ToR = eBGP (different ASes)
  Default: full mesh iBGP (works for <100 nodes)
  Scale: use Route Reflectors (dedicated nodes or ToR switches)
```

---

## 25. BGP Route Selection

```
When multiple paths exist to the same prefix, BGP picks ONE.

SELECTION ALGORITHM (in order — first decisive rule wins):
═══════════════════════════════════════════════════════════

  1. Highest LOCAL-PREF            (prefer this path — admin preference)
  2. Shortest AS-PATH              (fewer hops = better)
  3. Lowest ORIGIN type            (IGP < EGP < INCOMPLETE)
  4. Lowest MED                    (metric from neighbor)
  5. eBGP over iBGP                (external routes preferred)
  6. Lowest IGP metric to next-hop (closest next-hop)
  7. Oldest route                  (stability)
  8. Lowest router ID              (tie-breaker)

EXAMPLE IN KUBERNETES:
  Node 1 advertises: 10.244.1.0/24 via AS-PATH [64512]
  Node 2 advertises: 10.244.2.0/24 via AS-PATH [64512]
  
  ToR switch learns both → installs routes → forwards correctly.
  
  If Node 1 goes down → BGP WITHDRAW message → route removed.
  Traffic to 10.244.1.0/24 stops being forwarded to dead node.
  Kubernetes reschedules pods → new node advertises new routes.
```

---

## 26. BGP in Kubernetes

```
TWO MAIN USE CASES:

1. POD ROUTING (Calico BGP mode):
   Nodes advertise pod CIDRs to physical network.
   Eliminates VXLAN overlay → native routing → better performance.

   Node 1 ──BGP──→ ToR Switch: "10.244.1.0/24 via me (10.0.1.10)"
   Node 2 ──BGP──→ ToR Switch: "10.244.2.0/24 via me (10.0.1.20)"

   ToR switch installs:
     10.244.1.0/24 → next-hop 10.0.1.10
     10.244.2.0/24 → next-hop 10.0.1.20

   Cross-node pod traffic goes through ToR — no tunnel.

2. SERVICE EXTERNAL IP (MetalLB / Calico):
   Advertise LoadBalancer service IPs via BGP.
   External routers learn where to send traffic.

   MetalLB speaker ──BGP──→ Router: "203.0.113.50/32 via me"

   Router installs route → traffic reaches node → kube-proxy/eBPF
   does DNAT to pod.

   Multi-node announcement → ECMP (Equal-Cost Multi-Path)
   → router load-balances across multiple nodes.

  ┌─────────────────────────────────────────────────────────┐
  │  EXTERNAL CLIENT                                         │
  │       │                                                  │
  │       ▼                                                  │
  │  ┌─────────┐                                             │
  │  │ ROUTER  │  has route: 203.0.113.50 → ECMP {node1,2}  │
  │  └────┬────┘                                             │
  │    ┌──┴──┐                                               │
  │    │     │                                               │
  │  Node1  Node2    (both announce 203.0.113.50 via BGP)    │
  │    │     │                                               │
  │  Pod A  Pod B    (service endpoints)                     │
  └─────────────────────────────────────────────────────────┘
```

---

## 27. Calico BGP Peering Configuration

```yaml
# ── BGP Configuration (global) ──────────────────────────
apiVersion: projectcalico.org/v3
kind: BGPConfiguration
metadata:
  name: default
spec:
  logSeverityScreen: Info
  nodeToNodeMeshEnabled: true     # full mesh iBGP between all nodes
  asNumber: 64512                  # AS number for all Calico nodes

---
# ── Peer with ToR switch (eBGP) ─────────────────────────
apiVersion: projectcalico.org/v3
kind: BGPPeer
metadata:
  name: tor-switch-rack1
spec:
  peerIP: 10.0.1.1                 # ToR switch IP
  asNumber: 64500                   # ToR's AS (different = eBGP)
  nodeSelector: rack == "rack1"     # only nodes in rack1

---
# ── IP Pool ─────────────────────────────────────────────
apiVersion: projectcalico.org/v3
kind: IPPool
metadata:
  name: default-pool
spec:
  cidr: 10.244.0.0/16
  encapsulation: None              # NO VXLAN, use BGP native routing
  natOutgoing: true                # SNAT for external traffic
  blockSize: 26                    # /26 = 64 IPs per node block
```

```bash
# Check BGP peering status
calicoctl node status

# Output:
# IPv4 BGP status
# +--------------+-------------------+-------+----------+-------------+
# | PEER ADDRESS | PEER TYPE         | STATE | SINCE    | INFO        |
# +--------------+-------------------+-------+----------+-------------+
# | 10.0.1.20    | node-to-node mesh | up    | 10:00:00 | Established |
# | 10.0.1.30    | node-to-node mesh | up    | 10:00:00 | Established |
# | 10.0.1.1     | global            | up    | 10:00:01 | Established |
# +--------------+-------------------+-------+----------+-------------+

# Check advertised routes
calicoctl get bgpconfig default -o yaml
ip route | grep bird    # routes installed by BIRD BGP daemon
```

---

## 28. Full Mesh vs Route Reflectors

```
FULL MESH (default — good for < 100 nodes):
═══════════════════════════════════════════
  Every node peers with every other node.
  Each node runs BIRD → speaks iBGP to all others.
  
  Advantage: Simple. No single point of failure.
  Disadvantage: N² sessions. 100 nodes = 4,950 sessions.

ROUTE REFLECTOR (scale to 1000+ nodes):
═══════════════════════════════════════
  Disable node-to-node mesh.
  Designate 2-3 nodes as Route Reflectors.
  All other nodes peer ONLY with Route Reflectors.
  RR re-advertises routes to all clients.
```

```yaml
# Disable full mesh
apiVersion: projectcalico.org/v3
kind: BGPConfiguration
metadata:
  name: default
spec:
  nodeToNodeMeshEnabled: false     # ← turn off mesh
  asNumber: 64512

---
# Configure Route Reflector nodes
# Label the nodes:
#   kubectl label node rr-node-1 route-reflector=true

# Route Reflector peering: clients → RR
apiVersion: projectcalico.org/v3
kind: BGPPeer
metadata:
  name: peer-to-rr
spec:
  nodeSelector: !has(route-reflector)     # non-RR nodes
  peerSelector: has(route-reflector)       # peer with RR nodes

---
# Route Reflector peering: RR → RR (mesh between RRs)
apiVersion: projectcalico.org/v3
kind: BGPPeer
metadata:
  name: rr-mesh
spec:
  nodeSelector: has(route-reflector)
  peerSelector: has(route-reflector)
```

```
  TOPOLOGY:
  
  ┌────────┐ ┌────────┐ ┌────────┐ ┌────────┐ ┌────────┐
  │Node 1  │ │Node 2  │ │Node 3  │ │Node 4  │ │Node 5  │
  │client  │ │client  │ │client  │ │client  │ │client  │
  └───┬────┘ └───┬────┘ └───┬────┘ └───┬────┘ └───┬────┘
      │          │          │          │          │
      └──────┬───┘          │          └───┬──────┘
             │              │              │
        ┌────▼────┐    ┌────▼────┐    ┌────▼────┐
        │ RR-1    │←──→│ RR-2    │←──→│ RR-3    │
        │(reflect)│    │(reflect)│    │(reflect)│
        └─────────┘    └─────────┘    └─────────┘
  
  5 nodes + 3 RRs = 5 + 3 = 8 sessions (vs 28 in full mesh)
  500 nodes + 3 RRs = 503 sessions (vs 124,750 in full mesh!)
```

---

# Part V — Writing eBPF Programs in Go

---

## 29. eBPF Development Ecosystem

```
DEVELOPMENT FLOW:
═════════════════

  ┌──────────────┐   clang -target bpf     ┌───────────────┐
  │ eBPF C code  │────────────────────────→│ .o ELF object │
  │ (kernel-side)│                          │ (BPF bytecode)│
  └──────────────┘                          └───────┬───────┘
                                                    │
  ┌──────────────┐   cilium/ebpf Go library         │
  │ Go program   │←────────────────────────────────┘
  │ (user-side)  │
  │ • Load .o    │
  │ • Attach     │
  │ • Read maps  │
  └──────────────┘

TWO PARTS TO EVERY eBPF PROGRAM:
  1. KERNEL-SIDE: Written in restricted C, compiled to BPF bytecode
  2. USER-SIDE:   Written in Go (or C/Rust/Python), loads and manages

GO LIBRARIES:
┌───────────────────┬──────────────────────────────────────────────┐
│ cilium/ebpf       │ Pure Go. Most popular. Used by Cilium itself.│
│                   │ bpf2go: auto-generates Go from C at build.   │
├───────────────────┼──────────────────────────────────────────────┤
│ aquasecurity/     │ libbpf-based Go bindings.                    │
│ libbpfgo          │ Requires CGo + libbpf C library.             │
├───────────────────┼──────────────────────────────────────────────┤
│ dropbox/goebpf    │ Simpler API, less feature-complete.          │
├───────────────────┼──────────────────────────────────────────────┤
│ iovisor/gobpf     │ BCC-based. Heavy dependency.                 │
└───────────────────┴──────────────────────────────────────────────┘

RECOMMENDATION: cilium/ebpf — pure Go, no CGo, production-proven.
```

---

## 30. Go eBPF Libraries (cilium/ebpf)

```
SETUP:
  go get github.com/cilium/ebpf
  go get github.com/cilium/ebpf/cmd/bpf2go

WORKFLOW WITH bpf2go:
═════════════════════

  1. Write eBPF C code: myprogram.c
  2. Add Go generate directive
  3. Run: go generate ./...
     → bpf2go compiles C to BPF → generates Go boilerplate
  4. In your Go code: load and attach

DIRECTORY STRUCTURE:
  myproject/
  ├── main.go           ← user-space Go program
  ├── bpf/
  │   └── xdp.c         ← kernel-side eBPF C program
  ├── xdp_bpfel.go      ← auto-generated by bpf2go (little-endian)
  ├── xdp_bpfel.o       ← compiled BPF bytecode
  ├── xdp_bpfeb.go      ← auto-generated by bpf2go (big-endian)
  └── go.mod
```

---

## 31. Hello World: First eBPF Program in Go

```c
// bpf/hello.c — kernel-side eBPF program
// This runs INSIDE the kernel.

//go:build ignore

#include "vmlinux.h"              // kernel types (auto-generated)
#include <bpf/bpf_helpers.h>      // eBPF helper functions

// eBPF map: shared between kernel and user-space
struct {
    __uint(type, BPF_MAP_TYPE_ARRAY);
    __type(key, __u32);
    __type(value, __u64);
    __uint(max_entries, 1);
} pkt_count SEC(".maps");

// XDP program: runs on every incoming packet
SEC("xdp")
int count_packets(struct xdp_md *ctx) {
    __u32 key = 0;
    __u64 *count;

    // Look up counter in map
    count = bpf_map_lookup_elem(&pkt_count, &key);
    if (count) {
        // Atomic increment
        __sync_fetch_and_add(count, 1);
    }

    return XDP_PASS;  // let packet through
}

char LICENSE[] SEC("license") = "GPL";
```

```go
// main.go — user-space Go program
package main

import (
    "fmt"
    "log"
    "net"
    "os"
    "os/signal"
    "time"

    "github.com/cilium/ebpf"
    "github.com/cilium/ebpf/link"
)

//go:generate go run github.com/cilium/ebpf/cmd/bpf2go -cc clang hello bpf/hello.c -- -I/usr/include

func main() {
    // Load compiled eBPF objects (generated by bpf2go)
    var objs helloObjects
    if err := loadHelloObjects(&objs, nil); err != nil {
        log.Fatalf("loading objects: %v", err)
    }
    defer objs.Close()

    // Find the network interface to attach to
    ifaceName := "eth0"
    iface, err := net.InterfaceByName(ifaceName)
    if err != nil {
        log.Fatalf("interface %s: %v", ifaceName, err)
    }

    // Attach XDP program to the interface
    xdpLink, err := link.AttachXDP(link.XDPOptions{
        Program:   objs.CountPackets,
        Interface: iface.Index,
    })
    if err != nil {
        log.Fatalf("attaching XDP: %v", err)
    }
    defer xdpLink.Close()

    fmt.Printf("XDP program attached to %s. Counting packets...\n", ifaceName)

    // Read the counter every second
    stop := make(chan os.Signal, 1)
    signal.Notify(stop, os.Interrupt)

    ticker := time.NewTicker(1 * time.Second)
    defer ticker.Stop()

    for {
        select {
        case <-ticker.C:
            var count uint64
            key := uint32(0)
            if err := objs.PktCount.Lookup(key, &count); err != nil {
                log.Printf("reading map: %v", err)
                continue
            }
            fmt.Printf("Packets: %d\n", count)

        case <-stop:
            fmt.Println("\nDetaching XDP program.")
            return
        }
    }
}
```

```bash
# Build and run:
go generate ./...           # compiles C → BPF, generates Go bindings
go build -o hello-xdp .
sudo ./hello-xdp            # needs root for BPF syscall

# Output:
# XDP program attached to eth0. Counting packets...
# Packets: 142
# Packets: 287
# Packets: 456
```

---

## 32. XDP Packet Filter in Go

```c
// bpf/xdp_filter.c — drop packets from specific IPs

//go:build ignore

#include "vmlinux.h"
#include <bpf/bpf_helpers.h>
#include <bpf/bpf_endian.h>

// Map: blocked IP addresses (set by user-space Go program)
struct {
    __uint(type, BPF_MAP_TYPE_HASH);
    __type(key, __u32);           // IPv4 address
    __type(value, __u64);         // drop counter
    __uint(max_entries, 10000);
} blocked_ips SEC(".maps");

// Stats map
struct {
    __uint(type, BPF_MAP_TYPE_ARRAY);
    __type(key, __u32);
    __type(value, __u64);
    __uint(max_entries, 3);       // [0]=passed, [1]=dropped, [2]=errors
} stats SEC(".maps");

static __always_inline void increment_stat(__u32 idx) {
    __u64 *val = bpf_map_lookup_elem(&stats, &idx);
    if (val)
        __sync_fetch_and_add(val, 1);
}

SEC("xdp")
int xdp_firewall(struct xdp_md *ctx) {
    void *data = (void *)(long)ctx->data;
    void *data_end = (void *)(long)ctx->data_end;

    // Parse Ethernet header
    struct ethhdr *eth = data;
    if ((void *)(eth + 1) > data_end) {
        increment_stat(2); // error
        return XDP_PASS;
    }

    // Only process IPv4
    if (eth->h_proto != bpf_htons(ETH_P_IP)) {
        increment_stat(0); // pass
        return XDP_PASS;
    }

    // Parse IP header
    struct iphdr *ip = (void *)(eth + 1);
    if ((void *)(ip + 1) > data_end) {
        increment_stat(2);
        return XDP_PASS;
    }

    // Check if source IP is in blocked list
    __u32 src_ip = ip->saddr;
    __u64 *blocked = bpf_map_lookup_elem(&blocked_ips, &src_ip);
    if (blocked) {
        // Found in blocked list — DROP and count
        __sync_fetch_and_add(blocked, 1);
        increment_stat(1); // dropped
        return XDP_DROP;
    }

    increment_stat(0); // passed
    return XDP_PASS;
}

char LICENSE[] SEC("license") = "GPL";
```

```go
// main.go — user-space: manage blocked IPs
package main

import (
    "encoding/binary"
    "fmt"
    "log"
    "net"

    "github.com/cilium/ebpf"
    "github.com/cilium/ebpf/link"
)

//go:generate go run github.com/cilium/ebpf/cmd/bpf2go -cc clang filter bpf/xdp_filter.c -- -I/usr/include

func main() {
    var objs filterObjects
    if err := loadFilterObjects(&objs, nil); err != nil {
        log.Fatal(err)
    }
    defer objs.Close()

    // Attach to interface
    iface, _ := net.InterfaceByName("eth0")
    l, err := link.AttachXDP(link.XDPOptions{
        Program:   objs.XdpFirewall,
        Interface: iface.Index,
    })
    if err != nil {
        log.Fatal(err)
    }
    defer l.Close()

    // Block some IPs
    blockIP(objs.BlockedIps, "192.168.1.100")
    blockIP(objs.BlockedIps, "10.0.0.50")

    fmt.Println("Firewall active. Blocking 192.168.1.100 and 10.0.0.50")

    // Monitor stats
    // ... (similar ticker loop as hello world)
}

func blockIP(m *ebpf.Map, ipStr string) {
    ip := net.ParseIP(ipStr).To4()
    key := binary.LittleEndian.Uint32(ip)
    value := uint64(0) // counter starts at 0
    if err := m.Put(key, value); err != nil {
        log.Printf("blocking %s: %v", ipStr, err)
    }
}

func unblockIP(m *ebpf.Map, ipStr string) {
    ip := net.ParseIP(ipStr).To4()
    key := binary.LittleEndian.Uint32(ip)
    m.Delete(key)
}
```

---

## 33. TC (Traffic Control) Program in Go

```c
// bpf/tc_redirect.c — TC program for packet redirection (CNI-style)

//go:build ignore

#include "vmlinux.h"
#include <bpf/bpf_helpers.h>
#include <bpf/bpf_endian.h>

// Endpoint map: pod IP → interface index (for redirect)
struct {
    __uint(type, BPF_MAP_TYPE_HASH);
    __type(key, __u32);           // destination IPv4
    __type(value, __u32);         // ifindex to redirect to
    __uint(max_entries, 65536);
} endpoints SEC(".maps");

// TC ingress program — runs on packets entering an interface
SEC("tc")
int tc_ingress(struct __sk_buff *skb) {
    void *data = (void *)(long)skb->data;
    void *data_end = (void *)(long)skb->data_end;

    struct ethhdr *eth = data;
    if ((void *)(eth + 1) > data_end)
        return TC_ACT_OK;

    if (eth->h_proto != bpf_htons(ETH_P_IP))
        return TC_ACT_OK;

    struct iphdr *ip = (void *)(eth + 1);
    if ((void *)(ip + 1) > data_end)
        return TC_ACT_OK;

    // Look up destination in endpoint map
    __u32 dst_ip = ip->daddr;
    __u32 *target_ifindex = bpf_map_lookup_elem(&endpoints, &dst_ip);

    if (target_ifindex) {
        // Redirect packet to the target interface (pod's veth)
        return bpf_redirect(*target_ifindex, 0);
    }

    return TC_ACT_OK; // not in our map, let normal routing handle it
}

char LICENSE[] SEC("license") = "GPL";
```

```go
// main.go — attach TC program (like a mini CNI datapath)
package main

import (
    "encoding/binary"
    "fmt"
    "log"
    "net"

    "github.com/cilium/ebpf"
    "github.com/cilium/ebpf/link"
    "golang.org/x/sys/unix"
)

//go:generate go run github.com/cilium/ebpf/cmd/bpf2go -cc clang tc bpf/tc_redirect.c -- -I/usr/include

func main() {
    var objs tcObjects
    if err := loadTcObjects(&objs, nil); err != nil {
        log.Fatal(err)
    }
    defer objs.Close()

    // Attach TC program to an interface
    ifaceName := "cilium_host"
    iface, err := net.InterfaceByName(ifaceName)
    if err != nil {
        log.Fatal(err)
    }

    // Attach to TC ingress
    tcLink, err := link.AttachTCX(link.TCXOptions{
        Program:   objs.TcIngress,
        Attach:    ebpf.AttachTCXIngress,
        Interface: iface.Index,
    })
    if err != nil {
        log.Fatal(err)
    }
    defer tcLink.Close()

    // Register a pod endpoint:
    // Pod IP 10.244.1.5 → redirect to interface "lxc-pod-a" (ifindex 7)
    registerEndpoint(objs.Endpoints, "10.244.1.5", 7)

    fmt.Println("TC redirect program active")
    // Keep running...
    select {}
}

func registerEndpoint(m *ebpf.Map, podIP string, ifindex uint32) {
    ip := net.ParseIP(podIP).To4()
    key := binary.LittleEndian.Uint32(ip)
    if err := m.Put(key, ifindex); err != nil {
        log.Printf("registering endpoint %s: %v", podIP, err)
    }
}
```

---

## 34. Socket-Level Load Balancer in Go

```c
// bpf/sock_lb.c — socket-level service load balancing
// Intercepts connect() calls and rewrites destination.
// This is how Cilium replaces kube-proxy at the socket level.

//go:build ignore

#include "vmlinux.h"
#include <bpf/bpf_helpers.h>
#include <bpf/bpf_endian.h>

// Service key: ClusterIP + port
struct service_key {
    __u32 ip;
    __u16 port;
    __u16 proto;
};

// Backend value: pod IP + port
struct backend_value {
    __u32 ip;
    __u16 port;
    __u16 pad;
};

// Service → backend count
struct {
    __uint(type, BPF_MAP_TYPE_HASH);
    __type(key, struct service_key);
    __type(value, __u32);           // number of backends
    __uint(max_entries, 65536);
} services SEC(".maps");

// Backend lookup: (service_key hash + backend_index) → backend
struct backend_key {
    struct service_key svc;
    __u32 index;
};

struct {
    __uint(type, BPF_MAP_TYPE_HASH);
    __type(key, struct backend_key);
    __type(value, struct backend_value);
    __uint(max_entries, 65536);
} backends SEC(".maps");

// Intercept connect4() syscall via cgroup
SEC("cgroup/connect4")
int sock4_connect(struct bpf_sock_addr *ctx) {
    struct service_key svc_key = {
        .ip = ctx->user_ip4,
        .port = ctx->user_port,     // already in network byte order
        .proto = ctx->protocol,
    };

    // Is this a known service (ClusterIP)?
    __u32 *backend_count = bpf_map_lookup_elem(&services, &svc_key);
    if (!backend_count || *backend_count == 0)
        return 1; // not a service, let it through unchanged

    // Select a backend (simple random selection)
    __u32 index = bpf_get_prandom_u32() % *backend_count;

    struct backend_key bk = {
        .svc = svc_key,
        .index = index,
    };

    struct backend_value *backend = bpf_map_lookup_elem(&backends, &bk);
    if (!backend)
        return 1; // fallback: no rewrite

    // REWRITE destination address at socket level!
    // The actual packet will be created with the backend IP/port.
    // No DNAT needed. No conntrack entry needed.
    ctx->user_ip4 = backend->ip;
    ctx->user_port = backend->port;

    return 1; // allow the (rewritten) connection
}

char LICENSE[] SEC("license") = "GPL";
```

```go
// main.go — load and manage the socket-level LB
package main

import (
    "encoding/binary"
    "fmt"
    "log"
    "net"
    "os"

    "github.com/cilium/ebpf"
    "github.com/cilium/ebpf/link"
)

//go:generate go run github.com/cilium/ebpf/cmd/bpf2go -cc clang socklb bpf/sock_lb.c -- -I/usr/include

func main() {
    var objs socklbObjects
    if err := loadSocklbObjects(&objs, nil); err != nil {
        log.Fatal(err)
    }
    defer objs.Close()

    // Attach to cgroup (affects all pods in this cgroup hierarchy)
    cgroupPath := "/sys/fs/cgroup"
    l, err := link.AttachCgroup(link.CgroupOptions{
        Path:    cgroupPath,
        Attach:  ebpf.AttachCGroupInet4Connect,
        Program: objs.Sock4Connect,
    })
    if err != nil {
        log.Fatal(err)
    }
    defer l.Close()

    // Register a service: ClusterIP 10.96.0.100:80 → 2 backends
    registerService(objs.Services, objs.Backends,
        "10.96.0.100", 80,
        []Backend{
            {IP: "10.244.1.5", Port: 8080},
            {IP: "10.244.2.3", Port: 8080},
        },
    )

    fmt.Println("Socket-level LB active. ClusterIP 10.96.0.100:80 → 2 backends")
    select {} // keep running
}

type Backend struct {
    IP   string
    Port uint16
}

func registerService(
    svcMap, bkMap *ebpf.Map,
    clusterIP string, port uint16,
    backends []Backend,
) {
    ip := net.ParseIP(clusterIP).To4()
    svcKey := struct {
        IP    uint32
        Port  uint16
        Proto uint16
    }{
        IP:    binary.LittleEndian.Uint32(ip),
        Port:  htons(port),
        Proto: 6, // TCP
    }

    count := uint32(len(backends))
    svcMap.Put(svcKey, count)

    for i, bk := range backends {
        bkIP := net.ParseIP(bk.IP).To4()
        bkKey := struct {
            Svc   [8]byte
            Index uint32
        }{Index: uint32(i)}
        // Copy service key bytes
        binary.LittleEndian.PutUint32(bkKey.Svc[0:4], svcKey.IP)
        binary.LittleEndian.PutUint16(bkKey.Svc[4:6], svcKey.Port)
        binary.LittleEndian.PutUint16(bkKey.Svc[6:8], svcKey.Proto)

        bkVal := struct {
            IP   uint32
            Port uint16
            Pad  uint16
        }{
            IP:   binary.LittleEndian.Uint32(bkIP),
            Port: htons(bk.Port),
        }

        bkMap.Put(bkKey, bkVal)
    }
}

func htons(v uint16) uint16 {
    return (v>>8) | (v<<8)
}
```

---

## 35. Building a Mini CNI Plugin with eBPF in Go

```go
// A simplified CNI plugin skeleton that uses eBPF for datapath.
// Real CNI plugins (Cilium) are 100k+ lines. This shows the structure.

package main

import (
    "encoding/json"
    "fmt"
    "net"
    "os"
    "runtime"

    "github.com/containernetworking/cni/pkg/skel"
    "github.com/containernetworking/cni/pkg/types"
    current "github.com/containernetworking/cni/pkg/types/100"
    "github.com/containernetworking/cni/pkg/version"
    "github.com/vishvananda/netlink"
    "github.com/vishvananda/netns"
)

// CNI config from /etc/cni/net.d/
type PluginConfig struct {
    types.NetConf
    PodCIDR string `json:"podCIDR"`
    MTU     int    `json:"mtu"`
}

func main() {
    skel.PluginMainFuncs(skel.CNIFuncs{
        Add:   cmdAdd,
        Del:   cmdDel,
        Check: cmdCheck,
    }, version.All, "mini-ebpf-cni")
}

// cmdAdd: called when a new pod is created
func cmdAdd(args *skel.CmdArgs) error {
    var conf PluginConfig
    if err := json.Unmarshal(args.StdinData, &conf); err != nil {
        return fmt.Errorf("parsing config: %w", err)
    }

    // 1. Allocate an IP for the pod (simplified — real IPAM is complex)
    podIP, podNet, _ := net.ParseCIDR("10.244.1.5/32")

    // 2. Create veth pair
    hostVeth, containerVeth, err := createVethPair(args.ContainerID)
    if err != nil {
        return err
    }

    // 3. Move container end into pod's network namespace
    containerNs, err := netns.GetFromPath(args.Netns)
    if err != nil {
        return err
    }
    defer containerNs.Close()

    contLink, _ := netlink.LinkByName(containerVeth)
    netlink.LinkSetNsFd(contLink, int(containerNs))

    // 4. Configure interface inside pod namespace
    err = configureContainerInterface(containerNs, args.IfName, podIP, conf.MTU)
    if err != nil {
        return err
    }

    // 5. Add route on host: pod IP → via host veth
    hostLink, _ := netlink.LinkByName(hostVeth)
    netlink.RouteAdd(&netlink.Route{
        Dst:       podNet,
        LinkIndex: hostLink.Attrs().Index,
        Scope:     netlink.SCOPE_LINK,
    })

    // 6. Attach eBPF programs to the veth (TC ingress/egress)
    err = attachEBPFToVeth(hostVeth)
    if err != nil {
        return err
    }

    // 7. Update eBPF endpoint map (pod IP → ifindex)
    err = updateEndpointMap(podIP, hostLink.Attrs().Index)
    if err != nil {
        return err
    }

    // 8. Return result
    result := &current.Result{
        CNIVersion: conf.CNIVersion,
        IPs: []*current.IPConfig{
            {
                Address: net.IPNet{IP: podIP, Mask: net.CIDRMask(32, 32)},
            },
        },
    }
    return types.PrintResult(result, conf.CNIVersion)
}

// cmdDel: called when a pod is deleted
func cmdDel(args *skel.CmdArgs) error {
    // 1. Remove eBPF endpoint entry
    // 2. Remove route
    // 3. veth pair is auto-deleted when namespace is gone
    return nil
}

func cmdCheck(args *skel.CmdArgs) error {
    return nil
}

func createVethPair(containerID string) (string, string, error) {
    hostName := "veth" + containerID[:8]
    contName := "eth0_tmp"

    veth := &netlink.Veth{
        LinkAttrs: netlink.LinkAttrs{Name: hostName, MTU: 1500},
        PeerName:  contName,
    }
    err := netlink.LinkAdd(veth)
    if err != nil {
        return "", "", err
    }
    netlink.LinkSetUp(veth)
    return hostName, contName, nil
}

func configureContainerInterface(ns netns.NsHandle, ifName string, ip net.IP, mtu int) error {
    // Switch to container namespace
    runtime.LockOSThread()
    defer runtime.UnlockOSThread()

    origNs, _ := netns.Get()
    defer origNs.Close()
    defer netns.Set(origNs)

    netns.Set(ns)

    // Rename and configure
    link, _ := netlink.LinkByName("eth0_tmp")
    netlink.LinkSetName(link, ifName)
    netlink.LinkSetMTU(link, mtu)
    netlink.LinkSetUp(link)

    addr := &netlink.Addr{
        IPNet: &net.IPNet{IP: ip, Mask: net.CIDRMask(32, 32)},
    }
    netlink.AddrAdd(link, addr)

    // Default route → host side (proxy ARP)
    gw := net.ParseIP("169.254.1.1")
    netlink.RouteAdd(&netlink.Route{
        Gw:        gw,
        LinkIndex: link.Attrs().Index,
    })

    return nil
}

func attachEBPFToVeth(ifName string) error {
    // Load pre-compiled eBPF program
    // Attach to TC ingress hook on the veth
    // This is where network policy enforcement happens
    fmt.Printf("Attaching eBPF to %s (stub)\n", ifName)
    return nil
}

func updateEndpointMap(podIP net.IP, ifindex int) error {
    // Open pinned eBPF map and insert/update entry
    // Real implementation: bpf map at /sys/fs/bpf/endpoints
    fmt.Printf("Endpoint: %s → ifindex %d (stub)\n", podIP, ifindex)
    return nil
}
```

---

## 36. eBPF Observability: Tracing Network Events

```c
// bpf/trace_connect.c — trace all TCP connections from pods

//go:build ignore

#include "vmlinux.h"
#include <bpf/bpf_helpers.h>
#include <bpf/bpf_core_read.h>

// Event structure sent to user-space
struct event {
    __u32 pid;
    __u32 uid;
    __u32 saddr;
    __u32 daddr;
    __u16 dport;
    char comm[16];
};

// Ring buffer for sending events to user-space
struct {
    __uint(type, BPF_MAP_TYPE_RINGBUF);
    __uint(max_entries, 256 * 1024);  // 256KB
} events SEC(".maps");

// Trace tcp_connect kernel function
SEC("kprobe/tcp_connect")
int trace_tcp_connect(struct pt_regs *ctx) {
    struct sock *sk = (struct sock *)PT_REGS_PARM1(ctx);

    struct event *e = bpf_ringbuf_reserve(&events, sizeof(*e), 0);
    if (!e) return 0;

    e->pid = bpf_get_current_pid_tgid() >> 32;
    e->uid = bpf_get_current_uid_gid() & 0xFFFFFFFF;

    BPF_CORE_READ_INTO(&e->saddr, sk, __sk_common.skc_rcv_saddr);
    BPF_CORE_READ_INTO(&e->daddr, sk, __sk_common.skc_daddr);
    BPF_CORE_READ_INTO(&e->dport, sk, __sk_common.skc_dport);

    bpf_get_current_comm(&e->comm, sizeof(e->comm));

    bpf_ringbuf_submit(e, 0);
    return 0;
}

char LICENSE[] SEC("license") = "GPL";
```

```go
// main.go — read connection events from ring buffer
package main

import (
    "bytes"
    "encoding/binary"
    "fmt"
    "log"
    "net"
    "os"
    "os/signal"

    "github.com/cilium/ebpf/link"
    "github.com/cilium/ebpf/ringbuf"
)

//go:generate go run github.com/cilium/ebpf/cmd/bpf2go -cc clang trace bpf/trace_connect.c -- -I/usr/include

type Event struct {
    PID   uint32
    UID   uint32
    SAddr uint32
    DAddr uint32
    DPort uint16
    Comm  [16]byte
}

func main() {
    var objs traceObjects
    if err := loadTraceObjects(&objs, nil); err != nil {
        log.Fatal(err)
    }
    defer objs.Close()

    // Attach kprobe to tcp_connect
    kp, err := link.Kprobe("tcp_connect", objs.TraceTcpConnect, nil)
    if err != nil {
        log.Fatal(err)
    }
    defer kp.Close()

    // Open ring buffer reader
    rd, err := ringbuf.NewReader(objs.Events)
    if err != nil {
        log.Fatal(err)
    }
    defer rd.Close()

    // Handle Ctrl+C
    stop := make(chan os.Signal, 1)
    signal.Notify(stop, os.Interrupt)
    go func() {
        <-stop
        rd.Close()
    }()

    fmt.Printf("%-8s %-16s %-18s %-18s %-6s\n",
        "PID", "COMMAND", "SOURCE", "DESTINATION", "PORT")

    // Read events
    for {
        record, err := rd.Read()
        if err != nil {
            return
        }

        var event Event
        binary.Read(bytes.NewReader(record.RawSample), binary.LittleEndian, &event)

        srcIP := intToIP(event.SAddr)
        dstIP := intToIP(event.DAddr)
        port := ntohs(event.DPort)
        comm := nullTermStr(event.Comm[:])

        fmt.Printf("%-8d %-16s %-18s %-18s %-6d\n",
            event.PID, comm, srcIP, dstIP, port)
    }
}

func intToIP(n uint32) string {
    ip := make(net.IP, 4)
    binary.LittleEndian.PutUint32(ip, n)
    return ip.String()
}

func ntohs(v uint16) uint16 { return (v>>8) | (v<<8) }

func nullTermStr(b []byte) string {
    n := bytes.IndexByte(b, 0)
    if n < 0 { n = len(b) }
    return string(b[:n])
}
```

```
OUTPUT:
PID      COMMAND          SOURCE             DESTINATION        PORT
1234     curl             10.244.1.5         10.96.0.100        80
1235     coredns          10.244.0.3         10.96.0.10         53
5678     controller       10.244.2.3         10.0.1.10          6443
```

---

## 37. Production Patterns & Debugging eBPF

```
DEBUGGING TOOLS:
════════════════

  # List loaded BPF programs
  bpftool prog list

  # Show map contents
  bpftool map dump id <map-id>

  # Show program bytecode
  bpftool prog dump xlated id <prog-id>

  # Show JIT-compiled native code
  bpftool prog dump jited id <prog-id>

  # Trace eBPF debug output
  cat /sys/kernel/debug/tracing/trace_pipe

  # Cilium-specific
  cilium bpf ct list global         # connection tracking table
  cilium bpf lb list                # service load balancer entries
  cilium bpf endpoint list          # endpoint map
  cilium bpf policy get <endpoint>  # policy for endpoint

  # Hubble (Cilium observability)
  hubble observe --namespace default
  hubble observe --protocol TCP --port 80
  hubble observe --verdict DROPPED         # see dropped traffic


PRODUCTION BEST PRACTICES:
══════════════════════════

  1. PIN MAPS to /sys/fs/bpf/ for persistence across restarts
     m.Pin("/sys/fs/bpf/my_endpoints")

  2. USE BTF (BPF Type Format) for CO-RE (Compile Once, Run Everywhere)
     Allows eBPF programs to run on different kernel versions
     without recompilation.

  3. TAIL CALLS for program chaining
     Split complex logic into smaller programs.
     Chain them via tail calls (BPF_MAP_TYPE_PROG_ARRAY).

  4. PER-CPU MAPS for counters (avoid lock contention)
     BPF_MAP_TYPE_PERCPU_HASH
     BPF_MAP_TYPE_PERCPU_ARRAY

  5. BATCH OPERATIONS for map updates
     BPF_MAP_LOOKUP_BATCH, BPF_MAP_UPDATE_BATCH

  6. VERIFIER LIMITS: stay within
     • 1M verified instructions
     • 512-byte stack
     • 33 tail calls max depth
     • Use bounded loops (kernel 5.3+)


MINIMUM KERNEL VERSIONS FOR eBPF NETWORKING:
════════════════════════════════════════════

  4.19  — BPF socket ops, cgroup connect
  5.3   — Bounded loops in eBPF
  5.4   — BPF trampolines, BTF for maps
  5.7   — BPF ring buffer
  5.10  — Recommended minimum for production eBPF CNI
  5.15  — BPF timers, better BTF
  6.1+  — Latest features, TCX attach


COMPLETE eBPF DEVELOPMENT WORKFLOW (Go):
════════════════════════════════════════

  1. Write C eBPF program (bpf/*.c)
  2. Generate vmlinux.h:
       bpftool btf dump file /sys/kernel/btf/vmlinux format c > vmlinux.h
  3. Add //go:generate directive
  4. go generate ./...  (compiles C → BPF ELF, generates Go bindings)
  5. Write Go loader (load, attach, manage maps)
  6. Build: go build
  7. Run: sudo ./myprogram (needs CAP_BPF or root)
  8. Debug: bpftool, trace_pipe, Hubble
```

---

## Quick Reference

```
═══════════════════════════════════════════════════════════════════════
  KUBERNETES CNI NETWORKING — CHEAT SHEET
═══════════════════════════════════════════════════════════════════════

PACKET PATHS:
  Pod→Pod same node:    veth → host route → veth (L3, no bridge)
  Pod→Pod diff node:    veth → host → VXLAN encap → wire → decap → veth
                    or: veth → host → BGP route → wire → host → veth
  Pod→Service:          iptables DNAT (kube-proxy) or eBPF rewrite (Cilium)
  External→Pod:         NodePort/LB → DNAT → pod-to-pod routing
  Pod→External:         SNAT (masquerade) → exit node eth0

CNI COMPARISON:
  Calico:  BGP or VXLAN. iptables or eBPF dataplane. BIRD for BGP.
  Cilium:  eBPF-native. Socket-level LB. Identity-based policy. Hubble.
  Flannel: Simple VXLAN overlay. Bridge per node. No network policy.

BGP IN K8s:
  Purpose:    Advertise pod CIDRs to physical network (no overlay)
  Calico:     BIRD daemon, full mesh or route reflectors
  MetalLB:    Advertise LoadBalancer IPs
  Private AS: 64512-65534

eBPF HOOK POINTS (fastest → slowest):
  XDP       → before sk_buff, at driver level
  TC        → after sk_buff, full packet access
  cgroup    → at socket/syscall level
  kprobe    → any kernel function

eBPF IN GO:
  Library:  github.com/cilium/ebpf
  Tool:     bpf2go (C → BPF → Go bindings)
  Pattern:  C kernel program + Go user-space loader
  Needs:    Linux 5.10+, root/CAP_BPF, clang
═══════════════════════════════════════════════════════════════════════
```
