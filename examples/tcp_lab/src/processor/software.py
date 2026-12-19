"""Independent Python processor program using modeled MMIO."""
from jem.tcp import serve_model

def evaluate(message):
    if message["op"]=="reset":return {}
    task=message["task"]
    if task["first"]:
        return {"operation":"write","address":0x1000,"value":42,"output":1}
    if task["state"]==0:
        return {"operation":"read","address":0x1000,"state":1,"output":2}
    return {"operation":"halt","output":task["data"]}

if __name__=="__main__":
    serve_model(evaluate,port=8768)
