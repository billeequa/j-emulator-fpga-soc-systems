"""Small two-state Verilog expression parser and native C code generator.

Only a recognized AST can generate code; arbitrary source text is never
passed to the C compiler. Vector widths follow unsigned Verilog rules.
"""
import re
from .project import ValidationError

IDENT=r"[A-Za-z_]\w*"
TOKEN=re.compile(r"\s*(\d+'[bBoOdDhH][0-9a-fA-F_]+|\d+|[A-Za-z_]\w*|<<|>>|<=|>=|==|!=|&&|\|\||[+*\-~!&|^<>()\[\]{}:,?])")
PREC={"||":1,"&&":2,"|":3,"^":4,"&":5,"==":6,"!=":6,"<":7,">":7,"<=":7,">=":7,"<<":8,">>":8,"+":9,"-":9,"*":10}
BOOL={"||","&&","==","!=","<",">","<=",">="}

def fail(message):raise ValidationError("unsupported Verilog: "+message)

def literal(token):
    if "'" in token:
        n,digits=token.split("'");w=int(n);base={"b":2,"o":8,"d":10,"h":16}[digits[0].lower()]
        try:v=int(digits[1:].replace("_",""),base)
        except ValueError:fail("invalid literal")
        if not 1<=w<=64:fail("literal width must be 1..64")
    else:
        w,v=32,int(token)
        if v>=2**31:fail("large unsized literal requires explicit width")
    return ("lit",w,v&((1<<w)-1))

class Parser:
    def __init__(self,text,widths):
        self.tokens=[];self.i=0;self.widths=widths
        text=text.strip()
        while text:
            m=TOKEN.match(text)
            if not m:fail("unexpected expression text "+text[:20])
            self.tokens.append(m[1]);text=text[m.end():]
            if len(self.tokens)>512:fail("expression is too large")
    def peek(self):return self.tokens[self.i] if self.i<len(self.tokens) else ""
    def take(self,expected=None):
        t=self.peek()
        if not t or expected is not None and t!=expected:fail(f"expected {expected or 'expression'}")
        self.i+=1;return t
    def expr(self,minimum=0):
        t=self.take()
        if t in ("~","!","+","-"):
            a=self.expr(11);left=("un",1 if t=="!" else a[1],t,a)
        elif t=="(":
            left=self.expr();self.take(")")
        elif t=="{":
            parts=[self.expr()]
            while self.peek()==",":self.take();parts.append(self.expr())
            self.take("}");w=sum(x[1] for x in parts)
            if w>64:fail("concatenation exceeds 64 bits")
            left=("cat",w,parts)
        elif t[0].isdigit():left=literal(t)
        elif t in self.widths:left=("ref",self.widths[t],t)
        else:fail("unknown identifier "+t)
        while self.peek()=="[":
            self.take();hi=self.take()
            if not hi.isdecimal():fail("selection index must be constant")
            lo=hi
            if self.peek()==":":self.take();lo=self.take()
            self.take("]")
            if not lo.isdecimal() or not 0<=int(lo)<=int(hi)<left[1]:fail("selection outside vector")
            left=("slice",int(hi)-int(lo)+1,left,int(lo))
        while self.peek() in PREC and PREC[self.peek()]>=minimum:
            op=self.take();right=self.expr(PREC[op]+1)
            w=1 if op in BOOL else left[1] if op in ("<<",">>") else max(left[1],right[1])
            left=("bin",w,op,left,right)
        if minimum==0 and self.peek()=="?":
            self.take();a=self.expr();self.take(":");b=self.expr()
            left=("mux",max(a[1],b[1]),left,a,b)
        return left

