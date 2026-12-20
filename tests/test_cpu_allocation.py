import sys
import unittest
import json
import tempfile
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'cpu'))
import cpu_allocation as proof


class Allocation(unittest.TestCase):
    def snapshot(self, at, idle, ns, *, epoch='boot/table', cpus=(0,1)):
        return dict(at=at, began=at, epoch=epoch, ticks=100,
                    idle={'0':idle, '1':idle}, projects={'a':list(cpus)},
                    units={'a':{'one':ns}})

    def test_host_idle_proves_shortfall_even_when_short_jobs_disappear(self):
        start=self.snapshot(0,0,0)
        end=self.snapshot(60,3000,0)
        end['units']['a']={}
        w=proof.interval(start,end)
        r=proof.summary([w],'a',1)
        self.assertEqual(r['status'],'missed')
        self.assertEqual(r['capacity_cpu_s'],120)
        self.assertAlmostEqual(r['idle_min_s'],59.98)
        self.assertEqual(r['owned_min_s'],0)

    def test_busy_host_alone_cannot_verify_project_use(self):
        w=proof.interval(self.snapshot(0,0,0),self.snapshot(60,0,0))
        self.assertEqual(proof.summary([w],'a',0.95)['status'],'unproven')

    def test_collected_and_new_invocations_get_only_in_window_service_time(self):
        a=self.snapshot(100,0,10_000_000_000)
        b=self.snapshot(160,0,18_000_000_000)
        b['units']['a']['new']=22_000_000_000
        b['starts']={'a':{'new':110,'short':122,'old':50}}
        b['finished']={'a':{'one':20_000_000_000,'short':4_000_000_000,'old':9_000_000_000}}
        r=proof.interval(a,b)['projects']['a']
        self.assertEqual(r['owned_min_s'],36)
        self.assertEqual(r['observed_service_cpu_s'],{'new':22,'one':10,'short':4})
        self.assertEqual(proof.summary([proof.interval(a,b)],'a',1)['contributors'],
                         {'new':22,'one':10,'short':4})

    def test_only_owned_time_can_meet_target_and_full_window_is_explicit(self):
        w=proof.interval(self.snapshot(0,0,0),self.snapshot(60,0,115_000_000_000))
        report=proof.summary([w],'a',0.95)
        self.assertEqual(report['status'],'met')
        self.assertFalse(report['full_window'])
        self.assertTrue(proof.summary([w]*15,'a',0.95)['full_window'])
        self.assertEqual(proof.summary([w],'a',1)['status'],'unproven')

    def test_epoch_change_gap_and_counter_reset_cannot_produce_proof(self):
        a=self.snapshot(0,100,100)
        for b in [self.snapshot(60,150,120,epoch='new'),self.snapshot(400,150,120),
                  self.snapshot(60,50,120),self.snapshot(60,150,120,cpus=(0,))]:
            self.assertIsNone(proof.interval(a,b))

    def test_drain_retains_the_previous_active_period_without_regrading_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            a=self.snapshot(100,0,0); b=self.snapshot(160,3000,0)
            w=proof.interval(a,b)
            (root/'allocation-proof.json').write_text(json.dumps({'snapshot':b,'windows':[w]}))
            cfg={'runtime':root,'file':root/'CPU.md','projects':{'a':{}}}
            inactive={'a':{'usable':[],'active':False}}
            with patch.object(proof,'epoch',return_value='new'),patch.object(proof.time,'monotonic',return_value=220):
                result=proof.observe(cfg,[],inactive,219,'new',lambda p,v:p.write_text(json.dumps(v)))
            self.assertEqual(result['a']['status'],'inactive')
            previous=result['a']['previous_period']
            self.assertEqual(previous['status'],'missed')
            self.assertEqual(previous['capacity_cpu_s'],120)
            self.assertFalse(previous['full_window'])
