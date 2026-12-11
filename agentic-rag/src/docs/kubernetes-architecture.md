# Kubernetes Architecture Guide
### From Basic to Advanced
#### Date: March 20, 2026

---

## Table of Contents

1. [Basic: The Big Picture](#basic-the-big-picture)
2. [Control Plane Components](#control-plane-components)
3. [Worker Node Components](#worker-node-components)
4. [Request Flow: kubectl apply](#request-flow)
5. [Networking](#networking)
6. [Storage Architecture](#storage-architecture)
7. [RBAC](#rbac)
8. [Admission Controllers](#admission-controllers)
9. [How Controllers Work Internally](#how-controllers-work-internally)
10. [API Server Authentication — Deep Dive](#api-server-authentication)

---

## 1. Basic: The Big Picture

Kubernetes is a **container orchestration platform** — it manages containers across multiple machines.

```
┌─────────────────────────────────────────────────────────┐
│                    Kubernetes Cluster                     │
│                                                          │
│   ┌──────────────┐     ┌──────────────┐                 │
│   │ Control Plane │     │ Worker Nodes  │                │
│   │   (Master)    │     │              │                 │
│   │              │     │  ┌────────┐  │                 │
│   │  Decides     │────►│  │  Pod   │  │                 │
│   │  WHAT runs   │     │  │┌──────┐│  │                 │
│   │  WHERE       │     │  ││ App  ││  │                 │
│   │              │     │  │└──────┘│  │                 │
│   └──────────────┘     │  └────────┘  │                 │
│                         └──────────────┘                 │
└─────────────────────────────────────────────────────────┘
```

### Two Main Parts

| Component | Role | Analogy |
|---|---|---|
| **Control Plane** | Brain — makes decisions | Airport control tower |
| **Worker Nodes** | Muscles — runs containers | Airport runways |

---

## 2. Control Plane Components

```
┌──────────────────────── Control Plane ───────────────────────────┐
│                                                                   │
│  ┌──────────────┐  ┌───────────────┐  ┌────────────────┐        │
│  │  API Server   │  │  Scheduler    │  │  Controller    │        │
│  │  (kube-api)   │  │               │  │  Manager       │        │
│  │               │  │ Decides WHICH │  │                │        │
│  │ Front door    │  │ node runs a   │  │ Ensures desired│        │
│  │ for ALL       │  │ new pod       │  │ state = actual │        │
│  │ requests      │  │               │  │ state          │        │
│  └──────┬───────┘  └───────────────┘  └────────────────┘        │
│         │                                                        │
│  ┌──────▼───────┐  ┌───────────────┐                             │
│  │    etcd       │  │  Cloud        │                             │
│  │               │  │  Controller   │                             │
│  │ Key-value DB  │  │  Manager      │                             │
│  │ Stores ALL    │  │  (optional)   │                             │
│  │ cluster state │  │  LoadBalancer │                             │
│  └──────────────┘  │  integration  │                             │
│                     └───────────────┘                             │
└──────────────────────────────────────────────────────────────────┘
```

### 2.1 API Server (kube-apiserver)

- **Single entry point** for all cluster operations
- Every component talks to the cluster **only through API Server**
- RESTful API — validates and processes requests
- Authenticates, authorizes, admits requests

```
kubectl get pods  →  API Server  →  etcd (reads state)  →  returns result
kubectl apply -f  →  API Server  →  etcd (writes state) →  notifies scheduler
```

### 2.2 etcd

- **Distributed key-value store** (Raft consensus)
- **Single source of truth** for the entire cluster
- Only API Server talks to etcd directly
- If etcd is lost → cluster state is lost

```
etcd stores everything:
├── /registry/pods/default/nginx-pod      → pod spec & status
├── /registry/services/default/my-service → service config
├── /registry/deployments/...             → deployment config
├── /registry/secrets/...                 → encrypted secrets
└── /registry/nodes/...                   → node information
```

### 2.3 Scheduler (kube-scheduler)

```
New pod created (unscheduled)
        │
        ▼
┌─────────────────────┐
│  Filtering Phase    │   Which nodes CAN run this pod?
│                     │
│  Node 1: 8GB RAM ✅ │   Pod needs 4GB → fits
│  Node 2: 2GB RAM ❌ │   Pod needs 4GB → doesn't fit
│  Node 3: 8GB RAM ✅ │   Pod needs 4GB → fits
└────────┬────────────┘
         │
         ▼
┌─────────────────────┐
│  Scoring Phase      │   Which node is BEST?
│                     │
│  Node 1: score 80   │   Less loaded
│  Node 3: score 60   │   More loaded
└────────┬────────────┘
         │
         ▼
   Assign pod to Node 1
```

### 2.4 Controller Manager (kube-controller-manager)

Runs **multiple controllers** in a single process — each is a **reconciliation loop**:

```
          Desired State: replicas: 3
                 │ compare
          Actual State: running pods: 2
                 │
          Difference detected → Create 1 more pod
```

Key controllers:

| Controller | Watches | Ensures |
|---|---|---|
| **ReplicaSet** | Pods | Correct number of pods running |
| **Deployment** | ReplicaSets | Rolling updates, rollbacks |
| **Node** | Nodes | Detects unhealthy nodes |
| **Job** | Jobs | Pods run to completion |
| **EndpointSlice** | Services + Pods | Service → Pod mapping |

---

## 3. Worker Node Components

```
┌──────────────────────── Worker Node ─────────────────────────┐
│                                                               │
│  ┌──────────────┐  ┌───────────────┐  ┌──────────────┐      │
│  │   kubelet     │  │  kube-proxy   │  │  Container   │      │
│  │               │  │               │  │  Runtime     │      │
│  │ Agent on each │  │ Network proxy │  │              │      │
│  │ node          │  │ on each node  │  │ containerd   │      │
│  │               │  │               │  │ or CRI-O     │      │
│  │ Ensures pods  │  │ Maintains     │  │              │      │
│  │ are running   │  │ iptables/IPVS │  │ Pulls images │      │
│  │ as expected   │  │ rules         │  │ Runs         │      │
│  │               │  │               │  │ containers   │      │
│  └──────────────┘  └───────────────┘  └──────────────┘      │
│                                                               │
│  ┌────────┐  ┌────────┐  ┌────────┐                         │
│  │ Pod A  │  │ Pod B  │  │ Pod C  │                         │
│  └────────┘  └────────┘  └────────┘                         │
└───────────────────────────────────────────────────────────────┘
```

### 3.1 kubelet

- Receives pod spec from API Server
- Pulls image, creates container, mounts volumes
- Runs liveness/readiness probes
- Reports status back to API Server

### 3.2 kube-proxy

```
Service: my-service (ClusterIP: 10.96.0.1:80)
         │
         ▼ kube-proxy creates iptables/IPVS rules
         
10.96.0.1:80 → Round Robin → Pod 1 (10.244.1.5:8080)
                             → Pod 2 (10.244.2.3:8080)
                             → Pod 3 (10.244.3.7:8080)
```

### 3.3 Container Runtime

```
kubelet ──CRI──► containerd ──► runc ──► Linux container
```

---

## 4. Request Flow: What Happens When You Run kubectl apply

```
Step 1: kubectl apply -f deployment.yaml
Step 2: API Server → Auth → Admission → Write to etcd
Step 3: Deployment Controller → Creates ReplicaSet
Step 4: ReplicaSet Controller → Creates 3 Pod objects (Pending)
Step 5: Scheduler → Assigns each pod to a node
Step 6: kubelet → Pulls image → Creates container → Running
Step 7: kube-proxy → Updates iptables rules
Step 8: Pod is Running and reachable ✅
```

---

## 5. Networking

### Three Networking Rules

1. **Pod-to-Pod**: Every pod can reach every other pod without NAT
2. **Node-to-Pod**: Every node can reach every pod without NAT
3. **Pod sees its own IP**: Same IP seen internally and externally

### Service Types

| Type | Access | Flow |
|---|---|---|
| **ClusterIP** | Internal only | ClusterIP → Pod IPs |
| **NodePort** | External via node port | NodeIP:30080 → ClusterIP → Pods |
| **LoadBalancer** | External via cloud LB | Cloud LB → NodePort → Pods |
| **Ingress** | L7 HTTP routing | domain.com/path → Service → Pods |

---

## 6. Storage Architecture

```
StorageClass (defines provisioner: aws-ebs, gce-pd, nfs)
     │
     ▼
PersistentVolumeClaim (PVC) — "I need 10GB of fast storage"
     │
     ▼ (dynamic provisioning)
PersistentVolume (PV) — "Here's a 10GB EBS volume"
     │
     ▼ (mounted by kubelet via CSI)
Pod — mountPath: /data
```

---

## 7. RBAC (Role-Based Access Control)

```
WHO (User/ServiceAccount) ──► RoleBinding ──► WHAT (Role)

Role example:
  resources: [pods, deployments]
  verbs: [get, list, create, delete]
  namespace: production
```

---

## 8. Admission Controllers Pipeline

```
kubectl apply
  │
  ├── 1. Authentication (certificates, tokens, OIDC)
  ├── 2. Authorization (RBAC)
  ├── 3. Mutating Admission Webhooks (inject sidecars, add labels)
  ├── 4. Schema Validation
  ├── 5. Validating Admission Webhooks (enforce policies)
  ├── 6. Persist to etcd
  └── 7. Return response
```

---

## 9. How Controllers Work Internally (Informer Pattern)

```
Informer (List+Watch API Server)
     │
     ▼
Local Cache (in-memory copy of etcd data)
     │
     ▼
Work Queue (keys of changed objects)
     │
     ▼
Reconcile()
  - Read desired state from spec
  - Read actual state from cluster
  - Take action to make actual = desired
```

---

## 10. API Server Authentication — Deep Dive

### Authentication Chain

```
Incoming Request
     │
     ├── X.509 Client Certificate?  → YES → Authenticated
     │                                 NO ↓
     ├── Bearer Token?              → YES → Authenticated
     │                                 NO ↓
     ├── Service Account Token?     → YES → Authenticated
     │                                 NO ↓
     ├── OIDC Token?                → YES → Authenticated
     │                                 NO ↓
     ├── Webhook Token?             → YES → Authenticated
     │                                 NO ↓
     └── 401 Unauthorized
```

### Method 1: X.509 Client Certificates

- Used by: **kubectl, admins**
- Certificate Subject determines identity:
  - CN = username
  - O = group

```
Certificate Subject:
  CN  = nikhil           → Username: nikhil
  O   = platform-team    → Group: platform-team
```

How to generate:
```bash
openssl genrsa -out nikhil.key 2048
openssl req -new -key nikhil.key -out nikhil.csr \
  -subj "/CN=nikhil/O=platform-team"
openssl x509 -req -in nikhil.csr \
  -CA ca.crt -CAkey ca.key \
  -out nikhil.crt -days 365
```

### Method 2: Service Account Tokens (For Pods)

- Used by: **Pods communicating with API Server**
- JWT token auto-mounted at `/var/run/secrets/kubernetes.io/serviceaccount/token`
- Modern (K8s 1.20+): Projected tokens — expire in 1 hour, auto-rotated

```json
{
  "sub": "system:serviceaccount:default:my-app",
  "aud": ["https://kubernetes.default.svc"],
  "exp": 1711000000
}
```

### Method 3: OpenID Connect (OIDC) — Enterprise

- Used by: **Users via Identity Providers (Okta, Azure AD, Google)**
- Best for production environments

```
User → Login to IdP → Get id_token (JWT)
     → kubectl with id_token → API Server
     → API Server validates JWT with IdP's public key
     → Authenticated ✅
```

API Server config:
```
kube-apiserver \
  --oidc-issuer-url=https://accounts.google.com \
  --oidc-client-id=my-k8s-cluster \
  --oidc-username-claim=email \
  --oidc-groups-claim=groups
```

### Method 4: Webhook Token Authentication

- Used by: **Custom integrations**
- API Server sends token to external service for validation

```
Client → Bearer token → API Server → POST to webhook
                                   ← { authenticated: true, user: "nikhil" }
```

### Method 5: Bootstrap Tokens

- Used by: **kubeadm join** (new nodes joining cluster)
- Short-lived (24 hours)

### Authentication Methods Comparison

| Method | Used By | Token Type | Expiry | Production |
|---|---|---|---|---|
| **X.509 Certs** | kubectl, admins | TLS cert | 1 year | ✅ Yes |
| **Service Account** | Pods | JWT | 1 hour (rotated) | ✅ Yes |
| **OIDC** | Users via IdP | JWT | IdP-controlled | ✅ Best |
| **Webhook** | Custom | Any | Custom | ✅ Yes |
| **Static Token** | Testing | Plain string | Never | ❌ No |
| **Bootstrap** | kubeadm | Short-lived | 24 hours | ✅ Setup only |

### After Authentication

```
Authentication (WHO are you?)
     │
     ▼
Authorization / RBAC (WHAT can you do?)
     │
     ▼
Admission Control (SHOULD we allow this?)
     │
     ▼
etcd (persist the request)
```

---

## Complete Architecture Diagram

```
                        ┌─────────────────────────────────────┐
                        │           Control Plane              │
  kubectl ──────────►   │                                      │
  Helm    ──────────►   │  ┌───────────┐    ┌──────────────┐  │
  CI/CD   ──────────►   │  │ API Server │◄──►│    etcd       │  │
                        │  └─────┬─────┘    └──────────────┘  │
                        │        │                             │
                        │  ┌─────┼────────────────┐           │
                        │  ▼     ▼                ▼           │
                        │ Sched  Controller   Cloud Ctrl      │
                        │ uler   Manager      Manager         │
                        └────────────┬────────────────────────┘
                                     │
                  ┌──────────────────┼──────────────────┐
                  │                  │                  │
           ┌──────▼──────┐   ┌──────▼──────┐   ┌──────▼──────┐
           │  Node 1     │   │  Node 2      │   │  Node 3     │
           │ kubelet     │   │ kubelet      │   │ kubelet     │
           │ kube-proxy  │   │ kube-proxy   │   │ kube-proxy  │
           │ containerd  │   │ containerd   │   │ containerd  │
           │ [Pod] [Pod] │   │ [Pod] [Pod]  │   │ [Pod] [Pod] │
           └─────────────┘   └─────────────┘   └─────────────┘
```

---

## Kubernetes Scheduling, Availability & Placement Features

### Complete Guide — Basic to Advanced

---

## 1. Pod Disruption Budgets (PDB)

### What is it?
A PDB tells Kubernetes: **"Don't disrupt too many of my pods at once."** It protects application availability during **voluntary disruptions** (node drains, cluster upgrades, autoscaler scale-downs).

### Key Concept
- **Voluntary disruption** = admin-initiated (drain, upgrade, scale-down)
- **Involuntary disruption** = unexpected (node crash, OOM kill) — PDB does NOT protect against these

### Basic Example

```yaml
apiVersion: policy/v1
kind: PodDisruptionBudget
metadata:
  name: my-app-pdb
spec:
  minAvailable: 2          # At least 2 pods must always be running
  selector:
    matchLabels:
      app: my-app
```

### Two Modes

| Field | Meaning | Example |
|-------|---------|---------|
| `minAvailable` | Minimum pods that must remain running | `minAvailable: 2` or `minAvailable: "80%"` |
| `maxUnavailable` | Maximum pods that can be down at once | `maxUnavailable: 1` or `maxUnavailable: "25%"` |

> You can only use ONE of `minAvailable` or `maxUnavailable`, not both.

### Advanced Example — Percentage-based

```yaml
apiVersion: policy/v1
kind: PodDisruptionBudget
metadata:
  name: web-pdb
spec:
  maxUnavailable: "25%"    # At most 25% of pods can be disrupted
  selector:
    matchLabels:
      app: web-frontend
```

### How it works during `kubectl drain`:

```
Cluster has 4 pods of app "web" on node-1 and node-2

PDB: maxUnavailable: 1

Admin runs: kubectl drain node-1

Kubernetes evicts pods ONE AT A TIME:
  1. Evict pod-1 → wait for replacement to be Ready
  2. Evict pod-2 → wait for replacement to be Ready
  3. ... continues respecting PDB
```

### When PDB blocks operations:

```
$ kubectl drain node-1
evicting pod "web-abc123"
error when evicting pods/"web-xyz789": Cannot evict pod as it would violate the pod's disruption budget.
```

---

## 2. Taints and Tolerations

### What is it?
**Taints** are applied to **nodes** — they repel pods.  
**Tolerations** are applied to **pods** — they allow pods to schedule on tainted nodes.

### Analogy
- Taint = "No Entry" sign on a node
- Toleration = "VIP Pass" on a pod that lets it ignore the sign

### Basic: Taint a Node

```bash
# Add a taint
kubectl taint nodes node1 key=value:NoSchedule

# Remove a taint (note the minus at end)
kubectl taint nodes node1 key=value:NoSchedule-
```

### Three Taint Effects

| Effect | Meaning |
|--------|---------|
| `NoSchedule` | New pods won't schedule here (existing pods stay) |
| `PreferNoSchedule` | Soft version — try to avoid, but allow if no other option |
| `NoExecute` | Evict existing pods AND prevent new ones |

### Basic: Pod Toleration

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: special-pod
spec:
  tolerations:
  - key: "key"
    operator: "Equal"
    value: "value"
    effect: "NoSchedule"
  containers:
  - name: app
    image: nginx
```

### Operators

| Operator | Meaning |
|----------|---------|
| `Equal` | Key AND value must match |
| `Exists` | Only key needs to exist (value is ignored) |

### Advanced: Real-World Use Cases

**1. Dedicated nodes for specific teams:**
```bash
kubectl taint nodes gpu-node-1 team=ml:NoSchedule
```

```yaml
# Only ML team pods can schedule here
tolerations:
- key: "team"
  operator: "Equal"
  value: "ml"
  effect: "NoSchedule"
```

**2. Taint with NoExecute and tolerationSeconds (auto-evict after time):**
```yaml
tolerations:
- key: "node.kubernetes.io/unreachable"
  operator: "Exists"
  effect: "NoExecute"
  tolerationSeconds: 300    # Pod stays for 5 min, then evicted
```

**3. Tolerate ALL taints (careful!):**
```yaml
tolerations:
- operator: "Exists"       # No key specified = matches everything
```

### Built-in Taints (added automatically by Kubernetes):

| Taint | When Added |
|-------|-----------|
| `node.kubernetes.io/not-ready` | Node is not ready |
| `node.kubernetes.io/unreachable` | Node is unreachable |
| `node.kubernetes.io/memory-pressure` | Node has memory pressure |
| `node.kubernetes.io/disk-pressure` | Node has disk pressure |
| `node.kubernetes.io/pid-pressure` | Node has too many processes |
| `node.kubernetes.io/unschedulable` | Node is cordoned |

---

## 3. Node Affinity

### What is it?
Node Affinity tells the scheduler: **"Place this pod on nodes matching certain labels."** It's like a more powerful `nodeSelector`.

### Comparison

| Feature | nodeSelector | Node Affinity |
|---------|-------------|---------------|
| Syntax | Simple key=value | Expressive (In, NotIn, Exists, Gt, Lt) |
| Soft preference | No | Yes (preferred) |
| Hard requirement | Yes | Yes (required) |

### Two Types

| Type | Meaning |
|------|---------|
| `requiredDuringSchedulingIgnoredDuringExecution` | **Hard** — pod won't schedule if no matching node |
| `preferredDuringSchedulingIgnoredDuringExecution` | **Soft** — scheduler prefers matching nodes but can fallback |

### Basic: Hard Requirement

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: gpu-pod
spec:
  affinity:
    nodeAffinity:
      requiredDuringSchedulingIgnoredDuringExecution:
        nodeSelectorTerms:
        - matchExpressions:
          - key: gpu-type
            operator: In
            values:
            - nvidia-a100
            - nvidia-v100
  containers:
  - name: ml-training
    image: ml-app:latest
```

### Advanced: Soft Preference with Weights

```yaml
spec:
  affinity:
    nodeAffinity:
      preferredDuringSchedulingIgnoredDuringExecution:
      - weight: 80              # Higher weight = stronger preference
        preference:
          matchExpressions:
          - key: zone
            operator: In
            values:
            - us-east-1a
      - weight: 20
        preference:
          matchExpressions:
          - key: zone
            operator: In
            values:
            - us-east-1b
```

### Operators Available

| Operator | Meaning |
|----------|---------|
| `In` | Label value is in the list |
| `NotIn` | Label value is NOT in the list |
| `Exists` | Label key exists (any value) |
| `DoesNotExist` | Label key does not exist |
| `Gt` | Label value > specified value (numeric) |
| `Lt` | Label value < specified value (numeric) |

---

## 4. Pod Affinity & Pod Anti-Affinity

### What is it?
- **Pod Affinity**: "Schedule me **near** pods with label X" (co-locate)
- **Pod Anti-Affinity**: "Schedule me **away from** pods with label X" (spread out)

### Key Concept: `topologyKey`
Defines what "near" or "away" means:
- `kubernetes.io/hostname` → same/different **node**
- `topology.kubernetes.io/zone` → same/different **zone**
- `topology.kubernetes.io/region` → same/different **region**

### Basic: Pod Affinity (co-locate cache with web)

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: cache
spec:
  affinity:
    podAffinity:
      requiredDuringSchedulingIgnoredDuringExecution:
      - labelSelector:
          matchExpressions:
          - key: app
            operator: In
            values:
            - web
        topologyKey: kubernetes.io/hostname    # Same node as "web" pods
  containers:
  - name: redis
    image: redis
```

### Basic: Pod Anti-Affinity (spread replicas across nodes)

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: web
spec:
  replicas: 3
  template:
    metadata:
      labels:
        app: web
    spec:
      affinity:
        podAntiAffinity:
          requiredDuringSchedulingIgnoredDuringExecution:
          - labelSelector:
              matchExpressions:
              - key: app
                operator: In
                values:
                - web
            topologyKey: kubernetes.io/hostname   # No two "web" pods on same node
      containers:
      - name: nginx
        image: nginx
```

### Advanced: Soft Anti-Affinity (prefer spreading but allow co-location)

```yaml
spec:
  affinity:
    podAntiAffinity:
      preferredDuringSchedulingIgnoredDuringExecution:
      - weight: 100
        podAffinityTerm:
          labelSelector:
            matchExpressions:
            - key: app
              operator: In
              values:
              - web
          topologyKey: topology.kubernetes.io/zone
```

---

## 5. Topology Spread Constraints

### What is it?
Controls **how evenly pods are distributed** across topology domains (zones, nodes, regions). More powerful and flexible than pod anti-affinity for spreading.

### Why not just use Pod Anti-Affinity?
- Anti-Affinity is binary: "don't co-locate" or "prefer not to"
- Topology Spread gives **fine-grained control** over skew (imbalance)

### Key Fields

| Field | Meaning |
|-------|---------|
| `maxSkew` | Maximum allowed difference in pod count between domains |
| `topologyKey` | The domain to spread across (zone, node, etc.) |
| `whenUnsatisfiable` | What to do if constraint can't be met |
| `labelSelector` | Which pods to count for spreading |

### `whenUnsatisfiable` Options

| Value | Meaning |
|-------|---------|
| `DoNotSchedule` | Hard constraint — don't schedule if violates |
| `ScheduleAnyway` | Soft constraint — schedule but minimize skew |

### Basic Example: Spread across zones

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: web
spec:
  replicas: 6
  template:
    metadata:
      labels:
        app: web
    spec:
      topologySpreadConstraints:
      - maxSkew: 1
        topologyKey: topology.kubernetes.io/zone
        whenUnsatisfiable: DoNotSchedule
        labelSelector:
          matchLabels:
            app: web
      containers:
      - name: nginx
        image: nginx
```

### What `maxSkew: 1` means visually:

```
Zone A: 2 pods  ✓
Zone B: 2 pods  ✓  (skew = 0, which is ≤ 1)
Zone C: 2 pods  ✓

Zone A: 3 pods  ✓
Zone B: 2 pods  ✓  (skew = 1, which is ≤ 1)
Zone C: 2 pods  ✓

Zone A: 4 pods  ✗
Zone B: 2 pods  ✗  (skew = 2, which is > 1) VIOLATION
Zone C: 2 pods  ✗
```

### Advanced: Multiple constraints (spread across zones AND nodes)

```yaml
spec:
  topologySpreadConstraints:
  - maxSkew: 1
    topologyKey: topology.kubernetes.io/zone
    whenUnsatisfiable: DoNotSchedule
    labelSelector:
      matchLabels:
        app: web
  - maxSkew: 1
    topologyKey: kubernetes.io/hostname
    whenUnsatisfiable: ScheduleAnyway    # Soft for node-level
    labelSelector:
      matchLabels:
        app: web
```

### Advanced: `minDomains` (Kubernetes 1.25+)

```yaml
spec:
  topologySpreadConstraints:
  - maxSkew: 1
    topologyKey: topology.kubernetes.io/zone
    whenUnsatisfiable: DoNotSchedule
    minDomains: 3       # Require at least 3 zones to have pods
    labelSelector:
      matchLabels:
        app: web
```

### Advanced: `matchLabelKeys` (Kubernetes 1.27+)

Automatically uses the pod's own labels for per-revision spreading (useful with rolling updates):

```yaml
spec:
  topologySpreadConstraints:
  - maxSkew: 1
    topologyKey: kubernetes.io/hostname
    whenUnsatisfiable: DoNotSchedule
    matchLabelKeys:
    - pod-template-hash    # Each ReplicaSet revision spreads independently
```

---

## 6. Priority Classes & Pod Priority

### What is it?
Priority Classes assign an **importance level** to pods. When the cluster is full, the scheduler can **preempt** (evict) lower-priority pods to make room for higher-priority ones.

### How it works

```
High-priority pod needs scheduling
        │
        ▼
No nodes have capacity
        │
        ▼
Scheduler finds nodes with lower-priority pods
        │
        ▼
Evicts lower-priority pods → schedules high-priority pod
```

### Built-in Priority Classes

| Name | Value | Purpose |
|------|-------|---------|
| `system-cluster-critical` | 2000000000 | Critical cluster components (coredns, etc.) |
| `system-node-critical` | 2000001000 | Critical node components (kube-proxy, etc.) |

### Basic: Create a PriorityClass

```yaml
apiVersion: scheduling.k8s.io/v1
kind: PriorityClass
metadata:
  name: high-priority
value: 1000000              # Higher number = higher priority
globalDefault: false        # Don't make this the default for all pods
preemptionPolicy: PreemptLowerPriority   # Can preempt lower-priority pods
description: "For production-critical workloads"
```

### Basic: Use in a Pod

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: critical-app
spec:
  priorityClassName: high-priority
  containers:
  - name: app
    image: my-app:latest
```

### Multiple Priority Levels (Real-World Setup)

```yaml
# Background jobs - can be preempted
apiVersion: scheduling.k8s.io/v1
kind: PriorityClass
metadata:
  name: background
value: 100
preemptionPolicy: Never         # These pods never preempt others
description: "Background batch jobs"
---
# Standard workloads
apiVersion: scheduling.k8s.io/v1
kind: PriorityClass
metadata:
  name: standard
value: 1000
description: "Standard applications"
---
# Production critical
apiVersion: scheduling.k8s.io/v1
kind: PriorityClass
metadata:
  name: production-critical
value: 10000
description: "Production-facing services"
```

### `preemptionPolicy` Options

| Value | Meaning |
|-------|---------|
| `PreemptLowerPriority` | Default — can evict lower-priority pods |
| `Never` | High priority for scheduling order, but won't evict others |

### Advanced: How Preemption Works Step-by-Step

```
1. Pod "critical-app" (priority=10000) is Pending
2. Scheduler can't find a node with enough resources
3. Scheduler evaluates each node:
   - Node-1: has pod "batch-job" (priority=100) using 2 CPU
   - If we evict "batch-job", critical-app fits!
4. Scheduler nominates Node-1 as preemption target
5. "batch-job" gets graceful termination (respects terminationGracePeriodSeconds)
6. After eviction, "critical-app" schedules on Node-1
```

---

## 7. Resource Requests and Limits

### What is it?
Defines how much CPU/memory a pod **needs** (requests) and the **maximum** it can use (limits).

### The Difference

| Field | Purpose | Used by |
|-------|---------|---------|
| `requests` | Guaranteed minimum resources | Scheduler (for placement decisions) |
| `limits` | Maximum allowed usage | Kubelet (enforces at runtime) |

### Basic Example

```yaml
spec:
  containers:
  - name: app
    image: my-app
    resources:
      requests:
        cpu: "250m"        # 0.25 CPU cores guaranteed
        memory: "128Mi"    # 128 MiB guaranteed
      limits:
        cpu: "500m"        # Max 0.5 CPU cores
        memory: "256Mi"    # Max 256 MiB (OOMKilled if exceeded)
```

### QoS Classes (assigned automatically)

| QoS Class | Condition | Eviction Priority |
|-----------|-----------|-------------------|
| `Guaranteed` | requests == limits for all containers | Last to be evicted |
| `Burstable` | At least one request set, requests ≠ limits | Middle |
| `BestEffort` | No requests or limits set | First to be evicted |

### Advanced: LimitRange (namespace defaults)

```yaml
apiVersion: v1
kind: LimitRange
metadata:
  name: default-limits
  namespace: production
spec:
  limits:
  - default:           # Default limits
      cpu: "500m"
      memory: "256Mi"
    defaultRequest:    # Default requests
      cpu: "100m"
      memory: "128Mi"
    max:               # Maximum allowed
      cpu: "2"
      memory: "2Gi"
    min:               # Minimum allowed
      cpu: "50m"
      memory: "64Mi"
    type: Container
```

### Advanced: ResourceQuota (namespace totals)

```yaml
apiVersion: v1
kind: ResourceQuota
metadata:
  name: team-quota
  namespace: team-a
spec:
  hard:
    requests.cpu: "10"
    requests.memory: "20Gi"
    limits.cpu: "20"
    limits.memory: "40Gi"
    pods: "50"
```

---

## 8. Pod Overhead

### What is it?
Accounts for resources consumed by the pod's **sandbox/runtime** (not the containers themselves). Relevant for VMs-in-containers (like Kata Containers) or heavy runtimes.

```yaml
apiVersion: node.k8s.io/v1
kind: RuntimeClass
metadata:
  name: kata-containers
handler: kata
overhead:
  podFixed:
    cpu: "250m"
    memory: "120Mi"
```

The scheduler adds this overhead to the pod's resource requests when making placement decisions.

---

## 9. Scheduler Profiles & Plugins

### What is it?
Kubernetes scheduler is plugin-based. You can configure which plugins run at each scheduling stage.

### Scheduling Stages (Pipeline)

```
Pod enters queue
     │
     ▼
┌─────────────┐
│  PreFilter   │  → Quick checks (does pod fit anywhere?)
└──────┬──────┘
       ▼
┌─────────────┐
│   Filter     │  → Remove nodes that don't meet requirements
└──────┬──────┘
       ▼
┌─────────────┐
│  PostFilter  │  → Handle preemption if no node found
└──────┬──────┘
       ▼
┌─────────────┐
│   Score      │  → Rank remaining nodes (higher = better)
└──────┬──────┘
       ▼
┌─────────────┐
│   Bind       │  → Assign pod to the winning node
└─────────────┘
```

### Advanced: Custom Scheduler Profile

```yaml
apiVersion: kubescheduler.config.k8s.io/v1
kind: KubeSchedulerConfiguration
profiles:
- schedulerName: default-scheduler
  plugins:
    score:
      disabled:
      - name: NodeResourcesBalancedAllocation
      enabled:
      - name: NodeResourcesFit
        weight: 2
```

---

## 10. Pod Topology Aware Routing (formerly Topology Aware Hints)

### What is it?
Routes traffic to pods in the **same zone** as the client to reduce latency and cross-zone costs.

```yaml
apiVersion: v1
kind: Service
metadata:
  name: my-service
  annotations:
    service.kubernetes.io/topology-mode: Auto
spec:
  selector:
    app: my-app
  ports:
  - port: 80
```

When enabled, kube-proxy/EndpointSlice controller hints at zone-local endpoints so traffic stays in-zone.

---

## 11. Node Selectors (Simple Placement)

### What is it?
The simplest way to constrain pods to specific nodes — matches node labels exactly.

```yaml
spec:
  nodeSelector:
    disktype: ssd
    gpu: "true"
```

Less powerful than Node Affinity but simpler for basic cases.

---

## 12. RuntimeClass

### What is it?
Allows running pods with different container runtimes (runc, gVisor, Kata Containers).

```yaml
apiVersion: node.k8s.io/v1
kind: RuntimeClass
metadata:
  name: gvisor
handler: runsc
---
apiVersion: v1
kind: Pod
metadata:
  name: sandboxed-pod
spec:
  runtimeClassName: gvisor
  containers:
  - name: app
    image: my-app
```

---

## 13. Pod Security Standards (PSA)

### What is it?
Namespace-level policies controlling what pods can do (replaces PodSecurityPolicy).

### Three Levels

| Level | Meaning |
|-------|---------|
| `privileged` | No restrictions |
| `baseline` | Minimal restrictions (no hostNetwork, no privileged containers) |
| `restricted` | Hardened (non-root, read-only root fs, drop ALL caps) |

### Three Modes

| Mode | Action |
|------|--------|
| `enforce` | Reject violating pods |
| `audit` | Log violations but allow |
| `warn` | Warn user but allow |

```yaml
apiVersion: v1
kind: Namespace
metadata:
  name: production
  labels:
    pod-security.kubernetes.io/enforce: restricted
    pod-security.kubernetes.io/audit: restricted
    pod-security.kubernetes.io/warn: restricted
```

---

## 14. Network Policies

### What is it?
Firewall rules for pod-to-pod traffic. By default, all pods can talk to all pods. NetworkPolicies restrict this.

### Basic: Allow only specific ingress

```yaml
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: allow-frontend-to-backend
  namespace: production
spec:
  podSelector:
    matchLabels:
      app: backend
  policyTypes:
  - Ingress
  ingress:
  - from:
    - podSelector:
        matchLabels:
          app: frontend
    ports:
    - protocol: TCP
      port: 8080
```

### Advanced: Default deny all traffic

```yaml
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: deny-all
spec:
  podSelector: {}       # Applies to ALL pods in namespace
  policyTypes:
  - Ingress
  - Egress
  # No ingress/egress rules = deny everything
```

---

## 15. Horizontal Pod Autoscaler (HPA)

### What is it?
Automatically scales pod replicas based on CPU, memory, or custom metrics.

```yaml
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: web-hpa
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: web
  minReplicas: 2
  maxReplicas: 10
  metrics:
  - type: Resource
    resource:
      name: cpu
      target:
        type: Utilization
        averageUtilization: 70    # Scale up when CPU > 70%
  behavior:
    scaleDown:
      stabilizationWindowSeconds: 300   # Wait 5 min before scaling down
      policies:
      - type: Percent
        value: 10
        periodSeconds: 60               # Scale down max 10% per minute
```

---

## 16. Vertical Pod Autoscaler (VPA)

### What is it?
Automatically adjusts resource **requests and limits** for containers based on actual usage.

```yaml
apiVersion: autoscaling.k8s.io/v1
kind: VerticalPodAutoscaler
metadata:
  name: my-app-vpa
spec:
  targetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: my-app
  updatePolicy:
    updateMode: "Auto"      # Auto, Recreate, Initial, Off
  resourcePolicy:
    containerPolicies:
    - containerName: app
      minAllowed:
        cpu: "100m"
        memory: "128Mi"
      maxAllowed:
        cpu: "2"
        memory: "4Gi"
```

---

## Summary: How All Features Work Together

```
                    ┌─────────────────────────────────────┐
                    │         Pod Scheduling Flow          │
                    └─────────────────┬───────────────────┘
                                      │
                    ┌─────────────────▼───────────────────┐
                    │  1. Priority Class                    │
                    │     → Determines scheduling order    │
                    │     → Enables preemption             │
                    └─────────────────┬───────────────────┘
                                      │
                    ┌─────────────────▼───────────────────┐
                    │  2. Resource Requests                 │
                    │     → Filters nodes with capacity    │
                    └─────────────────┬───────────────────┘
                                      │
                    ┌─────────────────▼───────────────────┐
                    │  3. Taints/Tolerations               │
                    │     → Filters nodes pod can't go to  │
                    └─────────────────┬───────────────────┘
                                      │
                    ┌─────────────────▼───────────────────┐
                    │  4. Node Affinity / nodeSelector     │
                    │     → Filters to matching nodes      │
                    └─────────────────┬───────────────────┘
                                      │
                    ┌─────────────────▼───────────────────┐
                    │  5. Pod Affinity/Anti-Affinity       │
                    │     → Co-locate or separate pods     │
                    └─────────────────┬───────────────────┘
                                      │
                    ┌─────────────────▼───────────────────┐
                    │  6. Topology Spread Constraints      │
                    │     → Even distribution across zones │
                    └─────────────────┬───────────────────┘
                                      │
                    ┌─────────────────▼───────────────────┐
                    │  7. Scoring & Binding                 │
                    │     → Pick best node, assign pod     │
                    └─────────────────────────────────────┘

               Post-Scheduling Protection:
               ┌──────────────────────────────────────────┐
               │  PDB → Protects during voluntary eviction │
               │  HPA → Scales replicas based on load      │
               │  VPA → Right-sizes resource requests      │
               └──────────────────────────────────────────┘
```

### Quick Reference: When to Use What

| Scenario | Feature |
|----------|---------|
| Dedicated GPU nodes | Taints + Tolerations |
| Spread pods across AZs | Topology Spread Constraints |
| Keep cache near app server | Pod Affinity |
| No two replicas on same node | Pod Anti-Affinity |
| Pods only on SSD nodes | Node Affinity / nodeSelector |
| Protect during upgrades | PDB |
| Critical pod gets resources first | Priority Class |
| Auto-scale based on traffic | HPA |
| Right-size pod resources | VPA |
| Restrict pod capabilities | Pod Security Standards |
| Control pod-to-pod traffic | Network Policies |
| Harden container runtime | SecurityContext |

---

## 17. SecurityContext

### What is it?
`securityContext` defines **privilege and access control settings** for a Pod or Container. It controls things like: which user runs the process, whether the container is privileged, filesystem permissions, Linux capabilities, and more.

### Two Levels

| Level | Scope | Field |
|-------|-------|-------|
| **Pod-level** | Applies to ALL containers in the pod | `spec.securityContext` |
| **Container-level** | Applies to a SINGLE container | `spec.containers[].securityContext` |

> Container-level settings **override** pod-level settings when both are specified.

---

### Basic: Run as Non-Root User

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: secure-pod
spec:
  securityContext:
    runAsNonRoot: true       # Fail if image tries to run as root
    runAsUser: 1000          # Run all containers as UID 1000
    runAsGroup: 3000         # Primary GID 3000
    fsGroup: 2000            # All mounted volumes owned by GID 2000
  containers:
  - name: app
    image: my-app:latest
```

### What each field does:

| Field | Purpose |
|-------|---------|
| `runAsUser` | UID to run the container process as |
| `runAsGroup` | Primary GID for the container process |
| `runAsNonRoot` | Kubelet rejects the pod if container would run as root (UID 0) |
| `fsGroup` | GID applied to all mounted volumes — files created will have this group |

---

### Basic: Read-Only Root Filesystem

Prevents the container from writing to its filesystem (forces use of volumes for state):

```yaml
spec:
  containers:
  - name: app
    image: my-app
    securityContext:
      readOnlyRootFilesystem: true
    volumeMounts:
    - name: tmp
      mountPath: /tmp        # Writable tmp via volume
  volumes:
  - name: tmp
    emptyDir: {}
```

---

### Intermediate: Linux Capabilities

By default, containers get a limited set of Linux capabilities. You can **drop** or **add** specific ones:

```yaml
spec:
  containers:
  - name: app
    image: my-app
    securityContext:
      capabilities:
        drop:
        - ALL                 # Drop everything first
        add:
        - NET_BIND_SERVICE    # Only add back what's needed (bind port < 1024)
```

### Common Capabilities

| Capability | What it allows |
|-----------|----------------|
| `NET_BIND_SERVICE` | Bind to ports < 1024 |
| `NET_RAW` | Use raw sockets (ping, tcpdump) |
| `SYS_TIME` | Modify system clock |
| `SYS_PTRACE` | Trace/debug other processes |
| `NET_ADMIN` | Network configuration (iptables, routing) |
| `SYS_ADMIN` | Broad admin ops (mount, namespaces) — avoid! |

### Best Practice: Drop ALL, add only what's needed

```yaml
capabilities:
  drop: ["ALL"]
  add: ["NET_BIND_SERVICE"]
```

---

### Intermediate: Privileged Containers

A **privileged** container has full access to the host — almost no isolation. Use with extreme caution.

```yaml
spec:
  containers:
  - name: node-debugger
    image: busybox
    securityContext:
      privileged: true       # Full host access — DANGEROUS
```

> **When to use:** CNI plugins, device plugins, node-level debugging. Never for application workloads.

---

### Intermediate: Privilege Escalation

Controls whether a child process can gain more privileges than its parent:

```yaml
spec:
  containers:
  - name: app
    image: my-app
    securityContext:
      allowPrivilegeEscalation: false    # Blocks setuid, setgid binaries
```

> Setting `allowPrivilegeEscalation: false` also ensures `no_new_privs` flag is set on the process.

---

### Advanced: SELinux Context

Assign SELinux labels to containers:

```yaml
spec:
  securityContext:
    seLinuxOptions:
      level: "s0:c123,c456"    # MCS label
      type: "container_t"
      role: "system_r"
      user: "system_u"
```

---

### Advanced: Seccomp Profiles

Restrict which **system calls** the container can make:

```yaml
spec:
  securityContext:
    seccompProfile:
      type: RuntimeDefault     # Use container runtime's default profile
```

| Type | Meaning |
|------|---------|
| `RuntimeDefault` | CRI's built-in seccomp profile (blocks ~40 dangerous syscalls) |
| `Unconfined` | No restrictions (default if not specified) |
| `Localhost` | Custom profile from node's disk |

### Custom seccomp profile:

```yaml
spec:
  securityContext:
    seccompProfile:
      type: Localhost
      localhostProfile: profiles/my-app.json   # Relative to kubelet's seccomp dir
```

---

### Advanced: AppArmor

Restrict container behavior via AppArmor profiles:

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: apparmor-pod
  annotations:
    container.apparmor.security.beta.kubernetes.io/app: runtime/default
spec:
  containers:
  - name: app
    image: my-app
```

From Kubernetes 1.30+, AppArmor moved to a native field:

```yaml
spec:
  containers:
  - name: app
    image: my-app
    securityContext:
      appArmorProfile:
        type: RuntimeDefault
```

---

### Advanced: Proc Mount

Controls what's visible in `/proc` inside the container:

```yaml
spec:
  containers:
  - name: app
    securityContext:
      procMount: Unmasked    # Needed for nested containers
      # Default is "Default" which masks sensitive /proc paths
```

---

### Complete Hardened Pod Example

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: hardened-pod
spec:
  securityContext:
    runAsNonRoot: true
    runAsUser: 65534          # nobody
    runAsGroup: 65534
    fsGroup: 65534
    seccompProfile:
      type: RuntimeDefault
  containers:
  - name: app
    image: my-app:latest
    securityContext:
      allowPrivilegeEscalation: false
      readOnlyRootFilesystem: true
      capabilities:
        drop:
        - ALL
    resources:
      requests:
        cpu: "100m"
        memory: "128Mi"
      limits:
        cpu: "500m"
        memory: "256Mi"
    volumeMounts:
    - name: tmp
      mountPath: /tmp
  volumes:
  - name: tmp
    emptyDir:
      sizeLimit: "64Mi"
```

---

### SecurityContext vs Pod Security Standards (PSA)

| Feature | SecurityContext | PSA |
|---------|---------------|-----|
| Scope | Per pod/container | Per namespace |
| Who sets it | Developer in pod spec | Admin via namespace labels |
| Enforcement | Kubelet runs with these settings | Admission controller rejects violations |
| Relationship | PSA **requires** pods to have correct securityContext settings |

**How they work together:**

```
Namespace label: pod-security.kubernetes.io/enforce: restricted
                          │
                          ▼
Pod submitted ──► Admission Controller checks:
                    ✓ runAsNonRoot: true?
                    ✓ allowPrivilegeEscalation: false?
                    ✓ capabilities.drop: ALL?
                    ✓ seccompProfile set?
                          │
                    If any missing → REJECTED
                    If all present → ALLOWED → kubelet enforces
```

---

### Quick Reference: SecurityContext Fields

| Field | Level | Purpose |
|-------|-------|---------|
| `runAsUser` | Pod/Container | UID for the process |
| `runAsGroup` | Pod/Container | Primary GID |
| `runAsNonRoot` | Pod/Container | Reject if runs as root |
| `fsGroup` | Pod only | GID for volume ownership |
| `fsGroupChangePolicy` | Pod only | `Always` or `OnRootMismatch` |
| `supplementalGroups` | Pod only | Additional GIDs |
| `readOnlyRootFilesystem` | Container only | Make rootfs read-only |
| `allowPrivilegeEscalation` | Container only | Block setuid/setgid |
| `privileged` | Container only | Full host access |
| `capabilities` | Container only | Add/drop Linux capabilities |
| `seccompProfile` | Pod/Container | Restrict syscalls |
| `seLinuxOptions` | Pod/Container | SELinux labels |
| `appArmorProfile` | Container only | AppArmor profile |
| `procMount` | Container only | /proc visibility |

---

## 18. Container Types in Kubernetes

### Overview: Types of Containers in a Pod

```
┌──────────────────────────────────────────────────────────────┐
│                           POD                                 │
│                                                              │
│  ┌──────────────┐   ┌──────────────┐   ┌──────────────┐    │
│  │Init Container│──►│Init Container│──►│Init Container│    │
│  │     #1       │   │     #2       │   │     #3       │    │
│  └──────────────┘   └──────────────┘   └──────────────┘    │
│         │                                      │             │
│         ▼ (all init containers complete)       ▼             │
│  ┌─────────────────────────────────────────────────────┐    │
│  │              Main Containers (run in parallel)        │    │
│  │  ┌──────────┐  ┌──────────┐  ┌──────────────────┐  │    │
│  │  │   App    │  │ Sidecar  │  │ Sidecar (native) │  │    │
│  │  │Container │  │Container │  │ initContainer w/  │  │    │
│  │  │          │  │          │  │ restartPolicy:    │  │    │
│  │  │          │  │          │  │ Always            │  │    │
│  │  └──────────┘  └──────────┘  └──────────────────┘  │    │
│  └─────────────────────────────────────────────────────┘    │
│                                                              │
│  ┌─────────────────────────────────────────────────────┐    │
│  │  Ephemeral Containers (injected for debugging)       │    │
│  │  ┌──────────────┐                                    │    │
│  │  │ Debug Shell  │  ← added at runtime via kubectl   │    │
│  │  └──────────────┘                                    │    │
│  └─────────────────────────────────────────────────────┘    │
└──────────────────────────────────────────────────────────────┘
```

---

### 18.1 Init Containers

#### What is it?
Init containers run **before** the main app containers start. They run **sequentially** (one after another), and each must **complete successfully** before the next one starts.

#### Key Differences from Regular Containers

| Feature | Init Containers | Regular Containers |
|---------|----------------|-------------------|
| Run order | Sequential, one at a time | All start in parallel |
| Must complete | Yes (exit 0) before next starts | Run continuously |
| Restart on failure | Re-runs until success | Depends on restartPolicy |
| Probes | No readiness/liveness probes | Has probes |
| Resource limits | Calculated separately | Combined with others |

#### Use Cases

| Use Case | Example |
|----------|---------|
| Wait for a dependency | Wait until database is reachable |
| Clone/download data | `git clone` a config repo |
| Generate config files | Template config from environment |
| Database migrations | Run schema migration before app starts |
| Permission setup | `chmod`/`chown` on mounted volumes |
| Register with service mesh | Wait for sidecar proxy to be ready |

#### Basic Example

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: myapp
spec:
  initContainers:
  - name: wait-for-db
    image: busybox
    command: ['sh', '-c', 'until nslookup mysql-service; do echo waiting for db; sleep 2; done']
  - name: init-schema
    image: my-migration-tool
    command: ['./migrate', '--up']
  containers:
  - name: app
    image: my-app:latest
    ports:
    - containerPort: 8080
```

#### Execution Flow

```
Pod Created
    │
    ▼
Init Container #1: "wait-for-db"
    │ Runs until exit 0 (db is reachable)
    │ If fails → restart init container (NOT move to next)
    ▼
Init Container #2: "init-schema"
    │ Runs migration
    │ Exit 0
    ▼
Main containers start (app)
```

#### Advanced: Resource Calculation

Init container resources are calculated as the **max** of all init containers (since they run sequentially), not the sum:

```yaml
initContainers:
- name: init-1
  resources:
    requests:
      cpu: "500m"       # These don't add up
      memory: "256Mi"
- name: init-2
  resources:
    requests:
      cpu: "200m"       # Max is used: 500m CPU, 256Mi memory
      memory: "128Mi"
containers:
- name: app
  resources:
    requests:
      cpu: "250m"
      memory: "512Mi"

# Effective pod requests = max(init requests, sum of container requests)
# = max(500m, 250m) CPU = 500m
# = max(256Mi, 512Mi) memory = 512Mi
```

---

### 18.2 Sidecar Containers

#### What is it?
A sidecar is a container that runs **alongside** the main application container in the same pod. It augments or extends the main container's functionality.

#### Two Ways to Create Sidecars

**1. Traditional Sidecar (regular container in the pod):**

```yaml
spec:
  containers:
  - name: app
    image: my-app
  - name: log-shipper       # Sidecar — runs alongside app
    image: fluentd
```

**2. Native Sidecar (Kubernetes 1.28+) — Init container with `restartPolicy: Always`:**

```yaml
spec:
  initContainers:
  - name: istio-proxy
    image: istio/proxyv2
    restartPolicy: Always    # ← This makes it a native sidecar
  containers:
  - name: app
    image: my-app
```

#### Native Sidecar Advantages (1.28+)

| Feature | Traditional Sidecar | Native Sidecar |
|---------|-------------------|----------------|
| Startup order | Starts with app (no guarantee) | Starts BEFORE app containers |
| Shutdown order | Killed with app | Killed AFTER app containers exit |
| Job completion | Pod never completes (sidecar keeps running) | Pod completes when main container exits |
| Readiness | Not checked before app starts | Must be ready before app starts |

#### Common Sidecar Patterns

| Pattern | Sidecar Purpose | Example |
|---------|-----------------|---------|
| **Service Mesh Proxy** | Handle network traffic | Envoy/Istio proxy |
| **Log Collection** | Ship logs to central system | Fluentd, Filebeat |
| **Config Reload** | Watch and reload config | ConfigMap watcher |
| **TLS Termination** | Handle certificates | nginx SSL proxy |
| **Monitoring** | Export metrics | Prometheus exporter |
| **Vault Agent** | Inject secrets | HashiCorp Vault agent |

#### Full Example: App + Log Shipper + Proxy

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: web-app
spec:
  initContainers:
  - name: envoy-proxy
    image: envoyproxy/envoy:latest
    restartPolicy: Always        # Native sidecar — starts first, stops last
    ports:
    - containerPort: 9901
  containers:
  - name: app
    image: my-web-app:latest
    ports:
    - containerPort: 8080
    volumeMounts:
    - name: logs
      mountPath: /var/log/app
  - name: log-shipper
    image: fluentd:latest
    volumeMounts:
    - name: logs
      mountPath: /var/log/app
      readOnly: true
  volumes:
  - name: logs
    emptyDir: {}
```

---

### 18.3 Ephemeral Containers

#### What is it?
Ephemeral containers are **temporary containers** injected into a **running pod** for debugging purposes. They cannot be defined in the pod spec — they're added at runtime.

#### Why?
- Distroless images have no shell (`/bin/sh` not available)
- Production pods shouldn't include debugging tools
- You need to inspect a pod without restarting it

#### Basic: Add a debug container to a running pod

```bash
# Attach a debug container to a running pod
kubectl debug -it my-pod --image=busybox --target=app

# --target=app → share process namespace with the "app" container
#                so you can see its processes with ps
```

#### What happens

```
Running Pod "my-pod"
┌─────────────────────────────────┐
│ Container: app                  │
│   PID 1: /app/server           │
│                                 │
│ + Ephemeral Container added     │
│   image: busybox                │
│   PID namespace shared          │
│   Can run: ps, ls /proc/1       │
└─────────────────────────────────┘
```

#### Key Characteristics

| Property | Value |
|----------|-------|
| Defined in pod spec? | No — added via API at runtime |
| Ports | Not allowed |
| Resource requests/limits | Not allowed |
| Probes (liveness/readiness) | Not allowed |
| Restartable | No — once it exits, it's done |
| Removable | No — stays in pod status until pod is deleted |

#### Advanced: Debug with a copy of the pod

```bash
# Create a copy of the pod with a debug container (original pod untouched)
kubectl debug my-pod -it --image=ubuntu --copy-to=debug-pod

# Copy and change the command (replace entrypoint with shell)
kubectl debug my-pod -it --image=ubuntu --copy-to=debug-pod --container=app -- sh
```

#### Advanced: Debug a node

```bash
# Create a debugging pod on a specific node (host namespace access)
kubectl debug node/my-node -it --image=ubuntu

# This creates a pod with hostPID, hostNetwork, and mounts host's /
# The host filesystem is at /host inside the debug pod
```

---

### 18.4 Debug Pods (kubectl debug)

#### What is it?
`kubectl debug` is a command that creates ephemeral containers or pod copies for troubleshooting.

#### Three Modes

| Mode | Command | Use Case |
|------|---------|----------|
| Ephemeral container | `kubectl debug -it pod/name --image=busybox` | Debug running pod without restart |
| Pod copy | `kubectl debug pod/name --copy-to=debug --image=busybox` | Debug with modified pod |
| Node debugging | `kubectl debug node/name --image=ubuntu` | Debug node-level issues |

#### Practical Debugging Examples

```bash
# 1. Debug a CrashLoopBackOff pod (can't exec because it keeps restarting)
kubectl debug -it crashy-pod --image=busybox --target=app

# 2. Debug distroless image (no shell in the image)
kubectl debug -it my-pod --image=nicolaka/netshoot --target=app
# Now you have: curl, dig, tcpdump, ss, ip, etc.

# 3. Debug networking from a pod's perspective
kubectl debug -it my-pod --image=nicolaka/netshoot -- bash
# Run: dig kubernetes.default, curl http://other-service:8080

# 4. Debug with same environment variables (copy pod)
kubectl debug my-pod -it --copy-to=debug-pod --share-processes

# 5. Override entrypoint to prevent crash
kubectl debug my-pod -it --copy-to=debug-pod --container=app -- sleep infinity
```

---

### 18.5 Multi-Container Pod Patterns (Summary)

| Pattern | Description | Example |
|---------|-------------|---------|
| **Sidecar** | Extends main container | Log shipper, proxy, config reloader |
| **Ambassador** | Proxy to external services | Local DB proxy, API gateway |
| **Adapter** | Transform output format | Log format converter, metrics adapter |
| **Init** | Setup before main starts | Schema migration, config download |

---

## 19. Complete Kubernetes Resource Specs — Full Breakdown

### The Universal Structure

Every Kubernetes resource follows this structure:

```yaml
apiVersion: <group/version>    # Which API to use
kind: <ResourceType>           # What type of object
metadata:                      # Identity & organization
  name: ...
  namespace: ...
  labels: ...
  annotations: ...
spec:                          # Desired state (what YOU want)
  ...
status:                        # Actual state (what K8s reports) — READ ONLY
  ...
```

---

### 19.1 Pod Spec — Complete Breakdown

```yaml
apiVersion: v1                          # Core API group, version 1
kind: Pod
metadata:
  name: my-pod                          # Unique name within namespace
  namespace: default                    # Namespace (default if omitted)
  labels:                               # Key-value pairs for selection
    app: web
    version: v1
    environment: production
  annotations:                          # Non-identifying metadata
    description: "Main web server"
    prometheus.io/scrape: "true"
  ownerReferences: []                   # Who owns this pod (set by controllers)
spec:
  # ─── SCHEDULING ───────────────────────────────────────────
  nodeName: ""                          # Direct node assignment (bypasses scheduler)
  nodeSelector:                         # Simple label matching
    disktype: ssd
  affinity:                             # Advanced scheduling rules
    nodeAffinity: ...
    podAffinity: ...
    podAntiAffinity: ...
  topologySpreadConstraints: []         # Even distribution
  tolerations: []                       # Allow scheduling on tainted nodes
  priorityClassName: ""                 # Priority for scheduling/preemption
  schedulerName: default-scheduler      # Which scheduler to use
  runtimeClassName: ""                  # Container runtime (kata, gvisor)
  overhead: {}                          # Runtime overhead resources
  preemptionPolicy: PreemptLowerPriority

  # ─── INIT CONTAINERS ─────────────────────────────────────
  initContainers:
  - name: init-db
    image: busybox:1.35
    command: ['sh', '-c', 'until nc -z db 5432; do sleep 1; done']
    restartPolicy: Always               # If set → native sidecar (1.28+)
    resources:
      requests:
        cpu: "50m"
        memory: "32Mi"
    volumeMounts:
    - name: config
      mountPath: /etc/config
    env:
    - name: DB_HOST
      value: "postgres"

  # ─── MAIN CONTAINERS ─────────────────────────────────────
  containers:
  - name: app                           # Container name (unique in pod)
    image: my-app:v2.1.0                # Image with tag/digest
    imagePullPolicy: IfNotPresent       # Always, Never, IfNotPresent
    command: ["/app/server"]            # Override ENTRYPOINT
    args: ["--port=8080"]               # Override CMD

    # --- Ports ---
    ports:
    - name: http
      containerPort: 8080               # Informational — not enforced
      protocol: TCP

    # --- Environment ---
    env:
    - name: APP_ENV
      value: "production"               # Static value
    - name: DB_PASSWORD
      valueFrom:
        secretKeyRef:                   # From Secret
          name: db-secret
          key: password
    - name: CONFIG_MAP_VAL
      valueFrom:
        configMapKeyRef:                # From ConfigMap
          name: app-config
          key: log-level
    - name: POD_NAME
      valueFrom:
        fieldRef:                       # From pod metadata
          fieldPath: metadata.name
    - name: CPU_LIMIT
      valueFrom:
        resourceFieldRef:               # From resource limits
          containerName: app
          resource: limits.cpu
    envFrom:
    - configMapRef:                     # ALL keys from ConfigMap as env vars
        name: app-config
    - secretRef:                        # ALL keys from Secret as env vars
        name: app-secrets

    # --- Resources ---
    resources:
      requests:
        cpu: "250m"                     # 0.25 cores guaranteed
        memory: "256Mi"                 # 256 MiB guaranteed
        ephemeral-storage: "1Gi"
      limits:
        cpu: "1"                        # Max 1 core
        memory: "512Mi"                 # OOMKilled if exceeded
        ephemeral-storage: "2Gi"

    # --- Volume Mounts ---
    volumeMounts:
    - name: data
      mountPath: /app/data
      readOnly: false
      subPath: app-specific             # Mount only a subpath of volume
    - name: config
      mountPath: /etc/config
      readOnly: true
    - name: secrets
      mountPath: /etc/secrets
      readOnly: true

    # --- Health Checks ---
    startupProbe:                       # Slow-starting apps — checked first
      httpGet:
        path: /healthz
        port: 8080
      failureThreshold: 30
      periodSeconds: 10                 # 30 × 10s = 5 min to start

    livenessProbe:                      # Is the app alive? Kill if fails.
      httpGet:
        path: /healthz
        port: 8080
      initialDelaySeconds: 0
      periodSeconds: 10
      timeoutSeconds: 5
      failureThreshold: 3

    readinessProbe:                     # Is the app ready for traffic?
      httpGet:
        path: /ready
        port: 8080
      initialDelaySeconds: 5
      periodSeconds: 5
      successThreshold: 1
      failureThreshold: 3

    # --- Lifecycle Hooks ---
    lifecycle:
      postStart:
        exec:
          command: ["/bin/sh", "-c", "echo started > /tmp/started"]
      preStop:
        exec:
          command: ["/bin/sh", "-c", "sleep 10"]  # Graceful shutdown

    # --- Security ---
    securityContext:
      runAsUser: 1000
      runAsGroup: 3000
      runAsNonRoot: true
      readOnlyRootFilesystem: true
      allowPrivilegeEscalation: false
      capabilities:
        drop: ["ALL"]
        add: ["NET_BIND_SERVICE"]
      seccompProfile:
        type: RuntimeDefault

  # ─── VOLUMES ──────────────────────────────────────────────
  volumes:
  - name: data
    persistentVolumeClaim:
      claimName: app-data-pvc
  - name: config
    configMap:
      name: app-config
      items:                            # Optional: select specific keys
      - key: app.conf
        path: application.conf
  - name: secrets
    secret:
      secretName: app-secrets
      defaultMode: 0400                 # File permissions
  - name: temp
    emptyDir:
      sizeLimit: "100Mi"
  - name: host-path
    hostPath:
      path: /var/log
      type: Directory
  - name: projected
    projected:
      sources:
      - serviceAccountToken:
          path: token
          expirationSeconds: 3600
      - configMap:
          name: app-config

  # ─── POD-LEVEL SETTINGS ──────────────────────────────────
  restartPolicy: Always                 # Always, OnFailure, Never
  terminationGracePeriodSeconds: 30     # Time given for graceful shutdown
  dnsPolicy: ClusterFirst               # ClusterFirst, Default, None
  dnsConfig:
    nameservers: ["8.8.8.8"]
    searches: ["my-ns.svc.cluster.local"]
  hostNetwork: false                    # Use host's network namespace
  hostPID: false                        # Use host's PID namespace
  hostIPC: false                        # Use host's IPC namespace
  shareProcessNamespace: false          # Containers share PID namespace
  serviceAccountName: my-service-account
  automountServiceAccountToken: true
  imagePullSecrets:
  - name: registry-cred
  securityContext:                      # Pod-level security
    runAsNonRoot: true
    runAsUser: 1000
    fsGroup: 2000
    fsGroupChangePolicy: OnRootMismatch
    seccompProfile:
      type: RuntimeDefault
  enableServiceLinks: true
  hostname: my-pod
  subdomain: my-subdomain              # Creates DNS: my-pod.my-subdomain.ns.svc.cluster.local
```

---

### 19.2 Deployment Spec — Complete Breakdown

```yaml
apiVersion: apps/v1                     # apps group, version 1
kind: Deployment
metadata:
  name: web-app
  namespace: production
  labels:
    app: web
    team: platform
  annotations:
    kubernetes.io/change-cause: "Updated to v2.1"
spec:
  # ─── REPLICA MANAGEMENT ──────────────────────────────────
  replicas: 3                           # Desired number of pods
  revisionHistoryLimit: 10              # Number of old ReplicaSets to keep
  progressDeadlineSeconds: 600          # Max time for deployment to progress

  # ─── SELECTOR (REQUIRED — must match template labels) ────
  selector:
    matchLabels:
      app: web                          # MUST match pod template labels
    matchExpressions:                   # Optional: advanced selection
    - key: environment
      operator: In
      values: ["production", "staging"]

  # ─── UPDATE STRATEGY ─────────────────────────────────────
  strategy:
    type: RollingUpdate                 # RollingUpdate or Recreate
    rollingUpdate:
      maxSurge: "25%"                   # Max extra pods during update
      maxUnavailable: "25%"             # Max pods that can be down during update

  # ─── POD TEMPLATE ────────────────────────────────────────
  template:
    metadata:
      labels:
        app: web                        # MUST match selector above
        version: v2
      annotations:
        prometheus.io/scrape: "true"
        prometheus.io/port: "9090"
    spec:
      # ... (same as Pod spec above) ...
      containers:
      - name: web
        image: my-web:v2.1.0
        ports:
        - containerPort: 8080
        resources:
          requests:
            cpu: "200m"
            memory: "256Mi"
          limits:
            cpu: "500m"
            memory: "512Mi"
        livenessProbe:
          httpGet:
            path: /health
            port: 8080
        readinessProbe:
          httpGet:
            path: /ready
            port: 8080
```

#### How Deployment → ReplicaSet → Pods work:

```
Deployment (manages rollout strategy)
    │
    ├──► ReplicaSet v2 (current) — replicas: 3
    │       ├── Pod web-app-abc123
    │       ├── Pod web-app-def456
    │       └── Pod web-app-ghi789
    │
    └──► ReplicaSet v1 (old) — replicas: 0
            (kept for rollback, controlled by revisionHistoryLimit)
```

#### Strategy Types

| Type | Behavior |
|------|----------|
| `RollingUpdate` | Gradually replace old pods with new ones (zero downtime) |
| `Recreate` | Kill ALL old pods first, then create new ones (brief downtime) |

#### Rolling Update Parameters

```
replicas: 4, maxSurge: 1, maxUnavailable: 1

Step 1: Scale up new RS to 1    → Total pods: 5 (4 old + 1 new)
Step 2: Scale down old RS by 1  → Total pods: 4 (3 old + 1 new)
Step 3: Scale up new RS to 2    → Total pods: 5 (3 old + 2 new)
Step 4: Scale down old RS by 1  → Total pods: 4 (2 old + 2 new)
... continues until all pods are new
```

---

### 19.3 Service Spec — Complete Breakdown

```yaml
apiVersion: v1                          # Core group
kind: Service
metadata:
  name: web-service
  namespace: production
  labels:
    app: web
  annotations:
    # Cloud provider specific
    service.beta.kubernetes.io/aws-load-balancer-type: "nlb"
    service.beta.kubernetes.io/aws-load-balancer-internal: "true"
spec:
  # ─── SERVICE TYPE ────────────────────────────────────────
  type: ClusterIP                       # ClusterIP, NodePort, LoadBalancer, ExternalName

  # ─── SELECTOR (which pods to target) ─────────────────────
  selector:
    app: web                            # Route to pods with these labels

  # ─── PORTS ───────────────────────────────────────────────
  ports:
  - name: http
    protocol: TCP
    port: 80                            # Port exposed by the Service
    targetPort: 8080                    # Port on the Pod (can be name or number)
    nodePort: 30080                     # Only for NodePort/LoadBalancer (30000-32767)
  - name: https
    protocol: TCP
    port: 443
    targetPort: 8443

  # ─── CLUSTER IP ──────────────────────────────────────────
  clusterIP: ""                         # Auto-assigned, or set "None" for headless
  clusterIPs: []
  ipFamilies: ["IPv4"]                  # IPv4, IPv6, or dual-stack
  ipFamilyPolicy: SingleStack           # SingleStack, PreferDualStack, RequireDualStack

  # ─── SESSION AFFINITY ────────────────────────────────────
  sessionAffinity: None                 # None or ClientIP
  sessionAffinityConfig:
    clientIP:
      timeoutSeconds: 10800             # Sticky session timeout

  # ─── TRAFFIC POLICY ──────────────────────────────────────
  externalTrafficPolicy: Cluster        # Cluster or Local
  internalTrafficPolicy: Cluster        # Cluster or Local

  # ─── LOAD BALANCER SPECIFIC ──────────────────────────────
  loadBalancerIP: ""                    # Request specific IP (if supported)
  loadBalancerSourceRanges:             # Restrict access
  - "10.0.0.0/8"
  - "192.168.1.0/24"
  loadBalancerClass: ""                 # Which LB implementation to use

  # ─── OTHER ───────────────────────────────────────────────
  externalIPs: []                       # Additional IPs that route to this service
  externalName: "api.external.com"      # Only for type: ExternalName
  publishNotReadyAddresses: false       # Include not-ready pods in endpoints
  allocateLoadBalancerNodePorts: true   # Auto-allocate node ports for LB
```

#### Service Types Explained

| Type | What it does | Accessible from |
|------|-------------|-----------------|
| `ClusterIP` | Internal cluster IP only | Inside cluster only |
| `NodePort` | Exposes on each node's IP at a static port | Outside cluster via `<NodeIP>:<NodePort>` |
| `LoadBalancer` | Provisions external load balancer | Internet/external network |
| `ExternalName` | DNS CNAME record (no proxy) | Returns CNAME to external service |

```
                    Internet
                       │
           ┌───────────▼───────────┐
           │    LoadBalancer        │  ← type: LoadBalancer
           │  (cloud provider LB)  │
           └───────────┬───────────┘
                       │
           ┌───────────▼───────────┐
           │  NodePort (30080)     │  ← type: NodePort
           │  on every node        │
           └───────────┬───────────┘
                       │
           ┌───────────▼───────────┐
           │  ClusterIP (internal) │  ← type: ClusterIP
           │  10.96.45.123:80      │
           └───────────┬───────────┘
                       │
              ┌────────┼────────┐
              ▼        ▼        ▼
           Pod:8080  Pod:8080  Pod:8080
```

#### Headless Service (clusterIP: None)

```yaml
apiVersion: v1
kind: Service
metadata:
  name: my-db
spec:
  clusterIP: None              # Headless — no load balancing
  selector:
    app: database
  ports:
  - port: 5432
```

DNS returns **individual pod IPs** instead of a single VIP. Used with StatefulSets.

#### externalTrafficPolicy

| Value | Behavior | Pros | Cons |
|-------|----------|------|------|
| `Cluster` | Distribute across all pods (may hop nodes) | Even distribution | Extra network hop, loses source IP |
| `Local` | Only route to pods on the receiving node | Preserves source IP, no hop | Uneven distribution |

---

### 19.4 StatefulSet Spec — Complete Breakdown

```yaml
apiVersion: apps/v1
kind: StatefulSet
metadata:
  name: postgres
  namespace: database
spec:
  serviceName: postgres-headless        # REQUIRED — headless service for DNS
  replicas: 3
  podManagementPolicy: OrderedReady     # OrderedReady or Parallel

  # ─── SELECTOR ────────────────────────────────────────────
  selector:
    matchLabels:
      app: postgres

  # ─── UPDATE STRATEGY ─────────────────────────────────────
  updateStrategy:
    type: RollingUpdate                 # RollingUpdate or OnDelete
    rollingUpdate:
      partition: 0                      # Only update pods with ordinal >= partition

  # ─── POD TEMPLATE ────────────────────────────────────────
  template:
    metadata:
      labels:
        app: postgres
    spec:
      containers:
      - name: postgres
        image: postgres:15
        ports:
        - containerPort: 5432
        volumeMounts:
        - name: data
          mountPath: /var/lib/postgresql/data
        env:
        - name: POSTGRES_PASSWORD
          valueFrom:
            secretKeyRef:
              name: pg-secret
              key: password

  # ─── VOLUME CLAIM TEMPLATES ──────────────────────────────
  volumeClaimTemplates:                 # Creates PVC for EACH pod
  - metadata:
      name: data
    spec:
      accessModes: ["ReadWriteOnce"]
      storageClassName: fast-ssd
      resources:
        requests:
          storage: 50Gi
```

#### StatefulSet Guarantees

| Feature | Detail |
|---------|--------|
| Stable network identity | `postgres-0`, `postgres-1`, `postgres-2` |
| Stable DNS | `postgres-0.postgres-headless.database.svc.cluster.local` |
| Ordered deployment | 0 → 1 → 2 (each must be Ready before next) |
| Ordered deletion | 2 → 1 → 0 |
| Stable storage | Each pod gets its own PVC that persists across restarts |

---

### 19.5 DaemonSet Spec — Complete Breakdown

```yaml
apiVersion: apps/v1
kind: DaemonSet
metadata:
  name: node-exporter
  namespace: monitoring
spec:
  selector:
    matchLabels:
      app: node-exporter

  # ─── UPDATE STRATEGY ─────────────────────────────────────
  updateStrategy:
    type: RollingUpdate                 # RollingUpdate or OnDelete
    rollingUpdate:
      maxUnavailable: 1                 # Or percentage
      maxSurge: 0                       # 0 for DaemonSets (1 pod per node)

  # ─── POD TEMPLATE ────────────────────────────────────────
  template:
    metadata:
      labels:
        app: node-exporter
    spec:
      hostNetwork: true                 # Access node's network
      hostPID: true                     # Access node's processes
      tolerations:
      - operator: Exists                # Run on ALL nodes (even tainted ones)
      containers:
      - name: node-exporter
        image: prom/node-exporter:latest
        ports:
        - containerPort: 9100
        volumeMounts:
        - name: proc
          mountPath: /host/proc
          readOnly: true
        - name: sys
          mountPath: /host/sys
          readOnly: true
      volumes:
      - name: proc
        hostPath:
          path: /proc
      - name: sys
        hostPath:
          path: /sys
```

> DaemonSet ensures **exactly one pod per node** (or per matching node). Used for node-level agents.

---

### 19.6 Job & CronJob Spec

#### Job

```yaml
apiVersion: batch/v1
kind: Job
metadata:
  name: data-migration
spec:
  completions: 5                        # Number of successful completions needed
  parallelism: 2                        # Max pods running in parallel
  backoffLimit: 3                       # Retries before marking failed
  activeDeadlineSeconds: 600            # Max total runtime
  ttlSecondsAfterFinished: 3600         # Auto-delete after 1 hour
  completionMode: Indexed               # NonIndexed or Indexed

  template:
    spec:
      restartPolicy: Never              # Never or OnFailure (NOT Always)
      containers:
      - name: migrator
        image: my-migration:latest
        command: ["./migrate"]
```

#### CronJob

```yaml
apiVersion: batch/v1
kind: CronJob
metadata:
  name: nightly-backup
spec:
  schedule: "0 2 * * *"                 # Cron expression: 2 AM daily
  timeZone: "America/New_York"          # Timezone (1.27+)
  concurrencyPolicy: Forbid             # Allow, Forbid, Replace
  successfulJobsHistoryLimit: 3
  failedJobsHistoryLimit: 1
  startingDeadlineSeconds: 200          # Max delay to start missed job
  suspend: false                        # Pause the cron

  jobTemplate:
    spec:
      template:
        spec:
          restartPolicy: OnFailure
          containers:
          - name: backup
            image: backup-tool:latest
            command: ["./backup.sh"]
```

#### ConcurrencyPolicy

| Value | Meaning |
|-------|---------|
| `Allow` | Multiple jobs can run simultaneously |
| `Forbid` | Skip new job if previous still running |
| `Replace` | Kill running job, start new one |

---

### 19.7 Ingress Spec

```yaml
apiVersion: networking.k8s.io/v1
kind: Ingress
metadata:
  name: web-ingress
  annotations:
    nginx.ingress.kubernetes.io/rewrite-target: /
    cert-manager.io/cluster-issuer: "letsencrypt-prod"
spec:
  ingressClassName: nginx               # Which ingress controller

  # ─── TLS ─────────────────────────────────────────────────
  tls:
  - hosts:
    - app.example.com
    - api.example.com
    secretName: app-tls-cert            # TLS certificate Secret

  # ─── DEFAULT BACKEND ─────────────────────────────────────
  defaultBackend:
    service:
      name: default-service
      port:
        number: 80

  # ─── RULES ───────────────────────────────────────────────
  rules:
  - host: app.example.com
    http:
      paths:
      - path: /
        pathType: Prefix                # Prefix, Exact, ImplementationSpecific
        backend:
          service:
            name: frontend-service
            port:
              number: 80
      - path: /api
        pathType: Prefix
        backend:
          service:
            name: api-service
            port:
              number: 8080
  - host: api.example.com
    http:
      paths:
      - path: /
        pathType: Prefix
        backend:
          service:
            name: api-service
            port:
              number: 8080
```

---

### 19.8 ConfigMap & Secret

#### ConfigMap

```yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: app-config
data:
  # Simple key-value
  LOG_LEVEL: "info"
  DATABASE_HOST: "postgres.database.svc"

  # File-like keys (multi-line)
  app.conf: |
    server.port=8080
    server.host=0.0.0.0
    cache.ttl=300

  nginx.conf: |
    server {
        listen 80;
        location / {
            proxy_pass http://localhost:8080;
        }
    }

binaryData:                             # For binary files (base64-encoded)
  logo.png: <base64-encoded-data>

immutable: true                         # Prevent edits (performance optimization)
```

#### Secret

```yaml
apiVersion: v1
kind: Secret
metadata:
  name: app-secrets
type: Opaque                            # Opaque, kubernetes.io/tls, kubernetes.io/dockerconfigjson
data:                                   # Base64-encoded values
  password: cGFzc3dvcmQxMjM=           # echo -n "password123" | base64
  api-key: c2VjcmV0LWtleQ==
stringData:                             # Plain text (converted to base64 by API server)
  connection-string: "postgres://user:pass@host:5432/db"
immutable: true
```

#### Secret Types

| Type | Purpose |
|------|---------|
| `Opaque` | Generic secret (default) |
| `kubernetes.io/tls` | TLS cert + key (fields: `tls.crt`, `tls.key`) |
| `kubernetes.io/dockerconfigjson` | Docker registry credentials |
| `kubernetes.io/basic-auth` | Username + password |
| `kubernetes.io/ssh-auth` | SSH private key |
| `kubernetes.io/service-account-token` | Auto-generated SA token |

---

### 19.9 PersistentVolumeClaim (PVC) & PersistentVolume (PV)

#### PVC

```yaml
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: app-data
spec:
  accessModes:
  - ReadWriteOnce                       # RWO, ROX, RWX, RWOP
  storageClassName: gp3                 # StorageClass name (or "" for static binding)
  resources:
    requests:
      storage: 100Gi
  volumeMode: Filesystem                # Filesystem or Block
  selector:                             # Optional: bind to specific PV
    matchLabels:
      type: fast
```

#### PV

```yaml
apiVersion: v1
kind: PersistentVolume
metadata:
  name: fast-disk-1
  labels:
    type: fast
spec:
  capacity:
    storage: 100Gi
  accessModes:
  - ReadWriteOnce
  persistentVolumeReclaimPolicy: Retain # Retain, Delete, Recycle
  storageClassName: gp3
  csi:
    driver: ebs.csi.aws.com
    volumeHandle: vol-0abc123
  nodeAffinity:                         # Restrict PV to specific nodes
    required:
      nodeSelectorTerms:
      - matchExpressions:
        - key: topology.kubernetes.io/zone
          operator: In
          values:
          - us-east-1a
```

#### Access Modes

| Mode | Abbreviation | Meaning |
|------|-------------|---------|
| ReadWriteOnce | RWO | One node can mount read-write |
| ReadOnlyMany | ROX | Many nodes can mount read-only |
| ReadWriteMany | RWX | Many nodes can mount read-write |
| ReadWriteOncePod | RWOP | Exactly one pod can mount read-write |

---

### 19.10 HorizontalPodAutoscaler (HPA)

```yaml
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: web-hpa
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: web
  minReplicas: 2
  maxReplicas: 20
  metrics:
  - type: Resource
    resource:
      name: cpu
      target:
        type: Utilization
        averageUtilization: 70
  - type: Resource
    resource:
      name: memory
      target:
        type: AverageValue
        averageValue: "500Mi"
  - type: Pods                          # Custom metric per pod
    pods:
      metric:
        name: requests_per_second
      target:
        type: AverageValue
        averageValue: "100"
  - type: External                      # External metric (e.g., queue depth)
    external:
      metric:
        name: sqs_queue_length
        selector:
          matchLabels:
            queue: orders
      target:
        type: Value
        value: "50"
  behavior:
    scaleUp:
      stabilizationWindowSeconds: 0
      policies:
      - type: Percent
        value: 100
        periodSeconds: 60
    scaleDown:
      stabilizationWindowSeconds: 300
      policies:
      - type: Percent
        value: 10
        periodSeconds: 60
```

---

### 19.11 ServiceAccount

```yaml
apiVersion: v1
kind: ServiceAccount
metadata:
  name: my-app-sa
  namespace: production
  annotations:
    # AWS IRSA
    eks.amazonaws.com/role-arn: "arn:aws:iam::123456789:role/my-app-role"
    # GCP Workload Identity
    iam.gke.io/gcp-service-account: "my-app@project.iam.gserviceaccount.com"
automountServiceAccountToken: false     # Don't auto-mount token in pods
```

---

### 19.12 NetworkPolicy

```yaml
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: backend-policy
  namespace: production
spec:
  podSelector:
    matchLabels:
      app: backend
  policyTypes:
  - Ingress
  - Egress
  ingress:
  - from:
    - podSelector:                      # From pods with label
        matchLabels:
          app: frontend
    - namespaceSelector:                # From specific namespace
        matchLabels:
          name: monitoring
    - ipBlock:                          # From specific CIDR
        cidr: 10.0.0.0/16
        except:
        - 10.0.1.0/24
    ports:
    - protocol: TCP
      port: 8080
  egress:
  - to:
    - podSelector:
        matchLabels:
          app: database
    ports:
    - protocol: TCP
      port: 5432
  - to:                                 # Allow DNS
    - namespaceSelector: {}
      podSelector:
        matchLabels:
          k8s-app: kube-dns
    ports:
    - protocol: UDP
      port: 53
```

---

### API Versions Quick Reference

| Resource | apiVersion |
|----------|-----------|
| Pod, Service, ConfigMap, Secret, PVC, Namespace, ServiceAccount | `v1` |
| Deployment, StatefulSet, DaemonSet, ReplicaSet | `apps/v1` |
| Job, CronJob | `batch/v1` |
| Ingress, NetworkPolicy | `networking.k8s.io/v1` |
| HPA | `autoscaling/v2` |
| PDB | `policy/v1` |
| PriorityClass | `scheduling.k8s.io/v1` |
| RuntimeClass | `node.k8s.io/v1` |
| ClusterRole, ClusterRoleBinding, Role, RoleBinding | `rbac.authorization.k8s.io/v1` |
| StorageClass, CSIDriver | `storage.k8s.io/v1` |
| Gateway, HTTPRoute | `gateway.networking.k8s.io/v1` |

---