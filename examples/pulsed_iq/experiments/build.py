"""Recreate this project using only J-Emulator CLI operations for graph authoring."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import sys

def build(destination, source, *, legacy=False):
    destination = Path(destination).resolve()
    source = Path(source).resolve()
    commands = []
    operations = []
    def invoke(action, *args, **params):
        argv = [sys.executable, "-m", "jem", action, str(destination), *map(str, args)]
        for k, v in params.items():
            argv += ["--param", k + "=" + json.dumps(v, separators=(",", ":"))]
        result = subprocess.run(argv, text=True, capture_output=True)
        try: response = json.loads(result.stdout)
        except ValueError: raise RuntimeError(f"{argv}: {result.stderr}") from None
        if result.returncode or not response["ok"]: raise RuntimeError(f"{argv}: {response}")
        commands.append([action, *map(str,args), *[f"{k}={json.dumps(v)}" for k,v in params.items()]])
        return response["result"]
    def cli(action,*args,**params):
        if legacy:return invoke(action,*args,**params)
        if action=="new":return None
        if action=="add":operation={"op":"add","kind":args[0],"id":args[1],"params":params}
        elif action=="import":operation={"op":"import","kind":args[0],"id":args[1],"source":str(args[2]),"params":params}
        elif action=="connect":operation={"op":"connect","from":args[0],"to":args[1]}
        elif action=="bus":operation={"op":"bus","id":args[0],"latency":args[2]}
        elif action=="map":operation={"op":"map","bus":args[0],"address":args[1],"node":args[2],"access":args[4] if len(args)>3 else "rw"}
        else:raise ValueError(action)
        operations.append(operation)
    def add(kind, name, x, y, **params):
        cli("add",kind,name,x=x,y=y,**params)
    def wire(src, dst):
        cli("connect",src,dst)
    def attach_clk(*ids):
        for node in ids: wire("fabric_clk.out",node+".clk")
    def import_hdl(name, src, x, y):
        cli("import","verilog_seq",name,source/"fpga"/src,x=x,y=y)
    cli("new","--profile","devices/cyclone-v-sx-c6.json")
    add("clock","fabric_clk",20,30,period="12.5ns")
    add("clock","arm_clk",20,210,period="25ns")
    add("power_reset","boot",20,390,release="200ns")
    add("tcp_processor","arm",260,210,width=32,bus="llrf",port=8872)
    cli("bus","llrf","--latency","10ns")
    for j,name in enumerate(("gi","gq","sp","ff","commit")):
        add("mmio_register","shadow_"+name,510,40+j*120,width=32)
        cli("map","llrf",hex(0x1000+4*j),"shadow_"+name)
    import_hdl("config","config.v",760,210)
    import_hdl("pi_i","pi_i.v" if (source/"fpga"/"pi_i.v").exists() else "pi_axis.v",1110,120)
    add("verilog_seq","pi_q",1110,430,source="src/fpga/pi_i.v")
    import_hdl("duc","duc.v",1430,210)
    import_hdl("ddc","ddc.v",760,710)
    add("reset_counter","phase",1110,760,width=2)
    add("register","dac_phase",1430,710,width=2)
    add("register","adc_phase1",490,980,width=2)
    add("register","adc_phase2",760,980,width=2)
    conv = dict(width=16,minimum=-2,maximum=2-1/16384,encoding="twos_complement")
    add("sampled_dac","dac",1710,210,latency_cycles=0,**conv)
    add("tcp_component","plant",1950,420,port=8871,
        inputs={"drive":"real","phase":{"type":"uint","width":2}},
        outputs={"out":"real","phase":{"type":"uint","width":2},"i":"real","q":"real","drive_i":"real","drive_q":"real"})
    add("sampled_adc","adc",1430,980,latency_cycles=1,**conv)
    for name in ("gi","gq","sp","ff","commit"): wire("shadow_"+name+".out","config."+name)
    wire("arm_clk.out","arm.clk");wire("boot.out","arm.reset")
    cli("map","llrf","0x1014","config","--access","ro")
    attach_clk("config","pi_i","pi_q","duc","ddc","phase","dac_phase","dac","plant","adc","adc_phase1","adc_phase2")
    for node in ("config","pi_i","pi_q","duc","ddc"):wire("boot.out",node+".reset")
    wire("boot.out","phase.b")
    for node in ("config","pi_i","pi_q"):wire("ddc.tick",node+".tick")
    for axis in ("i","q"):
        n="pi_"+axis
        for src,dst in (("sp_"+axis,"setpoint"),("kp_"+axis,"kp"),("ki_"+axis,"ki"),("ff_"+axis,"feedforward"),("gate","gate")):
            wire("config."+src,n+"."+dst)
        wire("ddc."+axis,n+".measured");wire(n+".drive","duc."+axis)
    wire("config.gate","duc.gate")
    wire("phase.out","duc.phase");wire("phase.out","dac_phase.a")
    wire("duc.out","dac.a");wire("dac.out","plant.drive");wire("dac_phase.out","plant.phase")
    wire("plant.out","adc.a");wire("plant.phase","adc_phase1.a");wire("adc_phase1.out","adc_phase2.a")
    wire("adc_phase2.out","ddc.phase");wire("adc.out","ddc.sample");wire("adc.valid","ddc.valid")
    # External sources are independent peers, not plug-ins. Batch attaches them as
    # authored files in the same validated transaction as the graph.
    if not legacy:
        for sub,name in (("processor","arm.py"),("environment","plant.py")):
            operations.append({"op":"attach","source":str(source/sub/name),"destination":f"src/{sub}/{name}"})
        with tempfile.TemporaryDirectory() as tmp:
            definition=Path(tmp)/"operations.json"
            definition.write_text(json.dumps({"schema":1,"operations":operations}))
            batch=invoke("apply",definition,"--create","devices/cyclone-v-sx-c6.json","--policy","strict")
            assert batch["validation"]["valid"]
    else:
        for sub,name in (("processor","arm.py"),("environment","plant.py")):
            shutil.copy2(source/sub/name,destination/"src"/sub/name)
    ports=invoke("ports")
    assert ports["config"]["widths"]["ack"]==32 and "tick" in ports["ddc"]["outputs"]
    report=invoke("check","--policy","strict")
    # Copy adjunct experiment scripts/layouts, never the source project manifest.
    home=Path(__file__).resolve().parent
    for name in ("build.py","control.py","verify.py","services.json","measurements.json"):
        src=home/name;dest=destination/"experiments"/name
        if src.is_file() and src.resolve()!=dest.resolve():shutil.copy2(src,dest)
    for src in (home.parent/"layouts").glob("*.json"):
        dest=destination/"layouts"/src.name
        if src.resolve()!=dest.resolve():shutil.copy2(src,dest)
    print(json.dumps({"passed":True,"cli_calls":len(commands),"batch_operations":len(operations),"resources":report["resources"],"warnings":report["warnings"]}))
    return commands

if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination")
    parser.add_argument("--source-dir",type=Path,default=Path(__file__).resolve().parents[1]/"src")
    parser.add_argument("--legacy",action="store_true",help="Use individual CLI commands for comparison")
    opts=parser.parse_args()
    build(opts.destination,opts.source_dir,legacy=opts.legacy)
