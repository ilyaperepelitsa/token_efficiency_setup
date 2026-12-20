"""Bound allocation attainment with admitted service counters and per-CPU idle ticks."""
import fcntl
import json
import os
from pathlib import Path
import subprocess
import time


def epoch(table):
    stat = table.stat()
    return [Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
            stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns]


def admission(runtime, unit, invocation, projects):
    if not unit.endswith('.service') or '/' in unit or not invocation:
        return None
    try:
        row = json.loads((runtime/'service-admissions'/(unit+'.json')).read_text())
        cpus = set(row['cpus'])
        if row['invocation'] == invocation and cpus and cpus <= set(projects[row['project']]):
            return row
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def admitted_counters(runtime, live, projects):
    units = {name: {} for name in projects}
    for row in live:
        name, unit = row['project'], row['unit']
        if name not in units or not unit.endswith('.service') or not row.get('invocation'):
            continue
        try:
            record = admission(runtime,unit,row['invocation'],projects)
            ns = int(row['cpu_ns'])
            if (record and record['project'] == name and set(row['cpus']) == set(record['cpus'])
                    and 0 <= ns < 2**64-1):
                units[name][unit+'/'+row['invocation']] = ns
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return units


def recent_service_events(runtime, projects, since):
    starting = '7d4958e842da4a758f6c1cdc7b36dcc5'
    consumed = 'ae8f7b866b0347b9af31fe1c80b127c0'
    starts, finished = {}, {}
    try:
        raw = subprocess.check_output([
            'journalctl','--user','--boot','--since=-3min','-n','512','--no-pager','-o','json',
            '--output-fields=MESSAGE_ID,USER_UNIT,USER_INVOCATION_ID,CPU_USAGE_NSEC',
            '_COMM=systemd','MESSAGE_ID='+starting,'MESSAGE_ID='+consumed],
            text=True, timeout=2, stderr=subprocess.DEVNULL)
    except (OSError,subprocess.SubprocessError):
        return starts,finished
    for line in raw.splitlines():
        try:
            event = json.loads(line)
            at = int(event['__MONOTONIC_TIMESTAMP'])/1e6
            if at < since:
                continue
            unit, invocation = event['USER_UNIT'], event['USER_INVOCATION_ID']
            record = admission(runtime,unit,invocation,projects)
            if not record:
                continue
            key = unit+'/'+invocation
            name = record['project']
            if event['MESSAGE_ID'] == starting:
                starts.setdefault(name,{})[key] = at
            elif event['MESSAGE_ID'] == consumed:
                ns = int(event['CPU_USAGE_NSEC'])
                if 0 <= ns < 2**64-1:
                    finished.setdefault(name,{})[key] = ns
        except (KeyError, ValueError, TypeError):
            continue
    return starts,finished


def interval(old, new):
    seconds = new['at'] - old['at']
    if (not 60 <= seconds <= 150 or old['epoch'] != new['epoch']
            or old['projects'] != new['projects'] or old['ticks'] != new['ticks']):
        return None
    projects = {}
    for name, cpus in new['projects'].items():
        keys = [str(cpu) for cpu in cpus]
        if any(k not in old['idle'] or k not in new['idle'] for k in keys):
            return None
        deltas = [new['idle'][k]-old['idle'][k] for k in keys]
        if any(d < 0 for d in deltas):
            return None
        # Subtract endpoint quantization and the previous inventory's time
        # envelope. Both counters are conservative lower bounds for this window.
        capacity = len(cpus)*seconds
        uncertainty = len(cpus)*(old['at']-old['began'])
        idle = max(0, sum(max(0, d-1) for d in deltas)/new['ticks'] - uncertainty)
        before = old['units'][name]
        after = {**new['units'][name], **new.get('finished',{}).get(name,{})}
        starts = new.get('starts',{}).get(name,{})
        services = {key:(ns-before.get(key,0))/1e9 for key,ns in after.items()
                    if ns>before.get(key,0) and (key in before or old['at'] <= starts.get(key,-1) <= new['at'])}
        owned = max(0,sum(services.values())-uncertainty)
        if idle + owned > capacity:
            return None  # contradictory counters cannot establish attainment
        projects[name] = {'capacity_cpu_s':capacity, 'idle_min_s':idle, 'owned_min_s':owned,
                          'observed_service_cpu_s':services}
    return {'seconds':seconds, 'projects':projects}