def parse_verilog(path,sequential=False):
    s=re.sub(r"//[^\n]*|/\*[\s\S]*?\*/","",path.read_text()).strip()
    m=re.fullmatch(rf"module\s+{IDENT}\s*\((.*?)\)\s*;(.*?)endmodule\s*",s,re.S)
    if not m:fail("expected one ANSI-style module")
    inputs={};outputs={};direction=None;w=1;reg=False
    for declaration in m[1].split(","):
        q=re.fullmatch(rf"\s*(?:(input|output)\s+(?:(wire|reg)\s+)?(?:\[\s*(\d+)\s*:\s*0\s*\]\s*)?)?({IDENT})\s*",declaration)
        if not q:fail("invalid port declaration")
        if q[1]:direction=q[1];w=int(q[3])+1 if q[3] else 1;reg=q[2]=="reg"
        name=q[4]
        if not direction or not 1<=w<=64 or name in inputs or name in outputs:fail("invalid or duplicate port")
        if direction=="input":
            if reg:fail("input reg not supported")
            inputs[name]=w
        else:outputs[name]=(w,reg)
    if len(outputs)!=1:fail("exactly one output required")
    output,(w,reg)=next(iter(outputs.items()));body=m[2].strip();clock=None
    if sequential:
        q=re.fullmatch(rf"always\s*@\s*\(\s*posedge\s+({IDENT})\s*\)\s*(.*?)",body,re.S)
        if not q or not reg or inputs.get(q[1])!=1:fail("expected one rising-edge always block with reg output")
        clock=q[1];body=q[2].strip()
        if body.startswith("begin"):
            if not re.fullmatch(r"begin\b.*\bend",body,re.S):fail("unmatched begin/end")
            body=body[5:-3].strip()
        pat=rf"{output}\s*<=\s*(.*?)\s*;"
    else:
        if reg:fail("combinational output must be wire")
        pat=rf"assign\s+{output}\s*=\s*(.*?)\s*;"
    q=re.fullmatch(pat,body,re.S)
    if not q:fail("expected one output assignment")
    widths={k:v for k,v in inputs.items() if k!=clock}
    if sequential:widths[output]=w # feedback reads the pre-edge value
    parser=Parser(q[1],widths);ast=parser.expr()
    if parser.peek():fail("unexpected trailing expression")
    return {"inputs":inputs,"output":output,"width":w,"clock":clock,"ast":ast,"cost":len(parser.tokens)}

def mask(value,w):
    return f"(({value}) & UINT64_C({(1<<w)-1}))"

def emit(tree,refs,context=0):
    kind,w,*arg=tree
    w=max(w,context)
    if kind=="ref":return f"v[{refs[arg[0]]}]"
    if kind=="lit":return f"UINT64_C({arg[0]})"
    if kind=="slice":return mask(f"({emit(arg[0],refs)}) >> {arg[1]}",tree[1])
    if kind=="cat":
        shift=tree[1];parts=[]
        for part in arg[0]:
            shift-=part[1];parts.append(f"(({emit(part,refs)}) << {shift})")
        return "("+" | ".join(parts)+")"
    if kind=="mux":
        cond,a,b=arg
        return mask(f"({emit(cond,refs)}) ? ({emit(a,refs,w)}) : ({emit(b,refs,w)})",w)
    if kind=="un":
        op,a=arg
        return mask(f"{op}({emit(a,refs,0 if op=='!' else w)})",w)
    op,a,b=arg
    size=0 if op in ("&&","||") else max(a[1],b[1]) if op in BOOL else w
    if op in ("<<",">>"):
        return mask(f"jem_shift({emit(a,refs,w)}, {emit(b,refs)}, {int(op=='>>')})",w)
    return mask(f"({emit(a,refs,size)}) {op} ({emit(b,refs,size)})",w)

def native_source(nodes):
    """One generated translation unit, shared by all HDL and wire packs."""
    lines=["#include <stdint.h>","static inline uint64_t jem_shift(uint64_t a,uint64_t b,int right){return b>=64?0:right?a>>b:a<<b;}"]
    for i,n in enumerate(nodes):
        if n["lowered"]=="_expression":
            h=n["hdl"];refs=dict(n["inputs"]);refs[h["output"]]=i
            formula=emit(h["ast"],refs,n["width"])
        elif n["lowered"]=="_pack":
            formula=" | ".join(f"(v[{j}] << {offset})" for j,offset in n["parts"])
        else:continue
        lines.append(f"uint64_t expr_{i}(const uint64_t *v){{return {mask(formula,n['width'])};}}")
    return "\n".join(lines)+"\n"
