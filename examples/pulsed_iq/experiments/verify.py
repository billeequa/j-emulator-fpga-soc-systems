"""End-to-end black-box verification through the CLI, TCP ARM and simulation interfaces."""
import argparse
import json
import math
from pathlib import Path
import subprocess
import sys

from jem.tcp import ControlClient

ROOT = Path(__file__).resolve().parents[1]
SCALE = 16384

def signed(raw, width):
    return raw - (1 << width) if raw >= (1 << (width - 1)) else raw

def q(raw):
    return signed(raw, 16) / SCALE

SLOW = ["config.gate", "config.ack", "config.sp_i", "config.sp_q", "config.ff_i", "config.ff_q",
        "config.kp_i", "config.ki_i", "config.kp_q", "config.ki_q", "pi_i.drive", "pi_q.drive",
        "pi_i.saturated", "pi_q.saturated", "pi_i.error", "pi_q.error",
        "pi_i.p_debug", "pi_q.p_debug", "pi_i.i_debug", "pi_q.i_debug", "plant.i", "plant.q", "plant.drive_i", "plant.drive_q",
        "ddc.i", "ddc.q"]
FAST = SLOW + ["phase", "duc.held_i", "duc.held_q", "duc.out", "dac", "plant", "adc",
               "adc_phase2", "ddc.tick", "pi_i.integral", "pi_q.integral"]
def capture(sim, duration, probes=SLOW, sample_period="100ns"):
    return sim.request("run", duration=duration, sample_period=sample_period,
                       probes=probes, max_events=100000)["trace"]

def oracle(rows):
    """Integer PI reference from pre-edge inputs; quadrature and drive rails independently checked."""
    failures = []
    updates = 0
    for before, after in zip(rows, rows[1:]):
        if before["time_ps"] + 12500 != after["time_ps"]: raise ValueError("PI oracle grid")
        if not before["ddc.tick"] and before["config.gate"]: continue
        for axis in ("i", "q"):
            prefix = "pi_" + axis
            if not before["config.gate"]:
                expected, integ, sat = 0, 0, 0
            else:
                error = signed(before["config.sp_"+axis],16) - signed(before["ddc."+axis],16)
                p = error * signed(before["config.kp_"+axis],16)
                delta = error * signed(before["config.ki_"+axis],16)
                ff = signed(before["config.ff_"+axis],16) << 14
                old = signed(before[prefix+".integral"],36)
                limit = 1 << 28
                candidate = max(-limit, min(limit, old + delta))
                trial = p + candidate + ff
                sat = abs(trial) > limit
                integ = old if (trial > limit and delta > 0) or (trial < -limit and delta < 0) else candidate
                expected = max(-limit, min(limit,p+integ+ff)) >> 14
                updates += 1
            if (signed(after[prefix+".drive"],16),signed(after[prefix+".integral"],36),after[prefix+".saturated"]) != (expected,integ,sat):
                failures.append({"time_ps":after["time_ps"],"axis":axis})
    for r in rows:
        i, qword = signed(r["duc.held_i"],16), signed(r["duc.held_q"],16)
        if signed(r["duc.out"],16) != (i,-qword,-i,qword)[r["phase"]]:
            failures.append({"time_ps":r["time_ps"],"ssb":"sign or phase"})
    return updates, failures

