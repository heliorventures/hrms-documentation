"""UTC cron controls and observation freshness, with no external processes."""
import datetime as dt
import hashlib
import json
import io
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'operations'))


class CronTests(unittest.TestCase):
    def module(self):
        import job_schedule
        return job_schedule

    def test_numeric_grammar_calendar_and_day_or_semantics(self):
        cron = self.module().Cron('*/5 9-17 * * 1-5')
        self.assertTrue(cron.matches(dt.datetime(2026, 12, 7, 9, 10, tzinfo=dt.timezone.utc)))
        self.assertFalse(cron.matches(dt.datetime(2026, 12, 6, 9, 10, tzinfo=dt.timezone.utc)))
        either = self.module().Cron('0 0 1 * 1')
        self.assertTrue(either.matches(dt.datetime(2026, 12, 7, tzinfo=dt.timezone.utc)))
        self.assertTrue(either.matches(dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)))
        sunday = self.module().Cron('0 0 * * 7')
        self.assertTrue(sunday.matches(dt.datetime(2026, 12, 6, tzinfo=dt.timezone.utc)))
        self.module().Cron('0 0 29 2 *')  # leap day is possible

    def test_invalid_or_impossible_expression_is_rejected(self):
        for value in ['60 * * * *', '* 24 * * *', '* * 0 * *', '* * * 13 *',
                      '* * * * 8', '*/0 * * * *', '5-1 * * * *', '@daily',
                      '0 0 31 2 *', '* * * * *\n', '* * * * *; id', '0/2 * * * *']:
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.module().Cron(value)

    def test_slot_once_skip_no_catchup_and_configuration_change(self):
        m = self.module(); now = dt.datetime(2026, 12, 7, 9, 10, tzinfo=dt.timezone.utc).timestamp()
        policy = {'host': {'enabled': True, 'reconciliationCron': '*/5 * * * *'}}
        first = m.JobSchedules(policy, {}, now)
        self.assertTrue(first.due('host'))
        first.record('host', {'host': {'availableBytes': 7}})
        cache = first.cache
        again = m.JobSchedules(policy, cache, now+20)
        self.assertFalse(again.due('host'))
        self.assertEqual(again.observation('host')['host']['availableBytes'], 7)
        self.assertEqual(again.metadata('host')['observedAt'], now)
        self.assertFalse(m.JobSchedules(policy, cache, now+121).due('host'))
        self.assertEqual(m.JobSchedules(policy, cache, now+121).metadata('host')['state'], 'expired')
        changed = {'host': {'enabled': True, 'reconciliationCron': '0 * * * *'}}
        self.assertEqual(m.JobSchedules(changed, cache, now+20).observation('host'), {})
        self.assertEqual(m.JobSchedules(policy, cache, now+20, context={'target':'changed'}).observation('host'), {})
        self.assertFalse(m.JobSchedules(policy, {}, now+121).due('host'))

    def test_disabled_job_retains_no_cache_and_no_callbacks(self):
        m=self.module(); jobs=m.JobSchedules({'postgres': {'enabled': False}}, {}, 1000)
        self.assertFalse(jobs.due('postgres'))
        self.assertEqual(jobs.observation('postgres'), {})
        self.assertEqual(jobs.metadata('postgres')['state'], 'disabled')
        for policy in [{'arbitrary': {'enabled': True}}, {'host': {'enabled': 'false'}},
                       {'host': {'enabled': True, 'command': 'id'}},
                       {'host': {'enabled': True, 'maxAgeSeconds': 0}}]:
            with self.subTest(policy=policy), self.assertRaises(ValueError):
                m.JobSchedules(policy, {}, 1000)


