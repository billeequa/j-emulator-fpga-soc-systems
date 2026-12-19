"""Bounded single-module elaboration: declarations, parameters and clocked ASTs."""
import ast
import operator
import re
from .hdl import IDENT,Parser,fail,references,complexity

def constant(source,values):
    """Restricted integer parameter/dimension language (not host eval)."""
    try:tree=ast.parse(source.strip(),mode="eval").body
    except SyntaxError:fail("invalid constant expression")
    ops={ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,ast.LShift:operator.lshift,ast.RShift:operator.rshift}
    def run(n,depth=0):
        if depth>24:fail("parameter expression too deep")
        if isinstance(n,ast.Constant) and type(n.value)==int:v=n.value
        elif isinstance(n,ast.Name) and n.id in values:v=values[n.id]
        elif isinstance(n,ast.UnaryOp) and type(n.op) in (ast.UAdd,ast.USub):v=run(n.operand,depth+1)*(-1 if isinstance(n.op,ast.USub) else 1)
        elif isinstance(n,ast.BinOp) and type(n.op) in ops:
            a,b=run(n.left,depth+1),run(n.right,depth+1)
            if isinstance(n.op,(ast.LShift,ast.RShift)) and not 0<=b<=31:fail("parameter shift out of range")
            v=ops[type(n.op)](a,b)
        else:fail("unsupported constant expression")
        if not -(2**31)<=v<2**31:fail("parameter value outside signed 32-bit range")
        return v
    return run(tree)

def parameters(text,values,overrides,known,local=False):
    for part in text.split(","):
        m=re.fullmatch(rf"\s*(?:(?:parameter|localparam)\s+)?(?:integer\s+)?({IDENT})\s*=\s*(.+?)\s*",part,re.S)
        if not m or m[1] in values:fail("invalid or duplicate parameter")
        name,expr=m.groups();default=constant(expr,values)
        if not local:known.add(name)
        value=overrides.get(name,default) if not local else default
        if type(value)!=int or not -(2**31)<=value<2**31:fail(f"parameter {name} must be a signed 32-bit integer")
        values[name]=value

def declarations(text,values,signals,inputs,outputs,io=True):
    direction=None;storage="wire";w=1;sign=False
    for field in text.split(","):
        d=re.fullmatch(rf"\s*(?:(input|output)\s+)?(?:(wire|reg)\s+)?(?:(signed|unsigned)\s+)?(?:\[\s*(.*?)\s*:\s*0\s*\]\s*)?({IDENT})\s*",field,re.S)
        if not d:fail("invalid port or net declaration")
        new,kind,sgn,high,name=d.groups()
        if new or kind:
            direction=new if io else None
            storage=kind or "wire";sign=sgn=="signed";w=constant(high,values)+1 if high is not None else 1
        elif sgn or high is not None:fail("grouped declaration must specify direction or storage")
        if io and not direction:fail("expected ANSI input/output declaration")
        if not io and new or direction=="input" and storage=="reg":fail("invalid signal direction/storage")
        if name in signals or name in values or not 1<=w<=64:fail("invalid or duplicate signal")
        signals[name]=(w,sign,storage)
        if direction=="input":inputs[name]=w
        if direction=="output":outputs[name]=w

def ref(name,widths):
    w,sign=widths[name];return ("ref",w,name,sign)

def statement(p,depth=0):
    if depth>32:fail("procedural nesting too deep")
    if p.peek()=="begin":
        p.take();stmts=[]
        while p.peek()!="end":stmts.append(statement(p,depth+1))
        p.take();return ("block",stmts)
    if p.peek()=="if":
        p.take();p.take("(");cond=p.expr();p.take(")")
        yes=statement(p,depth+1);no=("block",[])
        if p.peek()=="else":p.take();no=statement(p,depth+1)
        return ("if",cond,yes,no)
    if p.peek()=="case":
        p.take();p.take("(");selector=p.expr();p.take(")");items=[];default=("block",[]);has_default=False
        while p.peek()!="endcase":
            if p.peek()=="default":
                if has_default:fail("duplicate case default")
                has_default=True;p.take();p.take(":");default=statement(p,depth+1)
            else:
                labels=[p.expr()]
                while p.peek()==",":p.take();labels.append(p.expr())
                p.take(":")
                condition=None
                for label in labels:
                    if references(label):fail("case labels must be constants")
                    eq=("bin",1,"==",selector,label)
                    condition=eq if condition is None else ("bin",1,"||",condition,eq)
                items.append((condition,statement(p,depth+1)))
                if len(items)>32:fail("case item limit exceeded")
        p.take("endcase")
        for cond,branch in reversed(items):default=("if",cond,branch,default)
        return default
    name=p.take();p.take("<=");value=p.expr();p.take(";")
    return ("set",name,value)

