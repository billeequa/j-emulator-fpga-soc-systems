"""Versioned, ordered memory-mapped register interface.

A processor submits one request per dispatch. The bus completes requests in
FIFO order, with a nonzero integer virtual latency per transaction.
"""
from collections import deque
from dataclasses import dataclass
from .project import ValidationError, ticks, INDEX, _uint, MAX_TIME

OPS = {0:"idle",1:"read",2:"write",3:"wait",4:"halt",5:"irq_ack"}
OK, UNMAPPED, ALIGNMENT, ACCESS = 0,1,2,3

def address(value):
    if isinstance(value,str):
        try: value=int(value,0)
        except ValueError as e: raise ValidationError(f"Invalid address {value!r}") from e
    return _uint(value,32,"address")

def validate_buses(data,nodes):
    """Return typed address maps, checked against the elaborated graph."""
    buses={}
    if not isinstance(data,dict): raise ValidationError("buses must be an object")
    ids={n["id"]:n for n in nodes}
    writable=set()
    for name,config in data.items():
        if not isinstance(name,str) or not INDEX.fullmatch(name):
            raise ValidationError(f"Invalid bus name {name!r}")
        latency=ticks(config.get("latency","10ns"))
        if latency<=0: raise ValidationError(f"{name}: bus latency must be positive")
        regs={}
        for r in config.get("registers",[]):
            a=address(r["address"]); node=r["node"]; access=r.get("access","rw")
            if a%4 or a in regs: raise ValidationError(f"{name}: unaligned or duplicate register at 0x{a:08x}")
            if node not in ids or ids[node]["type"]!="uint" or ids[node]["width"]>32:
                raise ValidationError(f"{name}: register {node} must name an unsigned signal of at most 32 bits")
            if access not in ("rw","ro","wo","w1c","rc"):
                raise ValidationError(f"{name}: unknown access {access}")
            if access!="ro":
                if ids[node]["kind"]!="mmio_register":
                    raise ValidationError(f"{name}: mutable register {node} must be an mmio_register block")
                if node in writable: raise ValidationError(f"{node}: multiple writable bus mappings")
                writable.add(node)
            regs[a]={"node":node,"access":access,"width":ids[node]["width"]}
        buses[name]={"latency_ps":latency,"registers":regs}
    for n in nodes:
        if n["kind"] in ("processor_mmio","tcp_processor") and n["params"].get("bus") not in buses:
            raise ValidationError(f"{n['id']}: choose an existing bus")
    return buses

@dataclass
class Request:
    issuer: str
    bus: str
    op: str
    address: int=0
    value: int=0
    ready_ps: int=0

class BusRuntime:
    """Per-simulation bus queue and transaction log; no wall-clock sleeps."""
    def __init__(self,buses):
        self.buses=buses
        self.queue={b:deque() for b in buses}
        self.log=[]
        self.log_limit=100000
        self.dropped=0
    def submit(self,request,time_ps):
        q=self.queue[request.bus]
        ready=max(time_ps,q[-1].ready_ps if q else time_ps)+self.buses[request.bus]["latency_ps"]
        if ready>MAX_TIME: raise ValidationError("Bus completion time overflow")
        request.ready_ps=ready
        q.append(request)
        return ready
    def cancel(self,issuer):
        for name,q in self.queue.items():self.queue[name]=deque(r for r in q if r.issuer!=issuer)
    def next_time(self):
        return min((q[0].ready_ps for q in self.queue.values() if q),default=MAX_TIME+1)
    def access(self,bus,op,addr,value,peek,write):
        a=address(addr)
        if bus not in self.buses: raise ValidationError(f"Unknown bus {bus}")
        if a%4:return ALIGNMENT,0
        reg=self.buses[bus]["registers"].get(a)
        if reg is None:return UNMAPPED,0
        access=reg["access"]; node=reg["node"]; mask=(1<<reg["width"])-1
        if op=="read":
            if access=="wo":return ACCESS,0
            result=peek(node)&mask
            if access=="rc":write(node,0)
            return OK,result
        if op=="write":
            if access in ("ro","rc"):return ACCESS,0
            v=value&mask
            write(node,peek(node)&~v if access=="w1c" else v)
            return OK,0
        raise ValidationError(f"Unknown bus operation {op}")
    def complete(self,time_ps,peek,write):
        results=[]
        # Deterministic order for unrelated address spaces. Mutable aliases
        # are forbidden at elaboration, so their writes cannot conflict.
        for bus in sorted(self.queue):
            q=self.queue[bus]
            while q and q[0].ready_ps==time_ps:
                request=q.popleft()
                status,data=self.access(bus,request.op,request.address,request.value,peek,write)
                record={"time_ps":time_ps,"issuer":request.issuer,"bus":bus,"operation":request.op,
                        "address":request.address,"value":request.value,"status":status,"result":data}
                if len(self.log)<self.log_limit:self.log.append(record)
                else:self.dropped+=1
                results.append((request.issuer,status,data))
        return results