class MonitorContinuityTests(unittest.TestCase):
    def observe(self, now, previous=None, observed_at=None, state='observed', cron=True):
        from test_infrastructure_monitor import config, evidence
        from infrastructure_monitor import evaluate
        c = config()
        names = ['host', 'containers', 'kafka', 'postgres', 'clickhouse']
        c['jobs'] = {name: dict(enabled=True, maxAgeSeconds=600,
                               **({'reconciliationCron': '*/5 * * * *'} if cron else {}))
                     for name in names}
        c['clickhouse'] = dict(container='ch-test', configFile='/etc/monitor.xml', trackedLimitBytes=100)
        d = evidence()
        d['host']['availableBytes'] = 1
        d['containers'][0]['memoryBytes'] = 99
        d['groups'][0]['partitions'][0]['end'] = 10
        d['clickhouse'] = dict(trackedBytes=99)
        d['jobSchedules'] = {name: dict(state=state, observedAt=now if observed_at is None else observed_at)
                             for name in names}
        return evaluate(c, d, previous or {}, now)

    def checks(self, result):
        return {row['id']: row for row in result['checks']}

    def test_five_minute_fresh_samples_escalate_pressure_and_detect_stall(self):
        first = self.observe(1200)
        result = self.observe(1500, first['samples'])
        checks = self.checks(result)
        for key in ['host-memory', 'container:pg-test', 'group:reader', 'clickhouse-memory']:
            with self.subTest(key=key): self.assertEqual(checks[key]['status'], 'critical')
        self.assertEqual(checks['slot:source_slot']['code'], 'CDC_FEEDBACK_NOT_OBSERVED')

    def test_cached_observation_never_advances_alert_time(self):
        first = self.observe(1200)
        cached = self.observe(1440, first['samples'], observed_at=1200)
        self.assertEqual(cached['samples'], first['samples'])
        self.assertEqual(self.checks(cached)['host-memory']['status'], 'warning')
        self.assertEqual(self.checks(cached)['slot:source_slot']['code'], 'OK')

    def test_expired_or_disabled_observation_breaks_continuity(self):
        first = self.observe(1200)
        for state in ['expired', 'disabled', 'unobserved']:
            with self.subTest(state=state):
                gap = self.observe(1440, first['samples'], observed_at=1200, state=state)
                self.assertEqual(gap['samples'], {})
                fresh = self.observe(1500, gap['samples'])
                self.assertEqual(self.checks(fresh)['host-memory']['status'], 'warning')
                self.assertEqual(self.checks(fresh)['slot:source_slot']['code'], 'OK')

    def test_missing_runs_past_freshness_and_clock_reversal_reset_history(self):
        first = self.observe(1200)
        for now in [1801, 1199]:
            with self.subTest(now=now):
                checks = self.checks(self.observe(now, first['samples']))
                self.assertEqual(checks['host-memory']['status'], 'warning')
                self.assertEqual(checks['slot:source_slot']['code'], 'OK')

    def test_unscheduled_monitor_keeps_existing_continuity_bound(self):
        first = self.observe(1200, cron=False)
        checks = self.checks(self.observe(1500, first['samples'], cron=False))
        self.assertEqual(checks['host-memory']['status'], 'warning')
        self.assertEqual(checks['slot:source_slot']['code'], 'OK')

    def test_source_reconnect_and_real_progress_reset_stall_history(self):
        for change in [dict(activePid=2), dict(replyMicros='99'), dict(confirmedLsn='0/10')]:
            with self.subTest(change=change):
                first = self.observe(1200)
                first['samples']['slot:source_slot'].update(change)
                fresh = self.observe(1500, first['samples'])
                self.assertEqual(self.checks(fresh)['slot:source_slot']['code'], 'OK')

    def test_slow_monitor_does_no_extra_collection_and_config_change_resets(self):
        from test_infrastructure_monitor import config, state_directory
        from job_schedule import FAMILIES
        from monitor_collectors import Collectors
        from infrastructure_monitor import run
        c = config(); c['jobs'] = {name: dict(enabled=False) for name in FAMILIES}
        c['jobs']['host'] = dict(enabled=True, reconciliationCron='*/5 * * * *', maxAgeSeconds=600)
        with state_directory() as directory:
            c['stateDirectory'] = directory
            collector = Collectors(c, run=lambda *_a, **_k: self.fail('unexpected database/process call'))
            with mock.patch.object(collector, 'host', return_value=dict(availableBytes=1, totalBytes=100)) as host:
                first = run(c, collect=collector.collect, now=1200)
                for now in [1260, 1320, 1380, 1440]:
                    cached = run(c, collect=collector.collect, now=now)
                    self.assertEqual(self.checks(cached)['host-memory']['status'], 'warning')
                self.assertEqual(host.call_count, 1)
                fresh = run(c, collect=collector.collect, now=1500)
                self.assertEqual(host.call_count, 2)
                self.assertEqual(self.checks(fresh)['host-memory']['status'], 'critical')
                c['thresholds'] = dict(sustainedSeconds=180)
                changed = run(c, collect=collector.collect, now=1800)
                self.assertEqual(host.call_count, 3)
                self.assertEqual(self.checks(changed)['host-memory']['status'], 'warning')

    def test_failed_scheduled_collection_breaks_history(self):
        from test_infrastructure_monitor import config, state_directory
        from job_schedule import FAMILIES
        from monitor_collectors import Collectors
        from infrastructure_monitor import run
        c = config(); c['jobs'] = {name: dict(enabled=False) for name in FAMILIES}
        c['jobs']['host'] = dict(enabled=True, reconciliationCron='*/5 * * * *', maxAgeSeconds=600)
        with state_directory() as directory:
            c['stateDirectory'] = directory
            collector = Collectors(c, run=lambda *_a, **_k: self.fail('unexpected database/process call'))
            low = dict(availableBytes=1, totalBytes=100)
            with mock.patch.object(collector, 'host', side_effect=[low, RuntimeError('unavailable'), low]):
                run(c, collect=collector.collect, now=1200)
                missing = run(c, collect=collector.collect, now=1500)
                self.assertEqual(self.checks(missing)['host-memory']['status'], 'unknown')
                fresh = run(c, collect=collector.collect, now=1800)
                self.assertEqual(self.checks(fresh)['host-memory']['status'], 'warning')


