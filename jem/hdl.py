"""Deliberately small, strict Verilog front end."""
import re
from .project import ValidationError

def parse_verilog(path, width, sequential=False):
    """Explicitly limited ANSI-style unsigned combinational module."""
    s=re.sub(r"//[^\n]*|/\*[\s\S]*?\*/","",path.read_text())
    # Port names intentionally fixed for this first front end.
    w=r"\[\s*"+str(width-1)+r"\s*:\s*0\s*\]"
    pat=rf"\s*module\s+\w+\s*\(\s*input\s+{w}\s+a\s*,\s*input\s+{w}\s+b\s*,\s*output\s+{w}\s+y\s*\)\s*;\s*assign\s+y\s*=\s*(a\s*(?:<<|>>|[+^&|*\-])\s*b|~\s*a|a|b)\s*;\s*endmodule\s*"
    if sequential:
        pat=rf"\s*module\s+\w+\s*\(\s*input\s+clk\s*,\s*input\s+{w}\s+a\s*,\s*input\s+{w}\s+b\s*,\s*output\s+reg\s+{w}\s+y\s*\)\s*;\s*always\s*@\s*\(\s*posedge\s+clk\s*\)\s*(?:begin\s+)?y\s*<=\s*(a\s*(?:<<|>>|[+^&|*\-])\s*b|~\s*a|a|b)\s*;\s*(?:end\s+)?endmodule\s*"
    if sequential and bool(re.search(r"\bbegin\b",s))!=bool(re.search(r"\bend\b",s)):
        raise ValidationError(f"{path.name}: unmatched begin/end")
    m=re.fullmatch(pat,s)
    if not m:
        raise ValidationError(f"{path.name}: unsupported Verilog; expected unsigned a,b,y and "+("always @(posedge clk) y <= a OP b" if sequential else "assign y = a OP b"))
    expr=re.sub(r"\s+","",m[1])
    if expr in ("a","b","~a"): return {"a":"_pass","b":"_pass_b","~a":"not"}[expr]
    return {"+":"add","-":"subtract","^":"xor","&":"and","|":"or","*":"multiply","<<":"shift_left",">>":"shift_right"}[expr[1:-1]]

