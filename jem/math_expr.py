"""Small safe expression language shared by virtual instruments and sources."""
import ast
import math
import operator
from .project import ValidationError

FUNCTIONS={k:getattr(math,k) for k in ("sin","cos","tan","atan2","sqrt","hypot","exp","log","log10","floor","ceil","fabs")}
FUNCTIONS.update(abs=abs,min=min,max=max)
BINARY={ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,ast.Div:operator.truediv,ast.Mod:operator.mod,ast.Pow:operator.pow}
CONSTANTS={"pi":math.pi,"e":math.e}

def bounded(value):
    if type(value)==int and value.bit_length()<=256:return value
    if type(value)==float and math.isfinite(value):return value
    raise ValidationError("Expression result must be a finite real or bounded integer")

class Expression:
    def __init__(self,source,names):
        if not isinstance(source,str) or not 1<=len(source)<=512:raise ValidationError("Expression must have 1..512 characters")
        try:self.tree=ast.parse(source,mode="eval").body
        except SyntaxError as e:raise ValidationError(f"Invalid mathematical expression: {source}") from e
        if sum(1 for _ in ast.walk(self.tree))>128:raise ValidationError("Expression too complex")
        self.names=set(names)
        self.check(self.tree,0)
    def check(self,node,depth):
        if depth>20:raise ValidationError("Expression nesting too deep")
        if isinstance(node,ast.Constant):bounded(node.value);return
        if isinstance(node,ast.Name) and node.id in self.names|CONSTANTS.keys():return
        if isinstance(node,ast.UnaryOp) and type(node.op) in (ast.UAdd,ast.USub):
            return self.check(node.operand,depth+1)
        if isinstance(node,ast.BinOp) and type(node.op) in BINARY:
            for child in (node.left,node.right):self.check(child,depth+1)
            return
        if isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id in FUNCTIONS and not node.keywords and 1<=len(node.args)<=8:
            for child in node.args:self.check(child,depth+1)
            return
        raise ValidationError("Only numeric expressions and standard math functions are supported")
    def __call__(self,values):
        # The common instrument binding needs no recursive AST traversal.
        if isinstance(self.tree,ast.Name):
            key=self.tree.id;return bounded(values[key] if key in values else CONSTANTS[key])
        if isinstance(self.tree,ast.Constant):return self.tree.value
        def ev(node):
            if isinstance(node,ast.Constant):return node.value
            if isinstance(node,ast.Name):return bounded(values[node.id] if node.id in values else CONSTANTS[node.id])
            if isinstance(node,ast.UnaryOp):return bounded((-1 if isinstance(node.op,ast.USub) else 1)*ev(node.operand))
            if isinstance(node,ast.BinOp):
                a,b=ev(node.left),ev(node.right)
                if isinstance(node.op,ast.Pow) and abs(b)>64:raise ValidationError("Exponent outside -64..64")
                return bounded(BINARY[type(node.op)](a,b))
            return bounded(FUNCTIONS[node.func.id](*(ev(c) for c in node.args)))
        try:return ev(self.tree)
        except (ArithmeticError,ValueError,TypeError) as e:raise ValidationError(f"Mathematical expression failed: {e}") from e