class MonitorPolicyTests(unittest.TestCase):
    def test_persisted_cache_survives_run_without_retimestamping_and_inventory_has_no_io(self):
        from test_infrastructure_monitor import config, state_directory
        from job_schedule import FAMILIES
        from monitor_collectors import Collectors
        from infrastructure_monitor import run
        import check_runtime
        c=config(); c['jobs']={name: {'enabled': False} for name in FAMILIES}
        c['jobs']['host']={'enabled': True, 'reconciliationCron': '* * * * *'}
        with state_directory() as directory:
            c['stateDirectory']=directory
            collector=Collectors(c,run=lambda *_a,**_k: self.fail('disabled I/O'))
            with mock.patch.object(collector,'host',return_value={'availableBytes': 5}) as host:
                first=run(c,collect=collector.collect,now=1200)
                again=run(c,collect=collector.collect,now=1220)
            self.assertEqual(host.call_count,1)
            self.assertEqual(again['jobSchedules']['host']['observedAt'],1200)
            self.assertEqual(first['jobSchedules']['host']['durationMs'],again['jobSchedules']['host']['durationMs'])
            path=Path(directory)/'config.json'; path.write_text(json.dumps(c)); path.chmod(0o600)
            output=io.StringIO()
            with mock.patch.object(sys,'argv',['check_runtime.py','--mode','infrastructure','--config',str(path),'--list-jobs']), \
                 mock.patch('monitor_collectors.Collectors',side_effect=AssertionError('listing collected data')), \
                 mock.patch('sys.stdout',output):
                self.assertEqual(check_runtime.main(),0)
            self.assertEqual(len(json.loads(output.getvalue())['jobs']),8)
            self.assertNotIn('systemId',output.getvalue())

    def test_legacy_coverage_cache_is_invalidated_when_target_or_policy_changes(self):
        from test_infrastructure_monitor import config
        from job_schedule import FAMILIES
        from monitor_collectors import Collectors
        c=config(); c['jobs']={name: {'enabled': False} for name in FAMILIES}
        c['jobs']['coverage']={'enabled': True}
        c['inventory']['coverage']=[dict(id='o', database='metadata',
            organizationId='00000000-0000-4000-8000-000000000001', tenantId='00000000-0000-4000-8000-000000000002',
            membershipId='00000000-0000-4000-8000-000000000003', membershipVersion=1,topic='events',partitions=[0])]
        digest=hashlib.sha256(json.dumps(c,sort_keys=True).encode()).hexdigest()
        prior={'__configSha256':digest,'o':dict(at=1000,row=dict(id='o',markerId='old'))}
        c['diskPath']=str(Path.cwd()/'changed-target')
        collector=Collectors(c,run=lambda *_a,**_k: self.fail('disabled family I/O'))
        with mock.patch.object(collector,'query',return_value=dict(markerId='fresh')) as query:
            result=collector.collect(cached=prior,now=1100)
        self.assertEqual(result['coverage'][0]['markerId'],'fresh')
        self.assertEqual(query.call_count,1)

    def test_cached_postgres_sample_does_not_invent_a_new_feedback_stall(self):
        from test_infrastructure_monitor import config, evidence
        from infrastructure_monitor import evaluate
        c=config(); c['jobs']={'postgres': {'enabled': True, 'reconciliationCron': '*/5 * * * *', 'maxAgeSeconds': 300}}
        data=evidence(); data['jobSchedules']={'postgres': {'state': 'observed', 'observedAt': 1000}}
        previous={'slot:source_slot': dict(at=1000,activePid=1,replyMicros='100',confirmedLsn='0/20',lastProgressAt=900)}
        result=evaluate(c,data,previous,1100)
        slot=next(r for r in result['checks'] if r['id']=='slot:source_slot')
        self.assertEqual(slot['code'], 'OK')
        self.assertEqual(slot['metadata']['observationAtUtc'], '1970-01-01T00:16:40+00:00')
        self.assertEqual(result['samples']['slot:source_slot'], previous['slot:source_slot'])

    def test_disabled_families_do_no_io_and_scheduled_host_cache_keeps_time(self):
        from test_infrastructure_monitor import config
        from job_schedule import FAMILIES
        from monitor_collectors import Collectors
        c=config(); c['jobs']={name: {'enabled': False} for name in FAMILIES}
        c['jobs']['host']={'enabled': True, 'reconciliationCron': '* * * * *'}
        collector=Collectors(c, run=lambda *_args, **_kw: self.fail('external process invoked'))
        with mock.patch.object(collector, 'postgres', side_effect=AssertionError('disabled PG queried')), \
             mock.patch.object(collector, 'host', return_value={'availableBytes': 7}) as host:
            first=collector.collect(now=1200)
            self.assertNotIn('postgres', first)
            self.assertEqual(first['jobSchedules']['postgres']['state'], 'disabled')
            again=collector.collect(cached={'__jobs': first['jobCache']}, now=1220)
            self.assertEqual(again['host'], {'availableBytes': 7})
            self.assertEqual(again['jobSchedules']['host']['observedAt'], 1200)
            self.assertGreaterEqual(first['jobSchedules']['host']['durationMs'], 0)
            self.assertEqual(first['jobSchedules']['host']['durationMs'], again['jobSchedules']['host']['durationMs'])
            self.assertEqual(host.call_count, 1)

    def test_disabled_check_and_cached_capacity_cannot_claim_fresh_health(self):
        from test_infrastructure_monitor import config, evidence
        from infrastructure_monitor import evaluate
        c=config(); c['jobs']={'postgres': {'enabled': False}}
        data=evidence(); data['jobSchedules']={'postgres': {'state': 'disabled', 'observedAt': None}}
        result=evaluate(c, data, {}, 1000)
        self.assertIsNone(result['connectionObservation'])
        self.assertEqual(next(r for r in result['checks'] if r['id']=='postgres')['status'], 'unknown')
        c['jobs']={'postgres': {'enabled': True, 'reconciliationCron': '*/5 * * * *'}}
        data['jobSchedules']['postgres']={'state': 'observed', 'observedAt': 960}
        data['postgres'].update(normalReservedConnections=0,superuserReservedConnections=3,
            maxWalSenders=10,maxReplicationSlots=10,clients=[dict(database='metadata',role='app',connections=4)])
        result=evaluate(c, data, {}, 1000)
        self.assertEqual(result['connectionObservation']['observedAtUtc'], '1970-01-01T00:16:00Z')


if __name__ == '__main__': unittest.main()
