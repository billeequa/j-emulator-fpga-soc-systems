"""Independent Python process; integrates a simple held input."""
from jem.tcp import serve_model

x=0.0
samples=0

def evaluate(message):
    global x,samples
    if message["op"]=="reset":
        x=0.0;samples=0
        return {}
    x+=message["inputs"]["drive"]*message["dt_ps"]*1e-12
    samples+=1
    return {"outputs":{"out":x,"samples":samples}}

if __name__=="__main__":
    serve_model(evaluate,port=8766)
