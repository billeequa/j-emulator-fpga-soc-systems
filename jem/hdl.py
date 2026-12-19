"""Two-state Verilog expressions and native C code generation.

Only validated ASTs reach the compiler; no source text becomes native code.
"""
import re
from .project import ValidationError

IDENT=r"[A-Za-z_]\w*"
TOKEN=re.compile(r"\s*(\d+'[sS]?[bBoOdDhH][0-9a-fA-F_]+|\d+|[A-Za-z_]\w*|>>>|<<<|<<|>>|<=|>=|==|!=|&&|\|\||[+*\-~!&|^<>()\[\]{}:,?;= @])")
PREC={"||":1,"&&":2,"|":3,"^":4,"&":5,"==":6,"!=":6,"<":7,">":7,"<=":7,">=":7,"<<":8,">>":8,"<<<":8,">>>":8,"+":9,"-":9,"*":10}
BOOL={"||","&&","==","!=","<",">","<=",">="}
SHIFT={"<<",">>","<<<",">>>"}
def fail(message):raise ValidationError("unsupported Verilog: "+message)

def literal(token):
    if "'" in token:
        n,digits=token.split("'");w=int(n);signed=digits[0].lower()=="s"
        if signed:digits=digits[1:]
        base={"b":2,"o":8,"d":10,"h":16}[digits[0].lower()]
        try:v=int(digits[1:].replace("_",""),base)
        except ValueError:fail("invalid literal")
        if not 1<=w<=64:fail("literal width must be 1..64")
    else:
        w,v,signed=32,int(token),True
        if v>=2**31:fail("large unsized literal requires explicit width")
    return ("lit",w,v&((1<<w)-1),signed)

def signed(tree):
    kind,w,*arg=tree
    if kind in ("lit","ref","resize"):return arg[1]
    if kind in ("slice","cat"):return False
    if kind=="un":return arg[0]!="!" and signed(arg[1])
    if kind=="mux":return signed(arg[1]) and signed(arg[2])
    op,a,b=arg
    return op not in BOOL and signed(a) and (op in SHIFT or signed(b))

def references(tree):
    kind,w,*arg=tree
    if kind=="ref":return {arg[0]}
    if kind=="lit":return set()
    if kind in ("slice","resize"):return references(arg[0])
    if kind=="cat":return set().union(*(references(t) for t in arg[0]))
    if kind=="un":return references(arg[1])
    if kind=="mux":return set().union(*(references(t) for t in arg))
    return references(arg[1])|references(arg[2])

def complexity(tree,limit=4096):
    stack=[(tree,0)];n=0
    while stack:
        node,depth=stack.pop();kind,w,*args=node;n+=1
        if depth>64:fail("expression tree depth exceeds limit")
        if n>limit:fail("expression/conditional expansion exceeds limit")
        if kind in ("slice","resize"):stack.append((args[0],depth+1))
        elif kind=="cat":stack.extend((arg,depth+1) for arg in args[0])
        elif kind=="un":stack.append((args[1],depth+1))
        elif kind=="mux":stack.extend((arg,depth+1) for arg in args)
        elif kind=="bin":stack.extend((arg,depth+1) for arg in args[1:])
    return n

def multiplication_widths(tree):
    kind,w,*arg=tree
    if kind=="bin":
        op,a,b=arg
        return ([(a[1],b[1])] if op=="*" else [])+multiplication_widths(a)+multiplication_widths(b)
    if kind in ("slice","resize"):return multiplication_widths(arg[0])
    if kind=="un":return multiplication_widths(arg[1])
    if kind in ("mux","cat"):return [x for part in (arg if kind=="mux" else arg[0]) for x in multiplication_widths(part)]
    return []

class Parser:
    def __init__(self,text,widths,constants=None,limit=512):
        self.tokens=[];self.i=0;self.widths=widths;self.constants=constants or {};self.depth=0
        text=text.strip()
        while text:
            m=TOKEN.match(text)
            if not m:fail("unexpected expression text "+text[:20])
            self.tokens.append(m[1]);text=text[m.end():]
            if len(self.tokens)>limit:fail("source expression is too large")
    def peek(self):return self.tokens[self.i] if self.i<len(self.tokens) else ""
    def take(self,expected=None):
        t=self.peek()
        if not t or expected is not None and t!=expected:fail(f"expected {expected or 'expression'}, got {t or 'end of source'}")
        self.i+=1;return t
    def expr(self,minimum=0):
        self.depth+=1
        if self.depth>64:fail("expression nesting exceeds limit")
        left=self._expr(minimum);self.depth-=1;return left
    def _expr(self,minimum):
        t=self.take()
        if t in ("~","!","+","-"):
            a=self.expr(11);left=("un",1 if t=="!" else a[1],t,a)
        elif t=="(":
            left=self.expr();self.take(")")
        elif t=="{":
            start=self.i;parts=[self.expr()]
            if self.peek()=="{":
                from .hdl_module import constant
                count=constant(" ".join(self.tokens[start:self.i]),self.constants);self.take("{");part=self.expr();self.take("}");self.take("}")
                if not 1<=count<=64 or count*part[1]>64:fail("replication exceeds 64 bits")
                left=("cat",count*part[1],[part]*count)
            else:
                while self.peek()==",":self.take();parts.append(self.expr())
                self.take("}");w=sum(x[1] for x in parts)
                if w>64:fail("concatenation exceeds 64 bits")
                left=("cat",w,parts)
        elif t[0].isdigit():left=literal(t)
        elif t in self.constants:
            val=self.constants[t];left=("lit",32,val&0xffffffff,True)
        elif t in self.widths:
            spec=self.widths[t];w,s=spec if isinstance(spec,tuple) else (spec,False)
            left=("ref",w,t,s)
        else:fail("unknown identifier "+t)
        while self.peek()=="[":
            from .hdl_module import constant
            self.take()
            def index():
                start=self.i
                while self.peek() not in ("",":","]"):self.take()
                return constant(" ".join(self.tokens[start:self.i]),self.constants)
            hi=index();lo=hi
            if self.peek()==":":self.take();lo=index()
            self.take("]")
            if not 0<=lo<=hi<left[1]:fail("selection outside vector or nonconstant index")
            left=("slice",hi-lo+1,left,lo)
        while self.peek() in PREC and PREC[self.peek()]>=minimum:
            op=self.take();right=self.expr(PREC[op]+1)
            w=1 if op in BOOL else left[1] if op in SHIFT else max(left[1],right[1])
            left=("bin",w,op,left,right)
        if minimum==0 and self.peek()=="?":
            self.take();a=self.expr();self.take(":");b=self.expr()
            left=("mux",max(a[1],b[1]),left,a,b)
        return left

