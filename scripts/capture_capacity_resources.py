"""Point samples of this project's isolated containers only; not a peak claim."""
from datetime import datetime,timezone
import json
from pathlib import Path
import subprocess
ROOT=Path(__file__).resolve().parents[1]
args=['docker','compose','--env-file','data/runtime/capacity/local.env','-f','compose.capacity.yml']
ids=subprocess.check_output(args+['ps','-q'],cwd=ROOT,text=True).split()
if not ids:raise SystemExit('capacity_containers_not_running')
stats=subprocess.check_output(['docker','stats','--no-stream','--format','{{json .}}',*ids],text=True)
limits={}
for identity in ids:
    memory,nanocpus=subprocess.check_output(['docker','inspect','--format','{{.HostConfig.Memory}} {{.HostConfig.NanoCpus}}',identity],text=True).split()
    limits[identity[:12]]=dict(memory_bytes=int(memory),nano_cpus=int(nanocpus))
hardware=subprocess.check_output(['docker','info','--format','{{.NCPU}} {{.MemTotal}}'],text=True).split()
path=ROOT/'reports/career-capacity-resources.json'
report=json.loads(path.read_text()) if path.exists() else dict(scope='Point samples, not peak resources; Docker host may run unrelated workloads',samples=[])
report['samples'].append(dict(at=datetime.now(timezone.utc).isoformat(),docker_cpus=int(hardware[0]),docker_memory_bytes=int(hardware[1]),limits=limits,
    containers=[json.loads(line) for line in stats.splitlines()]))
path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(dict(samples=len(report['samples']),containers=len(ids),docker_cpus=int(hardware[0]),docker_memory_bytes=int(hardware[1]))))