def verify(save=None):
    processes=[]
    def start(args):
        p=subprocess.Popen(args,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
        processes.append(p)
        line=p.stdout.readline()
        if not line:raise RuntimeError(f"{args}: {p.stderr.read()}")
    def arm(op,values=None):
        argv=[sys.executable,str(ROOT/"experiments/control.py"),op]
        if values is not None:argv.append(json.dumps(values))
        return json.loads(subprocess.check_output(argv,text=True))
    def avg_error(rows, lo, hi, target):
        data=[abs(complex(r["plant.i"],r["plant.q"])-target) for r in rows if lo<=r["time_ps"]<=hi]
        return math.sqrt(sum(x*x for x in data)/len(data))
    try:
        start([sys.executable,str(ROOT/"src/environment/plant.py")])
        start([sys.executable,str(ROOT/"src/processor/arm.py")])
        start([sys.executable,"-m","jem","serve-tcp",str(ROOT),"--port","8874","--trust"])
        accepted=arm("configure",{"enable":True})
        with ControlClient(port=8874,timeout=60) as sim:
            report=sim.request("describe")["validation"]
            first=capture(sim,"12us")
            fast=capture(sim,"1us",FAST,"12.5ns")
            first+=fast[8::8]
            first+=capture(sim,"19us")[1:]
            before_change=arm("status")
            # Independent analytic free evolution after RF removal.
            a=next(r for r in first if r["time_ps"]==24_000_000)
            b=next(r for r in first if r["time_ps"]==28_000_000)
            expected=complex(a["plant.i"],a["plant.q"])*complex(
                math.cos(2*math.pi*20_000*4e-6),math.sin(2*math.pi*20_000*4e-6)
            )*math.exp(-2*math.pi*100_000*4e-6)
            ringdown=abs(complex(b["plant.i"],b["plant.q"])-expected)
            changed=arm("configure",{"kp_i":.6,"ki_i":.04,"sp_q":.2})
            second=capture(sim,"10us")
            # Retune a second gain during the active pulse; no direct register writes by client.
            live=arm("configure",{"kp_q":.65})
            second+=capture(sim,"22us")[1:]
            final=arm("status")
            tx=sim.request("registers")["transactions"]
            updates,failures=oracle(fast)
            # Stress anti-windup with high setpoint and FF. A new pulse begins at 65.2us.
            arm("configure",{"kp_i":1.5,"ki_i":.1,"kp_q":1.5,"ki_q":.1,
                             "sp_i":1.0,"sp_q":.7,"ff_i":1.0,"ff_q":.7})
            stress=capture(sim,"7us")
            fast_stress=capture(sim,"1us",FAST,"12.5ns")
            u,f=oracle(fast_stress);updates+=u;failures+=f
            err1=avg_error(first,15_000_000,17_000_000,complex(.35,.10))
            err2=avg_error(second,47_000_000,49_000_000,complex(.35,.20))
            all_rows=first+second+stress+fast_stress
            ramp_levels=sorted({q(r["config.sp_i"]) for r in first if r["time_ps"]<5_000_000})
            commits=[r for r in tx["records"] if r["address"]==0x1010 and r["operation"]=="write"]
            statuses_ok=all(r["status"]==0 for r in tx["records"]) and tx["dropped"]==0
            tests={"first_flat_top_rms_below_0.01":err1<.01,"second_flat_top_rms_below_0.015":err2<.015,
                   "ringdown_analytic_error_below_1e-10":ringdown<1e-10,
                   "at_least_8_setpoint_levels":len(ramp_levels)>=8,
                   "first_arm_config_applied":before_change["applied_generation"]==accepted["generation"],
                   "live_tcp_config_applied":final["applied_generation"]==live["generation"] and changed["generation"]<live["generation"],
                   "new_gains_reached_fpga":any(r["config.kp_i"]==round(.6*SCALE) and r["config.ki_i"]==round(.04*SCALE) and r["config.kp_q"]==round(.65*SCALE) for r in second),
                   "bus_commits_observed":len(commits)>=16 and statuses_ok,
                   "drive_rails":all(abs(q(r["pi_"+axis+".drive"]))<=1 for r in all_rows for axis in ("i","q")),
                   "saturation_exercised":any(r["pi_i.saturated"] or r["pi_q.saturated"] for r in stress+fast_stress),
                   "exact_pi_and_ssb_oracle":updates>=70 and not failures,
                   "off_state_has_zero_drive":all(r["pi_i.drive"]==r["pi_q.drive"]==0 for r in first if r["time_ps"]>=22_000_000)}
            result={"passed":all(tests.values()),"checks":tests,"first_flat_top_rms":err1,"second_flat_top_rms":err2,
                    "ringdown_complex_error":ringdown,"pi_axis_updates_compared":updates,"oracle_failures":failures[:10],
                    "ssb_samples_compared":len(fast)+len(fast_stress),"ramp_levels":ramp_levels,
                    "mmio_transactions":len(tx["records"]),"commit_count":len(commits),"resource_estimates":report["resources"]}
            if save:
                save=Path(save);save.mkdir(parents=True,exist_ok=True)
                for name,rows in (("first_pulse",first),("retuned_pulse",second),("if_samples",fast),("stress",stress)):
                    (save/(name+".json")).write_text(json.dumps(rows)+"\n")
            return result
    finally:
        for p in processes:
            if p.poll() is None:p.terminate()
        for p in processes:
            try:p.wait(timeout=3)
            except subprocess.TimeoutExpired:p.kill();p.wait()
            p.stdout.close();p.stderr.close()

if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--save",type=Path)
    args=parser.parse_args()
    result=verify(args.save)
    print(json.dumps(result,indent=2,allow_nan=False))
    raise SystemExit(0 if result["passed"] else 1)
