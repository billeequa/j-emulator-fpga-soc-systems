"""Recreate this project using only J-Emulator CLI operations for graph authoring."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

def build(destination, source):
    destination = Path(destination).resolve()
    source = Path(source).resolve()
    commands = []
    def cli(action, *args, **params):
        argv = [sys.executable, "-m", "jem", action, str(destination), *map(str, args)]
        for k, v in params.items():
            argv += ["--param", k + "=" + json.dumps(v, separators=(",", ":"))]
        result = subprocess.run(argv, text=True, capture_output=True)
        try: response = json.loads(result.stdout)
        except ValueError: raise RuntimeError(f"{argv}: {result.stderr}") from None
        if result.returncode or not response["ok"]: raise RuntimeError(f"{argv}: {response}")
        commands.append([action, *map(str,args), *[f"{k}={json.dumps(v)}" for k,v in params.items()]])
        return response["result"]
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
    # No project.json access: schema and ports are obtained from CLI.
    ports=cli("ports")
    assert ports["config"]["widths"]["ack"]==32 and "tick" in ports["ddc"]["outputs"]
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
    report=cli("check","--policy","strict")
    # External source is intentionally not imported into the sim's runtime; the TCP nodes
    # connect to independent processes. Preserve source files in their language workspaces.
    for sub,name in (("processor","arm.py"),("environment","plant.py")):
        src=source/sub/name
        dest=destination/"src"/sub/name
        if src.resolve()!=dest.resolve():shutil.copy2(src,dest)
    # Copy adjunct experiment scripts/layouts, never the source project manifest.
    home=Path(__file__).resolve().parent
    for name in ("build.py","control.py","verify.py"):
        src=home/name;dest=destination/"experiments"/name
        if src.is_file() and src.resolve()!=dest.resolve():shutil.copy2(src,dest)
    for src in (home.parent/"layouts").glob("*.json"):
        dest=destination/"layouts"/src.name
        if src.resolve()!=dest.resolve():shutil.copy2(src,dest)
    print(json.dumps({"passed":True,"operations":len(commands),"resources":report["resources"],"warnings":report["warnings"]}))
    return commands

if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination")
    parser.add_argument("--source-dir",type=Path,default=Path(__file__).resolve().parents[1]/"src")
    opts=parser.parse_args()
    build(opts.destination,opts.source_dir)
