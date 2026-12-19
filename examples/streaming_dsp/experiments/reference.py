"""Independent spectral reference and exact native/reference execution comparison."""
import json
import math
from pathlib import Path
from jem import Project

ROOT=Path(__file__).resolve().parents[1]

def run(engine):
    p=Project.load(ROOT)
    probes=["fft_clk","fft.valid","fft.last","i_bin","q_bin","monitor.frames","monitor.bin_index"]
    with p.build() as sim:
        trace=sim.run("30us",probes,engine=engine)
    frames=[];current=[]
    for before,after in zip(trace,trace[1:]):
        if before["fft_clk"]==0 and after["fft_clk"]==1 and before["fft.valid"]:
            current.append(complex(before["i_bin"],before["q_bin"]))
            if before["fft.last"]:
                assert len(current)==16
                frames.append(current);current=[]
    return trace,frames

def verify():
    trace,frames=run("native");reference_trace,reference_frames=run("reference")
    # Analytic DFT/N of exp(2*pi*i*3*n/16): a unit peak in bin 3.
    errors=[abs(v-(1 if k==3 else 0)) for frame in frames for k,v in enumerate(frame)]
    peak=max(errors,default=math.inf)
    return {"passed":len(frames)>=3 and trace==reference_trace and peak<.002,
            "frames":len(frames),"bins_compared":len(errors),"native_reference_exact":trace==reference_trace,
            "max_complex_error":peak,"rms_complex_error":math.sqrt(sum(x*x for x in errors)/len(errors)) if errors else None,
            "absolute_tolerance":.002}

if __name__=="__main__":
    result=verify();print(json.dumps(result,allow_nan=False));raise SystemExit(0 if result["passed"] else 1)