def written(stmt):
    if stmt[0]=="set":return {stmt[1]}
    if stmt[0]=="block":return set().union(*(written(s) for s in stmt[1]))
    return written(stmt[2])|written(stmt[3])

def schedule(stmt,state,widths):
    """All RHSs read pre-edge signals. Later NBAs override earlier ones."""
    if stmt[0]=="set":
        name=stmt[1];w,sign=widths[name];state[name]=("resize",w,stmt[2],sign)
    elif stmt[0]=="block":
        for s in stmt[1]:schedule(s,state,widths)
    else:
        _,cond,yes,no=stmt;a,b=dict(state),dict(state)
        schedule(yes,a,widths);schedule(no,b,widths)
        for name in a:
            if a[name]!=b[name]:state[name]=("mux",max(a[name][1],b[name][1]),cond,a[name],b[name])
            else:state[name]=a[name]

def parse_module(path,sequential=False,overrides=None):
    if path.stat().st_size>262144:fail("module exceeds 256 KiB")
    source=re.sub(r"//[^\n]*|/\*[\s\S]*?\*/","",path.read_text()).strip()
    m=re.fullmatch(rf"module\s+{IDENT}\s*(?:#\s*\((.*?)\)\s*)?\((.*?)\)\s*;(.*?)endmodule\s*",source,re.S)
    if not m:fail("expected one ANSI-style module")
    if overrides is None:overrides={}
    if not isinstance(overrides,dict):fail("parameters must be an object")
    values={};known=set();signals={};inputs={};outputs={}
    if m[1]:parameters(m[1],values,overrides,known)
    declarations(m[2],values,signals,inputs,outputs)
    if not outputs:fail("module requires at least one output")
    if len(signals)>256:fail("too many ports")
    body=m[3].strip()
    # All internal declarations precede drivers. Localparams cannot be overridden.
    while q:=re.match(r"(parameter|localparam|wire|reg)\b(.*?);",body,re.S):
        keyword=q[1]
        if keyword in ("parameter","localparam"):parameters(q[2],values,overrides,known,keyword=="localparam")
        else:declarations(keyword+q[2],values,signals,inputs,outputs,False)
        body=body[q.end():].strip()
    if set(overrides)-known:fail("unknown or non-overridable parameter "+", ".join(sorted(set(overrides)-known)))
    if len(signals)>512:fail("too many declared signals")
    widths={k:(w,s) for k,(w,s,_) in signals.items()};drivers={};clocks=set()
    p=Parser(body,widths,values,limit=16384)
    def add(name,expr,clk,reg):
        if name not in signals or name in inputs or signals[name][2]!=("reg" if reg else "wire"):
            fail("invalid assignment target "+name)
        if name in drivers:fail("multiple drivers for "+name)
        cost=complexity(expr)
        drivers[name]={"output":name,"width":widths[name][0],"signed":widths[name][1],"ast":expr,"clock":clk,"cost":cost}
    while p.peek():
        token=p.take()
        if token=="assign":
            name=p.take();p.take("=");expr=p.expr();p.take(";");add(name,expr,None,False)
        elif token=="always" and sequential:
            p.take("@");p.take("(");p.take("posedge");clk=p.take();p.take(")")
            if inputs.get(clk)!=1:fail("expected one-bit input as rising-edge clock")
            clocks.add(clk);stmt=statement(p);targets=written(stmt)
            if not targets:fail("empty always block")
            if any(name not in widths or name in inputs or signals[name][2]!="reg" for name in targets):fail("always requires declared reg targets")
            state={name:ref(name,widths) for name in sorted(targets)};schedule(stmt,state,widths)
            for name,expr in state.items():add(name,expr,clk,True)
        else:fail("expected continuous assign or rising-edge always (use verilog_seq for clocked HDL)")
    if sequential and not clocks:fail("verilog_seq requires a rising-edge always block")
    if set(signals)-set(inputs)-set(drivers):fail("undriven signal(s): "+", ".join(sorted(set(signals)-set(inputs)-set(drivers))))
    for name,h in drivers.items():
        deps=references(h["ast"])
        if deps&clocks:fail("clock inputs are not data expressions")
        if h["clock"]:deps.discard(name)
        h["inputs"]={k:widths[k][0] for k in sorted(deps)}
        if h["clock"]:h["inputs"][h["clock"]]=1
    primary="out" if "out" in outputs else next(iter(outputs))
    return {**drivers[primary],"inputs":inputs,"outputs":outputs,"output":primary,"drivers":drivers,"clocks":sorted(clocks),
            "parameters":values,"signed_ports":{k:s for k,(w,s,_) in signals.items() if k in inputs or k in outputs}}
