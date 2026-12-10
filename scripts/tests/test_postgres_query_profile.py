"""Numeric profiling contract; no production transport is used."""
import copy
import sys
import os
import uuid
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'operations'))
import postgres_query_profile as p
import test_monitor_postgres_acceptance as native


def fixture():
    row = dict(queryId='42', userId=10, dbId=5, toplevel=True,statsSince='since')
    row.update({key: 10 for key in p.COUNTERS})
    return dict(version=1, at=100, identity=dict(systemId='123', major=17,
        serverVersion=170002, postmaster='start', databases=['postgres']),
        databases=[dict(database='postgres', state='verified', reset='reset',
            dealloc=0, rows=[row])])


class ProfileTests(unittest.TestCase):
    def test_config_rejects_extra_and_incomplete_identity(self):
        good = dict(postgresContainer='hrms-postgres', systemId='123', databases=['postgres'])
        self.assertEqual(p.config(good), good)
        for change in [dict(sql='select secret'), dict(databases=['z','a']), dict(systemId=''), dict(databases=[])]:
            with self.assertRaises(ValueError): p.config(good | change)

    def test_compare_numeric_delta_and_rank(self):
        before = fixture(); after = copy.deepcopy(before); after['at'] = 110
        after['databases'][0]['rows'][0]['calls'] += 2
        after['databases'][0]['rows'][0]['total_exec_time'] += 30
        result = p.compare(before, after)
        self.assertEqual(result['queries'][0]['calls'], 2)
        self.assertEqual(result['queries'][0]['total_exec_time'], 30)

    def test_reject_reset_restart_eviction_negative_or_missing_keys(self):
        before = fixture()
        for mutate in [lambda a: a['identity'].update(postmaster='restart'),
                       lambda a: a['databases'][0].update(reset='new'),
                       lambda a: a['databases'][0].update(dealloc=1),
                       lambda a: a['databases'][0]['rows'][0].update(statsSince='reset'),
                       lambda a: a['databases'][0]['rows'][0].update(calls=1),
                       lambda a: a['databases'][0].update(rows=[])]:
            after = copy.deepcopy(before); after['at'] = 110; mutate(after)
            with self.assertRaises(ValueError): p.compare(before, after)

    def test_unverified_is_never_workload_delta(self):
        before = fixture(); before['databases'][0] = dict(database='postgres', state='unverified')
        after = copy.deepcopy(before); after['at'] = 110
        with self.assertRaises(ValueError): p.compare(before, after)

    def test_fixed_sql_never_reads_statement_text(self):
        sql = p.stats_sql('public')
        self.assertNotIn('query,', sql)
        self.assertNotIn('query::', sql)
        self.assertIn('LIMIT 1001', sql)
        self.assertIn('pg_stat_statements_info', sql)

    def test_reject_secret_field_nonfinite_and_boolean_counter(self):
        for change in [dict(query='secret'), dict(calls=float('nan')), dict(calls=True)]:
            data = fixture(); data['databases'][0]['rows'][0].update(change)
            with self.assertRaises(ValueError): p.validate_snapshot(data)

    def test_snapshot_checks_inventory_and_explicit_missing_extension(self):
        identity = fixture()['identity']; queries = []
        def run(args, input=None):
            queries.append(input)
            return p.json.dumps(None if 'pg_extension' in input else identity)
        settings = dict(postgresContainer='fixture',systemId='123',databases=['postgres'])
        result = p.snapshot(settings,run)
        self.assertEqual(result['databases'],[dict(database='postgres',state='unverified')])
        self.assertTrue(all('BEGIN READ ONLY' in q and "statement_timeout='5s'" in q and "lock_timeout='1s'" in q for q in queries))
        with self.assertRaises(ValueError): p.snapshot(settings | dict(databases=['other']),run)

    def test_overflow_and_unsupported_major_fail_closed(self):
        data = fixture(); data['databases'][0]['rows'] *= 1001
        with self.assertRaisesRegex(ValueError,'STATEMENT_LIMIT'): p.validate_snapshot(data)
        data = fixture(); data['identity'].update(major=18,serverVersion=180000)
        with self.assertRaisesRegex(ValueError,'UNSUPPORTED'): p.validate_snapshot(data)

    def test_pg16_snapshot_has_no_false_reset_continuity(self):
        before = fixture(); before['identity'].update(major=16,serverVersion=160001)
        before['databases'][0]['rows'][0]['statsSince'] = None
        after = copy.deepcopy(before); after['at'] += 10
        self.assertIs(p.validate_snapshot(before), before)
        with self.assertRaisesRegex(ValueError,'PG16_RESET_CONTINUITY_UNVERIFIED'): p.compare(before,after)
        self.assertIn("'statsSince',NULL::text",p.stats_sql('public',16))

    def test_output_is_exclusive_and_oversized_output_leaves_no_file(self):
        directory = Path(__file__).resolve().parents[3] / 'outputs' / ('profile-test-'+uuid.uuid4().hex)
        directory.mkdir(mode=0o777 if os.name == 'nt' else 0o700)
        path = directory / 'private.json'
        try:
            p.private_write(path,dict(safe=1))
            with self.assertRaises(FileExistsError): p.private_write(path,dict(safe=2))
            self.assertEqual(p.json.loads(path.read_text()),dict(safe=1))
            overflow = directory / 'overflow.json'
            with self.assertRaisesRegex(ValueError,'FILE_LIMIT'): p.private_write(overflow,'x'*p.MAX_BYTES)
            self.assertFalse(overflow.exists())
        finally:
            if path.exists(): path.unlink()
            directory.rmdir()


@unittest.skipUnless(native.RUN_NATIVE and (native.BIN / ('initdb'+native.SUFFIX)).is_file(),
                     'Explicit --run-native with native PostgreSQL 17 is required')
class NativeProfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): native.NativeMonitorAcceptance.setUpClass()

    @classmethod
    def tearDownClass(cls): native.NativeMonitorAcceptance.tearDownClass()

    def test_fixed_sql_on_isolated_pg17_numeric_views_and_missing_extension(self):
        sql = native.NativeMonitorAcceptance.sql
        identity = p.json.loads(sql(p.IDENTITY_SQL))
        self.assertEqual(identity['major'],17)
        self.assertEqual(identity['databases'],['metadata','postgres'])
        self.assertIsNone(p.json.loads(sql(p.EXTENSION_SQL)))
        # Only disposable fixture objects; exercise production SQL without installing an extension.
        fields = ','.join('10::bigint AS '+key for key in p.COUNTERS)
        sql('CREATE VIEW public.pg_stat_statements AS SELECT 42::bigint AS queryid, '
            '10::oid AS userid,(SELECT oid FROM pg_database WHERE datname=current_database()) AS dbid,'
            'true AS toplevel,now() AS stats_since,'+fields+'; CREATE VIEW public.pg_stat_statements_info AS '
            "SELECT now() AS stats_reset,0::bigint AS dealloc;")
        result = p.json.loads(sql('BEGIN READ ONLY; SET LOCAL statement_timeout=\'5s\'; '
                                  "SET LOCAL lock_timeout='1s'; "+p.stats_sql('public')+' COMMIT;'))
        self.assertEqual(result['rows'][0]['queryId'],'42')
        self.assertEqual(result['rows'][0]['wal_bytes'],10)


if __name__ == '__main__': unittest.main()
