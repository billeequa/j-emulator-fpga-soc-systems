"""An ordinary Python experiment script using the public simulation API.
Run from the repository root with PYTHONPATH=. python3 examples/mmio/experiments/smoke.py
"""
from pathlib import Path
from jem import Project

project=Project.load(Path(__file__).resolve().parents[1])
with project.build(trust=True) as sim:
    sim.run("29ns")
    assert sim.peek("control")==0
    sim.run("1ns")
    assert sim.peek("control")==sim.peek("latched")==42
    sim.run("120ns")
    assert sim.peek("cpu")==42 and sim.peek("flags")==12
    assert sim.state()["tasks"]["cpu"]["halted"]
    print(sim.registers())
    print(sim.transactions())