def summary(windows, name, target):
    seconds = sum(w['seconds'] for w in windows)
    result = {key:sum(w['projects'][name][key] for w in windows)
              for key in ('capacity_cpu_s','idle_min_s','owned_min_s')}
    capacity = result['capacity_cpu_s']
    required = capacity*target
    contributors = {}
    for w in windows:
        for key,value in w['projects'][name].get('observed_service_cpu_s',{}).items():
            contributors[key] = contributors.get(key,0)+value
    largest = sorted(contributors.items(),key=lambda item:-item[1])
    status = 'unproven'
    if capacity and result['owned_min_s'] >= required:
        status = 'met'
    elif capacity and capacity-result['idle_min_s'] < required:
        status = 'missed'
    return {**result, 'seconds':seconds, 'full_window':seconds>=900, 'target':target,
            'contributors':dict(largest[:8]), 'other_observed_cpu_s':sum(v for _,v in largest[8:]),
            'status':status}


def label(proof):
    if proof and proof['status']=='inactive':
        return 'inactive'
    if not proof or not proof['seconds']:
        return 'awaiting measurement'
    seconds = proof['seconds']
    coverage = 'full window' if proof['full_window'] else 'partial window'
    return (f"{proof['status']} ({coverage}, {seconds:.0f}s, target {100*proof['target']:g}%, "
            f"owned >= {proof['owned_min_s']:.1f}, idle >= {proof['idle_min_s']:.1f} "
            f"of {proof['capacity_cpu_s']:.1f} CPU-s)")


def observe(cfg, live, state, began, generation, atomic):
    """Serialize checkpoints across concurrent guardian, audit and hook callers."""
    root = cfg['runtime']
    path = root/'allocation-proof.json'
    with (root/'allocation-proof.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            saved = json.loads(path.read_text())
        except (OSError, ValueError):
            saved = {}
        previous = saved.get('snapshot')
        windows = saved.get('windows', [])
        period = saved.get('period', windows)
        closed = saved.get('closed', {})
        projects = {name:sorted(p['usable']) for name,p in state.items() if p['active'] and p['usable']}
        if generation != epoch(cfg['file']):
            return {}
        now = time.monotonic()
        same = previous and previous['epoch'] == generation and previous['projects'] == projects
        if not same or now-previous['at'] >= 60:
            if previous and same and began < previous['at']:
                return {}  # an older in-flight inventory arrived out of order
            units = admitted_counters(root, live, projects)
            starts, finished = recent_service_events(root,projects,previous['at']) if same else ({},{})
            idle = {}
            for line in Path('/proc/stat').read_text().splitlines():
                fields = line.split()
                if fields and fields[0].startswith('cpu') and fields[0][3:].isdecimal():
                    idle[fields[0][3:]] = int(fields[4])
            current = dict(at=time.monotonic(), began=began, epoch=generation,
                           ticks=os.sysconf('SC_CLK_TCK'), idle=idle, projects=projects, units=units,
                           starts=starts, finished=finished)
            if generation != epoch(cfg['file']):
                return {}
            measured = interval(previous,current) if same else None
            if measured:
                period = period+[measured]
            if period and (not measured or sum(w['seconds'] for w in period)>=900):
                end = current if measured else previous
                for name,cpus in end['projects'].items():
                    target = end.get('targets',{}).get(name,cfg['projects'].get(name,{}).get('utilization_target',1.0))
                    record = summary(period,name,target)
                    record.update(cpus=cpus, end_monotonic=end['at'], epoch=end['epoch'])
                    closed[name] = (closed.get(name,[])+[record])[-8:]
                period = []
            windows = windows+[measured] if measured else []
            # Retain the shortest suffix covering at least 15 minutes.
            while windows and sum(w['seconds'] for w in windows[1:]) >= 900:
                windows.pop(0)
            current['targets'] = {n:cfg['projects'][n].get('utilization_target',1.0) for n in projects}
            atomic(path, {'snapshot':current,'windows':windows,'period':period,'closed':closed})
        results = {}
        for name in state:
            target = cfg['projects'][name].get('utilization_target',1.0)
            result = summary(windows,name,target) if name in projects else {'status':'inactive','seconds':0}
            if closed.get(name):
                result['previous_period'] = closed[name][-1]
            results[name] = result
        return results