def parse_verilog(path,sequential=False,parameters=None):
    from .hdl_module import parse_module
    return parse_module(path,sequential,parameters)

def mask(value,w):return f"(({value}) & UINT64_C({(1<<w)-1}))"
def extend(value,old,w,sign):
    if sign and w>old:return mask(f"jem_sext({value},{old})",w)
    return mask(value,w)

def emit(tree,refs,context=0,sign_context=None):
    kind,selfw,*arg=tree;w=max(selfw,context)
    sign=signed(tree) if sign_context is None else sign_context
    if kind=="ref":return extend(f"v[{refs[arg[0]]}]",selfw,w,sign)
    if kind=="lit":return extend(f"UINT64_C({arg[0]})",selfw,w,sign)
    if kind=="resize":return extend(mask(emit(arg[0],refs,selfw),selfw),selfw,w,sign)
    if kind=="slice":return mask(f"({emit(arg[0],refs)}) >> {arg[1]}",selfw)
    if kind=="cat":
        shift=selfw;parts=[]
        for part in arg[0]:
            # Comparisons and logical operators yield a C int. Widen before shifting.
            shift-=part[1];parts.append(f"((uint64_t)({emit(part,refs)}) << {shift})")
        return "("+" | ".join(parts)+")"
    if kind=="mux":
        cond,a,b=arg
        return mask(f"({emit(cond,refs)}) ? ({emit(a,refs,w,sign)}) : ({emit(b,refs,w,sign)})",w)
    if kind=="un":
        op,a=arg
        return mask(f"{op}({emit(a,refs,0 if op=='!' else w,None if op=='!' else sign)})",w)
    op,a,b=arg
    if op in ("&&","||"):return f"((uint64_t)(({emit(a,refs)}) {op} ({emit(b,refs)})))"
    if op in BOOL:
        size=max(a[1],b[1]);both=signed(a) and signed(b)
        av,bv=emit(a,refs,size,both),emit(b,refs,size,both)
        if both and op in ("<",">","<=",">="):
            flip=f"UINT64_C({1<<(size-1)})";av=f"(({av}) ^ {flip})";bv=f"(({bv}) ^ {flip})"
        return f"((uint64_t)(({av}) {op} ({bv})))"
    if op in SHIFT:
        if op==">>>" and sign:return mask(f"jem_sra({emit(a,refs,w,sign)}, {emit(b,refs)}, {w})",w)
        return mask(f"jem_shift({emit(a,refs,w,sign)}, {emit(b,refs)}, {int(op in ('>>','>>>'))})",w)
    return mask(f"({emit(a,refs,w,sign)}) {op} ({emit(b,refs,w,sign)})",w)

def native_source(nodes):
    lines=["#include <stdint.h>",
           "static inline uint64_t jem_shift(uint64_t a,uint64_t b,int right){return b>=64?0:right?a>>b:a<<b;}",
           "static inline uint64_t jem_sext(uint64_t a,unsigned w){uint64_t s=UINT64_C(1)<<(w-1);return (a^s)-s;}",
           "static inline uint64_t jem_sra(uint64_t a,uint64_t b,unsigned w){uint64_t v=jem_sext(a,w);int neg=(v>>63)!=0;if(!b)return v;if(b>=64)return neg?UINT64_MAX:0;return (v>>b)|(neg?(UINT64_MAX<<(64-b)):0);}"]
    for i,n in enumerate(nodes):
        if n["lowered"]=="_expression":
            h=n["hdl"];refs=dict(n["inputs"]);refs[h["output"]]=i;formula=emit(h["ast"],refs,n["width"])
        elif n["lowered"]=="_pack":
            formula=" | ".join(f"(v[{j}] << {offset})" for j,offset in n["parts"])
        else:continue
        lines.append(f"uint64_t expr_{i}(const uint64_t *v){{return {mask(formula,n['width'])};}}")
    return "\n".join(lines)+"\n"
